import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_quant_factors.bitget.backtest_replay import (
    CONTRACT,
    PAGE_SIZE,
    PERIODS,
    ReplayHistory,
    replay_window,
)
from ai_quant_factors.bitget.backtest_terminal_report import build_report
from ai_quant_factors.bitget.local_history import MINUTE, SCHEMA


def execution(key, time, side, offset, price, quantity, reason=None):
    return {"id": key, "orderid": "repeated-order", "time": time, "direction": side,
            "offset": offset, "price": price, "volume": quantity, "close_reason": reason}


def test_replay_links_completed_cycles_without_changing_fifo_rows_or_statistics():
    fills = [
        execution("short-entry", "2025-12-31T15:58:32.123456Z", "short", "open", 100, 2),
        execution("short-add", "2026-01-01T00:01:00+08:00", "short", "open", 110, 1),
        execution("short-reduce", "2025-12-31T19:13:00+01:00", "long", "close", 90, 1.5),
        execution("short-exit", "2026-01-04T15:17:01Z", "long", "close", 80, 1.5, "止损"),
        execution("long-entry", "2026-01-05T00:05:00+08:00", "long", "open", 80, 1),
        execution("long-exit", "2026-01-05T00:14:00+08:00", "short", "close", 100, 1),
        execution("unfinished", "2026-01-05T01:00:00+08:00", "long", "open", 100, 2),
        execution("unfinished-reduce", "2026-01-05T03:00:00+08:00", "short", "close", 100, 1),
    ]
    result = {
        "trades": fills,
        "research_manifest": {"parameters": {"rate": 0.001, "slippage": 0.2, "size": 3, "capital": 100}},
        "daily": [{"date": "2025-12-31", "balance": 100, "net_pnl": 0},
                  {"date": "2026-01-01", "balance": 110, "net_pnl": 10}],
    }
    old = build_report(result)
    report = build_report(result, include_replay=True)
    short_id, long_id = report["fills"][0]["replay_id"], report["fills"][4]["replay_id"]
    assert short_id != long_id
    allocation_id = report["closed"][-1]["replay_id"]
    assert [row.get("replay_id") for row in report["closed"]] == [short_id] * 3 + [long_id, allocation_id]
    assert [row.get("replay_id") for row in report["fills"]] == [short_id] * 4 + [long_id] * 2 + [None, allocation_id]
    short, long = report["replays"][short_id], report["replays"][long_id]
    assert short["side"] == -1 and long["side"] == 1
    assert short["entry"]["time"] == "2025-12-31 23:58:32.123456+08:00"
    assert short["exit"]["time"] == "2026-01-04 23:17:01+08:00"
    assert short["exit"]["reason"] == "止损" and "reason" not in long["exit"]
    assert [event["action"] for event in short["events"]] == ["entry", "add", "reduce", "exit"]
    assert [event["quantity"] for event in short["events"]] == [2, 1, 1.5, 1.5]
    assert short["quantity"] == 3
    assert short["entry_price"] == pytest.approx(310 / 3)
    assert short["exit_price"] == 85
    assert short["pnl"] == pytest.approx(sum(row["pnl"] for row in old["closed"][:3]))
    assert short["return"] == pytest.approx(short["pnl"] / 930)
    allocation = report["replays"][allocation_id]
    assert allocation["allocation"] and allocation["quantity"] == 1
    assert allocation["entry"]["quantity"] == 2 and allocation["entry"]["allocated"] == 1
    assert allocation["exit"]["action"] == "reduce"
    assert set(build_report(result, include_replay=True)["replays"]) == {short_id, long_id, allocation_id}
    copied = {**result, "research_manifest": {**result["research_manifest"], "job_id": "another-run"}}
    assert not set(build_report(copied, include_replay=True)["replays"]) & set(report["replays"])
    report.pop("replays")
    for row in (*report["closed"], *report["fills"]):
        row.pop("replay_id", None)
    assert report == old


def test_legacy_execution_keys_recover_distinct_fills_but_refuse_ambiguous_openings():
    first = execution(None, "2026-01-01T03:00:00Z", "long", "open", 100, 1)
    close = execution(None, "2026-01-01T04:00:00Z", "short", "close", 101, 1)
    last = {**first, "time": "2026-01-01T05:00:00Z"}
    spec = {"research_manifest": {"parameters": {"rate": 0, "slippage": 0, "size": 1}}}
    inputs = [first, close, last, {**close, "time": "2026-01-01T06:00:00Z"}]
    assert len(build_report({**spec, "trades": inputs}, include_replay=True)["replays"]) == 2
    # The archive has two semantically identical openings with no fill identifier.
    inputs = [first, {**first}, {**close, "volume": 2}]
    report = build_report({**spec, "trades": inputs}, include_replay=True)
    assert len(report["closed"]) == 2
    assert not report["replays"]


def epoch(value):
    return int(datetime.fromisoformat(value).astimezone(timezone.utc).timestamp()) * 1000


def write_minutes(path, start, end, open_, *, omit=()):
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(SCHEMA)
        connection.executemany("INSERT INTO candles VALUES (?, ?, ?, ?, ?, ?, ?)", (
            (stamp, open_, open_ + 2, open_ - 1, open_ + 1, 3, 0)
            for stamp in range(start, end, MINUTE) if stamp not in omit
        ))


def test_replay_pages_use_frozen_source_and_complete_utc_buckets(tmp_path):
    current = epoch("2026-01-01T00:00:00+08:00")
    snapshot = tmp_path / "jobs/one/dataset.sqlite"
    snapshot.parent.mkdir(parents=True)
    public = tmp_path / "public.sqlite"
    personal = tmp_path / "personal.sqlite"
    gap = current + MINUTE * 61
    write_minutes(snapshot, current, current + 240 * MINUTE, 100, omit=(gap,))
    write_minutes(personal, current - 240 * MINUTE, current + 480 * MINUTE, 200)
    write_minutes(public, current - 240 * MINUTE, current + 480 * MINUTE, 999)
    engine = SimpleNamespace(root=tmp_path, personal_cache=SimpleNamespace(path=personal, symbol="BTCUSDT"),
                             server_cache=SimpleNamespace(path=public, symbol="BTCUSDT"))
    result = {"research_manifest": {"parameters": {"vt_symbol": CONTRACT, "interval": "1h"},
              "data": {"dataset_id": "personal-csv", "start_ms": current, "end_ms": current + 240 * MINUTE}}}
    history = ReplayHistory(engine, "one", result)
    trade = {"entry": {"time_ms": current + MINUTE * 10}, "exit": {"time_ms": current + MINUTE * 194}}
    mismatched = {"research_manifest": {**result["research_manifest"], "job_id": "different"}}
    assert ReplayHistory(engine, "one", mismatched).frozen is None
    assert ReplayHistory(engine, "../jobs/one", result).frozen is None
    contents = {path: path.read_bytes() for path in (snapshot, personal, public)}
    for period, start_count in (("15m", 15), ("1h", 60), ("4h", 240)):
        page = history.page(trade, period, 0)
        candles = {bar[0]: bar for bar in page["candles"]}
        step = PERIODS[period]
        assert all(t % step == 0 for t in candles)
        assert candles[current - step][1:] == [200, 202, 199, 201, start_count * 3]
        assert candles[current + 240 * MINUTE][1] == 200
        assert (gap // step * step) not in candles
        if start_count < 240:
            assert candles[current][1:] == [100, 102, 99, 101, start_count * 3]
    assert all(path.read_bytes() == content for path, content in contents.items())

    long = {"entry": trade["entry"], "exit": {"time_ms": current + 18 * 1440 * MINUTE}}
    window = replay_window(long, PERIODS["15m"])
    first, second = (history.page(long, "15m", page) for page in (0, 1))
    assert first["start"] == window["start"] and first["end"] == second["start"]
    assert all(item["end"] - item["start"] == PAGE_SIZE * PERIODS["15m"] for item in (first, second))
    assert window["start"] < current < long["exit"]["time_ms"] < window["end"]
    with pytest.raises(ValueError, match="超出"):
        history.page(long, "15m", 999)


def test_saved_higher_resolution_limit_when_snapshot_and_minute_source_are_missing(tmp_path):
    start = epoch("2025-12-01T00:00:00+08:00")
    result = {"research_manifest": {"parameters": {"interval": "1h", "vt_symbol": CONTRACT}},
              "bars": [
                  {"time": (start + index * PERIODS["1h"]) / 1000, "open": 100 + index, "high": 102 + index,
                   "low": 99 + index, "close": 101 + index, "volume": index + 1}
                  for index in range(4)
              ]}
    history = ReplayHistory(SimpleNamespace(root=tmp_path), "legacy", result)
    trade = {"entry": {"time_ms": start}, "exit": {"time_ms": start + 85 * MINUTE}}
    assert history.page(trade, "15m", 0)["candles"] == []
    assert len(history.page(trade, "1h", 0)["candles"]) == 4
    assert history.page(trade, "4h", 0)["candles"] == [[start, 100, 105, 99, 104, 10]]


def test_replay_emits_altcoin_symbol_and_refuses_foreign_fallback_cache(tmp_path):
    job = tmp_path / "jobs" / "altcoin"
    job.mkdir(parents=True)
    (job / "request.json").write_text(json.dumps({"spec": {"symbol": "XRPUSDT", "pricetick": "0.00001"}}),
                                     encoding="utf-8")
    result = {"research_manifest": {"parameters": {"vt_symbol": "BITGET_USDT-FUTURES_XRPUSDT.GLOBAL"},
                                    "data": {"dataset_id": "public-local-history"}}}
    engine = SimpleNamespace(root=tmp_path, server_cache=SimpleNamespace(symbol="BTCUSDT"))
    history = ReplayHistory(engine, "altcoin", result)
    trade = {"entry": {"time_ms": 0}, "exit": {"time_ms": MINUTE}}
    details = history.details(trade)
    assert details["symbol"] == "XRPUSDT"
    assert details["contract"] == "BITGET_USDT-FUTURES_XRPUSDT.GLOBAL"
    assert details["pricetick"] == 0.00001
    assert history.cache is None

    script = Path(__file__).resolve().parents[1] / "src/ai_quant_factors/bitget/web_terminal/backtest_replay.js"
    assert "'BTCUSDT 永续'" not in script.read_text(encoding="utf-8")
