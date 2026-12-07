from datetime import datetime
from decimal import Decimal

import pytest

from ai_quant_factors.bitget.real_accounting import (
    external_cash_flows,
    position_accounting,
    position_return,
    realized_net,
    trading_fee,
)


def stamp(value):
    return int(datetime.fromisoformat(value).timestamp() * 1000)


def test_uta_position_uses_signed_fees_funding_and_official_profit_rate():
    fields = position_accounting({
        "total": "0.0008", "avgPrice": "62181.7", "leverage": "3",
        "unrealisedPnl": "2.401800", "curRealisedPnl": "0",
        "openFeeTotal": "-0.029847", "closeFeeTotal": "0", "totalFunding": "-0.000017",
        "profitRate": "0.1448",
    })
    assert fields["realized_gross"] == Decimal("0")
    assert fields["fee_total"] == Decimal("-0.029847")
    assert fields["funding_fee"] == Decimal("-0.000017")
    assert fields["realized_net"] == Decimal("-0.029864")
    assert fields["profit_rate_percent"] == Decimal("14.4800")
    assert fields["profit_rate_source"] == "profitRate"


def test_roi_fallback_requires_official_initial_margin_inputs_and_ignores_position_balance():
    percent, source = position_return("2", "70000", ".01", "3", "1", "")
    assert float(percent) == pytest.approx(0.8571428571428571)
    assert source == "calculated"
    assert position_return("2", "70000", ".01", "3", None, "")[0] is None


def test_realized_net_adds_signed_costs_exactly_once():
    fee = trading_fee("-0.029847", "0")
    assert fee == Decimal("-0.029847")
    assert realized_net("0", fee, "-0.000017") == Decimal("-0.029864")
    assert trading_fee("-0.1", None) is None


def test_external_flows_are_deduplicated_signed_and_require_usdt_coverage():
    start = stamp("2026-11-20T00:00:00+08:00")
    end = stamp("2026-11-21T23:59:00+08:00")
    rows = [
        dict(category="USDT-FUTURES", id="in", coin="USDT", type="TRANSFER_IN", amount="50", ts=str(start + 1000)),
        dict(category="USDT-FUTURES", id="in", coin="USDT", type="TRANSFER_IN", amount="50", ts=str(start + 1000)),
        dict(category="SPOT", id="out", coin="USDT", type="TRANSFER_OUT", amount="-10", ts=str(end - 1000)),
    ]
    result = external_cash_flows(rows, start_ms=start, end_ms=end,
                                 coverage_start_ms=start - 1000, source_complete=True)
    assert result["complete"]
    assert result["total"] == Decimal("40")
    assert sum(result["by_day"].values()) == Decimal("40")
    unknown_coin = rows + [dict(category="SPOT", id="btc", coin="BTC", type="TRANSFER_IN", amount="1", ts=str(end))]
    assert not external_cash_flows(unknown_coin, start_ms=start, end_ms=end,
                                   coverage_start_ms=start - 1000, source_complete=True)["complete"]
    assert not external_cash_flows(rows, start_ms=start, end_ms=end,
                                   coverage_start_ms=start + 1, source_complete=True)["complete"]


def test_frozen_account_example_and_cross_day_cash_flow_reconciliation():
    from ai_quant_factors.bitget.real_account_analysis import recorded_performance

    start = stamp("2026-11-20T06:30:58+08:00")
    coverage = stamp("2026-08-22T00:00:00+08:00")
    frozen = {"2026-11-20": dict(equity=Decimal("102.371936"),
                                  sample_time="2026-11-20T23:59:00+08:00",
                                  sample_unrealized=Decimal("2.4018"), baseline_ms=start,
                                  start_unrealized_known=True)}
    daily, summary, _ = recorded_performance(frozen, cash_flows=[], cash_flow_status="READY",
                                              coverage_start_ms=coverage)
    # Equity and floating samples alone do not prove settled trade accounting.
    assert daily["2026-11-20"]["daily_settled_change"] is None
    daily, summary, _ = recorded_performance(frozen, cash_flows=[], cash_flow_status="READY",
        coverage_start_ms=coverage, trade_history_status="READY",
        trade_daily={"2026-11-20": dict(realized=0, fees=.029864, funding_fee=0,
                                        daily_settled_change=-.029864)})
    assert daily["2026-11-20"]["daily_account_pnl"] == pytest.approx(2.371936)
    assert float(daily["2026-11-20"]["unrealized_change"]) == pytest.approx(2.4018)
    assert daily["2026-11-20"]["daily_settled_change"] == pytest.approx(-0.029864)
    assert summary["pnl"] == pytest.approx(2.371936)
    assert summary["return_percent"] == pytest.approx(2.371936)

    day_one = stamp("2026-11-20T12:00:00+08:00")
    day_two = stamp("2026-11-21T12:00:00+08:00")
    history = {
        "2026-11-20": dict(equity=Decimal("150"), sample_time="2026-11-20T12:00:00+08:00",
                            sample_unrealized=Decimal("0"), baseline_ms=day_one - 3600000),
        "2026-11-21": dict(equity=Decimal("142.371936"), sample_time="2026-11-21T12:00:00+08:00",
                            sample_unrealized=Decimal("2.4018"), baseline_ms=day_one - 3600000),
    }
    flows = [
        dict(category="USDT-FUTURES", id="capital-in", coin="USDT", type="TRANSFER_IN", amount="50", ts=str(day_one)),
        dict(category="USDT-FUTURES", id="capital-out", coin="USDT", type="TRANSFER_OUT", amount="10", ts=str(day_two)),
    ]
    daily, summary, _ = recorded_performance(history, cash_flows=flows, cash_flow_status="READY",
                                              coverage_start_ms=coverage)
    assert daily["2026-11-20"]["daily_account_pnl"] == 0
    assert daily["2026-11-21"]["daily_account_pnl"] == pytest.approx(2.371936)
    assert summary["pnl"] == pytest.approx(2.371936)
    # Net invested capital is 100 + 50 - 10 = 140 USDT.
    assert summary["return_percent"] == pytest.approx(2.371936 / 140 * 100)


def test_return_uses_net_contributions_after_full_withdrawal_and_redeposit():
    from ai_quant_factors.bitget.account_analysis_data import recorded_performance

    history = {
        "2026-12-01": dict(equity=103.24307939, sample_time="2026-12-01T23:59:59+08:00"),
        "2026-12-02": dict(equity=3.24307939, sample_time="2026-12-02T23:59:58+08:00"),
        "2026-12-03": dict(equity=3.24307939, sample_time="2026-12-03T23:59:58+08:00"),
        "2026-12-04": dict(equity=103.78848183, sample_time="2026-12-04T23:59:56+08:00"),
        "2026-12-05": dict(equity=104.04766335, sample_time="2026-12-05T00:42:35+08:00"),
    }
    for row in history.values():
        row["sample_unrealized"] = None
    flows = [
        dict(category="OTHER", id="out", coin="USDT", type="TRANSFER_OUT", amount="-100",
             ts=str(stamp("2026-12-02T00:19:59.848+08:00"))),
        dict(category="OTHER", id="in", coin="USDT", type="TRANSFER_IN", amount="100.02769281",
             ts=str(stamp("2026-12-04T19:52:34.056+08:00"))),
    ]
    daily, summary, detail = recorded_performance(history, cash_flows=flows, cash_flow_status="READY",
                                                   coverage_start_ms=0)
    assert summary["pnl"] == pytest.approx(4.01997054)
    assert summary["return_percent"] == pytest.approx(4.01997054 / 100.02769281 * 100)
    assert daily["2026-12-02"]["cumulative_return_percent"] is None
    assert daily["2026-12-03"]["cumulative_return_percent"] is None
    assert daily["2026-12-04"]["cumulative_return_percent"] == pytest.approx(
        3.76078902 / 100.02769281 * 100)
    assert daily["2026-12-05"]["cumulative_return_percent"] == summary["return_percent"]
    assert "净投入本金" in detail


def test_flows_after_a_sample_do_not_rewrite_its_return():
    from ai_quant_factors.bitget.account_analysis_data import recorded_performance

    history = {
        "2026-12-01": dict(equity=110, sample_time="2026-12-01T12:00:00+08:00", sample_unrealized=0),
        "2026-12-02": dict(equity=60, sample_time="2026-12-02T12:00:00+08:00", sample_unrealized=0),
    }
    flows = [dict(category="OTHER", id="out", coin="USDT", type="TRANSFER_OUT", amount="-50",
                  ts=str(stamp("2026-12-01T18:00:00+08:00")))]
    daily, summary, _ = recorded_performance(history, cash_flows=flows, cash_flow_status="READY",
                                              coverage_start_ms=0)
    assert daily["2026-12-01"]["profit"] == pytest.approx(10)
    assert daily["2026-12-01"]["cumulative_return_percent"] == pytest.approx(10)
    assert daily["2026-12-01"]["external_cash_flow"] == 0
    assert summary["pnl"] == pytest.approx(10)
    assert summary["return_percent"] == pytest.approx(20)


@pytest.mark.parametrize("withdrawal", ["100", "101"])
def test_return_is_unknown_when_net_contributed_capital_is_not_positive(withdrawal):
    from ai_quant_factors.bitget.account_analysis_data import recorded_performance

    history = {"2026-12-01": dict(equity="2", sample_time="2026-12-01T12:00:00+08:00",
                                   sample_unrealized=0)}
    flows = [dict(category="OTHER", id="out", coin="USDT", type="TRANSFER_OUT", amount=withdrawal,
                  ts=str(stamp("2026-12-01T10:00:00+08:00")))]
    daily, summary, _ = recorded_performance(history, cash_flows=flows, cash_flow_status="READY",
                                              coverage_start_ms=0)
    assert summary["pnl"] is not None
    assert summary["return_percent"] is None
    assert daily["2026-12-01"]["nav"] is None
    assert daily["2026-12-01"]["drawdown_equity"] is None


def test_net_capital_return_handles_withdrawal_and_large_deposit():
    from ai_quant_factors.bitget.account_ui import equity_drawdowns
    from ai_quant_factors.bitget.real_account_analysis import recorded_performance

    start = stamp("2026-11-20T03:12:44+08:00") + 1
    coverage = stamp("2026-08-22T00:00:00+08:00")
    history = {
        "2026-11-19": dict(equity=100.0, equity_raw="100.0", sample_time="2026-11-19T23:59:59.999000+08:00",
                           sample_unrealized=0.0, baseline_ms=start),
        "2026-11-24": dict(equity=102.62, equity_raw="102.62", sample_time="2026-11-24T23:59:59.999000+08:00",
                           sample_unrealized=0.5, baseline_ms=start),
        "2026-11-25": dict(equity=101.74, equity_raw="101.74", sample_time="2026-11-25T23:59:59.999000+08:00",
                           sample_unrealized=0.62, baseline_ms=start),
        "2026-11-26": dict(equity=901.566, equity_raw="901.566", sample_time="2026-11-26T23:59:59.999000+08:00",
                           sample_unrealized=-100.174, baseline_ms=start),
    }
    flows = [
        dict(category="OTHER", id="w1", coin="USDT", type="TRANSFER_OUT", amount="-1",
             ts=str(stamp("2026-11-25T14:57:01+08:00"))),
        # The cumulative net contribution after this deposit is 999 USDT.
        dict(category="OTHER", id="d1", coin="USDT", type="TRANSFER_IN", amount="900",
             ts=str(stamp("2026-11-26T00:00:00+08:00"))),
    ]
    daily, summary, _ = recorded_performance(history, cash_flows=flows, cash_flow_status="READY",
                                             coverage_start_ms=coverage)
    drawdowns = equity_drawdowns(daily, 100)
    assert daily["2026-11-25"]["external_cash_flow"] == pytest.approx(-1.0)
    assert daily["2026-11-25"]["daily_account_pnl"] == pytest.approx(0.12)
    assert daily["2026-11-25"]["cumulative_return_percent"] == pytest.approx(2.74 / 99 * 100)
    assert drawdowns["2026-11-25"] == pytest.approx(0.0)
    assert summary["pnl"] == pytest.approx(901.566 - 100 - 899)
    assert summary["return_percent"] == pytest.approx(-97.434 / 999 * 100)
    assert drawdowns["2026-11-26"] == pytest.approx(
        ((1 - 97.434 / 999) / (1 + 2.74 / 99) - 1) * 100)


def test_twr_modified_dietz_midday_weight_and_nonpositive_denominator():
    from ai_quant_factors.bitget.real_accounting import daily_twr_returns

    t0 = stamp("2026-11-20T00:00:00+08:00")
    t1 = stamp("2026-11-20T12:00:00+08:00")
    t2 = stamp("2026-11-21T00:00:00+08:00")
    series = daily_twr_returns(
        [("2026-11-20", "215", t2)],
        initial_capital=Decimal("100"),
        start_ms=t0,
        flow_events=[(t1, Decimal("100"))],
    )
    # Opening 100, midday +100 (weight 0.5 -> capital 150), PnL = 215 - 100 - 100 = 15 -> +10%
    assert float(series["2026-11-20"]["cumulative_return_percent"]) == pytest.approx(10.0)

    invalid = daily_twr_returns(
        [("2026-11-20", "10", t2)],
        initial_capital=Decimal("100"),
        start_ms=t0,
        flow_events=[(t0, Decimal("-120"))],
    )
    assert invalid["2026-11-20"]["nav"] is None
    assert invalid["2026-11-20"]["cumulative_return_percent"] is None


def test_unknown_flow_history_does_not_become_zero_profit():
    from ai_quant_factors.bitget.real_account_analysis import recorded_performance

    row = dict(equity=102.37, sample_time="2026-11-20T12:00:00+08:00", sample_unrealized=2.4,
               baseline_ms=stamp("2026-11-20T06:30:58+08:00"))
    daily, summary, detail = recorded_performance({"2026-11-20": row})
    assert summary == {"pnl": None, "return_percent": None}
    assert daily["2026-11-20"]["daily_account_pnl"] is None
    assert "暂不可核算" in detail


@pytest.mark.parametrize("gross,opening,closing,funding,expected", [
    ("0", "0", "0", "0", "0"),
    ("0", "-.029847", "0", "-.000017", "-.029864"),
    ("4", "-.03", "-.02", ".01", "3.96"),
    ("1.5", "-.03", "-.01", "-.01", "1.45"),
    ("-2", "-.06", "-.04", "-.02", "-2.12"),
])
def test_position_lifecycle_signed_net(gross, opening, closing, funding, expected):
    assert realized_net(gross, trading_fee(opening, closing), funding) == Decimal(expected)


def test_small_costs_keep_sign_and_nonzero_precision():
    from ai_quant_factors.bitget.real_accounting import format_amount
    assert format_amount("-0.000000017", minimum_places=6) == "-0.000000017"
    assert format_amount(".000000001", minimum_places=6, positive_sign=True) == "+0.000000001"
    assert format_amount(None) == "—"


def test_external_cashflow_does_not_create_daily_drawdown():
    from ai_quant_factors.bitget.account_ui import equity_drawdowns
    rows = {"2026-11-20": dict(equity=150, drawdown_equity=100),
            "2026-11-21": dict(equity=90, drawdown_equity=100)}
    assert equity_drawdowns(rows, 100) == {"2026-11-20": 0, "2026-11-21": 0}


def test_equity_storage_preserves_api_decimal_text(tmp_path):
    from ai_quant_factors.bitget.real_account_analysis import RealEquityHistory
    h=RealEquityHistory("a",tmp_path/"exact.sqlite")
    ts=datetime.fromisoformat("2026-11-20T23:59:59+08:00").timestamp()
    rows=h.read(dict(identity="a",fresh=True,received=ts,equity=102.371936,
                     equity_raw="102.371936123456789",unrealized_usdt_raw="2.401800123456789",positions=[]))
    assert rows["2026-11-20"]["equity_raw"]=="102.371936123456789"
    reopened=RealEquityHistory("a",h.path).read({})
    assert reopened["2026-11-20"]["sample_unrealized_raw"]=="2.401800123456789"
