from datetime import datetime

import pytest

from ai_quant_factors.bitget.account_pnl_calendar import calendar_records
from ai_quant_factors.bitget.paper_ledger import PaperEquityLedger


def test_calendar_reconciles_samples_and_excludes_external_cashflow():
    ledger = PaperEquityLedger(100)
    date = datetime.fromisoformat
    ledger.record_equity(4, date("2026-11-18T23:59:00+08:00"))
    ledger.configure(fee_rate=0, balance=140, now=date("2026-11-19T10:00:00+08:00"))
    ledger.record_equity(7, date("2026-11-19T23:59:00+08:00"))
    daily = ledger.snapshot()["daily"]
    first, second = calendar_records(daily, daily.items(), real=False)
    assert first["dailyAccountPnl"] is None
    assert second["equity"] == 147
    assert second["dailySettledPnl"] == 0
    assert second["unrealizedChange"] == 3
    assert second["dailyAccountPnl"] == pytest.approx(147 - 104 - 40)


def test_calendar_omits_unreconciled_breakdown_and_never_spans_missing_days():
    daily = {
        "2026-11-17": dict(profit=2, sample_unrealized=2, sample_time="2026-11-17"),
        "2026-11-18": dict(profit=5, sample_unrealized=5, sample_time="2026-11-18", realized=1, fees=0),
        "2026-11-20": dict(profit=7, sample_time="2026-11-20"),
    }
    second, gap = calendar_records(daily, list(daily.items())[1:], real=False)
    assert second["dailyAccountPnl"] == 3
    assert second["dailySettledPnl"] == 1
    assert second["unrealizedChange"] is None
    assert gap["dailyAccountPnl"] is None
