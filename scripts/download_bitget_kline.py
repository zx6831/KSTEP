"""Download Bitget USDT futures 1m bars and aggregate them locally."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import sys
import threading
import time
from calendar import monthrange
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ai_quant_factors.bitget.minute_coverage import minute_coverage  # noqa: E402
from ai_quant_factors.bitget.market_storage import archive_path as canonical_archive, bars_path, data_root, record_dataset

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = "https://api.bitget.com"
HISTORY_PATH = "/api/v3/market/history-candles"
TIME_PATH = "/api/v3/market/time"
MINUTE_MS = 60_000
CATEGORY = "USDT-FUTURES"
AGGREGATIONS = {
    "5m": ("5min", 5), "15m": ("15min", 15), "30m": ("30min", 30),
    "1h": ("1h", 60), "4h": ("4h", 240), "1d": ("1D", 1440),
}


class DownloadError(RuntimeError):
    pass


class PublicClient:
    """Thread-safe public client with a global request-rate cap."""

    def __init__(self, rate: float) -> None:
        if not 0 < rate <= 18:
            raise ValueError("rate must be > 0 and <= 18 requests/second")
        self.local = threading.local()
        self.rate_lock = threading.Lock()
        self.interval = 1 / rate
        self.next_request = 0.0
        self.request_count = 0

    def _session(self) -> requests.Session:
        session = getattr(self.local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = "vnpy-bitget-kline/1.0"
            self.local.session = session
        return session

    def get(self, path: str, params: dict[str, str] | None = None) -> Any:
        last_error: Exception | None = None
        for attempt in range(8):
            with self.rate_lock:
                now = time.monotonic()
                if now < self.next_request:
                    time.sleep(self.next_request - now)
                self.next_request = max(time.monotonic(), self.next_request) + self.interval
                self.request_count += 1
            try:
                response = self._session().get(
                    BASE_URL + path, params=params, timeout=(8, 30)
                )
                if response.status_code == 429 or response.status_code >= 500:
                    retry_after = response.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after else min(2**attempt, 30))
                    continue
                response.raise_for_status()
                document = response.json()
                if str(document.get("code")) != "00000":
                    raise DownloadError(
                        f"Bitget code={document.get('code')}, msg={document.get('msg')}"
                    )
                return document.get("data")
            except (requests.RequestException, ValueError, DownloadError) as exc:
                last_error = exc
                if attempt < 7:
                    time.sleep(min(2**attempt, 30))
        raise DownloadError(f"request failed after retries: {last_error}")

    def server_time_ms(self) -> int:
        return int(self.get(TIME_PATH)["serverTime"])

    def close(self) -> None:
        session = getattr(self.local, "session", None)
        if session is not None:
            session.close()

class Archive:
    """SQLite source of truth with a durable cursor after every API page."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS candles(
              timestamp_ms INTEGER PRIMARY KEY,
              open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
              close REAL NOT NULL, base_volume REAL NOT NULL,
              quote_turnover REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS metadata(
              key TEXT PRIMARY KEY, value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pages(
              start_ms INTEGER PRIMARY KEY,
              end_ms INTEGER NOT NULL,
              row_count INTEGER NOT NULL
            );
            """
        )

    def meta(self, key: str) -> str | None:
        row = self.db.execute(
            "SELECT value FROM metadata WHERE key=?", (key,)
        ).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: object) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO metadata(key,value) VALUES (?,?)",
            (key, str(value)),
        )

    def initialize(self, symbol: str, start_ms: int, end_ms: int) -> int:
        checks = {"symbol": symbol, "start_ms": start_ms, "end_ms": end_ms}
        for key, wanted in checks.items():
            existing = self.meta(key)
            if existing is not None and str(wanted) != existing:
                raise DownloadError(
                    f"archive {key}={existing}, requested {wanted}; use another --data-dir"
                )
            self.set_meta(key, wanted)
        self.set_meta("category", CATEGORY)
        cursor = int(self.meta("cursor_ms") or end_ms)
        self.set_meta("cursor_ms", cursor)
        self.set_meta("status", "downloading")
        self.db.commit()
        return cursor

    def store_page(self, rows: list[tuple], start_ms: int, end_ms: int) -> None:
        self.db.executemany(
            """INSERT OR REPLACE INTO candles
               (timestamp_ms,open,high,low,close,base_volume,quote_turnover)
               VALUES (?,?,?,?,?,?,?)""",
            rows,
        )
        self.db.execute(
            "INSERT OR REPLACE INTO pages(start_ms,end_ms,row_count) VALUES (?,?,?)",
            (start_ms, end_ms, len(rows)),
        )
        self.db.commit()

    def completed_pages(self) -> set[tuple[int, int]]:
        completed = set()
        for left, right in self.db.execute("SELECT start_ms,end_ms FROM pages"):
            if left % MINUTE_MS or right % MINUTE_MS or left >= right:
                continue
            present, expected = minute_coverage(self.db, left, right)
            if present == expected:
                completed.add((left, right))
        return completed

    def import_range(
        self, source_path: Path, start_ms: int, end_ms: int
    ) -> dict[str, Any]:
        """Import reusable candles and exact page checkpoints atomically."""
        source = sqlite3.connect(source_path)
        try:
            metadata = dict(source.execute("SELECT key,value FROM metadata"))
        finally:
            source.close()
        if metadata.get("status") != "complete":
            raise DownloadError(f"reuse archive is not complete: {source_path}")
        if metadata.get("symbol") != self.meta("symbol"):
            raise DownloadError(f"reuse archive symbol mismatch: {source_path}")
        if metadata.get("category") != CATEGORY:
            raise DownloadError(f"reuse archive category mismatch: {source_path}")
        if int(metadata["end_ms"]) != end_ms:
            raise DownloadError(f"reuse archive end time mismatch: {source_path}")

        before_rows = self.count()
        before_pages = self.db.execute("SELECT count(*) FROM pages").fetchone()[0]
        self.db.execute("ATTACH DATABASE ? AS reuse_archive", (str(source_path),))
        try:
            self.db.execute(
                """INSERT OR REPLACE INTO candles
                   SELECT * FROM reuse_archive.candles
                   WHERE timestamp_ms>=? AND timestamp_ms<?""",
                (start_ms, end_ms),
            )
            self.db.execute(
                """INSERT OR REPLACE INTO pages
                   SELECT * FROM reuse_archive.pages
                   WHERE start_ms>=? AND end_ms<=?""",
                (start_ms, end_ms),
            )
            self.set_meta("reused_from", str(source_path.resolve()))
            self.db.commit()
        finally:
            self.db.execute("DETACH DATABASE reuse_archive")
        return {
            "source": str(source_path.resolve()),
            "rows_imported": self.count() - before_rows,
            "pages_imported": self.db.execute("SELECT count(*) FROM pages").fetchone()[0] - before_pages,
        }

    def count(self) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM candles").fetchone()[0])

    def finish(self) -> None:
        self.set_meta("status", "complete")
        self.db.commit()

    def timestamps(self) -> list[int]:
        return [
            row[0] for row in self.db.execute(
                "SELECT timestamp_ms FROM candles ORDER BY timestamp_ms"
            )
        ]

    def frame(self, start_ms: int, end_ms: int) -> pd.DataFrame:
        frame = pd.read_sql_query(
            """SELECT timestamp_ms,open,high,low,close,base_volume,quote_turnover
               FROM candles WHERE timestamp_ms>=? AND timestamp_ms<?
               ORDER BY timestamp_ms""",
            self.db,
            params=(start_ms, end_ms),
        )
        if not frame.empty:
            frame["datetime"] = pd.to_datetime(
                frame.pop("timestamp_ms"), unit="ms", utc=True
            )
            frame.set_index("datetime", inplace=True)
        return frame

    def close(self) -> None:
        self.db.close()


def floor_minute(value: int) -> int:
    return value // MINUTE_MS * MINUTE_MS


def years_before(value: int, years: int) -> int:
    current = datetime.fromtimestamp(value / 1000, timezone.utc)
    year = current.year - years
    day = min(current.day, monthrange(year, current.month)[1])
    return int(current.replace(year=year, day=day).timestamp() * 1000)


def reusable_archive(
    data_dir: Path, target_path: Path, symbol: str, years: int
) -> tuple[Path, int, int] | None:
    """Find the longest complete shorter archive to seed a new year archive."""
    candidates: list[tuple[int, int, Path]] = []
    pattern = f"{symbol}_{CATEGORY}_1m_*y.sqlite"
    for path in data_dir.glob(pattern):
        if path.resolve() == target_path.resolve():
            continue
        try:
            db = sqlite3.connect(path)
            try:
                metadata = dict(db.execute("SELECT key,value FROM metadata"))
            finally:
                db.close()
            if (
                metadata.get("status") != "complete"
                or metadata.get("symbol") != symbol
                or metadata.get("category") != CATEGORY
            ):
                continue
            source_start = int(metadata["start_ms"])
            source_end = int(metadata["end_ms"])
            requested_start = floor_minute(years_before(source_end, years))
            if source_start <= requested_start or source_start >= source_end:
                continue
            candidates.append((source_end - source_start, source_end, path))
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
            continue
    if not candidates:
        return None
    _, end_ms, path = max(candidates, key=lambda item: (item[0], item[1]))
    return path, floor_minute(years_before(end_ms, years)), end_ms


def parse_rows(data: Any, start_ms: int, end_ms: int) -> list[tuple]:
    if not isinstance(data, list):
        raise DownloadError("unexpected response type")
    parsed: dict[int, tuple] = {}
    for row in data:
        if not isinstance(row, list) or len(row) < 7:
            raise DownloadError("malformed candle row")
        timestamp = int(row[0])
        if timestamp % MINUTE_MS or not start_ms <= timestamp < end_ms:
            continue
        values = tuple(float(item) for item in row[1:7])
        if not all(math.isfinite(item) for item in values):
            raise DownloadError("non-finite candle value")
        open_, high, low, close, volume, turnover = values
        if min(open_, high, low, close) <= 0 or min(volume, turnover) < 0:
            raise DownloadError("invalid price or volume")
        if high < max(open_, low, close) or low > min(open_, high, close):
            raise DownloadError("inconsistent OHLC")
        item = (timestamp, *values)
        if timestamp in parsed and parsed[timestamp] != item:
            raise DownloadError(f"conflicting duplicate at {timestamp}")
        parsed[timestamp] = item
    return [parsed[key] for key in sorted(parsed)]


def download(
    archive: Archive,
    client: PublicClient,
    symbol: str,
    start_ms: int,
    end_ms: int,
) -> dict[str, Any]:
    archive.initialize(symbol, start_ms, end_ms)
    windows: list[tuple[int, int]] = []
    right = end_ms
    while right > start_ms:
        left = max(start_ms, right - 100 * MINUTE_MS)
        windows.append((left, right))
        right = left
    pending = {}
    total = (end_ms - start_ms) // MINUTE_MS
    initial = 0
    for left, right in windows:
        present, expected = minute_coverage(archive.db, left, right)
        initial += present
        if present < expected:
            pending[left, right] = present
    started = time.monotonic()

    def fetch(window: tuple[int, int]) -> tuple[int, int, list[tuple]]:
        left, right = window
        data = client.get(
            HISTORY_PATH,
            {
                "category": CATEGORY, "symbol": symbol, "interval": "1m",
                "startTime": str(left), "endTime": str(right), "limit": "100",
            },
        )
        return left, right, parse_rows(data, left, right)

    incomplete = 0
    with tqdm(
        total=total, initial=initial, unit="min", dynamic_ncols=True,
        desc=f"{symbol} 1m",
    ) as progress, ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(fetch, window) for window in pending]
        for future in as_completed(futures):
            left, right, rows = future.result()
            archive.store_page(rows, left, right)
            present, expected = minute_coverage(archive.db, left, right)
            incomplete += expected - present
            progress.update(present - pending[left, right])
            elapsed = max(time.monotonic() - started, 0.001)
            progress.set_postfix(
                rows=archive.count(), req=client.request_count,
                req_s=f"{client.request_count / elapsed:.1f}",
            )
    if incomplete:
        archive.set_meta("status", "incomplete")
        archive.db.commit()
        raise DownloadError(f"{symbol}: {incomplete} missing minutes; saved available rows, retry to fill gaps")
    archive.finish()
    return {
        "pages_this_run": len(pending), "requests_this_run": client.request_count,
        "rows_total": archive.count(),
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }

def gap_report(timestamps: list[int], start_ms: int, end_ms: int) -> dict[str, Any]:
    ranges: list[dict[str, Any]] = []
    missing_total = 0
    previous = start_ms - MINUTE_MS
    for current in [*timestamps, end_ms]:
        expected = previous + MINUTE_MS
        if current > expected:
            missing = (current - expected) // MINUTE_MS
            missing_total += missing
            if len(ranges) < 10_000:
                ranges.append({
                    "start_utc": datetime.fromtimestamp(expected / 1000, timezone.utc).isoformat(),
                    "end_exclusive_utc": datetime.fromtimestamp(current / 1000, timezone.utc).isoformat(),
                    "missing_minutes": missing,
                })
        previous = current
    return {"missing_minutes": missing_total, "gap_count": len(ranges), "ranges": ranges}


def aggregate(frame: pd.DataFrame, rule: str, expected: int) -> pd.DataFrame:
    grouped = frame.resample(rule, origin="epoch", label="left", closed="left")
    result = grouped.agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), base_volume=("base_volume", "sum"),
        quote_turnover=("quote_turnover", "sum"), source_count=("close", "count"),
    )
    result = result[result["source_count"] == expected].copy()
    result["complete"] = True
    return result


def _guard_parquet_output(target: Path, allowed_root: Path | None, forbidden_root: Path | None) -> None:
    if allowed_root is None and forbidden_root is None:
        return
    for candidate in (target.parent, target, target.with_suffix('.tmp.parquet')):
        resolved = candidate.resolve()
        if forbidden_root is not None and resolved.is_relative_to(forbidden_root):
            raise ValueError("禁止直接写入共享公共缓存目录，请显式指定独立缓存路径")
        if allowed_root is not None and not resolved.is_relative_to(allowed_root):
            raise ValueError("目标缓存分区路径越界，拒绝通过链接写入目录外")


def export_parquet(
    archive: Archive, root: Path, symbol: str, start_ms: int, end_ms: int,
    *, stop_event=None, forbidden_root: Path | None = None,
) -> dict[str, int]:
    allowed_root = root.resolve() if forbidden_root is not None else None
    forbidden_resolved = forbidden_root.resolve() if forbidden_root is not None else None
    counts = {"1m": 0, **{name: 0 for name in AGGREGATIONS}}
    cursor = datetime.fromtimestamp(start_ms / 1000, timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    end = datetime.fromtimestamp(end_ms / 1000, timezone.utc)
    months = (end.year - cursor.year) * 12 + end.month - cursor.month + 1
    with tqdm(total=months, unit="month", desc="Local aggregation") as progress:
        while cursor < end:
            if stop_event is not None and stop_event.is_set():
                from ai_quant_factors.bitget.cache_sync import SyncCancelled
                raise SyncCancelled()
            next_month = (
                cursor.replace(year=cursor.year + 1, month=1)
                if cursor.month == 12 else cursor.replace(month=cursor.month + 1)
            )
            left = max(start_ms, int(cursor.timestamp() * 1000))
            right = min(end_ms, int(next_month.timestamp() * 1000))
            frame = archive.frame(left, right)
            partition = Path(f"year={cursor.year:04d}") / f"month={cursor.month:02d}"
            if not frame.empty:
                source = frame.reset_index()
                source.insert(0, "symbol", symbol)
                source.insert(1, "category", CATEGORY)
                source["source_count"] = 1
                source["complete"] = True
                path = root / "1m" / partition / "data.parquet"
                _guard_parquet_output(path, allowed_root, forbidden_resolved)
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix('.tmp.parquet')
                _guard_parquet_output(path, allowed_root, forbidden_resolved)
                source.to_parquet(temporary, compression="zstd", index=False)
                temporary.replace(path)
                counts["1m"] += len(source)
                for name, (rule, expected) in AGGREGATIONS.items():
                    result = aggregate(frame, rule, expected).reset_index()
                    if result.empty:
                        continue
                    result.insert(0, "symbol", symbol)
                    result.insert(1, "category", CATEGORY)
                    output = root / name / partition / "data.parquet"
                    _guard_parquet_output(output, allowed_root, forbidden_resolved)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    temporary = output.with_suffix('.tmp.parquet')
                    _guard_parquet_output(output, allowed_root, forbidden_resolved)
                    result.to_parquet(temporary, compression="zstd", index=False)
                    temporary.replace(output)
                    counts[name] += len(result)
            cursor = next_month
            progress.update(1)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--years", type=int, default=3)
    parser.add_argument("--days", type=int, help="small verification window")
    parser.add_argument("--rate", type=float, default=15, help="req/s; max 18")
    parser.add_argument("--data-dir", type=Path, default=data_root())
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument(
        "--no-reuse", action="store_true",
        help="do not seed a new multi-year archive from a shorter complete archive",
    )
    args = parser.parse_args()
    args.data_dir = data_root(args.data_dir)
    symbol = args.symbol.strip().upper()
    try:
        archive_path = canonical_archive(symbol, args.data_dir)
    except ValueError as exc:
        parser.error(str(exc))
    if not 1 <= args.years <= 8:
        raise SystemExit("--years must be between 1 and 8")
    if args.days is not None and not 1 <= args.days <= 90:
        raise SystemExit("--days must be between 1 and 90")

    archive = Archive(archive_path)
    client = PublicClient(args.rate)
    try:
        if args.skip_download:
            start_ms = int(archive.meta("start_ms") or 0)
            end_ms = int(archive.meta("end_ms") or 0)
            if not start_ms or not end_ms or archive.meta("status") != "complete":
                raise DownloadError("No complete archive found for --skip-download")
            present, expected = minute_coverage(archive.db, start_ms, end_ms)
            if present != expected:
                raise DownloadError(f"Archive has {expected - present} missing minutes; rerun without --skip-download")
            download_result: dict[str, Any] = {
                "skipped": True, "rows_total": archive.count(),
            }
        else:
            saved_start = archive.meta("start_ms")
            saved_end = archive.meta("end_ms")
            reuse_result: dict[str, Any] | None = None
            if saved_start and saved_end:
                start_ms = int(saved_start)
                end_ms = int(saved_end)
            else:
                seed = (
                    reusable_archive(args.data_dir, archive_path, symbol, args.years)
                    if not args.days and not args.no_reuse else None
                )
                if seed:
                    seed_path, start_ms, end_ms = seed
                    archive.initialize(symbol, start_ms, end_ms)
                    reuse_result = archive.import_range(seed_path, start_ms, end_ms)
                    print(json.dumps({"reuse": reuse_result}, ensure_ascii=False))
                else:
                    end_ms = floor_minute(client.server_time_ms())
                    start_ms = (
                        floor_minute(
                            end_ms - int(timedelta(days=args.days).total_seconds() * 1000)
                        )
                        if args.days else floor_minute(years_before(end_ms, args.years))
                    )
            download_result = download(archive, client, symbol, start_ms, end_ms)
            if reuse_result:
                download_result["reuse"] = reuse_result

        gaps = gap_report(archive.timestamps(), start_ms, end_ms)
        dataset_root = bars_path(symbol,args.data_dir)
        counts = export_parquet(archive, dataset_root, symbol, start_ms, end_ms)
        report = {
            "symbol": symbol, "category": CATEGORY,
            "start_utc": datetime.fromtimestamp(start_ms / 1000, timezone.utc).isoformat(),
            "end_exclusive_utc": datetime.fromtimestamp(end_ms / 1000, timezone.utc).isoformat(),
            "api": {
                "endpoint": HISTORY_PATH,
                "official_limit_requests_per_second_per_ip": 20,
                "configured_requests_per_second": args.rate, "page_size": 100,
            },
            "download": download_result, "bars": counts, "gaps": gaps,
            "aggregation": {
                "timezone": "UTC", "intervals": list(AGGREGATIONS),
                "incomplete_buckets": "excluded",
            },
        }
        manifest = dataset_root / "manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(report, ensure_ascii=False, indent=2)
        manifest.write_text(payload, encoding="utf-8")
        print(json.dumps({
            "manifest": str(manifest.resolve()),
            "manifest_sha256": hashlib.sha256(payload.encode()).hexdigest(),
            "bars": counts, "missing_minutes": gaps["missing_minutes"],
        }, ensure_ascii=False))
    finally:
        client.close()
        archive.close()
        record_dataset(archive_path,symbol,args.data_dir)


if __name__ == "__main__":
    main()
