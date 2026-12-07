"""No network: chart pages use complete buckets from read-only local databases."""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3

import pytest

from ai_quant_factors.bitget.client_chart_history import ChartHistory


MINUTE = 60000
START = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)


def archive(path, count, *, missing=(), shift=0):
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE candles(timestamp_ms INTEGER PRIMARY KEY,open REAL,high REAL,'
                   'low REAL,close REAL,base_volume REAL,quote_turnover REAL)')
        db.executemany('INSERT INTO candles VALUES (?,?,?,?,?,?,?)',
            [(START+i*MINUTE, 100+i+shift, 102+i+shift, 99+i+shift, 101+i+shift, 2, 200)
             for i in range(count) if i not in missing])
        db.commit()
    return path


def test_paging_can_read_all_history_beyond_the_live_snapshot_cap(tmp_path):
    path = archive(tmp_path/'public.sqlite', 1800)
    reader = ChartHistory([path])
    before, stamps, sizes = None, [], []
    for _ in range(20):
        page = reader.read('1m', before, 128)
        sizes.append(len(page['bars']))
        stamps.extend(bar['time'] for bar in page['bars'])
        if page['exhausted']:
            break
        assert before is None or page['next_before'] < before
        before = page['next_before']
    assert len(stamps) == len(set(stamps)) == 1800
    assert min(stamps) == START/1000
    assert max(sizes) == 128
    # Every connection is closed and no write/receipt/schema was added.
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('SELECT count(*) FROM candles').fetchone()[0] == 1800
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [('candles',)]


def test_aggregation_is_complete_and_uses_actual_ohlcv(tmp_path):
    reader = ChartHistory([archive(tmp_path/'public.sqlite', 50, missing=(12,))])
    page = reader.read('5m', (START+50*MINUTE)/1000)
    by_time = {bar['time']:bar for bar in page['bars']}
    assert (START+10*MINUTE)/1000 not in by_time
    assert by_time[START/1000] == dict(time=START/1000, open=100, high=106,
                                    low=99, close=105, volume=10)


def test_daily_pages_follow_exchange_utc8_boundaries(tmp_path):
    reader = ChartHistory([archive(tmp_path/'public.sqlite', 3*1440)])
    page = reader.read('1d', (START+3*1440*MINUTE)/1000)
    assert len(page['bars']) == 2
    assert all(int(bar['time']) % 86400 == 16*3600 for bar in page['bars'])
    assert all(bar['volume'] == 2880 for bar in page['bars'])


def test_preferred_local_cache_wins_overlap_and_older_archive_remains_available(tmp_path):
    older = archive(tmp_path/'older.sqlite', 1000)
    primary = archive(tmp_path/'primary.sqlite', 1000, shift=10)
    with closing(sqlite3.connect(primary)) as db:
        db.execute('DELETE FROM candles WHERE timestamp_ms<?', (START+500*MINUTE,))
        db.commit()
    reader = ChartHistory([primary, older])
    assert reader.read('1m', (START+1000*MINUTE)/1000, 100)['bars'][-1]['close'] == 1110
    old = reader.read('1m', (START+400*MINUTE)/1000, 100)
    assert old['bars'][0]['time'] == (START+300*MINUTE)/1000


def test_missing_archives_are_an_honest_history_end(tmp_path):
    page = ChartHistory([tmp_path/'missing.sqlite']).read('1m')
    assert page['bars'] == [] and page['exhausted'] and not page['available']
    assert not (tmp_path/'missing.sqlite').exists()


@pytest.mark.parametrize('period,before,limit', [
    ('bad', None, 1), ('1m', float('nan'), 1), ('1m', True, 1),
    ('1m', -1, 1), ('1m', None, 0), ('1m', None, 100000),
])
def test_invalid_requests_do_not_open_any_database(tmp_path, period, before, limit):
    with pytest.raises(ValueError):
        ChartHistory([tmp_path/'absent.sqlite']).read(period, before, limit)
