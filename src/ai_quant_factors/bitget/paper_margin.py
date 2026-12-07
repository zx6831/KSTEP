"""Local USDT futures margin book. No exchange client or network capability."""
from copy import copy,deepcopy
from datetime import datetime
import hashlib
import json
import math
from types import SimpleNamespace
import time
import threading
from uuid import uuid4
from vnpy.trader.constant import Direction,Offset,OrderType,Status,Exchange
from vnpy.trader.event import EVENT_ORDER,EVENT_TRADE,EVENT_POSITION,EVENT_TICK
from vnpy.trader.object import TradeData,PositionData,OrderData
from .paper_ledger import transactional,PaperPositionLedger,account_time


def positive(value):
    value=float(value)
    if not math.isfinite(value) or value<=0:raise ValueError('数值必须是有限正数')
    return value


def api(symbol):return symbol.removeprefix('BITGET_USDT-FUTURES_').split('.')[0]
def key(symbol,mode,side):return '|'.join((symbol,mode,side))
def closing(offset):return offset in {Offset.CLOSE,Offset.CLOSETODAY,Offset.CLOSEYESTERDAY}
def owner_kind(value):
    owner=str(value.get('owner',''))
    if owner in {'','MANUAL'}:return 'MANUAL'  # Original LOCAL books used empty manual owner.
    if owner.startswith('CtaStrategy_') and owner.removeprefix('CtaStrategy_'):return 'STRATEGY'
    return 'UNKNOWN'

def strategy_owned(value):return owner_kind(value)=='STRATEGY'

def same_owner(first,second):
    return first==second or first in {'','MANUAL'} and second in {'','MANUAL'}


def frozen_balance(ledger):
    state=ledger.margin_state or {}
    return sum(p['margin'] for p in state.get('positions',{}).values())+sum(o['reserved'] for o in state.get('orders',{}).values() if o['active'])


def apply_scoped_fill(ledger,trade,scope,fee,trade_id):
    """Called inside the primary ledger transaction; no external side effects."""
    state=ledger.margin_state
    order=state['orders'].get(trade.vt_orderid)
    if not order or not order['active']:raise RuntimeError('模拟成交找不到已冻结的委托')
    if any(scope[field]!=order[field] for field in ('symbol','mode','side')):raise RuntimeError('模拟成交范围不一致')
    expected_buy=(order['side']=='long')!=order['close']
    if closing(trade.offset)!=order['close'] or (trade.direction==Direction.LONG)!=expected_buy:
        raise RuntimeError('模拟成交开平或方向不一致')
    if trade.volume>order['remaining']+1e-12:raise RuntimeError('模拟成交超过剩余委托量')
    identity=key(scope['symbol'],scope['mode'],scope['side'])
    p=state['positions'].get(identity)
    realized=0
    owner=order.get('owner','')
    if owner and p and not same_owner(p.get('owner',''),owner):
        raise RuntimeError('策略成交不能接管其他所有者的模拟仓位')
    if closing(trade.offset):
        if not p or trade.volume>p['qty']+1e-12:raise RuntimeError('该独立仓位可平数量不足')
        realized=(trade.price-p['entry'])*trade.volume*(1 if p['side']=='long' else -1)
        if 'realized_pnl' in p:
            p['realized_pnl'] += realized
            p['close_fee'] -= fee
        fraction=max(0,(p['qty']-trade.volume)/p['qty'])
        p['qty']*=fraction;p['margin']*=fraction
        if p['qty']<1e-12:state['positions'].pop(identity)
    else:
        lev=order['leverage']
        if p and (not same_owner(p.get('owner',''),owner) or p['leverage']!=lev):
            raise RuntimeError('成交杠杆或所有者与目标模拟仓位冲突')
        if p:
            p['entry']=(p['entry']*p['qty']+trade.price*trade.volume)/(p['qty']+trade.volume)
            p['qty']+=trade.volume;p['margin']+=trade.price*trade.volume/lev
            if 'open_fee' in p:
                p['open_fee'] -= fee
        else:
            p=dict(symbol=scope['symbol'],mode=scope['mode'],side=scope['side'],qty=trade.volume,
                   entry=trade.price,margin=trade.price*trade.volume/lev,leverage=lev,owner=owner,
                   funding_position_id=trade_id,realized_pnl=0.,open_fee=-fee,close_fee=0.)
            state['positions'][identity]=p
    ratio=max(0,(order['remaining']-trade.volume)/order['remaining'])
    order['remaining']*=ratio;order['reserved']*=ratio
    if order['remaining']<1e-12:
        order['active']=False;order['remaining']=order['reserved']=0;order['status']=Status.ALLTRADED.value
    matching=[p for p in state['positions'].values() if p['symbol']==scope['symbol']]
    net=sum(p['qty']*(1 if p['side']=='long' else -1) for p in matching)
    cost=sum(p['entry']*p['qty']*(1 if p['side']=='long' else -1) for p in matching)
    ledger.positions[trade.vt_symbol]=PaperPositionLedger(net,cost/net if abs(net)>1e-12 else 0)
    state['revision']+=1
    return realized, p.get('funding_position_id')


class PaperMarginBook:
    """All durable fields live in the existing atomic equity ledger."""
    def __init__(self,ledger,mmr=.005,clock=time.monotonic):
        self.ledger,self.clock=ledger,clock
        self.mmr=float((ledger.margin_state or {}).get('mmr',mmr))
        if not 0<self.mmr<.5:raise ValueError('模拟维持保证金率无效')
        self.marks={}
        self.ensure_state()

    def ensure_state(self):
        if self.ledger.margin_state is not None:return
        with self.ledger.lock:
            state=dict(config={},positions={},orders={},revision=0,mmr=self.mmr,liquidation_blocked=False)
            for vt,p in self.ledger.positions.items():
                if abs(p.quantity)<1e-12:continue
                symbol=vt.rsplit('.',1)[0];side='long' if p.quantity>0 else 'short'
                state['positions'][key(symbol,'crossed',side)]=dict(symbol=symbol,mode='crossed',side=side,
                    qty=abs(p.quantity),entry=p.average_price,margin=abs(p.quantity)*p.average_price,leverage=1,legacy=True)
            before=self.ledger.margin_state
            self.ledger.margin_state=state
            try:self.ledger._save()
            except Exception:self.ledger.margin_state=before;raise

    @property
    def state(self):self.ensure_state();return self.ledger.margin_state

    def leverage(self,symbol,mode,side):
        return self.state['config'].get(key(symbol,mode,'both' if mode=='crossed' else side),1)

    def mark(self,symbol,price):
        with self.ledger.lock:self.marks[symbol]=(positive(price),self.clock())

    def price(self,symbol):
        price,stamp=self.marks.get(symbol,(None,0))
        return price if price is not None and self.clock()-stamp<=10 else None

    def pnl(self,p):
        price=self.price(p['symbol'])
        return None if price is None else (price-p['entry'])*p['qty']*(1 if p['side']=='long' else -1)

    def risk(self):
        with self.ledger.lock:
            positions=list(self.state['positions'].values())
            pnls=[self.pnl(p) for p in positions]
            fresh=all(v is not None for v in pnls)
            cash=self.ledger.cash_balance
            equity=cash+sum(pnls) if fresh else None
            used=sum(p['margin'] for p in positions)
            reserved=sum(o['reserved'] for o in self.state['orders'].values() if o['active'])
            maintenance=sum(p['qty']*self.price(p['symbol'])*self.mmr for p in positions) if fresh else None
            cross_pnl=sum(self.pnl(p) for p in positions if p['mode']=='crossed') if fresh else None
            return dict(currency='USDT',cash=cash,equity=equity,pnl=sum(pnls) if fresh else None,used=used+reserved,positionMargin=used,
                reserved=reserved,available=max(0,cash+cross_pnl-used-reserved) if fresh else None,
                effective=equity,maintenance=maintenance,marginEnabled=True)

    def available_qty(self,symbol,mode,side,exclude=None):
        p=self.state['positions'].get(key(symbol,mode,side))
        frozen=sum(o['remaining'] for oid,o in self.state['orders'].items() if oid!=exclude and o['active'] and o['close'] and (o['symbol'],o['mode'],o['side'])==(symbol,mode,side))
        return max(0,p['qty']-frozen) if p else 0

    def preview(self,symbol,mode,price,qty):
        price,qty=positive(price),positive(qty)
        if mode not in {'crossed','isolated'}:raise ValueError('请选择全仓或逐仓')
        available=self.risk()['available']
        result=dict(available=available)
        for side,name in [('long','buy'),('short','sell')]:
            leverage=self.leverage(symbol,mode,side)
            cost=price*qty*(1/leverage+self.ledger.fee_rate)
            result[name+'Cost']=cost;result[name+'Max']=available/(price*(1/leverage+self.ledger.fee_rate)) if available is not None else None
        return result

    def reserve(self,order,scope,price,execution=None):
        ledger=self.ledger
        @transactional
        def commit(ledger):
            state=self.state
            if order.vt_orderid in state['orders']:raise RuntimeError('模拟委托编号已存在，请重新提交')
            qty=positive(order.volume);close=closing(order.offset)
            owner=(execution or {}).get('owner','')
            leverage=positive((execution or {}).get('leverage',self.leverage(scope['symbol'],scope['mode'],scope['side'])))
            if not 1<=leverage<=125:raise ValueError('策略模拟杠杆须在1至125之间')
            position=state['positions'].get(key(scope['symbol'],scope['mode'],scope['side']))
            if owner and position and not same_owner(position.get('owner',''),owner):
                raise RuntimeError('策略不能接管其他所有者的模拟仓位')
            if close:
                if position:
                    if owner_kind({'owner':owner})=='STRATEGY' and leverage!=position['leverage']:
                        raise RuntimeError('策略杠杆与原持仓绑定不一致')
                    leverage=position['leverage']
                if qty>self.available_qty(scope['symbol'],scope['mode'],scope['side'])+1e-12:raise RuntimeError('该独立仓位可平数量不足')
                reserved=0
            else:
                if state.get('liquidation_blocked'):raise RuntimeError('模拟账户强平后已闭锁，请停止策略并核对/重置')
                if position and (not same_owner(position.get('owner',''),owner) or position['leverage']!=leverage):
                    raise RuntimeError('目标模拟仓位已有不同所有者或杠杆，禁止混仓')
                for other in state['positions'].values():
                    if (scope['mode']=='crossed' and other['mode']=='crossed'
                            and other['symbol']==scope['symbol'] and other['leverage']!=leverage):
                        raise RuntimeError('同合约全仓已有不同杠杆，请使用独立保证金范围')
                for other in state['orders'].values():
                    if not other['active'] or other['close'] or other['symbol']!=scope['symbol']:
                        continue
                    same=(other['mode'],other['side'])==(scope['mode'],scope['side'])
                    if same and (not same_owner(other.get('owner',''),owner) or other['leverage']!=leverage):
                        raise RuntimeError('目标范围存在不同所有者或杠杆的待成交委托')
                    if scope['mode']==other['mode']=='crossed' and other['leverage']!=leverage:
                        raise RuntimeError('同合约全仓待成交杠杆冲突')
                available=self.risk()['available']
                reserved=price*qty*(1/leverage+self.ledger.fee_rate)
                if available is None or reserved>available+1e-10:raise RuntimeError('模拟可用保证金不足或行情待同步')
            order_type='market' if order.type==OrderType.MARKET else 'limit' if order.type==OrderType.LIMIT else 'stop' if order.type==OrderType.STOP else None
            state['orders'][order.vt_orderid]=dict(**scope,qty=qty,remaining=qty,close=close,reserved=reserved,
                leverage=leverage,owner=owner,active=True,order_type=order_type,
                price=price,buy=order.direction==Direction.LONG,time=account_time(order.datetime).isoformat(),status=Status.NOTTRADED.value)
            state['revision']+=1;ledger._save()
        commit(ledger)

    def release(self,identity,status=None):
        @transactional
        def commit(ledger):
            o=self.state['orders'].get(identity)
            if o and o['active']:
                o['active']=False;o['reserved']=0;o['status']=status or Status.CANCELLED.value
                self.state['revision']+=1;ledger._save()
        commit(self.ledger)

    def liquidation_price(self,p):
        rate=self.mmr+self.ledger.fee_rate
        if p['mode']=='isolated':
            value=(p['entry']-p['margin']/p['qty'])/(1-rate) if p['side']=='long' else (p['entry']+p['margin']/p['qty'])/(1+rate)
        else:
            risk=self.risk()
            if risk['equity'] is None:return None
            crosses=[v for v in self.state['positions'].values() if v['mode']=='crossed']
            same=[v for v in crosses if v['symbol']==p['symbol']]
            net=sum(v['qty']*(1 if v['side']=='long' else -1) for v in same)
            gross=sum(v['qty'] for v in same)
            isolated=sum(v['margin'] for v in self.state['positions'].values() if v['mode']=='isolated')
            cross_eq=risk['cash']-isolated+sum(self.pnl(v) for v in crosses)
            mm=sum(v['qty']*self.price(v['symbol'])*rate for v in crosses)
            denominator=net-gross*rate
            if abs(denominator)<1e-12:return None
            value=self.price(p['symbol'])+(mm-cross_eq)/denominator
        return value if value>0 and math.isfinite(value) else None

    def positions(self):
        with self.ledger.lock:
            return [dict(id=key(p['symbol'],p['mode'],p['side']),symbol=api(p['symbol']),native=p['symbol'],mode=p['mode'],side=p['side'],
                qty=p['qty'],available=self.available_qty(p['symbol'],p['mode'],p['side']),entry=p['entry'],pnl=self.pnl(p),margin=p['margin'],
                realized_pnl=p.get('realized_pnl'),funding_fee=p.get('funding_fee', 0.) if self.ledger.funding_state is not None else None,
                open_fee=p.get('open_fee'),close_fee=p.get('close_fee'),margin_coin='USDT',
                leverage=p['leverage'],owner=p.get('owner',''),leverage_source='strategy' if strategy_owned(p) else 'manual',mmr=self.mmr,liquidation=self.liquidation_price(p)) for p in self.state['positions'].values()]

    def change(self,symbol,mode,side,action,value):
        value=positive(value)
        if mode not in {'crossed','isolated'} or side not in {'both','long','short'}:raise ValueError('调整范围无效')
        if mode=='crossed' and (side!='both' or action!='leverage'):raise ValueError('全仓仅支持合约多空共享杠杆')
        if mode=='isolated' and side=='both':raise ValueError('逐仓必须选择多仓或空仓')
        @transactional
        def commit(ledger):
            before=self.risk()
            matches=[p for p in self.state['positions'].values() if p['symbol']==symbol and p['mode']==mode and (side=='both' or p['side']==side)]
            scoped_orders=[o for o in self.state['orders'].values() if o['active'] and o['symbol']==symbol and o['mode']==mode and (side=='both' or o['side']==side)]
            if any(owner_kind(row)=='UNKNOWN' for row in matches+scoped_orders):raise RuntimeError('目标范围存在未知仓位归属，请先核对')
            if action=='leverage':
                if not 1<=value<=125:raise ValueError('模拟杠杆须在1至125之间')
                self.state['config'][key(symbol,mode,side)]=value
                shared_strategy_cross=mode=='crossed' and (any(strategy_owned(p) for p in matches) or any(strategy_owned(o) for o in scoped_orders))
                for p in matches:
                    if strategy_owned(p) or shared_strategy_cross:continue
                    extra=p['margin']-p['entry']*p['qty']/p['leverage']
                    p['margin']=p['entry']*p['qty']/value+extra;p['leverage']=value
                for order in scoped_orders:
                    if strategy_owned(order) or shared_strategy_cross:continue
                    order['leverage']=value
                    if not order['close']:
                        order['reserved']=order['price']*order['remaining']*(1/value+ledger.fee_rate)
            elif action in {'add','remove'}:
                if len(matches)!=1:raise RuntimeError('必须存在唯一的目标逐仓仓位')
                p=matches[0];p['margin']+=value*(1 if action=='add' else -1)
                if p['margin']+1e-10<p['entry']*p['qty']/p['leverage']:raise RuntimeError('不能减少低于当前杠杆所需的初始保证金')
            else:raise ValueError('不支持的模拟管理操作')
            for p in matches:
                if p['mode']=='isolated':
                    pnl=self.pnl(p);mark=self.price(symbol)
                    if pnl is None or p['margin']+pnl<=mark*p['qty']*(self.mmr+ledger.fee_rate):raise RuntimeError('逐仓保证金不足或行情待同步')
            after=self.risk()
            # risk.used already includes reservations; isolated unrealized gains
            # cannot fund another scope's margin requirement.
            capacity=after['cash']+sum(self.pnl(p) for p in self.state['positions'].values() if p['mode']=='crossed') if after['equity'] is not None else None
            if capacity is None or (after['used']>before['used']+1e-10 and after['used']>capacity+1e-10):raise RuntimeError('模拟可用保证金不足')
            self.state['revision']+=1;ledger._save()
        commit(self.ledger)


class PaperMarginService:
    """Keep native IDs/CTA next-tick ownership; use an atomic scoped cash book."""
    def __init__(self,main,account_service):
        self.main,self.accounts=main,account_service
        self.paper,self.ledger=account_service.paper,account_service.ledger
        self.book=PaperMarginBook(self.ledger)
        # Native PaperAccount does not restore pending orders. Release their
        # persisted reservations rather than inventing executable orders.
        for identity,order in list(self.book.state['orders'].items()):
            if order['active']:self.book.release(identity)
        self.lock=self.ledger.lock
        self.local=threading.local()
        self.original_put=self.paper.put_event
        self.paper.put_event=self.put_event
        self.paper.cross_order=self.cross_order
        self.paper.check_order_valid=lambda order,contract:None
        self.paper.calculate_pnl=self.calculate_pnl
        self.original_send=main.send_order
        main.send_order=self.send_order
        original_quote=main.send_quote
        def send_quote(req,route):
            if route=='PAPER':self.log('杠杆模拟请使用限价或市价委托，双边报价未启用');return ''
            return original_quote(req,route)
        main.send_quote=send_quote
        account_service.sample=self.sample
        account_service.publish=self.publish
        self.paper.margin_service=self
        self.gateway=PaperMarginGateway(self)
        self.gateway.margin_management=PaperMarginManagement(self)
        self.tick_handler=self.on_tick
        main.event_engine.register(EVENT_TICK,self.tick_handler)
        self.sync_native_positions()

    def log(self,message):self.accounts.log(message)

    def scope(self,req):
        if not req.symbol.startswith('BITGET_USDT-FUTURES_'):raise ValueError('杠杆模拟仅支持当前USDT合约')
        close=closing(req.offset)
        if req.direction not in {Direction.LONG,Direction.SHORT}:raise ValueError('委托方向无效')
        if req.offset!=Offset.OPEN and not close:raise ValueError('请选择开仓或平仓')
        side=('short' if req.direction==Direction.LONG else 'long') if close else ('long' if req.direction==Direction.LONG else 'short')
        mode=getattr(req,'margin_mode',None)
        if not mode and req.reference.startswith('CtaStrategy_'):
            cta=self.main.get_engine('CtaStrategy')
            strategy=getattr(cta,'strategies',{}).get(req.reference.removeprefix('CtaStrategy_'))
            mode=getattr(strategy,'margin_mode',None)
        if not mode and close:
            modes={p['mode'] for p in self.book.state['positions'].values() if p['symbol']==req.symbol and p['side']==side}
            if len(modes)>1:raise RuntimeError('存在多个保证金范围，请明确选择后平仓')
            mode=next(iter(modes),None)
        mode=mode or 'crossed'
        if mode not in {'crossed','isolated'}:raise ValueError('保证金模式无效')
        return dict(symbol=req.symbol,mode=mode,side=side)

    def strategy_execution(self,req,scope):
        if not req.reference.startswith('CtaStrategy_'):
            return None
        cta=self.main.get_engine('CtaStrategy')
        name=req.reference.removeprefix('CtaStrategy_')
        strategy=getattr(cta,'strategies',{}).get(name)
        if strategy is None:
            raise RuntimeError('策略委托未找到已注册的CTA实例')
        leverage=getattr(strategy,'strategy_leverage',None)
        if leverage is None:
            return None  # Existing templates keep their manual-default semantics.
        if getattr(strategy,'vt_symbol',None)!=req.vt_symbol:
            raise RuntimeError('策略委托合约与注册实例不一致')
        if (scope['mode']!=getattr(strategy,'margin_mode',None)
                or not getattr(strategy,'trading',False)):
            raise RuntimeError('策略保证金范围或托管状态不一致')
        if isinstance(leverage,bool):raise ValueError('策略杠杆不能是布尔值')
        leverage=positive(leverage)
        if not 1<=leverage<=125:raise ValueError('策略模拟杠杆须在1至125之间')
        return dict(owner=req.reference,leverage=leverage)

    def order_price(self,req):
        if req.type!=OrderType.MARKET:return positive(req.price)
        tick=self.paper.ticks.get(req.vt_symbol)
        if not tick or self.book.price(req.symbol) is None:raise RuntimeError('市价委托需要新鲜盘口')
        price=tick.ask_price_1 if req.direction==Direction.LONG else tick.bid_price_1
        contract=self.main.get_contract(req.vt_symbol)
        return positive(price+(1 if req.direction==Direction.LONG else -1)*self.paper.trade_slippage*contract.pricetick)

    def validate_close(self,req,scope,price):
        # Only a verified local reduction can bypass newer opening-size rules.
        from decimal import Decimal
        from .order_sizing import close_quantity,quantity_step
        available=self.book.available_qty(scope['symbol'],scope['mode'],scope['side'])
        close_quantity(available,req.volume,quantity_step(self.main,req.symbol),exact_full=True)
        spec=getattr(self.main.get_gateway('BITGET'),'instrument_specs',{}).get(api(req.symbol),{})
        maximum=Decimal(str(spec.get('maxMarketOrderQty' if req.type==OrderType.MARKET else 'maxOrderQty') or 0))
        if maximum and Decimal(str(req.volume))>maximum:
            raise ValueError('平仓数量超过单笔最大值')
        if req.type!=OrderType.MARKET:
            price_step=Decimal(str(spec.get('priceMultiplier') or 0))
            if price_step and Decimal(str(price))%price_step:
                raise ValueError('限价必须符合合约价格步长')

    def send_order(self,req,route):
        if route!='PAPER':return self.original_send(req,route)
        try:
            with self.lock:
                real=self.main.get_gateway('BITGET')
                if getattr(real,'live_trading_enabled',False):raise RuntimeError('当前为实盘路由，不能提交本地模拟委托')
                if self.accounts.busy or self.accounts.accounting_error:raise RuntimeError('模拟账户正在更新或入账闭锁')
                positive(req.volume)
                if req.type not in {OrderType.LIMIT,OrderType.MARKET,OrderType.STOP}:raise ValueError('模拟撮合暂不支持此委托类型')
                contract=self.main.get_contract(req.vt_symbol)
                if contract is None or contract.size!=1:raise ValueError('找不到有效的USDT合约规格')
                scope=self.scope(req)
                price=self.order_price(req)
                if closing(req.offset):
                    self.validate_close(req,scope,price)
                else:
                    real._validate_order_values(api(req.symbol),req)
                    from .order_sizing import opening_limits
                    from decimal import Decimal
                    limits=opening_limits(self.main,req.symbol,price,req.type==OrderType.MARKET)
                    if not limits['known']:raise RuntimeError('合约规格待同步')
                    qty=Decimal(str(req.volume))
                    if qty<Decimal(limits['minimum']) or qty%Decimal(limits['step']):raise ValueError('数量未满足最小开仓量/名义额或步长')
                    if limits['maximum'] and qty>Decimal(limits['maximum']):raise ValueError('超过单笔最大开仓量')
                self.local.staged=(scope,price,self.strategy_execution(req,scope))
                try:return self.original_send(req,route)
                finally:self.local.staged=None
        except Exception as exc:self.log('模拟委托拒绝：'+str(exc));return ''

    def put_event(self,event_type,data):
        if event_type==EVENT_ORDER and data.gateway_name=='PAPER':
            staged=getattr(self.local,'staged',None)
            if staged:self.book.reserve(data,*staged)
            metadata=self.book.state['orders'].get(data.vt_orderid)
            if metadata:
                data.extra={'paper_scope':{k:metadata[k] for k in ('symbol','mode','side')},'margin_mode':metadata['mode'],'leverage':metadata['leverage'],'strategy_owner':metadata.get('owner','')}
                if data.status in {Status.CANCELLED,Status.REJECTED}:self.book.release(data.vt_orderid,data.status.value)
        elif event_type=='ePaperNewOrder':
            metadata=self.book.state['orders'].get(data.vt_orderid)
            if metadata:data.extra={'paper_scope':{k:metadata[k] for k in ('symbol','mode','side')},'margin_mode':metadata['mode'],'leverage':metadata['leverage'],'strategy_owner':metadata.get('owner','')}
        self.original_put(event_type,data)

    def cross_order(self,order,tick):
        self.mark_tick(tick)
        contract=self.main.get_contract(order.vt_symbol)
        buy=order.direction==Direction.LONG
        price=tick.ask_price_1 if buy else tick.bid_price_1
        if not price or price<=0:return
        if order.type==OrderType.LIMIT and not (order.price>=price if buy else order.price<=price):return
        if order.type==OrderType.STOP and not (price>=order.price if buy else price<=order.price):return
        if order.type!=OrderType.LIMIT:price+=(1 if buy else -1)*self.paper.trade_slippage*contract.pricetick
        metadata=self.book.state['orders'].get(order.vt_orderid)
        if not metadata:self.reject(order,'委托范围记录缺失');return
        committed=False
        try:
            with self.lock:
                if not metadata['close']:
                    risk=self.book.risk();required=price*order.volume*(1/metadata['leverage']+self.ledger.fee_rate)
                    if risk['available'] is None or required>risk['available']+metadata['reserved']+1e-10:raise RuntimeError('成交前保证金不足')
                trade=TradeData(symbol=order.symbol,exchange=order.exchange,orderid=order.orderid,tradeid=order.orderid,
                    gateway_name='PAPER',direction=order.direction,offset=order.offset,price=price,volume=order.volume,datetime=datetime.now().astimezone())
                trade.extra={'paper_scope':{k:metadata[k] for k in ('symbol','mode','side')},'leverage':metadata['leverage'],'strategy_owner':metadata.get('owner','')}
                self.ledger.process_trade(trade)
                committed=True
                order.status=Status.ALLTRADED;order.traded=order.volume
                order.extra={'paper_scope':trade.extra['paper_scope'],'margin_mode':metadata['mode'],'leverage':metadata['leverage'],'strategy_owner':metadata.get('owner','')}
                self.original_put(EVENT_ORDER,copy(order));self.original_put(EVENT_TRADE,trade)
                self.sync_native_positions()
                self.sample()
        except Exception as exc:
            if committed or isinstance(exc,OSError):self.accounts.accounting_error=str(exc)
            if committed:self.log('模拟成交已持久化，后续发布失败，已闭锁：'+str(exc))
            else:self.reject(order,str(exc))

    def reject(self,order,message):
        try:self.book.release(order.vt_orderid,Status.REJECTED.value)
        except OSError as exc:self.accounts.accounting_error=str(exc)
        order.status=Status.REJECTED
        self.original_put(EVENT_ORDER,copy(order));self.log('模拟委托拒绝：'+message)

    def calculate_pnl(self,position):
        positions=[p for p in self.book.state['positions'].values() if p['symbol']==position.symbol]
        values=[self.book.pnl(p) for p in positions]
        position.pnl=sum(values) if all(v is not None for v in values) else 0

    def sync_native_positions(self):
        symbols=set(p['symbol'] for p in self.book.state['positions'].values())
        symbols.update(p.symbol for p in self.paper.positions.values())
        for symbol in symbols:
            vt=symbol+'.GLOBAL'
            p=self.ledger.positions.get(vt,PaperPositionLedger())
            native=PositionData(gateway_name='PAPER',symbol=symbol,exchange=Exchange.GLOBAL,direction=Direction.NET,volume=p.quantity,price=p.average_price)
            self.calculate_pnl(native)
            self.paper.positions[(vt,Direction.NET)]=native
            self.original_put(EVENT_POSITION,copy(native))

    def on_tick(self,event):
        tick=event.data
        if tick.symbol.startswith('BITGET_USDT-FUTURES_') and tick.last_price>0:
            self.mark_tick(tick)
            if not self.accounts.accounting_error:self.check_liquidation()

    def mark_tick(self,tick):
        raw=((getattr(tick,'extra',None) or {}).get('bitget_market',{})).get('mark_price')
        try:price=positive(raw)
        except (ValueError,TypeError):price=positive(tick.last_price)
        self.book.mark(tick.symbol,price)

    def check_liquidation(self):
        """Deterministic local maintenance model, not Bitget risk tiers/ADL."""
        with self.lock:
            positions=list(self.book.state['positions'].values())
            rate=self.book.mmr+self.ledger.fee_rate
            targets=[p for p in positions if p['mode']=='isolated' and self.book.pnl(p) is not None
                and p['margin']+self.book.pnl(p)<=p['qty']*self.book.price(p['symbol'])*rate]
            crosses=[p for p in positions if p['mode']=='crossed']
            if crosses and all(self.book.pnl(p) is not None for p in crosses):
                risk=self.book.risk()
                equity=risk['cash']-sum(p['margin'] for p in positions if p['mode']=='isolated')+sum(self.book.pnl(p) for p in crosses)
                if equity<=sum(p['qty']*self.book.price(p['symbol'])*rate for p in crosses):targets+=crosses
            if not targets:return
            try:
                for p in targets:
                    # Native active closes must be cancelled before consuming
                    # their frozen quantity; cancel all on account risk failure.
                    for group in self.paper.active_orders.values():
                        for identity,active in list(group.items()):
                            self.book.release(active.vt_orderid)
                            active.status=Status.CANCELLED
                            self.original_put(EVENT_ORDER,copy(active));group.pop(identity)
                    identity='LIQ'+uuid4().hex
                    order=OrderData(symbol=p['symbol'],exchange=Exchange.GLOBAL,orderid=identity,gateway_name='PAPER',
                        direction=Direction.SHORT if p['side']=='long' else Direction.LONG,offset=Offset.CLOSE,
                        type=OrderType.MARKET,volume=p['qty'],price=self.book.price(p['symbol']),datetime=datetime.now().astimezone())
                    scope={field:p[field] for field in ('symbol','mode','side')}
                    self.book.reserve(order,scope,order.price)
                    trade=TradeData(symbol=order.symbol,exchange=order.exchange,orderid=identity,tradeid=identity,gateway_name='PAPER',
                        direction=order.direction,offset=Offset.CLOSE,price=order.price,volume=order.volume,datetime=order.datetime)
                    trade.extra={'paper_scope':scope,'forced_liquidation':True,'leverage':p['leverage'],'strategy_owner':''}
                    # The blocked flag and liquidation fill share one atomic save.
                    @transactional
                    def settle(ledger):
                        ledger.margin_state['liquidation_blocked']=True
                        ledger.process_trade(trade)
                    settle(self.ledger)
                    order.status=Status.ALLTRADED;order.traded=order.volume;order.extra={'margin_mode':p['mode']}
                    self.original_put(EVENT_ORDER,order);self.original_put(EVENT_TRADE,trade)
                self.sync_native_positions();self.sample()
                self.log('模拟维持保证金触发强平，按当前标记价结算；账户已禁止新开仓，请停止策略并核对/重置')
            except Exception as exc:
                self.accounts.accounting_error=str(exc)
                self.log('模拟风险结算失败，账户已闭锁：'+str(exc))

    def sample(self):
        risk=self.book.risk()
        if risk['pnl'] is not None:self.ledger.record_equity(risk['pnl'])
        self.accounts.publish()

    def account(self):
        risk=self.book.risk()
        account=self.ledger.account(risk['pnl'] if risk['pnl'] is not None else self.ledger.last_unrealized)
        # Native AccountData permits explicit available, separate from frozen.
        # Unknown/stale risk is represented as unavailable for native consumers.
        account.available=risk['available'] if risk['available'] is not None else 0
        account.extra={'paper_margin':risk}
        return account

    def publish(self):self.main.get_gateway('BITGET').on_account(self.account())

    def preview(self,symbol,mode,price,qty,market=False):
        if market:
            price=self.book.price(symbol)
            if price is None:raise RuntimeError('等待新鲜行情')
        return self.book.preview(symbol,mode,price,qty)


class PaperMarginGateway:
    """Local management UI adapter, never installed as a real exchange gateway."""
    server='PAPER'
    private_state_ready=True
    private_client=SimpleNamespace(simulated=True)
    def __init__(self,service):self.service=service
    @property
    def live_trading_enabled(self):return not getattr(self.service.main.get_gateway('BITGET'),'live_trading_enabled',False)
    @property
    def live_generation(self):return self.service.book.state['revision']
    @property
    def instrument_specs(self):return getattr(self.service.main.get_gateway('BITGET'),'instrument_specs',{})
    @property
    def live_positions(self):
        return {p['id']:SimpleNamespace(symbol=p['native']) for p in self.service.book.positions()}
    @property
    def account_settings(self):
        rows=[]
        symbols=set(p['symbol'] for p in self.service.book.state['positions'].values())
        symbols.update(k.split('|')[0] for k in self.service.book.state['config'])
        for symbol in symbols:
            rows.extend([dict(category='USDT-FUTURES',symbol=api(symbol),marginMode='crossed',leverage=str(self.service.book.leverage(symbol,'crossed','long'))),
                         dict(category='USDT-FUTURES',symbol=api(symbol),marginMode='isolated',longLeverage=str(self.service.book.leverage(symbol,'isolated','long')),shortLeverage=str(self.service.book.leverage(symbol,'isolated','short')))])
        return dict(holdMode='hedge_mode',symbolConfigList=rows)


class PaperMarginManagement:
    running=False
    blocking=False
    clock=staticmethod(time.monotonic)
    def __init__(self,service):
        self.service,self.gateway=service,service.gateway
        self.state={};self.quote=None
    def bind(self,main):pass
    def invalidate_preview(self):self.quote=None
    def fingerprint(self):
        ledger=self.service.ledger
        value=dict(state=ledger.margin_state,cash=ledger.cash_balance,fee=ledger.fee_rate)
        return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
    def guard(self):
        if not self.gateway.live_trading_enabled:raise RuntimeError('请先切换至模拟盘')
        if self.service.accounts.busy or self.service.accounts.pending_fills or self.service.accounts.accounting_error:raise RuntimeError('模拟账户正在更新或入账异常')
    def prepare(self,scope,action,value):
        with self.service.lock,self.service.accounts.command_lock:
            self.guard();value=positive(value)
            symbol='BITGET_USDT-FUTURES_'+scope.symbol
            book=self.service.book
            before=book.leverage(symbol,scope.margin_mode,scope.pos_side) if action=='leverage' else book.state['positions'].get(key(symbol,scope.margin_mode,scope.pos_side),{}).get('margin')
            if before is None:raise RuntimeError('未找到目标独立仓位')
            # Validate by changing a disposable copy; no disk write or optimistic state.
            from .paper_ledger import PaperEquityLedger
            clone=PaperEquityLedger(1);clone.__dict__.update({k:deepcopy(v) for k,v in self.service.ledger.__dict__.items() if k not in {'lock','path'}})
            clone.path=None;test=PaperMarginBook(clone,book.mmr);test.marks=deepcopy(book.marks)
            test.change(symbol,scope.margin_mode,scope.pos_side,action,value)
            expected=value if action=='leverage' else before+value*(1 if action=='add' else -1)
            self.quote=dict(token=uuid4().hex,status='preview',scope=scope.to_dict(),action=action,value=value,
                before=str(before),expected=str(expected),currency='x' if action=='leverage' else 'USDT',environment='PAPER',
                generation=self.gateway.live_generation,created_at=time.monotonic(),fingerprint=self.fingerprint(),
                simulated=True,preview=dict(localEstimate=True,model='PAPER USDT fixed maintenance model'),message=('手动范围按预览调整；已有策略仓位保持自身杠杆' if action=='leverage' and any(strategy_owned(p) and p['symbol']==symbol and p['mode']==scope.margin_mode for p in book.state['positions'].values()) else '本地模拟预览，确认后写入模拟账本'))
            return deepcopy(self.quote)
    def commit(self,token,confirmed=False):
        with self.service.lock,self.service.accounts.command_lock:
            self.guard();quote=self.quote
            if not confirmed or not quote or token!=quote['token']:raise RuntimeError('请先预览并确认')
            if time.monotonic()-quote['created_at']>30 or quote['fingerprint']!=self.fingerprint():self.quote=None;raise RuntimeError('预览已过期或账户状态变化')
            scope=quote['scope']
            self.service.book.change('BITGET_USDT-FUTURES_'+scope['symbol'],scope['margin_mode'],scope['pos_side'],quote['action'],quote['value'])
            # Consume immediately after the atomic commit, including if the
            # following readback/publication fails: add/remove cannot be retried.
            self.quote=None
            ledger=self.service.ledger
            from .paper_ledger import PaperEquityLedger
            try:
                saved=PaperEquityLedger(ledger.initial_balance,path=ledger.path) if ledger.path else ledger
                saved_book=PaperMarginBook(saved,self.service.book.mmr)
                after=saved_book.leverage('BITGET_USDT-FUTURES_'+scope['symbol'],scope['margin_mode'],scope['pos_side']) if quote['action']=='leverage' else saved_book.state['positions'][key('BITGET_USDT-FUTURES_'+scope['symbol'],scope['margin_mode'],scope['pos_side'])]['margin']
                if saved.margin_state!=ledger.margin_state or abs(float(quote['expected'])-after)>1e-8:raise RuntimeError('模拟账本回读不一致')
            except Exception as exc:
                self.service.accounts.accounting_error='模拟配置已保存，回读失败：'+str(exc)
                self.state=dict(quote,status='failed',message=self.service.accounts.accounting_error)
                raise RuntimeError(self.service.accounts.accounting_error) from exc
            result=deepcopy(quote);result.update(status='confirmed',message='模拟账本已保存并回读确认',generation=self.gateway.live_generation)
            self.state=result
            try:self.service.sample()
            except Exception as exc:
                self.service.accounts.accounting_error=str(exc)
                result['message']+='；账户发布失败，已暂停新增委托：'+str(exc)
            return result
    def reconcile(self):return deepcopy(self.state)


def install_paper_margin(main,accounts):
    service=PaperMarginService(main,accounts)
    main.paper_margin_service=service
    return service
