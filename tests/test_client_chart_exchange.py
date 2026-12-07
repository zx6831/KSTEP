"""Client chart backfill uses public candles and an isolated cache, never trading."""
from contextlib import closing
import hashlib
import sqlite3

from ai_quant_factors.bitget.client_chart_history import ChartPages, PERIODS
from test_client_chart_history import archive, MINUTE, START


class Exchange:
    def __init__(self):
        self.calls = []
        self.fail_after = None

    def closed_end(self, period, stop=None):
        return START + 20000 * MINUTE

    def fetch(self, period, start, end, stop=None):
        self.calls.append((period, start, end))
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            raise OSError('injected public market timeout')
        step = PERIODS[period] * 1000
        return [dict(time=stamp/1000, open=200, high=205, low=198, close=203, volume=2)
                for stamp in range(start, end, step)]


def history(tmp_path, paths=(), source=None):
    source = source or Exchange()
    owner = ChartPages(paths, cache_path=tmp_path/'chart-cache.sqlite', source=source)
    return owner, source


def test_missing_local_bars_are_fetched_and_cached_without_mutating_archive(tmp_path):
    path = archive(tmp_path/'local.sqlite', 800, missing=(650, 651, 739))
    before_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    owner, source = history(tmp_path, [path])
    page = owner.history.read('1m', (START+800*MINUTE)/1000, 180)
    assert not page.get('error') and len(page['bars']) == 180
    assert all(b['time']-a['time'] == 60 for a,b in zip(page['bars'],page['bars'][1:]))
    assert source.calls and all(period == '1m' for period,_,_ in source.calls)
    calls = len(source.calls)
    again = owner.history.read('1m', (START+800*MINUTE)/1000, 180)
    assert again['bars'] == page['bars'] and len(source.calls) == calls
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before_hash
    owner.close()


def test_local_start_does_not_stop_older_exchange_history(tmp_path):
    owner, source = history(tmp_path, [archive(tmp_path/'local.sqlite', 200)])
    page = owner.history.read('1m', START/1000, 128)
    assert len(page['bars']) == 128 and not page['exhausted']
    assert page['bars'][0]['time'] == START/1000-128*60
    assert source.calls
    owner.close()


def test_native_period_backfill_is_complete_and_cached_by_period(tmp_path):
    owner, source = history(tmp_path)
    for period in ('1m', '5m', '15m', '1h', '4h', '1d'):
        step = PERIODS[period]*1000
        offset = 8*3600*1000 if period == '1d' else 0
        end = (START+offset)//step*step-offset
        page = owner.history.read(period, end/1000, 242)
        assert len(page['bars']) == 242 and not page.get('error')
        assert all(b['time']-a['time'] == step/1000
                   for a,b in zip(page['bars'],page['bars'][1:]))
        assert all((int(bar['time']*1000)+offset) % step == 0 for bar in page['bars'])
    assert {period for period,_,_ in source.calls} == {'1m','5m','15m','1h','4h','1d'}
    owner.close()


def test_failed_request_keeps_completed_pages_and_does_not_declare_history_end(tmp_path):
    source = Exchange();source.fail_after = 1
    owner, source = history(tmp_path, source=source)
    end = START+1000*MINUTE
    partial = owner.history.read('1m', end/1000, 250)
    assert partial.get('error') and not partial['exhausted']
    assert len(partial['bars']) == 100
    completed = source.calls[0]
    source.fail_after = None
    complete = owner.history.read('1m', end/1000, 250)
    assert not complete.get('error') and len(complete['bars']) == 250
    assert source.calls.count(completed) == 1
    owner.close()


def test_an_empty_exchange_response_is_retryable_not_a_local_history_limit(tmp_path):
    source = Exchange();source.fetch = lambda *args,**kwargs: []
    owner,_ = history(tmp_path, source=source)
    page = owner.history.read('1m', START/1000, 128)
    assert page.get('error') and not page['exhausted']
    owner.close()


def test_chart_cache_is_not_a_research_or_trading_database(tmp_path):
    owner,_ = history(tmp_path)
    owner.history.read('1h', START/1000, 128)
    with closing(sqlite3.connect(tmp_path/'chart-cache.sqlite')) as db:
        names = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert 'chart_candles' in names
        assert not names & {'orders','positions','tickets','candles','receipts'}
    owner.close()
