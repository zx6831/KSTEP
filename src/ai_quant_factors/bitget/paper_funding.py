"""Settle simulated USDT perpetual funding using Bitget's public history."""

import math
import threading
import time

from .history import PublicMarket

FUNDING_PATH = '/api/v3/market/history-fund-rate'
MARK_PATH = '/api/v3/market/history-candles'
CATEGORY = 'USDT-FUTURES'
MINUTE_MS = 60_000
PAGE_SIZE = 100


def settled_rates(market, symbol, after_ms, now_ms):
    rates = {}
    for page in range(1, 101):
        data = market.get(FUNDING_PATH, {
            'category': CATEGORY, 'symbol': symbol, 'cursor': str(page), 'limit': str(PAGE_SIZE),
        })
        rows = data['resultList']
        if not isinstance(rows, list):
            raise TypeError('Bitget 资金费率列表无效')
        timestamps = []
        for row in rows:
            stamp = int(row['fundingRateTimestamp'])
            rate = float(row['fundingRate'])
            if row['symbol'] != symbol or stamp <= 0 or not math.isfinite(rate):
                raise ValueError('Bitget 资金费率记录无效')
            timestamps.append(stamp)
            if after_ms < stamp <= now_ms and rates.setdefault(stamp, rate) != rate:
                raise ValueError('同一时点的 Bitget 结算费率冲突')
        if len(rows) < PAGE_SIZE or min(timestamps) <= after_ms:
            return sorted(rates.items())
    raise RuntimeError('Bitget 资金费率分页未覆盖上次结算')


def settlement_mark(market, symbol, stamp):
    # Use the last complete mark-price candle immediately before settlement.
    boundary = stamp // MINUTE_MS * MINUTE_MS
    rows = market.get(MARK_PATH, {
        'category': CATEGORY, 'symbol': symbol, 'interval': '1m', 'type': 'mark',
        'endTime': str(boundary), 'limit': '2',
    })
    prices = {float(row[4]) for row in rows if int(row[0]) == boundary - MINUTE_MS}
    if len(prices) != 1:
        raise ValueError(f'{symbol} 缺少结算前一分钟标记价')
    price = prices.pop()
    if not math.isfinite(price) or price <= 0:
        raise ValueError(f'{symbol} 结算标记价无效')
    return price


def reconcile_funding(ledger, market, now_ms, stop_event):
    epoch, cursors = ledger.funding_cursors()
    errors = []
    for symbol, after_ms in cursors.items():
        if stop_event.is_set():
            break
        try:
            for stamp, rate in settled_rates(market, symbol, after_ms, now_ms):
                if stop_event.is_set():
                    break
                mark = None
                if rate and ledger.funding_positions(symbol, stamp, epoch):
                    mark = settlement_mark(market, symbol, stamp)
                if not stop_event.is_set():
                    ledger.settle_funding(symbol, stamp, rate, mark, epoch)
        except (OSError, ValueError, TypeError, LookupError, RuntimeError, OverflowError) as exc:
            errors.append(f'{symbol} {exc}')
    return errors


class PaperFundingWorker:
    def __init__(self, ledger, log):
        self.stop_event = threading.Event()
        ledger.enable_funding(time.time_ns() // 1_000_000)
        self.thread = threading.Thread(target=self.run, args=(ledger, log), name='paper-funding', daemon=True)
        self.thread.start()

    def run(self, ledger, log):
        market = PublicMarket()
        previous = []
        try:
            while not self.stop_event.is_set():
                errors = reconcile_funding(ledger, market, time.time_ns() // 1_000_000, self.stop_event)
                if errors != previous and not self.stop_event.is_set():
                    log('模拟资金费等待重试：' + '；'.join(errors) if errors else '模拟资金费同步已恢复')
                previous = errors
                self.stop_event.wait(30)
        finally:
            market.close()

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=1)
