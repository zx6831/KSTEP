"""Validate a persisted PAPER strategy owner before releasing restart protection."""
import json
import math
from inspect import signature

from ..gateway import api_symbol
from .store import ProtocolError


def validate_strategy_recovery(host, name, *, restored=False):
    if (host.main.get_all_active_orders() or host.accounts.pending_fills
            or any(o['active'] for o in host.margin.book.state['orders'].values())):
        raise ProtocolError('仍有活动委托或待处理成交，不能恢复策略')
    strategy = host.cta.strategies.get(name)
    saved = host.cta.strategy_data.get(name)
    if (strategy is None or type(strategy).__name__ not in {'BtcUsdtV13StrictStrategy', 'BtcUsdtV14DualCoreStrategy'}
            or not isinstance(saved, dict) or getattr(host, 'initializing', ())):
        raise ProtocolError(f'缺少可核对的 {name} 持久化策略状态')
    symbol = strategy.vt_symbol.rsplit('.', 1)[0]
    # The Phase 0 host passes a callback already bound to this symbol.
    fresh = host._fresh
    fresh_args = (api_symbol(symbol),) if signature(fresh).parameters else ()
    if host.errors or host.accounts.accounting_error or not fresh(*fresh_args):
        raise ProtocolError('账本异常或行情陈旧，不能恢复策略')
    if saved.get('restart_blocked') or saved.get('execution_blocked'):
        raise ProtocolError(f'{name} 持久化状态存在执行闭锁，不能自动解除')
    try:
        binding = dict(schema=1, symbol=strategy.vt_symbol, mode=strategy.margin_mode,
                       leverage=float(strategy.strategy_leverage))
        if saved.get('bound_gateway_name') != 'PAPER' or json.loads(saved['margin_binding']) != binding:
            raise ValueError('PAPER路由、保证金模式或杠杆绑定不同')
        positions = [p for p in host.margin.book.state['positions'].values()
                     if p.get('owner') == 'CtaStrategy_' + name]
        if not positions:
            raise ValueError('缺少归属此策略的恢复仓位')
        if any(p['symbol'] != symbol
               or p['mode'] != strategy.margin_mode
               or p['leverage'] != float(strategy.strategy_leverage) for p in positions):
            raise ValueError('策略仓位范围与原绑定不一致')
        if len({p['side'] for p in positions}) != 1 or positions[0]['side'] not in {'long', 'short'}:
            raise ValueError('恢复仓位方向不唯一')
        net = sum(p['qty'] * (1 if p['side'] == 'long' else -1) for p in positions)
        state = json.loads(saved['runtime_state'])
        if not math.isclose(float(state['cost']), strategy.one_side_cost, abs_tol=1e-12, rel_tol=0):
            raise ValueError('持久化成本与策略参数不同')
        runtime = strategy.runtime_class(float(saved['initial_equity_usdt']), strategy.one_side_cost)
        # Seed the runtime with the contract rules before validating the persisted sleeves.
        runtime.step_size, runtime.min_qty, runtime.min_notional = strategy._contract_limits()
        runtime.restore_state(state)
        quantities = (net, float(saved['pos']), float(saved['target_qty']), runtime.target_qty)
        if any(not math.isfinite(q) or not math.isclose(q, net, abs_tol=1e-10, rel_tol=0) for q in quantities):
            raise ValueError('账本、CTA持仓、目标或策略分仓不一致')
        if restored:
            for field in ('pos', 'target_qty', 'runtime_state', 'bound_gateway_name', 'margin_binding'):
                if getattr(strategy, field, None) != saved.get(field):
                    raise ValueError('初始化后的策略变量与已核对状态不同：' + field)
    except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
        raise ProtocolError(f'{name} 恢复核对失败：{exc}') from exc
    return name + '策略仓位与持久化状态已核对并保留；可初始化后启动'
