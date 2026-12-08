"""Headless workbench operations shared with the existing trading domain."""
from copy import deepcopy
from decimal import Decimal
import json
import math
import time

from vnpy.trader.constant import Direction,Exchange,Offset,OrderType
from vnpy.trader.object import OrderRequest

from ..gateway import api_symbol, native_symbol
from ..margin_management import ManagementScope
from ..order_sizing import (opening_limits,quantity_step,reference_price,preview_quantity,
                           fraction_quantity,close_quantity)
from ..paper_margin import PaperMarginManagement
from .store import ProtocolError

class Workbench:
    def __init__(self,runtime):
        self.r=runtime
        self.previews={}
        self.manual_gate=False

    def _resolve_symbol(self, payload):
        payload = payload if isinstance(payload, dict) else {}
        if payload.get('operation') == 'close' and payload.get('positionId'):
            p = self.r.margin.book.state['positions'].get(payload.get('positionId'))
            if p:
                pos_sym = api_symbol(p['symbol'])
                if payload.get('symbol'):
                    try:
                        req_sym = api_symbol(str(payload['symbol']))
                    except ValueError:
                        raise ProtocolError('不支持的合约代码', 400) from None
                    if req_sym != pos_sym:
                        raise ProtocolError('平仓合约与仓位不匹配', 400)
                return pos_sym, native_symbol(pos_sym)
        raw = payload.get('symbol') or self.r.active_symbol
        try:
            api_sym = api_symbol(str(raw))
        except ValueError:
            raise ProtocolError('不支持的合约代码', 400) from None
        if api_sym not in self.r._allowed_symbols():
            raise ProtocolError('该币种暂无完整本地数据，暂不支持操作', 400)
        return api_sym, native_symbol(api_sym)

    def guard(self,request,*,paper=True):
        r=self.r
        if request.get('server_id')!=r.store.server_id or request.get('engine_epoch')!=r.epoch:
            raise ProtocolError('后台运行代次已经变化，请重新同步')
        if paper and (request.get('view','PAPER')!='PAPER' or request.get('environment')!='PAPER' or request.get('account_id')!='SIM'):
            raise ProtocolError('真实账户视图为只读，禁止交易性操作',403)

    def query(self,request):
        self.guard(request,paper=False)
        action=request.get('action')
        if action=='real.connect':
            if self.r.offline:raise ProtocolError('离线测试不允许私有网络',403)
            return dict(message=self.r.real.connect(request.get('source')))
        if action=='real.status':return self.r.real.snapshot()
        if action=='jobs.list':return self.r.jobs.snapshot()
        self.guard(request)
        if action in {'symbol.select', 'market.subscribe'}:
            api_sym, _ = self._resolve_symbol(request)
            self.r.ensure_symbol_active(api_sym)
            return dict(symbol=api_sym, fresh=self.r._fresh(api_sym))
        if action=='ticket.preview':
            ticket = request.get('ticket', {})
            api_sym, _ = self._resolve_symbol(ticket)
            self.r.ensure_symbol_active(api_sym)
            return dict(form=self.form(ticket))
        if action=='account.analysis':
            with self.r.ledger.lock:
                return dict(ledger=self.r.ledger.snapshot(),risk=self.r.margin.book.risk(),
                            summary=self.r.ledger.summary(),environment='PAPER',account_id='SIM')
        if action=='margin.preview':
            api_sym, native_sym = self._resolve_symbol(request)
            self.r.ensure_symbol_active(api_sym)
            if not self.r._fresh(api_sym):raise ProtocolError('行情陈旧，请等待新鲜报价')
            scope=ManagementScope(native_sym,request.get('mode'),request.get('side'))
            manager=PaperMarginManagement(self.r.margin)
            quote=manager.prepare(scope,request.get('operation'),request.get('value'))
            self.previews={k:m for k,m in self.previews.items() if m.quote and time.monotonic()-m.quote['created_at']<30}
            if len(self.previews)>=32:raise ProtocolError('预览过多，请稍后重试',429)
            self.previews[quote['token']]=manager
            return quote
        if action=='data.overview':
            symbol = request.get('symbol')
            if symbol:
                return self.r.jobs.overview(symbol)
            return self.r.jobs.overview()
        raise ProtocolError('未知工作台查询',400)

    def form(self,ticket):
        r=self.r
        api_sym, native_sym = self._resolve_symbol(ticket)
        mode=ticket.get('mode','crossed')
        if mode not in {'crossed','isolated'}:raise ValueError('保证金模式无效')
        kind=ticket.get('type','limit')
        if kind not in {'limit','market'}:raise ValueError('委托类型无效')
        market=kind=='market'
        try:qty=float(ticket.get('quantity') or 0)
        except (ValueError,TypeError):qty=0
        if not math.isfinite(qty) or qty<0:raise ValueError('数量必须是有限非负数')
        tick = r.ticks.get(api_sym)
        fresh = r._fresh(api_sym)
        limit=ticket.get('price') or (str(tick.last_price) if tick else '')
        buy=reference_price(r.main,native_sym,market,'long',limit)
        sell=reference_price(r.main,native_sym,market,'short',limit)
        buy_limits=opening_limits(r.main,native_sym,buy,market)
        sell_limits=opening_limits(r.main,native_sym,sell,market)
        account=r.margin.book.risk()
        price=buy if buy is not None else tick.last_price if tick else None
        quote={};preview_error=''
        if price and float(price)>0 and fresh and buy_limits['known']:
            try:
                # Valid read-only capacity probe; never copied to the actual quantity.
                probe=float(preview_quantity(r.main,native_sym,qty,price,market))
                quote=r.margin.preview(native_sym,mode,float(price),probe,market)
            except (ValueError,RuntimeError) as exc:
                preview_error=str(exc)
        long=r.margin.book.leverage(native_sym,mode,'long')
        short=r.margin.book.leverage(native_sym,mode,'short')
        return dict(symbol=api_sym,mode=mode,closePosition=ticket.get('positionId'),operation=ticket.get('operation','open'),
                    type=kind,price=limit,quantity=str(ticket.get('quantity') or ''),
                    quantityStep=str(quantity_step(r.main,native_sym)),buyLimits=buy_limits,sellLimits=sell_limits,
                    leverage=str(long)+'×' if mode=='crossed' else str(long)+'× / '+str(short)+'×',leverageLong=long,leverageShort=short,
                    notional=float(price)*qty if price else None,
                    costBuy=quote.get('buyCost') if qty else 0,costSell=quote.get('sellCost') if qty else 0,
                    availableBuy=account.get('available'),availableSell=account.get('available'),
                    maxBuy=quote.get('buyMax'),maxSell=quote.get('sellMax'),
                    enabled=fresh and not r.errors and not r.accounts.accounting_error,
                    pending=False,previewError=preview_error)

    def execute(self,request):
        self.guard(request)
        r=self.r
        action=request['action']
        if action=='manual.order':return self.order(request.get('ticket',{}))
        if action in {'manual.cancel','manual.cancel_all'}:
            target_native = None
            if action=='manual.cancel_all' and request.get('symbol'):
                _, target_native = self._resolve_symbol(request)
            orders=[o for o in r.main.get_all_active_orders() if o.gateway_name=='PAPER' and
                    (o.vt_orderid==request.get('order_id') if action=='manual.cancel' else (target_native is None or o.symbol==target_native))]
            if not orders:raise ProtocolError('该委托已经结束')
            for order in orders:
                meta=r.margin.book.state['orders'].get(order.vt_orderid,{})
                if str(meta.get('owner','')).startswith('CtaStrategy_') or r.cta.orderid_strategy_map.get(order.vt_orderid):
                    raise ProtocolError('策略委托由策略管理，请通过策略暂停/停止处理')
            for order in orders:r.main.cancel_order(order.create_cancel_request(),'PAPER')
            return 'PAPER撤单已提交，请核对最终委托状态'
        if action=='margin.commit':
            manager=self.previews.get(request.get('token'))
            if manager is None:raise ProtocolError('预览已过期，请重新预览')
            quote=getattr(manager,'quote',None) or {}
            scope_raw=(quote.get('scope') or {}).get('symbol') or quote.get('symbol')
            scope_sym=api_symbol(scope_raw) if scope_raw else r.active_symbol
            if not r._fresh(scope_sym):raise ProtocolError('行情陈旧，请重新预览')
            result=manager.commit(request['token'],request.get('confirmed') is True)
            self.previews.pop(request.get('token'),None)
            return result['message']
        if action=='account.configure':
            r.accounts.assert_editable()
            values=request.get('values',{})
            if values.get('reset') and request.get('confirmed') is not True:
                raise ProtocolError('重置账户必须明确确认')
            fee=float(values['fee_rate']);balance=float(values['balance'])
            slippage=values.get('slippage',0);interval=values.get('interval',1)
            if type(slippage) is not int or not 0<=slippage<=10000 or type(interval) is not int or not 1<=interval<=60:
                raise ValueError('滑点/刷新间隔无效')
            settings=dict(trade_slippage=slippage,timer_interval=interval)
            from ..paper_ledger import transactional
            next_version=r.margin.book.state['revision']+1
            @transactional
            def configure(ledger):
                if values.get('reset'):ledger.reset(balance,fee,matching_settings=settings)
                else:ledger.configure(fee_rate=fee,balance=balance,matching_settings=settings)
                r.margin.book.ensure_state()
                ledger.margin_state['revision']=next_version
                ledger._save()
            configure(r.ledger)
            r.paper.trade_slippage=slippage;r.paper.timer_interval=interval
            r.margin.book.ensure_state()
            return 'PAPER账户已原子保存；设置已生效'
        if action=='market.reconnect':
            if r.offline:raise ProtocolError('离线模式没有公共连接')
            if r.gateway.ws_api:r.gateway.ws_api.reconnect()
            if r.feed:r.feed.reconnect()
            r.tick_at_by_symbol.clear()
            return '公共连接重建中；收到新鲜行情前暂停新增风险'
        if action=='job.start':
            spec=request.get('job',{})
            if isinstance(spec,dict) and spec.get('kind') in {'backtest','optimization'}:
                raw = spec.get('symbol') or spec.get('vt_symbol') or 'BTCUSDT'
                api_sym = api_symbol(str(raw).upper().removesuffix('.GLOBAL'))
                instrument = r.gateway.instrument_specs.get(api_sym)
                if instrument:
                    fields = dict(quantity_step='quantityMultiplier', min_qty='minOrderQty',
                                  min_notional='minOrderAmount', price_step='priceMultiplier')
                    rules = {key: float(instrument[field]) for key, field in fields.items()
                             if instrument.get(field) not in (None, '')}
                    rules.update(spec.get('contract_spec') or {})
                    spec = dict(spec, contract_spec=rules)
            return '后台任务已创建：'+r.jobs.start(spec)
        if action=='job.cancel':
            return r.jobs.cancel(request.get('job_id'))
        raise ProtocolError('未知工作台操作',400)

    def order(self,ticket):
        r=self.r
        if not isinstance(ticket,dict):raise ValueError('委托输入无效')
        api_sym, native_sym = self._resolve_symbol(ticket)
        r.ensure_symbol_active(api_sym)
        if not r._fresh(api_sym):raise ProtocolError('行情陈旧，禁止提交委托')
        mode=ticket.get('mode')
        side=ticket.get('side')
        if mode not in {'crossed','isolated'} or side not in {'long','short'}:raise ValueError('方向/保证金范围无效')
        kind=ticket.get('type')
        if kind not in {'market','limit'}:raise ValueError('委托类型无效')
        close=ticket.get('operation')=='close'
        if r.recovery_blocked:
            raise ProtocolError('账户恢复闭锁，请使用明确的恢复减仓流程')
        price=reference_price(r.main,native_sym,kind=='market',side,ticket.get('price'))
        if price is None or not math.isfinite(float(price)) or float(price)<=0:raise ValueError('价格无效或盘口待同步')
        qty=ticket.get('quantity')
        if close:
            p=r.margin.book.state['positions'].get(ticket.get('positionId'))
            if not p or p['mode']!=mode or p['symbol']!=native_sym:raise ProtocolError('当前平仓范围已经变化')
            if p.get('owner','') not in {'','MANUAL'}:
                raise ProtocolError('策略仓位请通过策略退出或停止后的恢复流程管理')
            if side!=p['side']:raise ProtocolError('平仓方向与仓位不一致')
            available=r.margin.book.available_qty(native_sym,mode,p['side'])
            percent=ticket.get('sizing')=='percent'
            qty=close_quantity(available,ticket.get('percentage') if percent else qty,
                               quantity_step(r.main,native_sym),percent=percent,exact_full=True)
        else:
            if ticket.get('operation')!='open':raise ValueError('请选择开仓或平仓')
            if r.paused:raise ProtocolError('策略暂停期间同时禁止手动新增风险')
            limits=opening_limits(r.main,native_sym,price,kind=='market')
            if not limits['known']:raise ProtocolError('合约规格待同步')
            if ticket.get('sizing')=='percent':
                form=self.form(dict(ticket, symbol=api_sym))
                capacity=form['maxBuy' if side=='long' else 'maxSell']
                qty=fraction_quantity(capacity,ticket.get('percentage'),quantity_step(r.main,native_sym),limits['minimum'],limits['maximum'])
        qty=float(qty)
        if not math.isfinite(qty) or qty<=0:raise ValueError('委托数量必须是有限正数')
        req=OrderRequest(symbol=native_sym,exchange=Exchange.GLOBAL,
            direction=Direction.LONG if (side=='long')!=close else Direction.SHORT,
            type=OrderType.MARKET if kind=='market' else OrderType.LIMIT,
            price=0 if kind=='market' else float(price),volume=qty,
            offset=Offset.CLOSE if close else Offset.OPEN,reference='REMOTE_MANUAL')
        req.margin_mode=mode
        self.manual_gate=True
        try:identity=r.main.send_order(req,'PAPER')
        finally:self.manual_gate=False
        if not identity:raise ProtocolError('PAPER风险/资金/数量检查拒绝委托；请查看系统日志')
        return 'PAPER委托已提交：'+identity+'；请核对成交结果'
