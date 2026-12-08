import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

from ai_quant_factors.bitget.local_history import HistoryCache, pack_rows, read_archive, MINUTE


def rows(start, count):
    return [[start+i*MINUTE, 100., 102., 99., 101., 1., 101.] for i in range(count)]


class Source:
    def __init__(self, data): self.data=data;self.calls=[];self.fail=False
    def fetch(self,start,end,stop=None):
        self.calls.append((start,end))
        if self.fail: raise OSError('offline')
        return pack_rows([r for r in self.data if start<=r[0]<end],start,end,'test-server')


def test_missing_ranges_incremental_restart_and_offline(tmp_path):
    source=Source(rows(0,180))
    cache=HistoryCache(tmp_path/'history.sqlite',source=source,seed_paths=[])
    first=cache.ensure(0,120*MINUTE,now_ms=200*MINUTE)
    assert first['count']==120 and source.calls==[(0,120*MINUTE)]
    source.calls.clear()
    cache.ensure(0,180*MINUTE,now_ms=200*MINUTE)
    assert source.calls==[(120*MINUTE,180*MINUTE),(60*MINUTE,120*MINUTE)]
    source.fail=True
    assert HistoryCache(cache.path,source=source,seed_paths=[]).ensure(0,180*MINUTE,now_ms=200*MINUTE)['offline']
    with pytest.raises(ValueError,match='缺口'):
        cache.ensure(0,181*MINUTE,now_ms=200*MINUTE)


def test_corrupt_or_gapped_page_never_commits(tmp_path):
    source=Source(rows(0,10));cache=HistoryCache(tmp_path/'history.sqlite',source=source,seed_paths=[])
    good=source.fetch
    def corrupt(*args):
        result=good(*args);result['sha256']='wrong';return result
    source.fetch=corrupt
    with pytest.raises(ValueError,match='校验'):cache.ensure(0,10*MINUTE,now_ms=20*MINUTE)
    assert cache.missing(0,10*MINUTE)==[(0,10*MINUTE)]
    source.fetch=good;source.data.pop(4)
    with pytest.raises(ValueError,match='缺口'):cache.ensure(0,10*MINUTE,now_ms=20*MINUTE)
    assert cache.missing(0,10*MINUTE)==[(0,10*MINUTE)]


def test_closed_boundaries_hour_bars_and_local_only_delete(tmp_path):
    cache=HistoryCache(tmp_path/'history.sqlite',source=Source(rows(0,120)),seed_paths=[])
    with pytest.raises(ValueError,match='收盘'):cache.ensure(0,120*MINUTE,now_ms=119*MINUTE)
    cache.ensure(0,120*MINUTE,now_ms=121*MINUTE)
    hourly=cache.bars(0,120*MINUTE,'1h')
    assert len(hourly)==2 and hourly[0]['volume']==60
    assert cache.delete('1h')==0  # Derived hourly view deletion cannot delete minute source.
    assert len(cache.bars(0,120*MINUTE,'1m'))==120


def test_committed_chunks_resume_and_tail_revision_changes_fingerprint(tmp_path):
    source=Source(rows(0,7200));cache=HistoryCache(tmp_path/'history.sqlite',source=source,seed_paths=[])
    original=source.fetch
    def interrupted(a,b,stop=None):
        if a>=6000*MINUTE:raise OSError('interrupted')
        return original(a,b,stop)
    source.fetch=interrupted
    with pytest.raises(ValueError,match='缺口'):cache.ensure(0,7200*MINUTE,now_ms=7300*MINUTE)
    assert cache.missing(0,7200*MINUTE)==[(6000*MINUTE,7200*MINUTE)]
    source.fetch=original;source.calls.clear()
    receipt=cache.ensure(0,7200*MINUTE,now_ms=7300*MINUTE)
    assert source.calls[0]==(6000*MINUTE,7200*MINUTE)
    source.data[-1][4]=102.
    revised=cache.ensure(0,7200*MINUTE,now_ms=7300*MINUTE)
    assert revised['sha256']!=receipt['sha256']


def test_legacy_seed_is_fully_server_verified_before_incremental_mode(tmp_path):
    seed=tmp_path/'seed.sqlite'
    with sqlite3.connect(seed) as db:
        db.executescript('CREATE TABLE metadata(key TEXT,value TEXT); CREATE TABLE candles(timestamp_ms INTEGER PRIMARY KEY,open REAL,high REAL,low REAL,close REAL,base_volume REAL,quote_turnover REAL);')
        db.executemany('INSERT INTO metadata VALUES (?,?)',[('symbol','BTCUSDT'),('category','USDT-FUTURES')])
        db.executemany('INSERT INTO candles VALUES (?,?,?,?,?,?,?)',rows(0,120))
    source=Source(rows(0,120));cache=HistoryCache(tmp_path/'cache.sqlite',source=source,seed_paths=[seed])
    cache.ensure(0,120*MINUTE,now_ms=200*MINUTE)
    assert source.calls==[(0,120*MINUTE)]
    assert cache.unverified(0,120*MINUTE)==[]
    source.calls.clear();cache.ensure(0,120*MINUTE,now_ms=200*MINUTE)
    assert source.calls==[(60*MINUTE,120*MINUTE)]


def test_runtime_archive_seed_resolution_and_persistent_local_delete(tmp_path, monkeypatch):
    from ai_quant_factors.bitget.bitget_local_sync import bootstrap_local
    from ai_quant_factors.bitget.market_storage import runtime_archive_write_path
    from test_bitget_local_sync import seed

    monkeypatch.setenv('BITGET_DATA_ROOT', str(tmp_path / 'shared'))
    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    archive = runtime_archive_write_path(tmp_path, 'ETHUSDT')
    archive.parent.mkdir()
    seed(archive, 'ETHUSDT')
    path = tmp_path / 'research' / 'symbols' / 'ETHUSDT' / 'history.sqlite'
    cache = HistoryCache(path, symbol='ETHUSDT')
    assert archive in cache.seed_paths
    assert bootstrap_local(cache) == 199
    assert cache.delete('1h', suppress_seed=True) == 0
    assert not cache.seed_suppressed()
    assert cache.delete('1m', suppress_seed=True) == 199
    reopened = HistoryCache(path, symbol='ETHUSDT')
    assert reopened.seed_suppressed()
    assert bootstrap_local(reopened) == 0
    assert reopened.overview() == (None, None, 0)
    assert len(read_archive(archive, 0, 200 * MINUTE, symbol='ETHUSDT')) == 199
