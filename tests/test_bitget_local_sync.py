import sqlite3
import threading

import pytest

from ai_quant_factors.bitget.local_history import HistoryCache,MINUTE,pack_rows
from ai_quant_factors.bitget.bitget_local_sync import BitgetHistorySource,bootstrap_local,sync_latest


class Market:
    def __init__(self):self.calls=[];self.end=300*MINUTE
    def get(self,path,params=None):
        self.calls.append((path,params))
        if path.endswith('/time'):return dict(serverTime=self.end+12000)
        if path.endswith('/instruments'):return []
        end=int(params['endTime']);start=max(0,end-100*MINUTE)
        return [[t,100,102,99,101,1,101] for t in range(start,end,MINUTE)]
    def close(self):pass


def seed(path, symbol='BTCUSDT'):
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE metadata(key TEXT,value TEXT); CREATE TABLE candles(timestamp_ms INTEGER PRIMARY KEY,open REAL,high REAL,low REAL,close REAL,base_volume REAL,quote_turnover REAL);')
        db.executemany('INSERT INTO metadata VALUES (?,?)',[('symbol',symbol),('category','USDT-FUTURES')])
        db.executemany('INSERT INTO candles VALUES (?,?,?,?,?,?,?)',[(t,100,102,99,101,1,101) for t in range(0,200*MINUTE,MINUTE) if t!=50*MINUTE])


def test_refresh_bootstraps_existing_local_data_without_network(tmp_path):
    path=tmp_path/'existing.sqlite';seed(path)
    cache=HistoryCache(tmp_path/'cache.sqlite',seed_paths=[path])
    messages=[]
    assert bootstrap_local(cache,output=messages.append)==199
    assert cache.overview()==(0,199*MINUTE,199)
    assert cache.missing(0,200*MINUTE)==[(50*MINUTE,51*MINUTE)]
    assert messages and bootstrap_local(cache)==0


def test_refresh_merges_older_local_archive_into_nonempty_research_cache(tmp_path):
    from ai_quant_factors.bitget.local_history import pack_rows
    path=tmp_path/'existing.sqlite';seed(path)
    cache=HistoryCache(tmp_path/'cache.sqlite',seed_paths=[path])
    rows=[[t,200,202,199,201,1,201] for t in range(180*MINUTE,210*MINUTE,MINUTE)]
    cache._commit(pack_rows(rows,180*MINUTE,210*MINUTE,'bitget-public'),180*MINUTE,210*MINUTE)
    assert bootstrap_local(cache)==179
    assert cache.overview()==(0,209*MINUTE,209)
    assert cache.bars(180*MINUTE,181*MINUTE)[0]['close']==201
    assert bootstrap_local(cache)==0


def test_direct_bitget_sync_repairs_only_missing_closed_minutes(tmp_path):
    path=tmp_path/'existing.sqlite';seed(path)
    market=Market();source=BitgetHistorySource(market_factory=lambda:market)
    cache=HistoryCache(tmp_path/'cache.sqlite',source=source,seed_paths=[path]);bootstrap_local(cache)
    report=sync_latest(cache,source=source)
    assert report['inserted']==101 and report['remaining_gaps']==0
    assert cache.overview()==(0,299*MINUTE,300)
    historical=[p for path,p in market.calls if path.endswith('history-candles')]
    assert len(historical)==2
    assert all(int(p['endTime'])<=300*MINUTE for p in historical)
    market.calls.clear();report=sync_latest(cache,source=source)
    assert report['inserted']==0
    assert not any(path.endswith('history-candles') for path,_ in market.calls)


def test_cancel_preserves_committed_page_and_can_resume(tmp_path):
    import pytest
    from ai_quant_factors.bitget.local_history import Cancelled
    path=tmp_path/'existing.sqlite';seed(path)
    source=BitgetHistorySource(market_factory=Market)
    cache=HistoryCache(tmp_path/'cache.sqlite',source=source,seed_paths=[path]);bootstrap_local(cache)
    stop=threading.Event()
    with pytest.raises(Cancelled):
        sync_latest(cache,source=source,stop=stop,progress=lambda item:stop.set())
    assert cache.overview()[2]==200
    report=sync_latest(cache,source=source)
    assert report['inserted']==100 and cache.overview()[2]==300


def test_non_btc_sync_defaults_and_writes_symbol_scoped_parquet(tmp_path, monkeypatch):
    import pandas as pd
    from ai_quant_factors.bitget import cache_sync, market_storage

    monkeypatch.setenv('BITGET_DATA_ROOT', str(tmp_path / 'shared'))
    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    monkeypatch.setenv('BITGET_ARCHIVE', str(tmp_path / 'btc-override.sqlite'))
    monkeypatch.setenv('BITGET_BAR_CACHE', str(tmp_path / 'btc-override-bars'))
    market = Market()
    monkeypatch.setattr(cache_sync, 'PublicMarket', lambda: market)
    symbol, archive, bars = cache_sync.resolve_sync_targets(symbol='ethusdt')
    assert (symbol, archive, bars) == ('ETHUSDT', market_storage.local_sync_archive('ETHUSDT'),
                                      market_storage.local_sync_bars('ETHUSDT'))

    report = cache_sync.sync_closed_candles(symbol=symbol, lookback_minutes=4)
    assert report.symbol == symbol and report.inserted == 4
    assert market.calls[-1][1]['symbol'] == symbol
    part = next(bars.glob('1m/year=*/month=*/data.parquet'))
    assert pd.read_parquet(part)['symbol'].tolist() == [symbol] * 4
    assert not (tmp_path / 'shared').exists()


@pytest.mark.parametrize('requested_days, explicit_start', [(1, None), (None, 1990 * MINUTE)])
def test_requested_window_backfills_before_the_first_existing_bar(tmp_path, monkeypatch, requested_days, explicit_start):
    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    monkeypatch.setattr('ai_quant_factors.bitget.bitget_local_sync.time.sleep', lambda _: None)
    market = Market()
    market.end = 2010 * MINUTE
    symbol = 'ETHUSDT'
    source = BitgetHistorySource(market_factory=lambda: market, symbol=symbol)
    cache = HistoryCache(tmp_path / 'history.sqlite', symbol=symbol, seed_paths=[])
    first, right = 2000 * MINUTE, 2005 * MINUTE
    existing = [[t, 200, 202, 199, 201, 1, 201] for t in range(first, right, MINUTE)]
    cache._commit(pack_rows(existing, first, right, 'test', symbol=symbol), first, right)

    progress = []
    report = sync_latest(cache, source=source, lookback_days=requested_days, start_ms=explicit_start,
                         progress=progress.append)
    start = explicit_start if explicit_start is not None else market.end - 1440 * MINUTE
    assert cache.overview() == (start, market.end - MINUTE, (market.end - start) // MINUTE)
    assert cache.bars(first, first + MINUTE)[0]['close'] == 201
    assert progress[-1] == dict(symbol=symbol, done=report['count'] - 5, total=report['count'] - 5, percent=100)


def test_new_listing_only_backfills_available_closed_history(tmp_path, monkeypatch):
    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    monkeypatch.setattr('ai_quant_factors.bitget.bitget_local_sync.time.sleep', lambda _: None)

    class NewMarket(Market):
        def get(self, path, params=None):
            if path.endswith('/instruments'):
                return [{'symbol': 'ETHUSDT', 'launchTime': 290 * MINUTE + 1000}]
            return super().get(path, params)

    source = BitgetHistorySource(market_factory=NewMarket, symbol='ETHUSDT')
    cache = HistoryCache(tmp_path / 'history.sqlite', symbol='ETHUSDT', seed_paths=[])
    assert sync_latest(cache, source=source, lookback_days=365)['count'] == 10
    assert cache.overview() == (290 * MINUTE, 299 * MINUTE, 10)


def test_alternate_symbol_local_sync_archive_is_a_seed(tmp_path, monkeypatch):
    from ai_quant_factors.bitget.market_storage import local_sync_archive

    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    path = local_sync_archive('ETHUSDT')
    path.parent.mkdir(parents=True)
    seed(path, 'ETHUSDT')
    cache = HistoryCache(tmp_path / 'history.sqlite', symbol='ETHUSDT', seed_paths=[])
    assert bootstrap_local(cache) == 199
    assert cache.overview() == (0, 199 * MINUTE, 199)


def test_archive_database_batch_keeps_symbol_fallback_and_partial_results(tmp_path, monkeypatch):
    from ai_quant_factors.bitget import cache_sync, database_sync, market_storage

    monkeypatch.setenv('BITGET_DATA_ROOT', str(tmp_path / 'shared'))
    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    monkeypatch.setenv('BITGET_ARCHIVE', str(tmp_path / 'btc-override.sqlite'))
    sources = []
    monkeypatch.setattr(database_sync, 'sync_archive_database', lambda **kwargs: sources.append(kwargs) or 1)

    def sync(**kwargs):
        if kwargs['symbol'] == 'SOLUSDT':
            raise OSError('offline')
        return cache_sync.SyncReport(0, MINUTE, 2, 1, repaired_start_ms=0, symbol=kwargs['symbol'])

    monkeypatch.setattr(cache_sync, 'sync_closed_candles', sync)
    report = database_sync.sync_archives_and_database(['ETHUSDT', 'SOLUSDT', 'ethusdt'])
    assert report.inserted == 2 and report.database_bars == 2
    assert sources[0]['source'] == market_storage.archive_path('ETHUSDT')
    assert sources[1]['source'] == market_storage.local_sync_archive('ETHUSDT')
    assert report.by_symbol['ETHUSDT']['status'] == 'ok'
    assert report.by_symbol['SOLUSDT'] == dict(status='error', error='offline')


def test_download_cli_exports_only_the_requested_symbol(tmp_path, monkeypatch):
    import json
    import sys
    from ai_quant_factors.bitget import market_storage
    from scripts import download_bitget_kline

    path = market_storage.archive_path('ETHUSDT', tmp_path)
    archive = download_bitget_kline.Archive(path)
    try:
        archive.initialize('ETHUSDT', MINUTE, 2 * MINUTE)
        archive.db.execute('INSERT INTO candles VALUES (?, 100, 102, 99, 101, 1, 101)', (MINUTE,))
        archive.set_meta('status', 'complete')
        archive.db.commit()
    finally:
        archive.close()
    monkeypatch.setattr(sys, 'argv', ['download_bitget_kline.py', '--symbol', 'ethusdt', '--skip-download',
                                      '--data-dir', str(tmp_path)])

    download_bitget_kline.main()

    manifest = market_storage.bars_path('ETHUSDT', tmp_path) / 'manifest.json'
    assert json.loads(manifest.read_text(encoding='utf-8'))['symbol'] == 'ETHUSDT'
    assert not market_storage.archive_path('BTCUSDT', tmp_path).exists()
