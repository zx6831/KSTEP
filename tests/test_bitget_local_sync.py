import sqlite3
import threading

from ai_quant_factors.bitget.local_history import HistoryCache,MINUTE
from ai_quant_factors.bitget.bitget_local_sync import BitgetHistorySource,bootstrap_local,sync_latest


class Market:
    def __init__(self):self.calls=[];self.end=300*MINUTE
    def get(self,path,params=None):
        self.calls.append((path,params))
        if path.endswith('/time'):return dict(serverTime=self.end+12000)
        end=int(params['endTime']);start=max(0,end-100*MINUTE)
        return [[t,100,102,99,101,1,101] for t in range(start,end,MINUTE)]
    def close(self):pass


def seed(path):
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE metadata(key TEXT,value TEXT); CREATE TABLE candles(timestamp_ms INTEGER PRIMARY KEY,open REAL,high REAL,low REAL,close REAL,base_volume REAL,quote_turnover REAL);')
        db.executemany('INSERT INTO metadata VALUES (?,?)',[('symbol','BTCUSDT'),('category','USDT-FUTURES')])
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
