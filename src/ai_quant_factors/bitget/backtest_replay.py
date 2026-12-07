"""Read bounded candle pages for a published local backtest, independently of the engine."""

import sqlite3
from bisect import bisect_left
from contextlib import closing
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path

from .backtest_archive import BacktestArchive
from .local_history import MINUTE, read_archive

PERIODS = {"15m": 15 * MINUTE, "1h": 60 * MINUTE, "4h": 240 * MINUTE}
PAGE_SIZE = 192
CONTRACT = "BITGET_USDT-FUTURES_BTCUSDT.GLOBAL"


def replay_window(trade, step):
    entry = int(trade["entry"]["time_ms"] // step) * step
    exit_ = int(trade["exit"]["time_ms"] // step) * step
    padding = min(72, max(12, (exit_ - entry) // step // 5))
    return {"start": entry - padding * step, "end": exit_ + (padding + 1) * step,
            "step": step, "page_size": PAGE_SIZE}


def read_minutes(path, start, end):
    if start >= end or not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        return db.execute(
            "SELECT * FROM candles WHERE timestamp_ms >= ? AND timestamp_ms < ? ORDER BY timestamp_ms",
            (start, end),
        ).fetchall()


def aggregate(rows, start, end, step, base=MINUTE):
    """Emit only complete candles, keeping gaps on their original timeline."""
    candles = {}
    group = []
    for row in rows:
        bucket = row[0] // step * step
        if not group or group[0][0] // step * step != bucket:
            group = []
        group.append(row)
        if (start <= bucket < end and row[0] + base == bucket + step
                and len(group) == step // base
                and all(x[0] == bucket + i * base for i, x in enumerate(group))
                and all(isfinite(v) for x in group for v in x[1:6])):
            candles[bucket] = [bucket, group[0][1], max(x[2] for x in group),
                               min(x[3] for x in group), row[4], sum(x[5] for x in group)]
    return candles


class ReplayHistory:
    def __init__(self, engine, job, result):
        from .gateway import api_symbol, native_symbol

        manifest = result.get("research_manifest") or {}
        parameters = manifest.get("parameters") or {}
        data = manifest.get("data") or {}
        raw_vt = parameters.get("vt_symbol") or ""
        if not raw_vt and parameters.get("symbol"):
            try:
                raw_vt = f"{native_symbol(api_symbol(str(parameters['symbol'])))}.GLOBAL"
            except ValueError:
                raw_vt = ""
        if not raw_vt and data.get("contract") == "BTCUSDT.USDT-FUTURES":
            raw_vt = CONTRACT
        elif not raw_vt and isinstance(data.get("contract"), str) and data["contract"].endswith(".USDT-FUTURES"):
            try:
                raw_vt = f"{native_symbol(api_symbol(data['contract'].removesuffix('.USDT-FUTURES')))}.GLOBAL"
            except ValueError:
                raw_vt = ""
        self.contract = raw_vt or None
        self._api_symbol = None
        if self.contract:
            try:
                raw_contract = self.contract.removesuffix(".GLOBAL")
                sym = api_symbol(raw_contract)
                if self.contract == f"{native_symbol(sym)}.GLOBAL":
                    self._api_symbol = sym
            except ValueError:
                self._api_symbol = None
        self.strategy = parameters.get("class_name")
        self.dataset = data.get("dataset_id")
        if self.dataset is None and data.get("verification_status") == "personal_local":
            self.dataset = "personal-csv"
        self.bars = result.get("bars") or []
        self.base = {"1m": MINUTE, "1h": PERIODS["1h"]}.get(parameters.get("interval"))
        self.frozen = self.cache = None
        self.archives = ()
        root = getattr(engine, "root", None)
        bounds = manifest.get("evaluation_range") or {}
        self.start = data.get("start_ms", bounds.get("start_ms", 0))
        self.end = data.get("end_ms", bounds.get("end_ms", 0))
        if root is not None and self._api_symbol is not None:
            if self.start < self.end:
                self.frozen = BacktestArchive(root).frozen_dataset(job, manifest)
            if hasattr(engine, "get_cache"):
                if self.dataset in {"personal-csv", "public-local-history"}:
                    self.cache = engine.get_cache(self._api_symbol, personal=(self.dataset == "personal-csv"))
            elif self.dataset == "personal-csv":
                self.cache = getattr(engine, "personal_cache", None)
            elif self.dataset == "public-local-history":
                self.cache = getattr(engine, "server_cache", None)
            if self.dataset == "public-local-history" and self.cache is not None:
                self.archives = tuple(Path(path) for path in getattr(self.cache, "seed_paths", ()))

    def details(self, trade):
        return {**trade, "contract": self.contract, "strategy": self.strategy, "dataset": self.dataset,
                "windows": {period: replay_window(trade, step) for period, step in PERIODS.items()}}

    def external_minutes(self, start, end):
        if start >= end:
            return []
        rows = read_minutes(self.cache.path, start, end) if self.cache is not None else []
        if len(rows) == (end - start) // MINUTE:
            return rows
        minute_map = {row[0]: row for row in rows}
        for archive in self.archives:
            if archive.is_file():
                for row in read_archive(archive, start, end, symbol=self._api_symbol or "BTCUSDT"):
                    minute_map.setdefault(row[0], row)
            if len(minute_map) == (end - start) // MINUTE:
                break
        return [minute_map[key] for key in sorted(minute_map)]

    def saved_candles(self, start, end, step):
        if not self.bars or not self.base or step < self.base:
            return {}
        key = lambda bar: bar["time"] * 1000
        left = bisect_left(self.bars, start, key=key)
        right = bisect_left(self.bars, end, lo=left, key=key)
        rows = ((int(key(bar)), *(bar[field] for field in ("open", "high", "low", "close", "volume")))
                for bar in self.bars[left:right])
        return aggregate(rows, start, end, step, self.base)

    def page(self, trade, period, index):
        if not self._api_symbol:
            raise ValueError("存档缺少可核验的行情合约")
        step = PERIODS[period]
        window = replay_window(trade, step)
        start = window["start"] + index * PAGE_SIZE * step
        end = min(window["end"], start + PAGE_SIZE * step)
        if index < 0 or start >= end:
            raise ValueError("K 线页超出交易复盘范围")
        closed_end = min(end, int(datetime.now(timezone.utc).timestamp() * 1000) // step * step)
        if self.frozen is not None:
            rows = self.external_minutes(start, min(self.start, closed_end))
            rows.extend(read_minutes(self.frozen, max(start, self.start), min(self.end, closed_end)))
            rows.extend(self.external_minutes(max(start, self.end), closed_end))
            candles = aggregate(rows, start, closed_end, step)
        else:
            candles = aggregate(self.external_minutes(start, closed_end), start, closed_end, step)
            candles.update(self.saved_candles(start, closed_end, step))
        return {"start": start, "end": end,
                "candles": [candles[key] for key in sorted(candles)]}
