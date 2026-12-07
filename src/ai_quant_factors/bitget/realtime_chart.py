"""Chart-only provisional candles, reconciled with public exchange OHLCV snapshots."""
from collections import deque
from copy import copy
from datetime import datetime, timezone
import json
import math

from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.object import BarData
from .chart_marks import DISPLAY_TZ, PERIOD_SECONDS, timestamp
from .gateway import BitgetPublicWebsocket, api_symbol, native_symbol

API_PERIODS = {'1m':'1m','5m':'5m','15m':'15m','30m':'30m','1h':'1H','4h':'4H','1d':'1D'}


def period_start(stamp,period):
    step=PERIOD_SECONDS[period]
    offset=8*3600 if period=='1d' else 0
    return (stamp+offset)//step*step-offset


def make_bar(period, start_ms, values, symbol='BTCUSDT'):
    values = [float(value) for value in values]
    if len(values) != 6 or not all(math.isfinite(value) for value in values):
        raise ValueError('Invalid candle values')
    o,h,low,c,volume,turnover = values
    if min(o,h,low,c) <= 0 or min(volume,turnover) < 0 or low > min(o,c) or h < max(o,c):
        raise ValueError('Invalid candle OHLCV')
    if start_ms < 0 or period_start(start_ms/1000,period)*1000 != start_ms:
        raise ValueError('Candle timestamp is not aligned to UTC period')
    sym = native_symbol(api_symbol(symbol))
    return BarData(gateway_name='BITGET',symbol=sym,
        exchange=Exchange.GLOBAL,
        interval=Interval.DAILY if period=='1d' else Interval.HOUR if period.endswith('h') else Interval.MINUTE,
        datetime=datetime.fromtimestamp(start_ms/1000,timezone.utc).astimezone(DISPLAY_TZ),
        open_price=o,high_price=h,low_price=low,close_price=c,volume=volume,turnover=turnover)


def parse_kline_message_with_symbol(message):
    arg = message.get('arg') or {}
    if arg.get('topic') != 'kline' or arg.get('instType') != 'usdt-futures':
        return None
    try:
        symbol = api_symbol(str(arg.get('symbol') or ''))
    except ValueError:
        return None
    period = next((key for key,value in API_PERIODS.items() if value==arg.get('interval')),None)
    if period is None:
        return None
    bars=[]
    for row in message.get('data') or []:
        bars.append(make_bar(period,int(row['start']),[row['open'],row['high'],row['low'],row['close'],row['volume'],row['turnover']],symbol=symbol))
    return symbol, period, sorted(bars,key=lambda bar:timestamp(bar.datetime)), int(message['ts'])


def parse_kline_message(message):
    arg = message.get('arg') or {}
    if arg.get('symbol') != 'BTCUSDT':
        return None
    parsed = parse_kline_message_with_symbol(message)
    if parsed is None:
        return None
    return parsed[1], parsed[2], parsed[3]


class KlineWebsocket(BitgetPublicWebsocket):
    """Use the existing heartbeat/reconnect transport with chart-only topics."""
    def __init__(self,url,on_message,on_log,on_subscribed):
        super().__init__(url,on_message,on_log)
        self.on_subscribed=on_subscribed

    def _send_subscriptions(self,symbols):
        if self.ws is None:
            return False
        request={'op':'subscribe','args':[
            {'instType':'usdt-futures','topic':'kline','symbol':symbol,'interval':interval}
            for symbol in symbols for interval in API_PERIODS.values()]}
        try:
            self._ws_send(json.dumps(request,separators=(',',':')))
            self.on_subscribed()
            return True
        except Exception as exc:
            self.on_log(f'K 线订阅失败：{exc}')
            return False


class RealtimeCandles:
    """Keep all seven periods hot, without modifying closed cache/strategy data."""
    def __init__(self, symbol='BTCUSDT'):
        self.symbol = api_symbol(symbol)
        self.bars={period:{} for period in PERIOD_SECONDS}
        self.revisions={}
        self.partial=set()
        self.ticks=deque(maxlen=4096)
        self.last_tick=None

    def seed_history(self,period,bars):
        # Closed cache corrections supersede pre-close streamed observations.
        # A newer post-close exchange correction retains its higher revision.
        for bar in bars[-2:]:
            end_ms=int((timestamp(bar.datetime)+PERIOD_SECONDS[period])*1000)-1
            self.reconcile(period,[bar],end_ms)

    def update_tick(self,price,stamp):
        if not math.isfinite(price) or price<=0 or not math.isfinite(stamp):
            return False
        if self.last_tick and (stamp<self.last_tick[0] or (stamp,price)==self.last_tick):
            return False
        self.last_tick=(stamp,price)
        self.ticks.append((stamp,price))
        for period,step in PERIOD_SECONDS.items():
            start=period_start(stamp,period)
            existing=self.bars[period].get(start)
            if existing is None:
                existing=make_bar(period,int(start*1000),[price,price,price,price,0,0],symbol=self.symbol)
                self.partial.add((period,start))
            else:
                existing=copy(existing)
                existing.high_price=max(existing.high_price,price)
                existing.low_price=min(existing.low_price,price)
                existing.close_price=price
            # Tick volume is rolling 24h, never a cumulative session-volume delta.
            self.bars[period][start]=existing
            self._trim(period)
        return True

    def reconcile(self,period,bars,asof_ms):
        changed=False
        for incoming in bars:
            start=timestamp(incoming.datetime)
            key=(period,start)
            if asof_ms < self.revisions.get(key,-1):
                continue
            bar=copy(incoming)
            # Replay only ticks newer than the snapshot request/message revision.
            for stamp,price in self.ticks:
                if stamp*1000>asof_ms and start<=stamp<start+PERIOD_SECONDS[period]:
                    bar.high_price=max(bar.high_price,price)
                    bar.low_price=min(bar.low_price,price)
                    bar.close_price=price
            self.bars[period][start]=bar
            self.revisions[key]=asof_ms
            self.partial.discard(key)
            changed=True
        self._trim(period)
        return changed

    def merge(self,period,history):
        by_time={timestamp(bar.datetime):bar for bar in history}
        by_time.update(self.bars[period])
        return [by_time[stamp] for stamp in sorted(by_time)][-2000:]

    def _trim(self,period):
        if len(self.bars[period])>200:
            for start in sorted(self.bars[period])[:-200]:
                del self.bars[period][start]
                self.revisions.pop((period,start),None)
                self.partial.discard((period,start))
