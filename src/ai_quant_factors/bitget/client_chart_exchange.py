"""Unsigned exchange candles for the desktop chart; no account/trade API access."""
import hashlib
import math
import threading
import time

import requests

from .gateway import api_symbol
from .history import PublicMarket

INTERVALS = {'1m': (60, '1m'), '5m': (300, '5m'), '15m': (900, '15m'),
             '30m': (1800, '30m'), '1h': (3600, '1H'), '4h': (14400, '4H'),
             '1d': (86400, '1D')}


def checked_stop(stop):
    if stop is not None and stop.is_set():
        raise InterruptedError('图表已关闭')


def normalized_candles(period, rows, start, end):
    step = INTERVALS[period][0] * 1000
    offset = 8 * 3600 * 1000 if period == '1d' else 0
    result = {}
    if not isinstance(rows, list):
        raise ValueError('交易所K线响应格式无效')
    for row in rows:
        if not isinstance(row, list) or len(row) < 7:
            raise ValueError('交易所K线记录无效')
        stamp = int(row[0])
        if (stamp + offset) % step:
            raise ValueError('交易所K线时间未对齐')
        if stamp < start or stamp + step > end:
            continue
        opening, high, low, close, volume, turnover = map(float, row[1:7])
        if (not all(math.isfinite(value) for value in (opening, high, low, close, volume, turnover))
                or min(opening, high, low, close) <= 0 or min(volume, turnover) < 0
                or high < max(opening, close, low) or low > min(opening, close, high)):
            raise ValueError('交易所K线价格或成交量无效')
        bar = dict(time=stamp/1000, open=opening, high=high, low=low, close=close, volume=volume)
        if stamp in result and result[stamp] != bar:
            raise ValueError('交易所重复K线冲突')
        result[stamp] = bar
    return [result[key] for key in sorted(result)]


class SyntheticChartSource:
    """Repeatable closed candles for the isolated offline PAPER workbench."""

    _BASE_PRICES = {
        'BTCUSDT': (70000.0, 90.0, 24.0, 3.0, 1),
        'ETHUSDT': (3200.0, 18.0, 5.0, 0.8, 2),
        'SOLUSDT': (180.0, 2.5, 0.7, 0.15, 2),
        'BNBUSDT': (620.0, 4.5, 1.2, 0.25, 2),
    }

    @classmethod
    def base_profile(cls, symbol='BTCUSDT'):
        sym = api_symbol(symbol)
        if sym in cls._BASE_PRICES:
            return cls._BASE_PRICES[sym]
        digest = int.from_bytes(hashlib.sha256(sym.encode('utf-8')).digest()[:4], 'big')
        base = round(0.8 + (digest % 19000) / 100.0, 2)
        decimals = 4 if base < 5 else 3 if base < 50 else 2
        amp1 = round(base * 0.012, decimals)
        amp2 = round(base * 0.003, decimals)
        spread = round(max(10 ** -decimals, base * 0.0005), decimals)
        return (base, amp1, amp2, spread, decimals)

    @classmethod
    def base_price(cls, symbol='BTCUSDT'):
        return cls.base_profile(symbol)[0]

    def closed_end(self, period, stop=None):
        checked_stop(stop)
        step = INTERVALS[period][0] * 1000
        offset = 8 * 3600 * 1000 if period == '1d' else 0
        return (int(time.time()*1000) + offset) // step * step - offset

    def fetch(self, period, start, end, stop=None, symbol='BTCUSDT'):
        checked_stop(stop)
        sym = api_symbol(symbol)
        step = INTERVALS[period][0] * 1000
        base, amp1, amp2, spread_base, decimals = self.base_profile(sym)
        rows = []
        for stamp in range(start, end, step):
            index = stamp // step
            opening = round(base + amp1*math.sin(index/12) + amp2*math.sin(index/3), decimals)
            close = round(base + amp1*math.sin((index+1)/12) + amp2*math.sin((index+1)/3), decimals)
            spread = spread_base * (1 + (index % 9) * 0.25) if sym != 'BTCUSDT' else (3 + index % 9)
            rows.append(dict(time=stamp/1000, open=opening, close=close,
                             high=round(max(opening, close)+spread, decimals),
                             low=round(min(opening, close)-spread, decimals),
                             volume=5 + index % 29))
        return rows


class BitgetChartSource:
    """Public GET only, <=10 requests/s across this client's period workers."""
    def __init__(self, market_factory=PublicMarket):
        self.market_factory = market_factory
        self.rate_lock = threading.Lock()
        self.next_request = 0
        self.time_lock = threading.Lock()
        self.server_time = 0
        self.time_checked = 0

    def _get(self, market, path, params=None, stop=None):
        if path not in {'/api/v3/market/time', '/api/v3/market/history-candles'}:
            raise ValueError('图表仅允许公共行情查询')
        for attempt in range(3):
            checked_stop(stop)
            with self.rate_lock:
                delay = max(0, self.next_request-time.monotonic())
                if stop is not None:
                    stop.wait(delay)
                else:
                    time.sleep(delay)
                checked_stop(stop)
                self.next_request = time.monotonic()+.1
            try:
                result = market.get(path, params)
                checked_stop(stop)
                return result
            except Exception as exc:
                status = getattr(getattr(exc, 'response', None), 'status_code', None)
                if attempt == 2 or not (isinstance(exc, (requests.Timeout, requests.ConnectionError))
                        or status == 429 or status is not None and status >= 500):
                    raise
                if stop is not None:
                    stop.wait(.3*2**attempt)
                else:
                    time.sleep(.3*2**attempt)

    def closed_end(self, period, stop=None):
        with self.time_lock:
            if not self.server_time or time.monotonic()-self.time_checked > 20:
                market = self.market_factory()
                try:
                    data = self._get(market, '/api/v3/market/time', stop=stop)
                    self.server_time = int(data['serverTime'] if isinstance(data, dict) else data)
                    self.time_checked = time.monotonic()
                finally:
                    market.close()
            now = self.server_time + round((time.monotonic()-self.time_checked)*1000)
        step = INTERVALS[period][0]*1000
        offset = 8*3600*1000 if period == '1d' else 0
        return (now+offset)//step*step-offset

    def fetch(self, period, start, end, stop=None, symbol='BTCUSDT'):
        sym = api_symbol(symbol)
        step, interval = INTERVALS[period]
        step *= 1000
        if end-start > min(100*step, 90*86400*1000):
            raise ValueError('公共图表请求跨度超限')
        closed = self.closed_end(period, stop)
        end = min(end, closed)
        if end <= start:
            return []
        market = self.market_factory()
        try:
            cursor, result = end, {}
            while cursor > start:
                rows = self._get(market, '/api/v3/market/history-candles', dict(
                    category='USDT-FUTURES', symbol=sym, interval=interval,
                    endTime=str(cursor), limit='100', type='market'), stop)
                if rows == []:
                    break
                page = normalized_candles(period, rows, start, cursor)
                if not page:
                    raise ValueError('交易所历史分页未前进')
                result.update((row['time'], row) for row in page)
                cursor = round(page[0]['time']*1000)
            return [result[key] for key in sorted(result)]
        finally:
            market.close()
