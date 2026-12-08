import json
import sqlite3

import pytest

from ai_quant_factors.bitget.market_storage import archive_path, bars_path, migrate, list_datasets
from ai_quant_factors.bitget.research_parquet import prepare_snapshot, open_history
from ai_quant_factors.bitget.local_history import HistoryCache, MINUTE, pack_rows


def seed(path, symbol='BTCUSDT'):
    path.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE candles(timestamp_ms INTEGER PRIMARY KEY,open REAL,high REAL,low REAL,close REAL,base_volume REAL,quote_turnover REAL);CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT);CREATE TABLE pages(start_ms INTEGER PRIMARY KEY,end_ms INTEGER,row_count INTEGER);")
        db.executemany('INSERT INTO metadata VALUES(?,?)',[('symbol',symbol),('category','USDT-FUTURES')])
        db.executemany('INSERT INTO candles VALUES(?,?,?,?,?,?,?)',[(i*MINUTE,100.,102.,98.,101.,1.,101.) for i in range(120)])
        db.execute('INSERT INTO pages VALUES(0,?,120)',(120*MINUTE,))


def test_migrate_preserves_all_tables_and_catalog_without_old_layout(tmp_path):
    root=tmp_path/'data';old=root/'altcoins/ETHUSDT_USDT-FUTURES_1m.sqlite';seed(old,'ETHUSDT')
    result=migrate(root,tmp_path/'backup')
    target=root/'USDT-FUTURES/ETHUSDT/candles.sqlite'
    assert archive_path('ETHUSDT',root)==target
    assert bars_path('ETHUSDT',root)==target.parent/'bars'
    assert not old.exists() and (tmp_path/'backup/altcoins'/old.name).exists()
    with sqlite3.connect(target) as db:assert db.execute('SELECT * FROM pages').fetchone()==(0,120*MINUTE,120)
    assert result['databases']==1 and result['verified']
    items=list_datasets(root);assert len(items)==1 and items[0]['symbol']=='ETHUSDT' and items[0]['row_count']==120
    assert migrate(root,tmp_path/'backup')['databases']==0


def test_collision_never_overwrites_either_copy(tmp_path):
    root=tmp_path/'data';old=root/'altcoins/ETHUSDT_USDT-FUTURES_1m.sqlite';seed(old,'ETHUSDT')
    target=root/'USDT-FUTURES/ETHUSDT/candles.sqlite';seed(target,'ETHUSDT')
    with pytest.raises(FileExistsError):migrate(root,tmp_path/'backup')
    assert old.exists() and target.exists()


def test_parquet_reads_match_sqlite_both_periods_and_reject_tampering(tmp_path):
    cache=HistoryCache(tmp_path/'dataset.sqlite',seed_paths=[])
    rows=[(i*MINUTE,100.,102.,98.,101.,1.,101.) for i in range(120)]
    packet=pack_rows(rows,0,120*MINUTE,'test');cache._commit(packet,0,120*MINUTE)
    import hashlib
    packet['sha256']=hashlib.sha256(b''.join(json.dumps(row,separators=(',',':')).encode() for row in rows)).hexdigest()
    meta=prepare_snapshot(cache.path,tmp_path/'dataset.parquet',packet['sha256'])
    request=dict(frozen_parquet=meta,manifest={'data':{'sha256':packet['sha256']}})
    history=open_history(tmp_path,request)
    for interval in ('1m','1h'):assert history.bars(0,120*MINUTE,interval)==cache.bars(0,120*MINUTE,interval)
    with pytest.raises(ValueError,match='缺口'):history.bars(0,121*MINUTE)
    with pytest.raises(ValueError,match='边界'):history.bars(MINUTE,120*MINUTE,'1h')
    path=tmp_path/'dataset.parquet';path.write_bytes(path.read_bytes()+b'x')
    with pytest.raises(ValueError,match='指纹'):open_history(tmp_path,request)


def test_wrong_source_digest_and_unsafe_metadata_are_rejected(tmp_path):
    cache=HistoryCache(tmp_path/'dataset.sqlite',seed_paths=[])
    with pytest.raises(ValueError,match='指纹'):prepare_snapshot(cache.path,tmp_path/'bad.parquet','0'*64)
    assert not (tmp_path/'bad.parquet').exists()
    with pytest.raises(ValueError):open_history(tmp_path,{'frozen_parquet':{'file':'../escape.parquet'}})


def test_columnar_cache_reuse_and_eviction_preserve_frozen_job(tmp_path):
    import hashlib
    from ai_quant_factors.bitget.research_parquet import prepare_cached_snapshot,file_sha
    source=tmp_path/'dataset.sqlite';seed(source)
    with sqlite3.connect(source) as db:
        digest=hashlib.sha256(b''.join(json.dumps(row,separators=(',',':')).encode() for row in db.execute('SELECT * FROM candles ORDER BY timestamp_ms'))).hexdigest()
    first=prepare_cached_snapshot(source,tmp_path/'first.parquet',digest,tmp_path/'cache')
    assert first['cache_hit'] is False
    second=prepare_cached_snapshot(source,tmp_path/'second.parquet',digest,tmp_path/'cache',max_bytes=0)
    assert second['cache_hit'] is True and first['sha256']==second['sha256']
    assert file_sha(tmp_path/'first.parquet')==first['sha256']
    assert file_sha(tmp_path/'second.parquet')==first['sha256']
    assert not list((tmp_path/'cache').glob('*/dataset.parquet'))


def test_sqlite_writer_blocks_migration_without_publishing_target(tmp_path):
    root=tmp_path/'data';old=root/'altcoins/SOLUSDT_USDT-FUTURES_1m.sqlite';seed(old,'SOLUSDT')
    db=sqlite3.connect(old);db.execute('BEGIN IMMEDIATE')
    try:
        with pytest.raises(sqlite3.OperationalError):migrate(root,tmp_path/'backup')
        assert old.exists() and not archive_path('SOLUSDT',root).exists()
    finally:db.rollback();db.close()


def test_paths_preserve_custom_overrides_and_map_migrated_defaults(tmp_path,monkeypatch):
    from ai_quant_factors.bitget.market_storage import default_archive,default_bars
    root=tmp_path/'root';monkeypatch.setenv('BITGET_DATA_ROOT',str(root))
    assert default_archive()==root/'USDT-FUTURES/BTCUSDT/candles.sqlite'
    monkeypatch.setenv('BITGET_ARCHIVE',str(root/'BTCUSDT_USDT-FUTURES_1m_5y.sqlite'))
    assert default_archive()==root/'USDT-FUTURES/BTCUSDT/candles.sqlite'
    custom=tmp_path/'custom/BTCUSDT_USDT-FUTURES_1m_5y.sqlite'
    monkeypatch.setenv('BITGET_ARCHIVE',str(custom));assert default_archive()==custom
    monkeypatch.setenv('BITGET_BAR_CACHE',str(root/'BTCUSDT_USDT-FUTURES_5y'))
    assert default_bars()==root/'USDT-FUTURES/BTCUSDT/bars'


def test_runtime_archive_precedence_and_symbol_discovery(tmp_path, monkeypatch):
    from ai_quant_factors.bitget.market_storage import (
        discover_all_symbols, list_runtime_archives, local_sync_archive,
        record_dataset, resolve_runtime_archive, runtime_archive_write_path, unregister_dataset,
    )

    root, shared, research = (tmp_path / name for name in ('runtime', 'shared', 'research'))
    monkeypatch.setenv('BITGET_DATA_ROOT', str(shared))
    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    preferred = runtime_archive_write_path(root, 'ethusdt')
    assert preferred == root / 'archive/ETHUSDT_candles.sqlite'
    assert resolve_runtime_archive(root, 'ethusdt') == preferred
    assert runtime_archive_write_path(root, 'BTCUSDT') == root / 'archive/public_candles.sqlite'
    sync = local_sync_archive('ETHUSDT')
    seed(sync, 'ETHUSDT')
    assert resolve_runtime_archive(root, 'ETHUSDT') == sync
    canonical = archive_path('ETHUSDT')
    seed(canonical, 'ETHUSDT')
    record_dataset(canonical, 'ETHUSDT', summary=(0, 120 * MINUTE, 120))
    assert resolve_runtime_archive(root, 'ETHUSDT') == canonical
    legacy = root / 'archive/public_candles_ethusdt.sqlite'
    seed(legacy, 'ETHUSDT')
    assert resolve_runtime_archive(root, 'ETHUSDT') == legacy
    seed(preferred, 'ETHUSDT')
    assert resolve_runtime_archive(root, 'ETHUSDT') == preferred
    sol = archive_path('SOLUSDT')
    seed(sol, 'SOLUSDT')
    record_dataset(sol, 'SOLUSDT')
    personal = research / 'symbols/BNBUSDT/manual-history.sqlite'
    seed(personal, 'BNBUSDT')
    seed(local_sync_archive('XRPUSDT'), 'XRPUSDT')
    assert discover_all_symbols(research_root=research, extra_symbols=[
        'btcusdt', 'BITGET_USDT-FUTURES_ETHUSDT.GLOBAL', {'symbol':'adausdt'}, 'wrong',
    ]) == ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'ADAUSDT', 'XRPUSDT']
    assert list_runtime_archives(root) == {'ETHUSDT': str(preferred), 'SOLUSDT': str(sol)}
    unregister_dataset('solusdt')
    unregister_dataset('solusdt')
    assert sol.is_file() and list_runtime_archives(root) == {'ETHUSDT': str(preferred)}


def test_non_btc_frozen_history_and_bar_cache(tmp_path, monkeypatch):
    import hashlib
    import pyarrow.parquet as pq
    from ai_quant_factors.bitget.bar_cache import ClosedBarCache
    from ai_quant_factors.bitget.market_storage import local_sync_bars
    from ai_quant_factors.bitget.research_parquet import prepare_cached_snapshot

    monkeypatch.setenv('BITGET_DATA_ROOT', str(tmp_path / 'shared'))
    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    source = tmp_path / 'dataset.sqlite'
    seed(source, 'ETHUSDT')
    request = {'spec': {'vt_symbol': 'BITGET_USDT-FUTURES_ETHUSDT.GLOBAL'}, 'data_format': 'sqlite'}
    assert open_history(tmp_path, request).bars(0, MINUTE)[0]['close'] == 101
    with sqlite3.connect(source) as db:
        digest = hashlib.sha256(b''.join(json.dumps(row, separators=(',', ':')).encode()
                                        for row in db.execute('SELECT * FROM candles'))).hexdigest()
    parquet = tmp_path / 'dataset.parquet'
    prepare_cached_snapshot(source, parquet, digest, tmp_path/'cache', symbol='ETHUSDT')
    metadata = pq.read_schema(parquet).metadata
    assert metadata[b'symbol'] == b'ETHUSDT' and metadata[b'category'] == b'USDT-FUTURES'
    synced = local_sync_bars('ETHUSDT')
    synced.mkdir(parents=True)
    assert ClosedBarCache.for_symbol('ethusdt').root == synced
    canonical = bars_path('ETHUSDT')
    canonical.mkdir(parents=True)
    assert ClosedBarCache(symbol='ETHUSDT').root == canonical
    override = tmp_path / 'legacy'
    monkeypatch.setenv('BITGET_BAR_CACHE', str(override))
    assert ClosedBarCache().root == override


def test_local_csv_and_explicit_research_dataset_are_symbol_scoped(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from vnpy.event import EventEngine
    from vnpy.trader.constant import Exchange, Interval
    from ai_quant_factors.bitget.local_research import LocalBacktester, LocalData
    from ai_quant_factors.bitget.bitget_local_sync import BitgetHistorySource
    from ai_quant_factors.bitget.local_history import SshHistorySource

    monkeypatch.setenv('LOCAL_RESEARCH_DATA_FORMAT', 'sqlite')
    source = SshHistorySource(alias='alternate-quant')
    bt = LocalBacktester(EventEngine(), tmp_path / 'research', source=source)
    data = LocalData(bt)
    btc_cache = bt.cache
    eth_source = bt.get_cache('ETHUSDT').source
    assert eth_source.symbol == 'ETHUSDT' and eth_source.alias == 'alternate-quant'
    assert source.symbol == 'BTCUSDT'
    factory = object()
    bt._base_source = BitgetHistorySource(market_factory=factory)
    assert bt.get_cache('SOLUSDT').source.market_factory is factory
    assert not data.has_personal_for('BTCUSDT') and not data.has_personal_for('ETHUSDT')
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    csv_path = tmp_path / 'eth.csv'
    csv_path.write_text(
        'symbol,datetime,open,high,low,close,volume\nETHUSDT,2026-06-01T00:00:00Z,2500,2501,2499,2500,1\n',
        encoding='utf-8',
    )
    _, _, count = data.import_data_from_csv(
        csv_path, 'ETHUSDT', Exchange.GLOBAL, Interval.MINUTE, 'UTC',
        'datetime', 'open', 'high', 'low', 'close', 'volume', '', '', '',
    )
    assert count == 1 and data.has_personal_for('ETHUSDT') and not data.has_personal_for('SOLUSDT')
    assert data.all_local_symbols() == ['BTCUSDT', 'ETHUSDT', 'SOLUSDT']
    assert data._cache_for('ETHUSDT') is bt.get_cache('ETHUSDT', personal=True)
    assert bt.cache is btc_cache and bt._symbol == 'BTCUSDT'
    rules = dict(quantity_step=.01, min_qty=.01, min_notional=5, price_step=.001)
    assert bt.start_backtesting('PaperHeartbeatStrategy', 'ETHUSDT', Interval.MINUTE,
        start, start + timedelta(minutes=1), .0006, 0, 1, .001, 10_000, {},
        data_source='personal', contract_spec=rules)
    bt.thread.join(timeout=30)
    assert not bt.thread.is_alive() and bt.state == 'succeeded', bt.latest_progress
    request = json.loads((bt.root / 'jobs' / bt.job_id / 'request.json').read_text(encoding='utf-8'))
    assert request['spec']['contract_spec'] == rules
    assert request['manifest']['data']['dataset_id'] == 'personal-csv'
    assert bt.result['bars'][0]['close'] == 2500
    assert bt.cache is btc_cache and bt._symbol == 'BTCUSDT'
