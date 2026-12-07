"""Strategy fill annotations. Chart operations never mutate broker trade history."""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

from vnpy.trader.constant import Direction

DISPLAY_TZ = timezone(timedelta(hours=8))
PERIOD_SECONDS = {'1m':60, '5m':300, '15m':900, '30m':1800,
                  '1h':3600, '4h':14400, '1d':86400}


def timestamp(value):
    # Cache candles are UTC. Legacy naive vn.py trade times are local UTC+8.
    if value.tzinfo is None:
        value = value.replace(tzinfo=DISPLAY_TZ)
    return value.timestamp()


@dataclass(frozen=True)
class StrategyFill:
    identity: str
    strategy: str
    gateway: str
    symbol: str
    time: datetime
    price: float
    volume: float
    buy: bool
    offset: str

    @property
    def tooltip(self):
        side = '买入' if self.buy else '卖出'
        stamp = self.time.replace(tzinfo=DISPLAY_TZ) if self.time.tzinfo is None else self.time
        return (f'{self.strategy} · {self.gateway}\n{side} · {self.offset}\n'
                f'{stamp.astimezone(DISPLAY_TZ):%Y-%m-%d %H:%M:%S} UTC+8\n'
                f'{self.price:,.2f} × {self.volume:g}')


def strategy_fill(main_engine, trade):
    """Require explicit CTA order ownership; never infer it from direction/symbol."""
    if trade.datetime is None or trade.direction not in {Direction.LONG, Direction.SHORT}:
        return None
    cta = main_engine.get_engine('CtaStrategy')
    owner = getattr(cta, 'orderid_strategy_map', {}).get(trade.vt_orderid)
    name = getattr(owner, 'strategy_name', '')
    if not name:
        order = main_engine.get_order(trade.vt_orderid)
        reference = getattr(order, 'reference', '')
        if reference.startswith('CtaStrategy_'):
            name = reference[len('CtaStrategy_'):]
    if not name:
        return None
    return StrategyFill(trade.vt_tradeid, name, trade.gateway_name, trade.vt_symbol,
                        trade.datetime, trade.price, trade.volume,
                        trade.direction == Direction.LONG, trade.offset.value)


def fill_bar_index(fill, starts, period):
    """Only place inside an existing candle, never across gaps or outside history."""
    stamp = timestamp(fill.time)
    index = bisect_right(starts, stamp) - 1
    if index >= 0 and stamp < starts[index] + PERIOD_SECONDS[period]:
        return index
    return None
