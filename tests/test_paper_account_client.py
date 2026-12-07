from copy import deepcopy
import threading
import time

import httpx
import pytest

from ai_quant_factors.bitget.remote_client import RemoteCta, RemoteLedger, RemoteSession, ViewEvents


@pytest.fixture
def session():
    session = object.__new__(RemoteSession)
    session.lock = threading.RLock()
    session.command_lock = threading.RLock()
    session.on_update = []
    session.events = ViewEvents()
    session.snapshot = {}
    session.paper_account_id = 'SIM'
    session.stream = None
    session.refresh = lambda: session.snapshot
    session.last_error = ''
    common = dict(protocol_version=1, environment='PAPER', generated_at=time.time(), market_fresh=True,
                  positions=[], fills=[], logs=[], cta_logs=[], templates=[], registry_version=1, position_version=1)
    def account(name, balance):
        return dict(deepcopy(common), account_id=name, paper_epoch=name + '-epoch', account=dict(equity=balance),
            strategies=[dict(name=name, version=1, className='PaperHeartbeatStrategy', symbol='BTCUSDT.GLOBAL',
                             parameters={}, variables=dict(pos=0, inited=True, trading=True))])
    raw = dict(account('SIM', 123), server_id='public', engine_epoch='public-epoch', engine_generation=1,
        snapshot_seq=1, paper_snapshots=dict(SIM=account('SIM', 123), SIM_2=account('SIM_2', 100)),
        paper_accounts=[dict(id='SIM', name='模拟账户1'), dict(id='SIM_2', name='模拟账户2')])
    session._received(raw)
    return session


def test_account_switch_replaces_cta_rows_and_preserves_source_snapshot(session):
    cta = RemoteCta(session)
    events = []
    from vnpy_ctastrategy.base import EVENT_CTA_STRATEGY
    session.events.register(EVENT_CTA_STRATEGY, lambda event: events.append(event.data))
    cta.init_engine()
    assert set(cta.strategies) == {'SIM'}
    session.select_paper_account('SIM_2')
    assert session.snapshot['account']['equity'] == 100
    assert set(cta.strategies) == {'SIM_2'}
    assert any(row.get('removed') and row['strategy_name'] == 'SIM' for row in events)
    assert session.raw_snapshot['paper_snapshots']['SIM']['account']['equity'] == 123


def test_query_binds_account_and_discards_delayed_previous_account_result(session):
    session.select_paper_account('SIM_2')
    def request(method, path, body):
        assert body['account_id'] == 'SIM_2' and body['paper_epoch'] == 'SIM_2-epoch'
        session.select_paper_account('SIM')
        return dict(context={key: body[key] for key in
            ('request_id', 'server_id', 'engine_epoch', 'environment', 'account_id')})
    session.request = request
    with pytest.raises(RuntimeError, match='上下文'):
        session.query('account.analysis')


def test_analysis_cache_cannot_cross_accounts_even_inside_one_second(session):
    calls = []
    def query(action):
        calls.append(session.snapshot['account_id'])
        return dict(ledger={'fills': [session.snapshot['account_id']]}, summary=session.snapshot['account'])
    session.query = query
    ledger = RemoteLedger(session)
    assert ledger.read()['summary']['equity'] == 123
    session.select_paper_account('SIM_2')
    assert ledger.read()['summary']['equity'] == 100
    assert calls == ['SIM', 'SIM_2']


def test_timed_out_command_lookup_remains_bound_to_original_account(session):
    session.select_paper_account('SIM_2')
    requests = []
    pending = {}
    def request(method, path, body=None):
        requests.append((method, path))
        if method == 'POST':
            pending.update(body)
            raise httpx.ReadError('response lost')
        assert path.endswith('?paper_account=SIM_2')
        return dict(state='succeeded', command_id=pending['command_id'], request=pending, result={})
    session.request = request
    result = session.command('strategy.stop', 'SIM_2')
    assert result['state'] == 'succeeded'
    assert pending['account_id'] == 'SIM_2'
    assert len(requests) == 2


def test_command_queued_before_account_switch_cannot_target_new_owner(session):
    calls=[]
    def refresh():
        session.select_paper_account('SIM_2')
        return session.snapshot
    session.refresh=refresh
    session.request=lambda *args:calls.append(args)
    with pytest.raises(RuntimeError,match='提交前'):
        session.command('strategy.stop','SIM')
    assert calls==[]


def test_background_job_result_stays_with_original_account_after_switch(session):
    session.select_paper_account('SIM_2')
    def command(action, **values):
        assert values['_account_context'] == ('SIM_2', 'SIM_2-epoch')
        session.select_paper_account('SIM')
        return dict(result=dict(message='任务：job123'))
    session.command = command
    def request(method, path):
        assert path == '/v1/jobs/job123?paper_account=SIM_2'
        return dict(state='succeeded', result={'owner': 'SIM_2'})
    session.request = request
    assert session.job({'kind': 'backtest'}) == {'owner': 'SIM_2'}
