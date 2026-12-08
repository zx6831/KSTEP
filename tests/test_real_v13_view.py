import json
import sqlite3
import time
from contextlib import closing

from ai_quant_factors.bitget.server import real_v13_view


def test_v13_projection_is_account_bound_and_requires_a_reconciled_position(tmp_path, monkeypatch):
    state = {
        'live': True, 'can_open': True, 'binding': {'account_id': 'v13-account', 'capital_usdt': 100},
        'runtime': {'core_qty': -.0006, 'tactical_qty': 0},
        'last_decision': {'boundary': 1795117500, 'reason': 'hold', 'target_lots': -6},
    }
    with closing(sqlite3.connect(tmp_path / 'real_v13.sqlite')) as db, db:
        db.execute('CREATE TABLE state (id INTEGER PRIMARY KEY, document TEXT)')
        db.execute('INSERT INTO state VALUES (?, ?)', (1, json.dumps(state)))
    positions = [
        {'category': 'USDT-FUTURES', 'symbol': 'BTCUSDT', 'mode': 'crossed',
         'leverage': 3, 'side': 'short', 'qty': .0006, 'margin_coin': 'USDT',
         'realized_pnl': 2.125, 'pnl': -.375},
    ]
    account = {'account_id': 'v13-account', 'status': 'READY', 'received_at': time.time(), 'positions': positions}
    monkeypatch.setattr(real_v13_view, 'service_status', lambda _: 'running')
    v13 = real_v13_view.hosted_v13(tmp_path, account)
    assert v13['read_only'] is True and v13['name'] == 'V13'
    assert v13['variables']['pos'] == -.0006 and v13['variables']['trading'] is True
    assert v13['variables']['last_bar_time'] == '2026-11-20 03:45:00'
    assert v13['position_pnl'] == {'realized': 2.125, 'floating': -.375, 'total': 1.75}
    assert 'binding' not in v13 and 'runtime' not in v13
    assert real_v13_view.hosted_v13(tmp_path, dict(account, account_id='other-account')) is None
    mismatched = real_v13_view.hosted_v13(tmp_path, dict(account, positions=[]))
    assert mismatched['variables']['pos'] is None and mismatched['position_pnl'] == {}
    stale = real_v13_view.hosted_v13(tmp_path, dict(account, received_at=0))
    assert stale['variables']['execution_blocked'] and stale['position_pnl'] == {}
    assert real_v13_view.hosted_v13(tmp_path, dict(account, status='SYNCING'))['position_pnl'] == v13['position_pnl']
    positions[0]['realized_pnl'] = None
    assert real_v13_view.hosted_v13(tmp_path, account)['position_pnl'] == {
        'realized': None, 'floating': -.375, 'total': None,
    }
    monkeypatch.setattr(real_v13_view, 'service_status', lambda _: 'stopped')
    assert real_v13_view.hosted_v13(tmp_path, account)['variables']['trading'] is False


def test_named_v14_exposes_sleeves_and_multiplies_lots_by_symbol_step(tmp_path, monkeypatch):
    import time

    from ai_quant_factors.bitget.server import real_v13, real_v13_view
    from strategies.btcusdt_v14_dual_core.runtime import V14Runtime

    journal = real_v13.Journal(tmp_path / "real_v14_eth.sqlite")
    runtime = V14Runtime(100).state_dict()
    runtime.update(step_size=.025, core_qty=.075, core1_qty=.05, core2_qty=.025, second_used=True)
    try:
        journal.save("initialized", live=True, binding=dict(account_id="a", symbol="ETHUSDT"),
                     runtime=runtime, last_decision=dict(boundary=1795117500, target_lots=3))
        monkeypatch.setattr(real_v13_view, "service_status", lambda *_: "running")
        account = dict(account_id="a", status="READY", received_at=time.time(), positions=[
            dict(symbol="ETHUSDT", category="USDT-FUTURES", side="long", mode="crossed", leverage=3, qty=.075),
        ])
        row = real_v13_view.hosted_v13(tmp_path, account, strategy="v14_eth")
        assert row["className"] == "BtcUsdtV14DualCoreStrategy"
        assert row["variables"]["target_pos"] == .075
        assert row["variables"]["core1_qty"] == .05
        assert row["variables"]["core2_qty"] == .025
        assert row["variables"]["tactical_qty"] == 0
        assert row["variables"]["second_used"] is True
    finally:
        journal.db.close()
