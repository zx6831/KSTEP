"""REAL equity sampling continues without a desktop or snapshot request."""
from decimal import Decimal
import sqlite3
import threading
from datetime import datetime

from ai_quant_factors.bitget.server.real_account import (
    RealAccountReader,
    reconcile_cash_flow_state,
)


def reader(root):
    result = object.__new__(RealAccountReader)
    result.root = root
    result.lock = threading.Lock()
    result.wake = threading.Event()
    result.generation = 1
    result.state = {}
    return result


def publish(instance, when, equity, account='REAL_a', generation=1):
    return instance._publish_snapshot(generation, 0, status='READY', account_id=account,
        received_at=datetime.fromisoformat(when).timestamp(), positions=[],
        account=dict(display_equity=equity, equity_raw=str(equity), pnl_usdt=0))


def test_background_samples_cross_midnight_and_survive_restart(tmp_path):
    first = reader(tmp_path)
    publish(first, '2026-11-23T23:59:58+08:00', 102.5)
    publish(first, '2026-11-24T00:00:02+08:00', 102.6)
    restarted = reader(tmp_path)
    publish(restarted, '2026-11-24T10:00:00+08:00', 103)
    rows = restarted.state['equity_history']
    assert rows['2026-11-23']['equity'] == 102.5
    assert rows['2026-11-24']['equity'] == 103
    assert rows['2026-11-24']['first_equity'] == 102.6
    assert restarted.state['equity_history_account_id'] == 'REAL_a'
    assert not publish(restarted, '2026-11-25T00:00:00+08:00', 999, generation=0)
    publish(restarted, '2026-11-25T00:00:00+08:00', 200, account='REAL_b')
    assert list(restarted.state['equity_history']) == ['2026-11-25']


def test_history_write_failure_retries_without_erasing_live_account(tmp_path, monkeypatch):
    from ai_quant_factors.bitget.real_equity_history import RealEquityHistory
    original = RealEquityHistory.read
    monkeypatch.setattr(RealEquityHistory, 'read', lambda *args: (_ for _ in ()).throw(sqlite3.OperationalError('busy')))
    instance = reader(tmp_path)
    assert publish(instance, '2026-11-25T10:00:00+08:00', 102)
    assert instance.state['account']['display_equity'] == 102
    assert instance.state['equity_history_error']
    monkeypatch.setattr(RealEquityHistory, 'read', original)
    publish(instance, '2026-11-25T10:00:02+08:00', 103)
    assert instance.state['equity_history']['2026-11-25']['equity'] == 103
    assert instance.state['equity_history_error'] == ''


def test_cash_flow_reconciliation_handles_immediate_lagged_and_timeout_transfers():
    base_flows = [dict(category='OTHER', id='in1', coin='USDT', type='TRANSFER_IN', amount='100')]
    # Initial baseline capture
    last_cash, last_sum, reconciling, deadline, retry = reconcile_cash_flow_state(
        Decimal('102.12'), base_flows, 'READY',
        last_cash=None, last_flow_sum=None, reconciling=False, deadline=0.0, now_mono=10.0,
    )
    assert (last_cash, last_sum, reconciling, retry) == (Decimal('102.12'), Decimal('100'), False, None)

    # Cash drops by 1U, but Bitget financial-records hasn't landed yet -> enter reconciling with 3s retry
    last_cash, last_sum, reconciling, deadline, retry = reconcile_cash_flow_state(
        Decimal('101.12'), base_flows, 'READY',
        last_cash=last_cash, last_flow_sum=last_sum, reconciling=reconciling, deadline=deadline, now_mono=13.0,
    )
    assert reconciling is True and retry == 3.0 and last_cash == Decimal('102.12')

    # 3 seconds later, TRANSFER_OUT -1 arrives -> immediately reconciled and baseline advances
    with_out = base_flows + [dict(category='OTHER', id='out1', coin='USDT', type='TRANSFER_OUT', amount='-1')]
    last_cash, last_sum, reconciling, deadline, retry = reconcile_cash_flow_state(
        Decimal('101.12'), with_out, 'READY',
        last_cash=last_cash, last_flow_sum=last_sum, reconciling=reconciling, deadline=deadline, now_mono=16.0,
    )
    assert (last_cash, last_sum, reconciling, retry) == (Decimal('101.12'), Decimal('99'), False, None)

    # Unexplained delta times out after 20s rather than sticking forever
    _, _, reconciling, deadline, retry = reconcile_cash_flow_state(
        Decimal('96.12'), with_out, 'READY',
        last_cash=last_cash, last_flow_sum=last_sum, reconciling=False, deadline=0.0, now_mono=100.0,
    )
    assert reconciling is True and retry == 3.0
    last_cash, last_sum, reconciling, deadline, retry = reconcile_cash_flow_state(
        Decimal('96.12'), with_out, 'READY',
        last_cash=last_cash, last_flow_sum=last_sum, reconciling=reconciling, deadline=deadline, now_mono=125.0,
    )
    assert reconciling is False and last_cash == Decimal('96.12') and retry is None


def test_request_refresh_triggers_immediate_cash_flow_sync():
    instance = object.__new__(RealAccountReader)
    instance.wake = threading.Event()
    instance.refresh_aux = threading.Event()
    instance.refresh_cash_flows = threading.Event()
    instance.request_refresh()
    assert instance.wake.is_set()
    assert instance.refresh_aux.is_set()
    assert instance.refresh_cash_flows.is_set()
