import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge


def test_confirmed_open_and_close_feed_both_logs_and_real_history(tmp_path, monkeypatch):
    state = {'live': True, 'binding': {'account_id': 'REAL_a'}, 'runtime': {'core_qty': 0, 'tactical_qty': 0}}
    with closing(sqlite3.connect(tmp_path / 'real_v13.sqlite')) as db, db:
        db.execute('CREATE TABLE state (id INTEGER PRIMARY KEY, document TEXT)')
        db.execute('INSERT INTO state VALUES (1,?)', (json.dumps(state),))
        db.execute('CREATE TABLE events (id INTEGER PRIMARY KEY, at REAL, kind TEXT, document TEXT)')

        def event(kind, at, **doc):
            db.execute('INSERT INTO events(at,kind,document) VALUES (?,?,?)', (at, kind, json.dumps(doc)))

        def submit(oid, at, previous, target):
            event('submitting', at, pending=dict(previous=previous, target=target,
                payload=dict(clientOid=oid, symbol='BTCUSDT', posSide='short', qty='0.0008', marginMode='crossed')))

        submit('open', 1795117500, 0, -8)
        event('acknowledged', 1795117501, client_oid='open')
        event('filled', 1795117502, client_oid='unknown', qty='0.0008', avg_price='63200')
        event('filled', 1795117503, client_oid='open', qty='0.0008', avg_price='63105', order_id='123')
        event('filled', 1795117504, client_oid='open', qty='0.0008', avg_price='63105', order_id='123')
        submit('cancelled', 1795118400, -8, 0)
        event('cancelled_no_fill', 1795118401, client_oid='cancelled')
        submit('close', 1795119300, -8, 0)
        event('filled', 1795119303, client_oid='close', qty='0.0008', avg_price=None, order_id='124')
        submit('unconfirmed', 1795120200, 0, -8)

    monkeypatch.setattr('ai_quant_factors.bitget.server.real_v13_view.service_status', lambda _: 'running')
    real = dict(account_id='REAL_a', logs=[dict(time=1795119400, source='BITGET', message='手动委托')])
    bridge = ReadOnlyBridge(lambda *_: {'server_id': 's', 'engine_epoch': 'e'}, tmp_path, tmp_path)
    bridge.reader = SimpleNamespace(snapshot=lambda: dict(real), close=lambda: None)
    query = dict(action='real.v13.fills', strategy_id='V13', server_id='s', engine_epoch='e',
                 environment='REAL', account_id='REAL_a', view='REAL', request_id='r')
    try:
        fills = bridge('POST', '/v1/query', query)['fills']
        assert [(f['id'], f['close'], f['price']) for f in fills] == [('open', False, 63105), ('close', True, None)]
        snapshot = bridge('GET', '/v1/snapshot')
        home = snapshot['real_account']['logs']
        assert [row['message'] for row in home] == [
            '手动委托', '[V13] 开空成交 · BTCUSDT · 0.0008 BTC @ 63105 USDT · 委托号 123',
            '[V13] 平空成交 · BTCUSDT · 0.0008 BTC · 委托号 124',
        ]
        assert not snapshot['cta_logs']
        logs = bridge('POST', '/v1/query', dict(query, action='cta.logs', strategy='V13'))['logs']
        assert [row['message'] for row in logs] == [home[2]['message'], home[1]['message']]
        assert [row['time'] for row in logs] == [1795119303, 1795117503]
        with pytest.raises(HTTPException) as error:
            bridge('POST', '/v1/commands', query)
        assert error.value.status_code == 403
        with pytest.raises(HTTPException) as error:
            bridge('POST', '/v1/query', dict(query, account_id='REAL_b'))
        assert error.value.status_code == 403
        real.update(account_id='REAL_b', logs=[])
        assert not bridge('GET', '/v1/snapshot')['real_account']['logs']
        with pytest.raises(HTTPException) as error:
            bridge('POST', '/v1/query', dict(query, account_id='REAL_b'))
        assert error.value.status_code == 404
    finally:
        bridge.close()
