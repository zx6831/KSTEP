from datetime import datetime

import pytest
from vnpy_ctastrategy import CtaTemplate

from ai_quant_factors.bitget.backtest_terminal_report import (
    BEIJING,
    build_report,
    closed_fills,
    trade_page,
)
from ai_quant_factors.bitget.local_research import LocalBacktester
from ai_quant_factors.bitget.local_research_worker import backtest


def fill(day, direction, offset, price, volume, order="O"):
    return {"time": f"{day}T10:00:00+08:00", "direction": direction, "offset": offset,
            "price": price, "volume": volume, "orderid": order}


def test_close_pairing_costs_follow_quantity_and_leave_open_lots():
    fills = [
        fill("2025-12-30", "多", "开", 100, 2),
        fill("2025-12-31", "long", "open", 120, 1),
        fill("2026-01-01", "空", "平", 110, 2.5),
        fill("2026-01-02", "short", "open", 125, 2),
        fill("2026-01-03", "long", "close", 105, 2),
    ]
    result = closed_fills(fills, {"rate": 0.001, "slippage": 0.2, "size": 3})
    assert [row["quantity"] for row in result] == [2, 0.5, 2]
    assert [row["direction"] for row in result] == ["多头", "多头", "空头"]
    assert [row["pnl"] for row in result] == pytest.approx([
        (10 - 210 * 0.001 - 0.4) * 6,
        (-10 - 230 * 0.001 - 0.4) * 1.5,
        (20 - 230 * 0.001 - 0.4) * 6,
    ])
    assert closed_fills(fills[2:], {"rate": 0.001, "slippage": 0.2, "size": 3}) is None


def test_report_uses_daily_engine_pnl_and_previous_year_close():
    first = datetime(2025, 12, 30, tzinfo=BEIJING)
    end = datetime(2026, 1, 3, tzinfo=BEIJING)
    report = build_report({
        "research_manifest": {
            "parameters": {"capital": 100, "class_name": "Test", "interval": "1m"},
            "evaluation_range": {"start_ms": first.timestamp() * 1000, "end_ms": end.timestamp() * 1000},
        },
        "daily": [
            {"date": "2025-12-30", "balance": 98, "net_pnl": -2},
            {"date": "2025-12-31", "balance": 110, "net_pnl": 12},
            {"date": "2026-01-01", "balance": 106, "net_pnl": -4},
            {"date": "2026-01-02", "balance": 121, "net_pnl": 15},
        ],
    })
    assert [row["pnl"] for row in report["daily"]] == [-2, 12, -4, 15]
    assert [row["value"] for row in report["annual"]] == pytest.approx([0.1, 0.1])
    assert all(row["partial"] for row in report["annual"])
    assert report["metrics"]["drawdown"] == pytest.approx(-4 / 110 * 100)
    assert report["metrics"]["end"] == 121
    assert report["metrics"]["win"] is None
    assert report["scope"] == "Test · 1m · 2025-12-30 至 2026-01-03（不含）"


def test_no_fill_replay_has_flat_equity_on_verified_bar_dates():
    first = datetime(2026, 1, 1, tzinfo=BEIJING)
    last = datetime(2026, 1, 4, tzinfo=BEIJING)
    days = (datetime(2025, 12, 31, tzinfo=BEIJING), first,
            datetime(2026, 1, 3, tzinfo=BEIJING), last)
    result = {
        "research_manifest": {
            "parameters": {"kind": "backtest", "capital": 1000, "class_name": "NoFill", "interval": "1m"},
            "evaluation_range": {"start_ms": first.timestamp() * 1000, "end_ms": last.timestamp() * 1000},
        },
        "daily": [],
        "trades": [],
        "bars": [{"time": day.timestamp()} for day in days],
    }
    report = build_report(result)
    assert [row["date"] for row in report["daily"]] == ["2026-01-01", "2026-01-03"]
    assert [row["balance"] for row in report["daily"]] == [1000, 1000]
    assert [row["pnl"] for row in report["daily"]] == [0, 0]
    assert report["metrics"]["end"] == 1000 and report["metrics"]["return"] == 0
    assert report["metrics"]["win"] is None and report["metrics"]["sharpe"] is None
    del result["trades"]
    assert not build_report(result)["daily"]


def test_order_times_and_all_fills_are_available_across_pages():
    opening = fill("2025-12-30", "多", "开", 100, 2, "BACKTESTING.1")
    closing = fill("2025-12-31", "空", "平", 110, 2, "BACKTESTING.2")
    trades = [opening, closing, *[
        fill("2026-01-01", "多", "开", 120, 1, f"BACKTESTING.{index}") for index in range(3, 20)
    ]]
    report = build_report({
        "research_manifest": {"parameters": {"rate": 0.0006, "slippage": 0, "slippage_rate": 0.0002, "size": 3}},
        "trades": trades,
        "orders": [{"id": "BACKTESTING.1", "time": "2025-12-30T01:59:00Z"}],
    })
    paired = report["closed"][0]
    assert paired["entry_order_time"] == "2025-12-30 09:59:00+08:00"
    assert paired["entry"] == "2025-12-30 10:00:00+08:00"
    assert paired["pnl"] == pytest.approx((10 - 210 * 0.0008) * 6)
    pages = [trade_page(report["fills"], number) for number in (1, 2, 3)]
    assert [len(page["rows"]) for page in pages] == [8, 8, 3]
    assert [fill["orderid"] for page in pages for fill in page["rows"]] == [
        fill["orderid"] for fill in reversed(trades)
    ]
    assert pages[-1]["rows"][1]["order_time"] is None
    assert trade_page(report["fills"], 99) == pages[-1]


def test_new_backtest_cost_is_derived_and_old_callers_keep_price_slippage(monkeypatch):
    captured = []
    engine = object.__new__(LocalBacktester)
    monkeypatch.setattr(engine, "_start", lambda spec, _event: captured.append(spec) or True)
    args = (
        "BtcUsdtV13StrictStrategy", "BITGET_USDT-FUTURES_BTCUSDT.GLOBAL", "1m",
        datetime(2025, 12, 1, tzinfo=BEIJING), datetime(2025, 12, 2, tzinfo=BEIJING), 0.0006,
    )
    original = {"one_side_cost": 0.001, "order_slippage_bps": 10}
    assert engine.start_backtesting(*args, 0, 1, 0.1, 100, original, slippage_rate=0.0002)
    assert captured[-1]["parameters"] == {"one_side_cost": 0.0008, "order_slippage_bps": 10}
    assert captured[-1]["slippage"] == 0 and captured[-1]["slippage_rate"] == 0.0002
    assert original["one_side_cost"] == 0.001
    assert engine.start_backtesting(*args, 0.5, 1, 0.1, 100, original)
    assert "slippage_rate" not in captured[-1] and captured[-1]["slippage"] == 0.5
    assert captured[-1]["parameters"] == original


def test_percent_slippage_accepts_an_empty_daily_frame():
    class NoTradesStrategy(CtaTemplate):
        def on_init(self) -> None:
            pass

    spec = {
        "vt_symbol": "BITGET_USDT-FUTURES_BTCUSDT.GLOBAL",
        "interval": "1m",
        "start": "2025-12-01T00:00:00+08:00",
        "end": "2025-12-02T00:00:00+08:00",
        "rate": 0.0006,
        "slippage": 0,
        "slippage_rate": 0.0002,
        "size": 1,
        "pricetick": 0.1,
        "capital": 100,
        "parameters": {},
    }
    result = backtest(spec, [], NoTradesStrategy, lambda _message: None)
    assert result["daily"] == []
    assert result["statistics"] == {}
