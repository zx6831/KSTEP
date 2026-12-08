"""Recover closed minute gaps durably, independently of chart lifetime."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import threading

from .market_storage import (
    data_root,
    local_sync_archive,
    local_sync_bars,
)

from .file_lock import exclusive_file_lock
from .gateway import api_symbol
from .history import CATEGORY, PublicMarket, fetch_history

MINUTE_MS = 60_000


@dataclass(frozen=True)
class SyncReport:
    checked_start_ms: int
    end_ms: int
    inserted: int
    gap_ranges: int
    database_bars: int = 0
    repaired_start_ms: int | None = None
    symbol: str = "BTCUSDT"
    by_symbol: dict = field(default_factory=dict, hash=False)


@dataclass(frozen=True)
class SyncStatus:
    state: str
    message: str
    report: SyncReport | None = None


class SyncCancelled(Exception):
    """The application stopped before the next durable update."""


def _check_stop(stop_event):
    if stop_event.is_set():
        raise SyncCancelled()


def missing_ranges(db, start_ms, end_ms):
    """Return half-open absent-minute spans without materializing price history."""
    cursor = start_ms
    result = []
    for (stamp,) in db.execute(
        "SELECT timestamp_ms FROM candles WHERE timestamp_ms>=? AND timestamp_ms<? "
        "ORDER BY timestamp_ms", (start_ms, end_ms),
    ):
        if stamp % MINUTE_MS:
            raise ValueError("本地 K 线时间戳未按分钟对齐")
        if stamp > cursor:
            result.append((cursor, stamp))
        cursor = stamp + MINUTE_MS
    if cursor < end_ms:
        result.append((cursor, end_ms))
    return result


def _is_stale_legacy_default(path: Path, shared_dir: Path, names: set[str]) -> bool:
    resolved = path.resolve()
    return (not path.exists()) and resolved.parent == shared_dir and path.name in names


def has_active_env_archive() -> bool:
    override = os.getenv("BITGET_ARCHIVE")
    if not override:
        return False
    return not _is_stale_legacy_default(
        Path(override),
        data_root().resolve(),
        {"BTCUSDT_USDT-FUTURES_1m_3y.sqlite", "BTCUSDT_USDT-FUTURES_1m_5y.sqlite"},
    )


def resolve_sync_targets(*, archive_path=None, cache_root=None, symbol=None):
    sym = api_symbol(str(symbol or os.getenv("BITGET_SYMBOL", "BTCUSDT")))
    shared_dir = data_root().resolve()
    if archive_path is not None:
        path = Path(archive_path)
    elif sym == "BTCUSDT" and has_active_env_archive():
        path = Path(os.environ["BITGET_ARCHIVE"])
    else:
        path = local_sync_archive(sym)
    if path.resolve().is_relative_to(shared_dir):
        raise ValueError("禁止直接写入共享公共下载目录，请显式指定独立归档路径")

    if cache_root is not None:
        root = Path(cache_root)
    elif sym == "BTCUSDT":
        override = os.getenv("BITGET_BAR_CACHE")
        if override and not _is_stale_legacy_default(
            Path(override),
            shared_dir,
            {"BTCUSDT_USDT-FUTURES_3y", "BTCUSDT_USDT-FUTURES_5y"},
        ):
            root = Path(override)
        else:
            root = local_sync_bars("BTCUSDT")
    else:
        root = local_sync_bars(sym)
    if root.resolve().is_relative_to(shared_dir):
        raise ValueError("禁止直接写入共享公共缓存目录，请显式指定独立缓存路径")
    return sym, path, root


def sync_closed_candles(*, archive_path=None, cache_root=None,
                        lookback_minutes=None, stop_event=None, symbol=None):
    """Scan recent history AND the entire overdue tail; checkpoint each <=100 bars.

    Existing archive boundaries are respected. Empty archives seed the configured
    recent window. Only missing, closed bars are inserted; existing prices remain
    authoritative. Each invocation also retries a previously failed cache build.
    """
    from scripts.build_bitget_bar_cache import build_cache
    from scripts.download_bitget_kline import Archive

    if lookback_minutes is None:
        lookback_minutes = int(os.getenv("BITGET_CANDLE_CHECK_DAYS", "7")) * 1440
    if not isinstance(lookback_minutes, int) or lookback_minutes <= 0:
        raise ValueError("K 线检查窗口必须为正整数分钟")
    symbol, path, root = resolve_sync_targets(
        archive_path=archive_path, cache_root=cache_root, symbol=symbol
    )
    stop_event = stop_event or threading.Event()
    _check_stop(stop_event)
    with exclusive_file_lock(path.with_suffix(path.suffix + ".sync.lock"), forbidden_root=data_root().resolve()):
        market = PublicMarket()
        archive = None
        try:
            server = market.get("/api/v3/market/time")
            now = int(server["serverTime"] if isinstance(server, dict) else server)
            if now < MINUTE_MS:
                raise ValueError("交易所服务器时间无效")
            end = now // MINUTE_MS * MINUTE_MS
            _check_stop(stop_event)
            archive = Archive(path)
            existing_symbol = archive.meta("symbol")
            existing_category = archive.meta("category")
            if existing_symbol is not None and existing_symbol != symbol:
                raise ValueError(f"归档 symbol={existing_symbol} 与请求 {symbol} 不一致")
            if existing_category is not None and existing_category != CATEGORY:
                raise ValueError(f"归档 category={existing_category} 与请求 {CATEGORY} 不一致")
            has_rows = archive.db.execute("SELECT 1 FROM candles LIMIT 1").fetchone() is not None
            if has_rows and existing_symbol is None:
                raise ValueError("非空归档缺少 symbol 元数据，拒绝重新贴标写入")
            for key, wanted in (("symbol", symbol), ("category", CATEGORY)):
                archive.set_meta(key, wanted)
            archive.db.commit()
            first, latest = archive.db.execute(
                "SELECT min(timestamp_ms),max(timestamp_ms) FROM candles"
            ).fetchone()
            start = max(0, end - lookback_minutes * MINUTE_MS)
            if latest is not None:
                declared_start = int(archive.meta("start_ms") or first)
                start = max(declared_start, min(start, latest + MINUTE_MS))
            start = min(start, end)
            if start % MINUTE_MS:
                raise ValueError("归档起始时间未按分钟对齐")
            gaps = missing_ranges(archive.db, start, end)
            inserted = 0
            requested = False
            for left, right in gaps:
                while left < right:
                    _check_stop(stop_event)
                    # fetch_history's page limiter does not pause between distinct
                    # single-page calls, so rate-limit checkpoint requests here.
                    if requested and stop_event.wait(.08):
                        raise SyncCancelled()
                    batch_end = min(right, left + 100 * MINUTE_MS)
                    rows = fetch_history(market.get, symbol, "1m", left, batch_end, now_ms=now)
                    requested = True
                    _check_stop(stop_event)
                    before = archive.db.total_changes
                    with archive.db:
                        archive.db.executemany(
                            "INSERT OR IGNORE INTO candles "
                            "(timestamp_ms,open,high,low,close,base_volume,quote_turnover) "
                            "VALUES (?,?,?,?,?,?,?)", rows,
                        )
                    inserted += archive.db.total_changes - before
                    left = batch_end
            _check_stop(stop_event)
            if missing_ranges(archive.db, start, end):
                raise ValueError("K 线补齐后仍有缺口，下次自动重试")
            with archive.db:
                archive.set_meta("sync_checked_start_ms", start)
                archive.set_meta("sync_checked_end_ms", end)
            _check_stop(stop_event)
            build_cache(source=path, root=root, stop_event=stop_event, symbol=symbol)
            return SyncReport(start, end, inserted, len(gaps), symbol=symbol,
                              repaired_start_ms=min((left for left, _ in gaps), default=None))
        finally:
            if archive is not None:
                archive.close()
            market.close()


class ArchiveSyncService:
    """One serial worker; retries after failures and supports coalesced requests."""
    def __init__(self, *, sync=None, interval=60, notify=None):
        if interval <= 0:
            raise ValueError("同步间隔必须大于 0")
        self.sync = sync or sync_closed_candles
        self.interval = interval
        self.notify = notify or (lambda status: None)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self._guard = threading.Lock()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        with self._guard:
            if self._stop.is_set() or self.running:
                return
            self._thread = threading.Thread(
                target=self._run, name="bitget-archive-recovery", daemon=True)
            self._thread.start()

    def request_sync(self):
        if not self._stop.is_set():
            self._wake.set()
            self.start()

    def stop(self, timeout=1):
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def _emit(self, status):
        if not self._stop.is_set():
            self.notify(status)

    def _run(self):
        while not self._stop.is_set():
            self._wake.clear()
            self._emit(SyncStatus("syncing", "正在检查并补齐 K 线"))
            try:
                report = self.sync(stop_event=self._stop)
                self._emit(SyncStatus("success", f"已校验 K 线 · 本次补齐 {report.inserted} 根", report))
            except SyncCancelled:
                break
            except Exception as exc:
                self._emit(SyncStatus(
                    "error", f"K 线更新失败 · {self.interval:g} 秒后重试：{exc}"))
            self._wake.wait(self.interval)
