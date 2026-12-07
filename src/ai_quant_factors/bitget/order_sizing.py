"""Deterministic sizing shared by the terminal bridge and native ticket."""
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_CEILING
import time
from math import lcm


def percentage(value):
    if isinstance(value, bool):
        raise ValueError('比例须在0至100之间')
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('比例须在0至100之间') from exc
    if not number.is_finite() or not 0 <= number <= 100:
        raise ValueError('比例须在0至100之间')
    return number


def spec_quantity_step(spec,fallback='.00000001'):
    raw = spec.get('quantityMultiplier')
    precision=spec.get('quantityPrecision')
    grid=None
    if precision is not None:
        digits=int(precision)
        if not 0<=digits<=18:raise ValueError('合约数量精度无效')
        grid=Decimal(1).scaleb(-digits)
    step = Decimal(str(raw or grid or fallback))
    if not step.is_finite() or step <= 0:
        raise ValueError('合约数量步长无效')
    if grid is not None:
        scale=Decimal(10)**max(-step.as_tuple().exponent,-grid.as_tuple().exponent,0)
        step=Decimal(lcm(int(step*scale),int(grid*scale)))/scale
    return step


def quantity_step(main, symbol):
    gateway = main.get_gateway('BITGET')
    spec = getattr(gateway, 'instrument_specs', {}).get(symbol.removeprefix('BITGET_USDT-FUTURES_'), {})
    contract = getattr(main, 'get_contract', lambda _: None)(symbol + '.GLOBAL')
    return spec_quantity_step(spec,str(getattr(contract,'min_volume',0) or '.00000001'))


def opening_limits(main,symbol,price,market=False):
    spec=getattr(main.get_gateway('BITGET'),'instrument_specs',{}).get(symbol.removeprefix('BITGET_USDT-FUTURES_'),{})
    known=all(spec.get(k) not in (None,'') for k in ('minOrderQty','minOrderAmount')) and bool(spec.get('quantityMultiplier') or spec.get('quantityPrecision') is not None)
    result=dict(known=False,step=str(quantity_step(main,symbol)),minimum=None,maximum=None,minNotional=spec.get('minOrderAmount'),priceStep=spec.get('priceMultiplier'))
    if not known:return result
    try:
        price=Decimal(str(price));step=Decimal(result['step'])
        minimum=Decimal(str(spec['minOrderQty']));notional=Decimal(str(spec['minOrderAmount']))
        maximum=Decimal(str(spec.get('maxMarketOrderQty' if market else 'maxOrderQty') or 0))
        if any(not n.is_finite() for n in (price,minimum,notional,maximum)) or price<=0 or min(minimum,notional,maximum)<0:return result
        minimum=(max(step,minimum,notional/price)/step).to_integral_value(rounding=ROUND_CEILING)*step
        result.update(known=True,minimum=format(minimum,'f'),maximum=format(maximum,'f') if maximum else None)
    except (InvalidOperation,ValueError):pass
    return result


def reference_price(main,symbol,market,side,limit=None):
    if not market:return limit
    g=main.get_gateway('BITGET');tick=getattr(g,'ticks',{}).get(symbol)
    stamp=getattr(g,'tick_received_at',{}).get(symbol,0)
    if not stamp or time.monotonic()-stamp>10:return None
    return getattr(tick,'ask_price_1' if side=='long' else 'bid_price_1',None)


def preview_quantity(main, symbol, value,price=None,market=False):
    """Zero is a valid slider value; the read-only capacity API needs a size."""
    number=Decimal(str(value or '0'))
    if not number.is_finite() or number<0:raise ValueError('委托数量无效')
    gateway=main.get_gateway('BITGET')
    spec=getattr(gateway,'instrument_specs',{}).get(symbol.removeprefix('BITGET_USDT-FUTURES_'),{})
    limits=opening_limits(main,symbol,price,market)
    minimum=Decimal(limits['minimum']) if limits['known'] else max(quantity_step(main,symbol),Decimal(str(spec.get('minOrderQty') or 0)))
    return format(max(number,minimum),'f')


def fraction_quantity(available, value, step,minimum=0,maximum=None):
    capacity = Decimal(str(available))
    if not capacity.is_finite() or capacity < 0:
        raise ValueError('可用数量无效')
    if maximum is not None:capacity=min(capacity,Decimal(str(maximum)))
    amount = capacity * percentage(value) / 100
    quantity=(amount / step).to_integral_value(rounding=ROUND_DOWN) * step
    return format(quantity if quantity>=Decimal(str(minimum or 0)) else Decimal(0),'f')



def close_quantity(available, value, step, *, percent=False, exact_full=False):
    """Size a scoped reduction; PAPER may close all legacy available dust exactly.

    Opening minima do not apply. Partial/manual reductions keep the current grid,
    except an exact close of the re-read available PAPER quantity. Live callers
    leave exact_full=False and retain their exchange grid.
    """
    try:
        capacity=Decimal(str(available))
        unit=Decimal(str(step))
        if not capacity.is_finite() or capacity<=0:
            raise ValueError('该仓位没有可平数量')
        if not unit.is_finite() or unit<=0:
            raise ValueError('合约数量步长无效')
        if percent:
            ratio=percentage(value)
            quantity=capacity if exact_full and ratio==100 else Decimal(fraction_quantity(capacity,ratio,unit))
        else:
            if isinstance(value,bool):raise ValueError('平仓数量无效')
            quantity=Decimal(str(value))
            if not quantity.is_finite() or quantity<=0:raise ValueError('平仓数量必须是有限正数')
    except InvalidOperation as exc:
        raise ValueError('平仓数量无效') from exc
    if quantity>capacity:
        raise RuntimeError('平仓数量超过该仓位当前可平数量')
    if quantity%unit and not (exact_full and quantity==capacity):
        raise ValueError('平仓数量必须符合合约步长；模拟尾仓可选择100%全平')
    return format(quantity,'f')
