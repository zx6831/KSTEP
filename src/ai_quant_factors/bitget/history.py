from __future__ import annotations

import csv
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable

import requests
from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData

# Restrict to native vn.py intervals whose UTC boundaries have been checked.
INTERVALS = {"1m": (60_000, Interval.MINUTE), "1H": (3_600_000, Interval.HOUR)}
CATEGORY = "USDT-FUTURES"


def vt_symbol(symbol: str) -> str:
    if not symbol.isalnum() or not symbol.endswith("USDT"):
        raise ValueError("Expected a USDT futures symbol, e.g. BTCUSDT")
    # GLOBAL is the documented fallback in vn.py 4.5; retain venue and market.
    return f"BITGET_{CATEGORY}_{symbol}.GLOBAL"


class PublicMarket:
    """Unsigned GET requests only; uses the same V3 endpoints as the API example."""

    def __init__(self) -> None:
        self.session = requests.Session()

    def get(self, path: str, params: dict | None = None):
        response = self.session.get(
            os.getenv("BITGET_REST_URL", "https://api.bitget.com").rstrip("/") + path, params=params, timeout=(6, 15)
        )
        response.raise_for_status()
        doc = response.json()
        if doc.get("code") != "00000":
            raise RuntimeError(f"Bitget error {doc.get('code')}: {doc.get('msg')}")
        return doc["data"]

    def close(self) -> None:
        self.session.close()


def normalize_rows(rows: list, start_ms: int, end_ms: int, step: int) -> list[list]:
    """UTC [start, end), closed bars only; reject malformed/conflicting data."""
    unique: dict[int, list] = {}
    for row in rows:
        if not isinstance(row, list) or len(row) < 7:
            raise ValueError("Malformed candle row")
        ts = int(row[0])
        if ts % step:
            raise ValueError("Candle timestamp is not aligned to the interval")
        if ts < start_ms or ts + step > end_ms:
            continue
        values = [float(x) for x in row[1:7]]
        o, h, low, c, volume, turnover = values
        if not all(math.isfinite(x) for x in values):
            raise ValueError("Non-finite candle value")
        if min(o, h, low, c) <= 0 or min(volume, turnover) < 0:
            raise ValueError("Invalid price or volume")
        if h < max(o, low, c) or low > min(o, h, c):
            raise ValueError("Inconsistent OHLC")
        normalized = [ts, *values]
        if ts in unique and unique[ts] != normalized:
            raise ValueError(f"Conflicting duplicate candle: {ts}")
        unique[ts] = normalized
    return [unique[ts] for ts in sorted(unique)]


def fetch_history(
    get: Callable, symbol: str, interval: str, start_ms: int, end_ms: int,
    *, now_ms: int, pause: Callable = time.sleep,
) -> list[list]:
    """Paginate backwards; empty, missing or stalled pages fail visibly.

    end_ms is exclusive. now_ms should come from Bitget server time, not the PC.
    No bars are forward-filled across missing data.
    """
    vt_symbol(symbol)
    step, _ = INTERVALS[interval]
    if start_ms % step or end_ms % step or start_ms >= end_ms:
        raise ValueError("Use aligned UTC start < end boundaries")
    effective_end = min(end_ms, (now_ms // step) * step)
    if effective_end <= start_ms:
        raise ValueError("No closed candles in requested range")
    cursor = effective_end
    all_rows: list[list] = []
    while cursor > start_ms:
        rows = get("/api/v3/market/history-candles", {
            "category": CATEGORY, "symbol": symbol, "interval": interval,
            "endTime": str(cursor), "limit": "100",
        })
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"Missing history before {cursor}")
        normalized = normalize_rows(rows, start_ms, cursor, step)
        if not normalized:
            raise ValueError(f"Pagination made no progress before {cursor}")
        all_rows.extend(normalized)
        cursor = normalized[0][0]
        if cursor > start_ms:
            pause(0.08)
    result = normalize_rows(all_rows, start_ms, effective_end, step)
    expected = (effective_end - start_ms) // step
    if len(result) != expected:
        raise ValueError(f"Incomplete history: expected {expected}, received {len(result)}")
    return result


def to_bars(rows: list[list], symbol: str, interval: str) -> list[BarData]:
    native_symbol = vt_symbol(symbol).rsplit(".", 1)[0]
    _, native_interval = INTERVALS[interval]
    return [BarData(
        gateway_name="BITGET", symbol=native_symbol, exchange=Exchange.GLOBAL,
        datetime=datetime.fromtimestamp(row[0] / 1000, timezone.utc),
        interval=native_interval, open_price=row[1], high_price=row[2],
        low_price=row[3], close_price=row[4], volume=row[5], turnover=row[6],
    ) for row in rows]


def save_csv(rows: list[list], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp_ms", "open", "high", "low", "close",
                         "base_volume", "quote_turnover"])
        writer.writerows(rows)
