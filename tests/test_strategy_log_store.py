import json
import sqlite3
from datetime import datetime, timezone

import pytest
from ai_quant_factors.bitget.server.strategy_logs import StrategyLogStore


def snapshot(account='a'):
    return dict(server_id='s', engine_epoch='e', logs=[], strategies=[],
        real_account=dict(account_id=account, logs=[]))


def test_import_native_history_partial_append_restart_dedup_and_fill(tmp_path):
    folder = tmp_path / '.vntrader/log'
    folder.mkdir(parents=True)
    log = folder / 'vt_20261116.log'
    log.write_text('2026-11-17 10:40:45.773 | INFO | CtaStrategy | [V13]  初始化历史\n'
                   '2026-11-17 10:40:46.123 | INFO | CtaStrategy | [V13] 未完', encoding='utf-8')
    (tmp_path / '.vntrader/paper_equity.json').write_text(json.dumps(dict(fills=[dict(
        tradeid='trade1', time='2026-11-17T19:30:00+08:00', direction='空', position_side='short',
        strategy_owner='CtaStrategy_V13', volume=.0007, price=64393.9, fee=.027)])), encoding='utf-8')
    store = StrategyLogStore(tmp_path)
    try:
        store.sync(snapshot(), force=True)
        rows = store.page('PAPER', 'SIM')['logs']
        assert len(rows) == 2
        assert any('开空成交' in r['message'] and r['strategy'] == 'V13' for r in rows)
        assert min(r['time'] for r in rows) == pytest.approx(datetime(2026, 11, 17, 10, 40, 45, 773000, tzinfo=timezone.utc).timestamp(), rel=0, abs=.001)
        with log.open('a', encoding='utf-8') as stream:
            stream.write('成的日志\n')
        store.sync(snapshot(), force=True)
        assert len(store.page('PAPER', 'SIM')['logs']) == 3
    finally:
        store.close()
    store = StrategyLogStore(tmp_path)
    try:
        store.sync(snapshot(), force=True)
        assert len(store.page('PAPER', 'SIM')['logs']) == 3
        assert any('未完成的日志' in r['message'] for r in store.page('PAPER', 'SIM')['logs'])
    finally:
        store.close()


def test_paging_survives_restart_and_isolates_real_account_and_environment(tmp_path):
    store = StrategyLogStore(tmp_path)
    try:
        s = snapshot()
        s['logs'] = [dict(time=1000 + i, message=f'paper{i}', source='CtaStrategy') for i in range(610)]
        s['real_account']['logs'] = [dict(time=1000 + i, message=f'real{i}', source='BITGET') for i in range(12)]
        store.sync(s, force=True)
        store.sync(s, force=True)
        ids = set(); cursor = None
        while True:
            page = store.page('PAPER', 'SIM', before=cursor, limit=200)
            assert not ids.intersection(r['id'] for r in page['logs'])
            ids.update(r['id'] for r in page['logs'])
            if not page['has_more']:
                break
            cursor = page['next_cursor']
        assert len(ids) == 610
        assert len(store.page('REAL', 'a')['logs']) == 12
        assert store.page('REAL', 'b')['logs'] == []
        assert store.page('PAPER', 'a')['logs'] == []
    finally:
        store.close()


def test_probe_history_imports_beyond_snapshot_tail(tmp_path):
    with sqlite3.connect(tmp_path / 'real_minute_probe.sqlite') as db:
        db.execute('CREATE TABLE events(id INTEGER PRIMARY KEY,run_id TEXT,document TEXT)')
        db.execute('CREATE TABLE runs(id TEXT PRIMARY KEY,document TEXT)')
        db.execute('INSERT INTO runs VALUES(?,?)', ('run', json.dumps(dict(account_id='a'))))
        db.executemany('INSERT INTO events VALUES(?,?,?)', [(i, 'run', json.dumps(dict(
            time=1000 + i, strategy='real_minute_order_probe', kind='case_rejected', error=f'reason{i}')))
            for i in range(1, 401)])
    store = StrategyLogStore(tmp_path)
    try:
        store.sync(snapshot(), force=True)
        first = store.page('REAL', 'a', limit=500)
        assert len(first['logs']) == 400
        assert all(r['strategy'] == 'real_minute_order_probe' and r['level'] == 'ERROR' for r in first['logs'])
        store.sync(snapshot('b'), force=True)
        assert store.page('REAL', 'b')['logs'] == []
    finally:
        store.close()


def test_multiline_native_log_and_same_timestamp_command_batches(tmp_path):
    folder = tmp_path / '.vntrader/log'; folder.mkdir(parents=True)
    log = folder / 'vt_20261116.log'
    log.write_text('2026-11-17 10:40:45.773 | ERROR | CtaStrategy | [V13] 回调失败\nTraceback\n', encoding='utf-8')
    with sqlite3.connect(tmp_path / 'control.sqlite') as db:
        db.execute('CREATE TABLE commands(id TEXT,request TEXT,state TEXT,result TEXT,updated REAL)')
        db.executemany('INSERT INTO commands VALUES(?,?,?,?,?)', [(f'cmd{i:04}', json.dumps(dict(action='strategy.init',strategy_id='V13')),
            'succeeded', '{}', 1000.) for i in range(1200)])
    store = StrategyLogStore(tmp_path)
    try:
        store.sync(snapshot(), force=True)
        store.sync(snapshot(), force=True)
        with log.open('a', encoding='utf-8') as stream:stream.write('OriginalError\n')
        store.sync(snapshot(), force=True)
        with store.lock:
            assert store.db.execute('SELECT count(*) FROM logs').fetchone()[0] == 1201
        latest = store.page('PAPER','SIM')['logs'][0]
        assert latest['message'] == '[V13] 回调失败\nTraceback\nOriginalError'
    finally:store.close()


def test_bridge_history_query_context_and_source_failure_leave_snapshot_available(tmp_path):
    from fastapi import HTTPException
    from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge
    state = dict(snapshot(),server_id='s',engine_epoch='e',snapshot_seq=1)
    state['logs'] = [dict(time=1000.,source='CtaStrategy',message='paper-only')]
    state['real_account']['logs'] = [dict(time=1001.,source='BITGET',message='real-only')]
    bridge=ReadOnlyBridge(lambda *a:state,tmp_path,tmp_path)
    body=dict(action='cta.logs',server_id='s',engine_epoch='e',view='PAPER',environment='PAPER',account_id='SIM',request_id='r')
    try:
        result=bridge('POST','/v1/query',body)
        assert [r['message'] for r in result['logs']]==['paper-only']
        real=bridge('POST','/v1/query',dict(body,view='REAL',environment='REAL',account_id='a'))
        assert [r['message'] for r in real['logs']]==['real-only']
        assert real['context']['account_id']=='a'
        for change in (dict(account_id='forged'),dict(engine_epoch='stale'),dict(environment='REAL'),dict(limit=True),dict(before=dict(time=float('nan'),sequence=1))):
            with pytest.raises(HTTPException):bridge('POST','/v1/query',dict(body,**change))
        folder=tmp_path/'.vntrader';folder.mkdir()
        (folder/'paper_equity.json').write_text('{incomplete',encoding='utf-8')
        bridge.log_history.last_sync=0
        live=bridge('GET','/v1/snapshot')
        assert live['engine_epoch']=='e' and live['cta_logs']
        assert live['cta_log_error']
    finally:bridge.close()


def test_symbol_filter_migrates_existing_receipts_and_enriches_new_logs(tmp_path):
    old_schema = """
        CREATE TABLE logs(id INTEGER PRIMARY KEY, identity TEXT UNIQUE NOT NULL,
            environment TEXT NOT NULL, account TEXT NOT NULL, strategy TEXT NOT NULL,
            time REAL NOT NULL, level TEXT NOT NULL, source TEXT NOT NULL,
            message TEXT NOT NULL, provenance TEXT NOT NULL);
    """
    with sqlite3.connect(tmp_path / "cta_logs.sqlite") as db:
        db.executescript(old_schema)
        db.execute("INSERT INTO logs VALUES (1,?,?,?,?,?,?,?,?,?)", (
            "PAPER:SIM:fill:e1", "PAPER", "SIM", "eth_alpha", 1500, "INFO", "PAPER成交",
            "买入成交 · 0.2 BTC", "paper_fill_receipt",
        ))
    (tmp_path / ".vntrader").mkdir()
    fill = dict(tradeid="e1", time=1500, direction="多", position_side="long",
                strategy_owner="CtaStrategy_eth_alpha", volume=.2, price=2000,
                symbol="BITGET_USDT-FUTURES_ETHUSDT.GLOBAL")
    (tmp_path / ".vntrader/paper_equity.json").write_text(json.dumps({"fills": [fill]}), encoding="utf-8")
    data = snapshot()
    data["strategies"] = [dict(name="eth_alpha", symbol=fill["symbol"])]
    data["logs"] = [dict(time=1600, message="[eth_alpha] 初始化", source="CtaStrategy"),
                    dict(time=1700, message="其他合约日志", symbol="BTCUSDT")]
    store = StrategyLogStore(tmp_path)
    try:
        store.sync(data, force=True)
        rows = store.page("PAPER", "SIM", strategy="eth_alpha", symbol=fill["symbol"])["logs"]
        assert [row["symbol"] for row in rows] == ["ETHUSDT", "ETHUSDT"]
        assert rows[1]["id"] == "PAPER:SIM:1"
        assert "0.2 ETH" in rows[1]["message"]
        assert len(store.page("PAPER", "SIM", symbol="BTCUSDT")["logs"]) == 1
        assert len(store.page("PAPER", "SIM")["logs"]) == 3
    finally:
        store.close()
