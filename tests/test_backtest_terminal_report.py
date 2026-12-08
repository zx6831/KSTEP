from datetime import date, datetime
from types import SimpleNamespace

import pytest
from vnpy_ctastrategy import CtaTemplate

from ai_quant_factors.bitget.backtest_terminal_report import (
    BEIJING,
    build_report,
    closed_fills,
    trade_page,
)
from ai_quant_factors.bitget.local_research import LocalBacktester
from ai_quant_factors.bitget.local_research_worker import backtest, initialization_plan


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
    assert report["scope"] == "BTCUSDT · Test · 1m · 2025-12-30 至 2026-01-03（不含）"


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
        "research_manifest": {
            "parameters": {"vt_symbol": "BITGET_USDT-FUTURES_ETHUSDT.GLOBAL",
                           "interval": "1m", "capital": 1000, "pricetick": 0.01, "data_source": "personal",
                           "rate": 0.0006, "slippage": 0, "slippage_rate": 0.0002, "size": 3},
            "evaluation_range": {"start_ms": datetime(2025, 12, 30, tzinfo=BEIJING).timestamp() * 1000,
                                 "end_ms": datetime(2026, 1, 2, tzinfo=BEIJING).timestamp() * 1000},
        },
        "trades": trades,
        "orders": [{"id": "BACKTESTING.1", "time": "2025-12-30T01:59:00Z"}],
    })
    paired = report["closed"][0]
    assert report["symbol"] == report["contract"] == report["config"]["contract"] == "ETHUSDT"
    assert report["scope"].startswith("ETHUSDT · ")
    assert report["config"]["symbol"] == "1m"
    assert report["config"]["dataSource"] == "personal"
    assert report["pricetick"] == 0.01
    assert paired["symbol"] == "ETHUSDT"
    assert {row["symbol"] for row in report["fills"]} == {"ETHUSDT"}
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
    received = []

    class NoTradesStrategy(CtaTemplate):
        def _apply_contract_spec(self, spec):
            received.append(("apply", spec))

        def on_init(self) -> None:
            received.append(("init", self.cta_engine.contract_spec))

    spec = {
        "vt_symbol": "BITGET_USDT-FUTURES_ETHUSDT.GLOBAL",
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
        "contract_spec": {"quantity_step": 0.01, "min_qty": 0.02, "min_notional": 5, "price_step": 0.01},
    }
    assert initialization_plan(spec, NoTradesStrategy) == []
    result = backtest(spec, [], NoTradesStrategy, lambda _message: None)
    assert result["daily"] == []
    assert result["statistics"] == {}
    assert received == [("apply", spec["contract_spec"]), ("init", spec["contract_spec"])] * 2


def test_v13_initializes_eth_runtime_with_frozen_contract_rules():
    from strategies.btcusdt_v13_strict_vnpy_adapter.strategy import BtcUsdtV13StrictStrategy

    rules = []

    class ObserveV13(BtcUsdtV13StrictStrategy):
        def on_init(self):
            rules.append((self.runtime.step_size, self.runtime.min_qty, self.runtime.min_notional))
            super().on_init()

    spec = dict(vt_symbol="BITGET_USDT-FUTURES_ETHUSDT.GLOBAL", interval="1m",
                start="2025-12-01T00:00:00+08:00", end="2025-12-02T00:00:00+08:00",
                rate=0.0006, slippage=0, size=1, pricetick=0.01, capital=1000,
                parameters={"warmup_days": 0},
                contract_spec={"quantity_step": 0.01, "min_qty": 0.02, "min_notional": 6, "price_step": 0.01})
    assert initialization_plan(spec, ObserveV13) == []
    backtest(spec, [], ObserveV13, lambda _: None)
    assert rules == [(0.01, 0.02, 6), (0.01, 0.02, 6)]


def test_terminal_config_refresh_run_and_export_keep_symbol_and_source(tmp_path, monkeypatch):
    import csv
    import sqlite3
    from contextlib import closing

    from PySide6 import QtCore, QtWidgets

    from ai_quant_factors.bitget import backtest_terminal as module

    def text_field(value=""):
        return SimpleNamespace(text=lambda: value, setText=lambda _: None)

    def date_field():
        return SimpleNamespace(date=lambda: QtCore.QDate(2025, 12, 1), setDate=lambda _: None)

    def combo(value):
        return SimpleNamespace(currentText=lambda: value, setCurrentText=lambda _: None)

    contract_spec = {"price_step": 1e-8, "quantity_step": 1.0, "min_qty": 5.0, "min_notional": 2.0}
    snapshot = {"symbols": [{"symbol": "PEPEUSDT", "quantity_step": 1}, "ETHUSDT"],
                "instrument_specs": {"PEPEUSDT": {"priceMultiplier": "0.00000001",
                                                 "minOrderQty": "5", "minOrderAmount": "2"}}}
    native = SimpleNamespace(main_engine=SimpleNamespace(
        session=SimpleNamespace(snapshot=snapshot),
        data=SimpleNamespace(all_local_symbols=lambda: ["SOLUSDT"])),
        symbol_line=text_field("BTCUSDT"), class_combo=combo("Strategy"), interval_combo=combo("1m"),
        start_date_edit=date_field(), end_date_edit=date_field(), capital_line=text_field("1000"),
        rate_line=text_field("0.0006"), size_line=text_field("1"), pricetick_line=text_field("0.1"),
        slippage_line=text_field(), settings={"Strategy": {}}, setting_filename="unused.json")
    calls = []
    engine = SimpleNamespace(root=tmp_path, get_strategy_class_names=lambda: ["Strategy"],
                             get_cache=lambda symbol, personal: SimpleNamespace(overview=lambda: (
                                 (1000, 2000, 24) if (symbol, personal) == ("PEPEUSDT", True)
                                 else (None, None, 0))),
                             start_backtesting=lambda *args, **kwargs: calls.append((args, kwargs)) or True)
    terminal = type("TerminalStub", (), {
        name: getattr(module.BacktestTerminal, name) for name in (
            "_config", "_snapshot", "_available_symbols", "_contract_spec", "_cache_coverage",
            "_validate_inputs", "_validate_local_coverage", "run", "_confirm_and_run", "export_csv")
    })()
    terminal.native, terminal.engine = native, engine
    terminal._favorite_symbols, terminal._pending_contract, terminal._data_source = ("DOGEUSDT",), "", "local"
    terminal._slippage_rate, terminal._starting = 0.0002, True
    terminal._archive_overviews = {}
    terminal._poll = lambda: None
    messages = []
    terminal.bridge = SimpleNamespace(message=SimpleNamespace(emit=messages.append))
    monkeypatch.setattr(module, "list_datasets", lambda: [])
    monkeypatch.setattr(module, "resolve_archive_path", lambda symbol: tmp_path / f"{symbol}-archive.sqlite")
    monkeypatch.setattr(module, "local_sync_archive", lambda symbol: tmp_path / f"{symbol}-synced.sqlite")
    monkeypatch.setattr(module, "discover_all_symbols", lambda **kwargs: sorted({
        symbol for row in kwargs["extra_symbols"]
        if (symbol := module.normalized_symbol(row.get("symbol") if isinstance(row, dict) else row))
    }))

    config = terminal._config()
    assert set(config["symbols"]) == {"BTCUSDT", "PEPEUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"}
    meta = config["symbolMeta"]["PEPEUSDT"]
    assert {key: meta[key] for key in contract_spec} == contract_spec
    assert meta["coverage"] == {"first_ms": None, "last_ms": None, "count": 0, "has_local": False}
    snapshot["symbols"].append("XRPUSDT")
    with closing(sqlite3.connect(tmp_path / "XRPUSDT-synced.sqlite")) as db, db:
        db.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
        db.executemany("INSERT INTO metadata VALUES (?, ?)", [("symbol", "XRPUSDT"), ("category", "USDT-FUTURES")])
        db.execute("CREATE TABLE candles (timestamp_ms INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO candles VALUES (?)", [(60000,), (120000,)])
    assert "XRPUSDT" in terminal._config()["symbols"]
    assert terminal._config()["symbolMeta"]["XRPUSDT"]["coverage"]["last_ms"] == 120000

    datasets = []
    def confirm(_parent, values, dataset, parameters):
        datasets.append((values["contract"], dataset))
        return SimpleNamespace(exec=lambda: QtWidgets.QDialog.DialogCode.Accepted,
                               deleteLater=lambda: None, setting=parameters)
    monkeypatch.setattr(module, "BacktestConfirmation", confirm)
    monkeypatch.setattr(module, "save_json", lambda *args: None)
    values = dict(config["values"], contract="PEPEUSDT", tick="0.00000001",
                  startDate=date(2025, 12, 1).isoformat(), endDate=date(2025, 12, 2).isoformat())
    terminal._confirm_and_run(values, terminal._validate_inputs(values))
    assert not messages
    assert datasets == [("PEPEUSDT", "本地行情")]
    assert calls[0][0][1] == "BITGET_USDT-FUTURES_PEPEUSDT.GLOBAL"
    assert calls[0][1]["data_source"] == "local"
    assert calls[0][1]["contract_spec"] == contract_spec
    # Starting backtest on unavailable contract or out-of-range dates emits a clear prompt.
    terminal._starting = False
    terminal.busy = False
    terminal.run(values)
    assert any("PEPEUSDT 暂无本地行情数据" in m for m in messages)
    messages.clear()
    terminal.run(dict(values, contract="XRPUSDT"))
    assert any("XRPUSDT 所选日期超出本地可用行情区间" in m for m in messages)

    terminal._report = {"symbol": "PEPEUSDT"}
    terminal._trade_rows = {"closed": [{"id": "one", "symbol": "PEPEUSDT"}]}
    path = tmp_path / "export.csv"
    def save_dialog(_parent, _title, suggested, _filter):
        assert suggested == "cta-backtest-pepeusdt-trades.csv"
        return str(path), ""
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", save_dialog)
    terminal.export_csv()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        assert next(csv.DictReader(stream))["symbol"] == "PEPEUSDT"
