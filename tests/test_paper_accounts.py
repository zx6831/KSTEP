from copy import deepcopy
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from ai_quant_factors.bitget.paper_accounts import SHARED_MARKET_FIELDS, project_account
from ai_quant_factors.bitget.server.paper_accounts import AccountHub, AccountRegistry
from ai_quant_factors.bitget.server.public_market import PublicMarketFeed
from ai_quant_factors.bitget.server.stream import _encode_frame


class Core:
    def __init__(self, owner, balance):
        self.owner, self.calls = owner, []
        self.state = dict(server_id=owner, engine_epoch=owner + '-epoch', environment='PAPER',
            protocol_version=1, snapshot_seq=1, generated_at=time.time(), market_fresh=True,
            account_id='SIM', account=dict(balance=balance, equity=balance, pnl=0),
            strategies=[dict(name='same-name', variables=dict(trading=True))], positions=[dict(qty=balance / 1000)],
            templates=[], orders=[], fills=[], logs=[], real_account=dict(account_id='REAL_unchanged'))
        self.commands = {}

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, deepcopy(body)))
        if method == 'GET' and path == '/v1/snapshot':
            return deepcopy(self.state)
        if method == 'GET' and path.startswith('/v1/commands/'):
            key = path.rsplit('/', 1)[1]
            if key not in self.commands:
                raise HTTPException(404, 'Command not found')
            return deepcopy(self.commands[key])
        assert body['server_id'] == self.owner
        assert body['engine_epoch'] == self.state['engine_epoch']
        if body.get('view') == 'PAPER':
            assert body['account_id'] == 'SIM'
        if path == '/v1/commands':
            result = dict(command_id=body['command_id'], request=deepcopy(body), state='succeeded', result={})
            self.commands[body['command_id']] = result
            return result
        return dict(summary=self.state['account'], environment='PAPER', account_id='SIM', context={key: body[key] for key in
            ('server_id', 'engine_epoch', 'account_id', 'environment', 'request_id')})

    def close(self):
        pass


@pytest.fixture
def hub(tmp_path):
    registry = AccountRegistry(tmp_path)
    registry.create('模拟账户2', 100, 'create-two')
    cores = {'SIM': Core('core-one', 123), 'SIM_2': Core('core-two', 100)}
    router = AccountHub(cores['SIM'], registry, tmp_path,
                       endpoint_factory=lambda row: cores[row['id']] if row['id'] in cores else (_ for _ in ()).throw(OSError('starting')),
                       start_workers=False)
    for account in cores:
        router.poll_once(account)
    yield router, cores
    router.close()


def body(hub, account='SIM_2', **extra):
    snapshot = project_account(hub.snapshot(), account)
    return dict(server_id=snapshot['server_id'], engine_epoch=snapshot['engine_epoch'],
        paper_epoch=snapshot['paper_epoch'], account_id=account, environment='PAPER', view='PAPER',
        request_id='query-identity', **extra)


def test_registry_keeps_existing_owner_and_create_is_durable_idempotent(tmp_path):
    registry = AccountRegistry(tmp_path)
    row = registry.create('模拟账户2', 100, 'same-request')
    assert row['id'] == 'SIM_2'
    assert registry.create('模拟账户2', 100, 'same-request') == row
    assert AccountRegistry(tmp_path).list() == registry.list()
    assert registry.account_root('SIM') == tmp_path
    assert registry.account_root('SIM_2') == tmp_path / 'paper_accounts/SIM_2'
    with pytest.raises(ValueError, match='同一请求'):
        registry.create('模拟账户2', 200, 'same-request')
    for amount in (0, -1, float('nan'), float('inf'), True):
        with pytest.raises(ValueError):
            registry.create('bad', amount, 'invalid-request')
    with pytest.raises(ValueError):
        registry.account_root('../SIM')


def test_account_projection_never_sums_or_inherits_balances_positions(hub):
    router, _ = hub
    one = router('GET', '/v1/snapshot?paper_account=SIM')
    two = router('GET', '/v1/snapshot?paper_account=SIM_2')
    assert one['account']['balance'] == 123 and two['account']['balance'] == 100
    assert one['positions'] != two['positions']
    assert one['account_id'] == 'SIM' and two['account_id'] == 'SIM_2'
    assert one['server_id'] == two['server_id']
    assert one['real_account'] == two['real_account']
    two['account']['balance'] = 0
    assert router('GET', '/v1/snapshot?paper_account=SIM_2')['account']['balance'] == 100


def test_shared_market_fields_are_sent_once_and_restored_by_projection(hub):
    router, cores = hub
    bars = [dict(time=1_800_000_000 + i * 60, open=96000.25, high=96100.75,
                 low=95900.5, close=96010.75, volume=25.8) for i in range(300)]
    market = dict(
        charts={period: bars for period in ('1m', '5m', '15m', '30m', '1h', '4h', '1d')},
        bars=bars, mini=[bar['close'] for bar in bars], ticker={'last': 96010.75},
        tickers={'BTCUSDT': {'last': 96010.75}}, asks=[], bids=[],
        symbols=[{'symbol': 'BTCUSDT'}], instrument_specs={'BTCUSDT': {'pricePrecision': 2}},
        templates=[{'class_name': 'Example', 'defaults': {'window': 12}}],
        data_overview={'database': []}, archive_sync={'state': 'idle'}, market_connections={'ticker': {}},
    )
    for aid, core in cores.items():
        core.state.update(deepcopy(market))
        router.poll_once(aid)
    wire = router.snapshot()
    duplicated = deepcopy(wire)
    for aid, owner in wire['paper_snapshots'].items():
        assert not set(SHARED_MARKET_FIELDS).intersection(owner)
        projected = project_account(wire, aid)
        assert {field: projected[field] for field in SHARED_MARKET_FIELDS} == market
        assert projected['account'] == cores[aid].state['account']
        duplicated['paper_snapshots'][aid].update(market)
    compact_bytes = len(_encode_frame(None, wire).encode('utf-8'))
    duplicated_bytes = len(_encode_frame(None, duplicated).encode('utf-8'))
    print(f'Initial frame: {duplicated_bytes:,} -> {compact_bytes:,} bytes')
    assert compact_bytes < duplicated_bytes * 0.4

    cores['SIM_2'].state['templates'] = [{'class_name': 'Secondary'}]
    router.poll_once('SIM_2')
    distinct = router.snapshot()
    assert project_account(distinct, 'SIM_2')['templates'] == cores['SIM_2'].state['templates']


def test_homepage_preserves_fresh_core_prices_and_emits_price_changes(hub):
    router, cores = hub
    feed = PublicMarketFeed(enable_ws=False)
    feed._started = True
    feed._tickers = {'BTCUSDT': {'last': 90}, 'ETHUSDT': {'last': 180}}
    router.public_feed = feed
    cores['SIM'].state.update(
        symbol='BTCUSDT', ticker={'last': 100, 'open': 95},
        tickers={'ETHUSDT': {'last': 190, 'fresh': False}},
    )
    router.poll_once('SIM')
    before = router.snapshot()
    rows = {row['symbol']: row for row in before['symbols']}
    assert rows['BTCUSDT']['last'] == 100
    assert rows['BTCUSDT']['open_24h'] == 95
    assert rows['ETHUSDT']['last'] == 180

    router.cache['SIM']['ticker'] = {'last': 101}
    after = router.snapshot()
    assert after['snapshot_seq'] > before['snapshot_seq']
    assert next(row for row in after['symbols'] if row['symbol'] == 'BTCUSDT')['last'] == 101


def test_legacy_symbol_snapshot_uses_cached_owners_without_core_requests(hub, monkeypatch):
    router, cores = hub
    feed = PublicMarketFeed(enable_ws=False)
    feed._started = True
    router.public_feed = feed
    cores['SIM'].upstream = SimpleNamespace(_core_is_legacy_single=True)
    monkeypatch.delenv('LOCAL_RESEARCH_OFFLINE', raising=False)
    monkeypatch.setenv('KSTEP_PUBLIC_MARKET_OVERLAY', '1')
    monkeypatch.setattr(feed, 'ensure_symbol', lambda _: None)
    monkeypatch.setattr(feed, 'get_symbol_view', lambda _: dict(
        spec={'quantityMultiplier': '0.01'}, ticker={'last': 200, 'fresh': True},
        asks=[], bids=[], charts={}, bars=[], mini=[], fresh=True,
    ))
    for aid, core in cores.items():
        core.state.update(symbol='BTCUSDT', market_source='BITGET_PUBLIC',
                          form={'symbol': 'BTCUSDT', 'enabled': True, 'owner': aid})
        router.poll_once(aid)
    original = router.snapshot()
    call_counts = {aid: len(core.calls) for aid, core in cores.items()}
    for _ in range(3):
        switched = router('GET', '/v1/snapshot?symbol=ETHUSDT')
        assert switched['symbol'] == 'ETHUSDT'
        assert switched['ticker']['last'] == 200
        for aid, core in cores.items():
            projected = project_account(switched, aid)
            assert projected['symbol'] == projected['active_symbol'] == 'ETHUSDT'
            assert projected['market_fresh']
            assert projected['account'] == core.state['account']
            assert projected['form'] == {'symbol': 'ETHUSDT', 'enabled': False, 'owner': aid,
                                         'price': '200', 'quantityStep': '0.01'}
            assert 'ticker' not in switched['paper_snapshots'][aid]
    assert {aid: len(core.calls) for aid, core in cores.items()} == call_counts
    assert router.snapshot() is original
    assert original['paper_snapshots']['SIM_2']['symbol'] == 'BTCUSDT'


def test_queries_and_same_named_strategy_commands_route_to_exact_owner(hub):
    router, cores = hub
    request = body(router, action='account.analysis')
    result = router('POST', '/v1/query', request)
    assert result['summary']['balance'] == 100
    assert result['context']['account_id'] == 'SIM_2'
    assert result['account_id'] == 'SIM_2'
    assert result['context']['server_id'] == request['server_id']
    assert cores['SIM_2'].calls[-1][2]['account_id'] == 'SIM'
    assert not any(call[0] == 'POST' for call in cores['SIM'].calls)
    command = body(router, action='strategy.stop', strategy_id='same-name', command_id='unique-command')
    record = router('POST', '/v1/commands', command)
    assert record['request'] == command
    assert router('GET', '/v1/commands/unique-command?paper_account=SIM_2')['request'] == command
    with pytest.raises(HTTPException) as exc:
        router('GET', '/v1/commands/unique-command?paper_account=SIM')
    assert exc.value.status_code == 404


def test_worker_restart_and_cross_account_request_contexts_are_rejected(hub):
    router, cores = hub
    request = body(router, action='account.analysis')
    cores['SIM_2'].state['engine_epoch'] = 'restarted-two'
    router.poll_once('SIM_2')
    with pytest.raises(HTTPException) as exc:
        router('POST', '/v1/query', request)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        router('POST', '/v1/query?paper_account=SIM', body(router, action='account.analysis'))
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        router('POST', '/v1/query', dict(request, account_id='missing'))
    assert exc.value.status_code == 404


def test_primary_failure_does_not_block_second_account(hub):
    router, cores = hub
    cores['SIM_2'].state['charts'] = {'1m': [{'close': 123}]}
    router.poll_once('SIM_2')
    router.readers['SIM'] = lambda *args: (_ for _ in ()).throw(HTTPException(503, 'offline'))
    router.poll_once('SIM')
    assert router.snapshot()['charts'] == cores['SIM_2'].state['charts']
    selected = router('GET', '/v1/snapshot?paper_account=SIM_2')
    assert selected['market_fresh'] and selected['account']['balance'] == 100
    assert router('POST', '/v1/query', body(router, action='account.analysis'))['summary']['balance'] == 100
    assert not router('GET', '/v1/snapshot?paper_account=SIM')['market_fresh']
    router.readers['SIM'] = cores['SIM']


def test_legacy_default_epoch_cannot_survive_primary_restart(hub):
    router, cores = hub
    old = body(router, 'SIM', action='account.analysis')
    old.pop('paper_epoch')
    cores['SIM'].state['engine_epoch'] = 'restarted-one'
    with pytest.raises(HTTPException) as exc:
        router('POST', '/v1/query', old)
    assert exc.value.status_code == 409


def test_api_view_restart_keeps_core_epoch_and_account_books(hub, tmp_path):
    router, cores = hub
    before = router.snapshot()
    restored = AccountHub(cores['SIM'], AccountRegistry(tmp_path), tmp_path,
        endpoint_factory=lambda row: cores[row['id']], start_workers=False)
    try:
        for account in cores:
            restored.poll_once(account)
        assert restored.snapshot()['engine_epoch'] == before['engine_epoch']
        assert restored('GET', '/v1/snapshot?paper_account=SIM_2')['account']['balance'] == 100
    finally:
        restored.close()


def test_account_creation_request_id_deduplicates_without_changing_existing_book(hub):
    router, cores = hub
    before = deepcopy(cores['SIM'].state)
    request = body(router, 'SIM', action='paper.account.create', name='模拟账户3', balance=100,
                   expires_at=time.time() + 30)
    result = router('POST', '/v1/commands', request)
    assert result['account']['id'] == 'SIM_3'
    assert router('POST', '/v1/commands', request)['account'] == result['account']
    assert cores['SIM'].state == before
