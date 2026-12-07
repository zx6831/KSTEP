"""Unsigned chart wire contract, pagination and cancellation against fake public GET."""
import threading

import pytest
import requests

from ai_quant_factors.bitget.client_chart_exchange import BitgetChartSource, normalized_candles
from test_client_chart_history import START, MINUTE


def test_exact_end_cursor_handles_a_boundary_row_without_losing_the_first_candle():
    calls = []
    end = START+200*MINUTE

    class Market:
        def get(self, path, params=None):
            calls.append((path, params))
            if path.endswith('/time'):
                return dict(serverTime=end+MINUTE)
            assert params['category'] == 'USDT-FUTURES' and params['symbol'] == 'BTCUSDT'
            assert params['interval'] == '1m' and params['type'] == 'market'
            assert params['limit'] == '100' and not any('key' in name.lower() for name in params)
            cursor = int(params['endTime'])
            # Endpoint returns the boundary row as well: local cropping must be exact.
            return [[str(cursor-i*MINUTE),'100','105','99','103','2','200'] for i in range(100)]

        def close(self):
            pass

    rows = BitgetChartSource(Market).fetch('1m', end-100*MINUTE, end)
    assert len(rows) == 100 and rows[0]['time'] == (end-100*MINUTE)/1000
    cursors = [int(params['endTime']) for path,params in calls if path.endswith('history-candles')]
    assert cursors == [end,end-99*MINUTE]


def test_cancelled_chart_never_sends_a_public_request():
    calls = []

    class Market:
        def get(self, *args):
            calls.append(args)
            raise AssertionError('Unexpected request after chart closed')

        def close(self):
            pass

    stop = threading.Event();stop.set()
    with pytest.raises(InterruptedError):
        BitgetChartSource(Market).fetch('1m', START, START+MINUTE, stop)
    assert calls == []


def test_transient_public_timeout_retries_without_any_private_api():
    calls = []

    class Market:
        def get(self, path, params=None):
            calls.append(path)
            if len(calls) == 1:
                raise requests.Timeout('injected')
            return dict(serverTime=START+MINUTE)

        def close(self):
            pass

    source = BitgetChartSource(Market)
    assert source.closed_end('1m') == START+MINUTE
    assert calls == ['/api/v3/market/time']*2
    with pytest.raises(ValueError):
        source._get(Market(), '/api/v3/trade/place-order')


@pytest.mark.parametrize('rows', [
    None,
    [['1','100','105','99','103','2','200']],
    [[str(START),'100','99','99','103','2','200']],
    [[str(START),'100','105','99','nan','2','200']],
    [[str(START),'100','105','99','103','-1','200']],
    [[str(START),'100','105','99','103','2','200'],
     [str(START),'100','105','99','102','2','200']],
])
def test_malformed_public_history_is_not_silently_cached(rows):
    with pytest.raises(ValueError):
        normalized_candles('1m', rows, START, START+MINUTE)
