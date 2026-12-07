"""Home-page manual REAL orders; cloud credentials stay in the API process."""
from decimal import Decimal,InvalidOperation,ROUND_CEILING,ROUND_FLOOR
import json,time,secrets,uuid,hashlib
from .live_acceptance import LiveAcceptance,AcceptanceTransport
from ..gateway import api_symbol
from ..private import PrivateRequestRejected,PrivateWriteCancelled,BitgetPrivateClient
from urllib.parse import urlsplit
from .real_operations import serialized_write,opening_write_allowed


class ManualTransport(AcceptanceTransport):
    def request(self,method,url,**kwargs):
        p=urlsplit(url)
        preview=(method.upper()=='POST' and p.path=='/api/v3/account/max-open-available')
        if not preview:return super().request(method,url,**kwargs)
        if p.scheme!='https' or p.hostname!='api.bitget.com' or p.port not in {None,443} or p.username or p.password:raise ValueError('实盘预览地址无效')
        result=self.delegate.request(method,url,allow_redirects=False,**kwargs)
        if 300<=result.status_code<400:raise RuntimeError('实盘预览拒绝重定向')
        return result


class ManualTrading(LiveAcceptance):
    JOURNAL='manual_orders.sqlite'
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw)
        self._activity_cache={}
        self.db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, account TEXT NOT NULL, document TEXT NOT NULL)')
    def _make_client(self):
        from .secret_credentials import load_secret_credentials
        client=BitgetPrivateClient(*load_secret_credentials(self.root/'secret_manager_readonly.json'))
        client.base_url='https://api.bitget.com';client.session=ManualTransport(client.session)
        return client
    def _save(self,data):
        old=self.db.execute('SELECT phase FROM tickets WHERE id=?',(data['quote_id'],)).fetchone()
        data.setdefault('created_at',time.time());data['updated_at']=time.time()
        result=super()._save(data)
        if result is data and data['phase']!='prepared' and (old is None or old[0]!=data['phase']):
            names=dict(submitting='提交委托',live='委托已受理',new='委托已受理',cancel_requested='请求撤单',cancelled='委托已撤销',
                filled='委托已成交',partially_filled='委托部分成交',rejected='委托被拒绝',unknown='委托结果待核对',cancel_unknown='撤单结果待核对')
            p=data['payload'];event=dict(time=data['updated_at'],level='ERROR' if data['phase'] in {'rejected','unknown','cancel_unknown'} else 'INFO',
                source='BITGET',phase=data['phase'],message=f"{names.get(data['phase'],data['phase'])} · {p.get('symbol')} · {p.get('marginMode')} · {p.get('side')} · {p.get('qty')} @ {p.get('price')} · {data.get('order_id') or p.get('clientOid')}"+((' · '+data['error']) if data.get('error') else ''))
            self.db.execute('INSERT INTO events(account,document) VALUES(?,?)',(data['account_id'],json.dumps(event,ensure_ascii=False)))
        return result
    def activity(self,s):
        r=self._guard(s);account=r['account_id']
        if not self.lock.acquire(blocking=False):return self._activity_cache.get(account,dict(orders=[],logs=[]))
        try:
            result=self._read_activity(s);self._activity_cache[account]=result;return result
        finally:self.lock.release()
    def _read_activity(self,s):
        from .real_account import order_views
        r=self._guard(s)
        with self.lock:
            records=[json.loads(row[0]) for row in self.db.execute("SELECT document FROM tickets WHERE phase!='prepared' AND json_extract(document,'$.account_id')=? ORDER BY rowid DESC LIMIT 200",(r['account_id'],))]
            logs=[json.loads(row[0]) for row in self.db.execute('SELECT document FROM events WHERE account=? ORDER BY id DESC LIMIT 300',(r['account_id'],))]
        orders=[]
        for d in records:
            p=dict(d['payload'],**d.get('exchange_order',{}));p.update(d.get('order_metadata',{}));p.update(orderId=d.get('order_id') or p.get('orderId') or p.get('clientOid'),orderStatus=d['phase'])
            if not p.get('createdTime'):p['createdTime']=str(int(d.get('created_at',d.get('expires_at',30)-30)*1000))
            orders.extend(order_views([p]))
            # Earlier releases did not persist transitions. Report their actual
            # terminal receipt without fabricating an earlier event timeline.
            if not any((d.get('order_id') or d['payload'].get('clientOid')) in l['message'] for l in logs):
                logs.append(dict(time=float(p['createdTime'])/1000,level='INFO',source='BITGET',phase=d['phase'],message='历史委托记录 · '+str(p['orderId'])+' · '+d['phase']))
        return dict(orders=orders,logs=logs)
    def refresh_for_probe(self,s):
        """Authoritative post-leverage reads, never reuse pre-change balances."""
        from .real_account import account_view,position_views,order_views
        from ..private import private_list_rows
        r=self._guard(s);c=self._client()
        expected='REAL_'+hashlib.sha256(c.key.encode()).hexdigest()[:12]
        if r['account_id']!=expected:raise ValueError('实盘客户端账户与测试账户不一致')
        assets=c.get_account_assets();settings=c.get_account_settings()
        ps=[dict(p,category='USDT-FUTURES') for p in private_list_rows(c.get_positions('USDT-FUTURES'),'持仓')]
        os=[dict(o,category='USDT-FUTURES') for o in private_list_rows(c.get_unfilled_orders('USDT-FUTURES'),'委托')]
        return dict(s,real_account=dict(r,account=account_view(assets),settings=settings,positions=position_views(ps),orders=order_views(os),received_at=time.time(),status='READY'))
    def ticket_symbol(self,quote_id):
        with self.lock:
            row=self.db.execute('SELECT document FROM tickets WHERE id=?',(quote_id,)).fetchone()
            if not row:return None
            doc=json.loads(row[0])
            return doc.get('payload',{}).get('symbol') or doc.get('ticket',{}).get('symbol')
    def ticket_for_order(self,order_id,s):
        identity=str(order_id or '').removeprefix('REAL.')
        with self.lock:
            row=self.db.execute("SELECT id FROM tickets WHERE json_extract(document,'$.order_id')=? OR json_extract(document,'$.exchange_order.orderId')=? LIMIT 1",(identity,identity)).fetchone()
            if not row:raise ValueError('委托未在当前终端记录')
            self._get(row[0],s)
            return row[0]
    def config(self):
        try:data=json.loads((self.root/'manual_trading.json').read_text())
        except (OSError,ValueError):return dict(enabled=False,max_notional_usdt=None)
        # The user removed the manual terminal's old acceptance-only cap.
        # Independent diagnostic strategies retain their own configured bounds.
        return dict(enabled=data.get('enabled') is True,max_notional_usdt=None)
    def _resolve_symbol(self,s,ticket):
        r=self._guard(s)
        if ticket.get('operation')=='close' and ticket.get('positionId'):
            p=next((p for p in r.get('positions',[]) if p.get('id')==ticket.get('positionId')),None)
            if p and p.get('symbol'):
                pos_sym=api_symbol(p['symbol'])
                if ticket.get('symbol') and api_symbol(ticket['symbol'])!=pos_sym:
                    raise ValueError('平仓合约与仓位不匹配')
                sym=pos_sym
            else:
                sym=api_symbol(ticket.get('symbol') or s.get('symbol') or 'BTCUSDT')
        else:
            sym=api_symbol(ticket.get('symbol') or s.get('symbol') or 'BTCUSDT')
        if sym not in s.get('instrument_specs',{}):
            raise ValueError(f'合约 {sym} 规格尚未就绪')
        return sym
    def _snapshot_book(self,s,sym):
        snap_sym=api_symbol(s.get('symbol') or 'BTCUSDT')
        if snap_sym==sym:
            return s.get('asks',[]),s.get('bids',[])
        ticker=(s.get('tickers') or {}).get(sym)
        if isinstance(ticker,dict):
            if ticker.get('fresh') is not True:
                raise ValueError(f'{sym} 行情已陈旧或快照币种不匹配')
            asks=ticker.get('asks') or ([dict(price=ticker['ask_price_1'])] if ticker.get('ask_price_1') else [])
            bids=ticker.get('bids') or ([dict(price=ticker['bid_price_1'])] if ticker.get('bid_price_1') else [])
            if asks or bids:return asks,bids
        raise ValueError('当前快照币种与下单合约不匹配，请先切换合约')
    def _symbol_fresh(self,s,sym):
        snap_sym=api_symbol(s.get('symbol') or 'BTCUSDT')
        if snap_sym==sym:
            return bool(s.get('market_fresh'))
        ticker=(s.get('tickers') or {}).get(sym)
        return isinstance(ticker,dict) and ticker.get('fresh') is True
    def _guard(self,s,opening=False):
        r=super()._guard(s)
        if opening:
            if not self.config()['enabled']:raise ValueError('实盘下单未启用')
            if not s.get('market_fresh') or not 0<=time.time()-s.get('generated_at',0)<5:raise ValueError('行情已陈旧')
            if r.get('status') not in {'READY','SYNCING'} or not 0<=time.time()-r.get('received_at',0)<15:raise ValueError('账户已陈旧')
            if r.get('settings',{}).get('holdMode') not in {'hedge_mode','one_way_mode'}:raise ValueError('持仓模式未就绪')
        return r
    @staticmethod
    def number(value,zero=False):
        try:n=Decimal(str(value))
        except InvalidOperation:raise ValueError('价格或数量无效') from None
        if not n.is_finite() or n<0 or (not zero and n==0):raise ValueError('价格或数量无效')
        return n
    def _terms(self,s,ticket,estimate=None):
        r=self._guard(s,opening=True);sym=self._resolve_symbol(s,ticket);spec=s['instrument_specs'][sym]
        if ticket.get('type','limit') not in {'limit','market'} or ticket.get('mode','crossed') not in {'crossed','isolated'}:raise ValueError('委托类型无效')
        side=ticket.get('side');operation=ticket.get('operation','open')
        if side not in {'long','short'} or operation not in {'open','close'}:raise ValueError('请选择开仓或平仓方向')
        position=self._close_position(r,ticket,sym) if operation=='close' else None
        kind=ticket.get('type','limit')
        qty=self.number(ticket.get('quantity'))
        step=self.number(spec['quantityMultiplier']);price_step=self.number(spec['priceMultiplier'])
        buy=(side=='short') if operation=='close' else side=='long'
        asks,bids=self._snapshot_book(s,sym)
        book_side=asks if buy else bids
        if not book_side:raise ValueError('盘口报价待同步')
        reference=self.number(book_side[0]['price'])
        price=reference if kind=='market' else self.number(ticket.get('price'))
        minimum=self.number(spec['minOrderQty']) if operation=='close' else max(self.number(spec['minOrderQty']),self.number(spec['minOrderAmount'])/price)
        if qty<minimum or qty%step or (kind=='limit' and price%price_step):raise ValueError('数量或价格不符合合约规格')
        maximum=spec.get('maxMarketOrderQty' if kind=='market' else 'maxOrderQty')
        if maximum not in (None,'') and qty>self.number(maximum):raise ValueError('数量超过交易所单笔数量上限')
        notional=qty*max(price,reference) if kind=='market' else qty*price
        if operation=='close':
            if qty>self.number(position.get('available'),zero=True):raise ValueError('数量超过当前可平仓位')
        payload=dict(category='USDT-FUTURES',symbol=sym,side='buy' if buy else 'sell',orderType=kind,
            qty=format(qty,'f'),marginMode=ticket.get('mode','crossed'),stpMode='cancel_taker')
        if kind=='limit':
            tif=ticket.get('time_in_force','gtc')
            if tif not in {'gtc','post_only'}:raise ValueError('委托有效类型无效')
            payload.update(price=format(price,'f'),timeInForce=tif)
        if r['settings']['holdMode']=='hedge_mode':payload['posSide']=side
        else:payload['reduceOnly']='yes' if operation=='close' else 'no'
        if operation=='close':
            return r,payload,notional,dict(cost=Decimal(0),available=self.number(position['available'],zero=True),maximum=self.number(position['available'],zero=True))
        estimate=estimate if estimate is not None else self._estimate(dict(ticket,symbol=sym,price=str(price)),qty)
        available=(r.get('account') or {}).get('available')
        if available is None:raise ValueError('统一交易账户USDT可用余额未知')
        budget=min(self.number(available,zero=True),estimate['available'])
        if ticket.get('percentage') is not None:
            percentage=self.number(ticket['percentage'],zero=True)
            if percentage>100:raise ValueError('比例必须在0至100之间')
            budget*=percentage/100
        if estimate['cost']>budget:raise ValueError('开仓成本超过当前可用保证金')
        if qty>estimate['maximum']:raise ValueError('数量超过交易所最大可开 '+format(estimate['maximum'],'f')+' '+sym.removesuffix('USDT'))
        return r,payload,notional,estimate
    def _close_position(self,r,ticket,sym):
        p=next((p for p in r.get('positions',[]) if p.get('id')==ticket.get('positionId')),None)
        if not p or api_symbol(p.get('symbol') or '')!=sym or p.get('category')!='USDT-FUTURES' or p.get('mode')!=ticket.get('mode') or p.get('side')!=ticket.get('side'):
            raise ValueError('平仓仓位、模式或方向已变化，请重新选择')
        if self.number(p.get('available'),zero=True)<=0:raise ValueError('暂无可平仓位')
        if r.get('settings',{}).get('holdMode')=='one_way_mode' and any(o.get('active') and o.get('close') and api_symbol(o.get('symbol') or '')==sym and o.get('mode')==p['mode'] for o in r.get('orders',[]) if o.get('symbol')):
            raise ValueError('该仓位已有平仓委托，请先核对或撤销原委托')
        return p
    def _fresh_close_state(self,s):
        from .real_account import position_views,order_views
        from ..private import private_list_rows
        c=self._client();r=self._guard(s,opening=True)
        settings=c.get_account_settings()
        if r.get('settings',{}).get('uid') is not None and settings.get('uid')!=r['settings']['uid']:raise ValueError('账户身份已变化，请重新连接')
        positions=position_views([dict(p,category='USDT-FUTURES') for p in private_list_rows(c.get_positions('USDT-FUTURES'),'持仓')])
        orders=order_views([dict(o,category='USDT-FUTURES') for o in private_list_rows(c.get_unfilled_orders('USDT-FUTURES'),'委托')])
        return dict(s,real_account=dict(r,settings=settings,positions=positions,orders=orders))
    def _close_form(self,s,ticket):
        r=self._guard(s);sym=self._resolve_symbol(s,ticket);spec=s['instrument_specs'][sym];step=self.number(spec['quantityMultiplier']);errors={};quotes={}
        p=next((p for p in r.get('positions',[]) if p.get('id')==ticket.get('positionId')),None)
        side=p.get('side') if p else ticket.get('side','long');ticket=dict(ticket,symbol=sym,side=side)
        _,bids=self._snapshot_book(s,sym)
        qty=ticket.get('quantity') or '';price=ticket.get('price') or (str(bids[0]['price']) if bids else '')
        try:
            p=self._close_position(r,ticket,sym)
            if ticket.get('percentage') is not None:
                ratio=self.number(ticket['percentage'],zero=True)
                if ratio>100:raise ValueError('比例必须在0至100之间')
                qty=format((self.number(p['available'],zero=True)*ratio/100/step).to_integral_value(rounding=ROUND_FLOOR)*step,'f')
            if qty:quotes[side]=self.preview(s,dict(ticket,quantity=qty,price=price))
        except ValueError as exc:errors[side]=str(exc)
        maximum=p.get('available') if p else 0
        limits=dict(known=p is not None,minimum=float(step),maximum=maximum,step=str(step),priceStep=spec['priceMultiplier'],minNotional=0)
        return dict(form=dict(symbol=sym,mode=ticket.get('mode','crossed'),operation='close',type=ticket.get('type','limit'),price=price,quantity=qty,
            closePosition=ticket.get('positionId'),quantityStep=str(step),buyLimits=limits,sellLimits=limits,
            leverage=(str(p['leverage'])+'×') if p and p.get('leverage') is not None else '未设置',costBuy=None,costSell=None,
            maxBuy=maximum,maxSell=maximum,enabled=bool(self.config()['enabled'] and self._symbol_fresh(s,sym)),pending=False,
            buyEnabled='long' in quotes,sellEnabled='short' in quotes,previewError=next(iter(errors.values()),''),sideErrors=errors),quotes=quotes,errors=errors)
    def _estimate(self,ticket,qty):
        side=ticket.get('side','long');buy=side=='long';sym=api_symbol(ticket.get('symbol') or 'BTCUSDT')
        try:
            payload=dict(category='USDT-FUTURES',symbol=sym,orderType=ticket.get('type','limit'),
                side='buy' if buy else 'sell',size=str(qty),marginMode=ticket.get('mode','crossed'))
            if payload['orderType']=='limit':payload['price']=str(ticket['price'])
            row=self._client().get_max_open_available(payload)
        except PrivateRequestRejected as exc:raise ValueError(str(exc)) from None
        except Exception:raise ValueError('交易所开仓成本暂未核对成功') from None
        if not isinstance(row,dict):raise ValueError('实盘开仓预估响应无效')
        return dict(available=self.number(row.get('available'),zero=True),cost=self.number(row.get('buyOpenCost' if buy else 'sellOpenCost')),
            maximum=self.number(row.get('maxBuyOpen' if buy else 'maxSellOpen'),zero=True))
    def form(self,s,ticket):
        if ticket.get('operation')=='close':return self._close_form(s,ticket)
        r=self._guard(s);sym=self._resolve_symbol(s,ticket);spec=s['instrument_specs'][sym]
        kind=ticket.get('type','limit');qty=ticket.get('quantity') or '';quotes={};errors={}
        asks,bids=self._snapshot_book(s,sym)
        price=str((asks or [{}])[0].get('price','')) if kind=='market' else ticket.get('price') or str((bids or [{}])[0].get('price',''))
        step=self.number(spec['quantityMultiplier']);reference=self.number(price)
        minimum=(max(self.number(spec['minOrderQty']),self.number(spec['minOrderAmount'])/reference)/step).to_integral_value(rounding=ROUND_CEILING)*step
        ticket=dict(ticket,symbol=sym,price=price);estimates={};maximums={};costs={}
        for side in ('long','short'):
            try:
                estimate=self._estimate(dict(ticket,side=side),self.number(qty) if qty else minimum)
                estimates[side]=estimate;maximums[side]=float((estimate['maximum']/step).to_integral_value(rounding=ROUND_FLOOR)*step)
                costs[side]=float(estimate['cost']) if qty else None
            except Exception as exc:errors[side]=str(exc) if isinstance(exc,ValueError) else '交易所开仓预估暂不可用'
        percentage=ticket.get('percentage')
        if percentage is not None:
            ratio=self.number(percentage,zero=True)
            if ratio>100:raise ValueError('比例必须在0至100之间')
            side=ticket.get('sizeSide','long');estimate=estimates.get(side)
            if estimate is not None:
                available=(r.get('account') or {}).get('available')
                if available is None:raise ValueError('可用保证金未知')
                budget=min(estimate['available'],self.number(available,zero=True))*ratio/100
                probe=self.number(qty) if qty else minimum
                target=min(estimate['maximum'],budget*probe/estimate['cost']) if estimate['cost']>0 else Decimal(0)
                qty=format((target/step).to_integral_value(rounding=ROUND_FLOOR)*step,'f')
                ticket=dict(ticket,quantity=qty)
                estimates={}
        ready=r.get('status') in {'READY','SYNCING'} and time.time()-r.get('received_at',0)<15 and self._symbol_fresh(s,sym)
        if qty:
            for side in ('long','short'):
                try:
                    est=estimates.get(side) or self._estimate(dict(ticket,side=side),self.number(qty))
                    costs[side]=float(est['cost'])
                    quotes[side]=self.preview(s,dict(ticket,side=side),estimate=est)
                except ValueError as exc:errors[side]=str(exc)
        from ..leverage_presentation import leverage_form
        leverages=leverage_form(r.get('settings',{}),sym,ticket.get('mode','crossed'),r.get('positions',[]))
        limits=lambda side:dict(known=side in estimates or side in maximums,minimum=float(minimum),maximum=maximums.get(side),step=str(step),priceStep=spec['priceMultiplier'],minNotional=spec['minOrderAmount'])
        return dict(form=dict(symbol=sym,mode=ticket.get('mode','crossed'),operation=ticket.get('operation','open'),type=kind,price=price,quantity=str(qty),
            closePosition=ticket.get('positionId'),quantityStep=str(step),buyLimits=limits('long'),sellLimits=limits('short'),
            **leverages,costBuy=costs.get('long'),costSell=costs.get('short'),
            maxBuy=maximums.get('long'),maxSell=maximums.get('short'),enabled=bool(ready),pending=False,
            buyEnabled='long' in quotes,sellEnabled='short' in quotes,sideErrors=errors,previewError='；'.join(('开多：' if side=='long' else '开空：')+error for side,error in errors.items())),quotes=quotes,errors=errors)
    def preview(self,s,ticket,estimate=None):
        r,payload,value,estimate=self._terms(s,ticket,estimate);identity=uuid.uuid4().hex;payload['clientOid']='manual_'+identity[:24]
        sym=payload['symbol'];ticket=dict(ticket,symbol=sym)
        from ..leverage_presentation import leverage_form
        leverages=leverage_form(r.get('settings',{}),sym,ticket.get('mode','crossed'),r.get('positions',[]))
        leverage=leverages['leverageLong' if ticket.get('side')=='long' else 'leverageShort']
        metadata=dict(leverage=leverage,marginCoin='USDT',orderType=payload['orderType'],positionSide=ticket['side'],close=ticket.get('operation')=='close')
        data=dict(quote_id=identity,phase='prepared',server_id=s['server_id'],engine_epoch=s['engine_epoch'],account_id=r['account_id'],order_metadata=metadata,
            expires_at=time.time()+30,payload=payload,ticket=ticket,notional_usdt=float(value),confirmation_token=secrets.token_urlsafe(32),
            strategy_name=ticket.get('strategy_owner'),opening_estimate={k:format(v,'f') for k,v in estimate.items()},request_sha256=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest())
        with self.lock:return self._save(data)
    @serialized_write
    def place(self,identity,s,confirmed=False,confirmation_token=None):
        if confirmed is not True:raise ValueError('缺少下单确认')
        with self.lock:
            data=self._get(identity,s)
            if data['phase']!='prepared':return data
            if not isinstance(confirmation_token,str) or not secrets.compare_digest(confirmation_token,data['confirmation_token']):raise ValueError('预览已失效')
            if data['ticket'].get('operation')=='close':s=self._fresh_close_state(s)
            _,payload,_,estimate=self._terms(s,data['ticket'])
            data['submission_estimate']={k:format(v,'f') for k,v in estimate.items()}
            if time.time()>data['expires_at'] or {k:v for k,v in data['payload'].items() if k!='clientOid'}!=payload:raise ValueError('订单上下文已变化，请重新预览')
            if data['ticket'].get('operation')=='close':
                pending=self.db.execute("SELECT id FROM tickets WHERE phase IN ('live','new','partially_filled','cancel_requested','cancel_unknown') AND json_extract(document,'$.ticket.positionId')=? AND json_extract(document,'$.account_id')=? LIMIT 1",(data['ticket']['positionId'],data['account_id'])).fetchone()
                if pending:
                    previous=self.status(pending[0],s)
                    if previous['phase'] not in {'cancelled','filled','rejected','expired'}:raise ValueError('此仓位已有未结束平仓委托，请先核对或撤销原委托')
            self.db.execute('BEGIN IMMEDIATE')
            try:
                data=self._get(identity,s)
                if data['phase']!='prepared':self.db.execute('COMMIT');return data
                data['submission_estimate']={k:format(v,'f') for k,v in estimate.items()}
                if self.db.execute("SELECT 1 FROM tickets WHERE phase IN ('submitting','unknown') LIMIT 1").fetchone():raise ValueError('上一笔委托结果尚未确认')
                data['phase']='submitting';self._save(data);self.db.execute('COMMIT')
            except Exception:self.db.execute('ROLLBACK');raise
            if not opening_write_allowed():
                data.update(phase='expired',error='停止信号在发送前到达，本委托未提交')
                return self._save(data)
            try:
                result=self._client().place_order(dict(data['payload']));data.update(phase='live',order_id=str(result.get('orderId') or ''))
                if not data['order_id']:data['phase']='unknown'
            except PrivateWriteCancelled as exc:data.update(phase='expired',error=str(exc))
            except PrivateRequestRejected as exc:data.update(phase='rejected',error=str(exc))
            except Exception:data.update(phase='unknown',error='委托结果未知，请查询原委托')
            return self._save(data)

    @serialized_write
    def cancel(self,*args,**kwargs):return super().cancel(*args,**kwargs)
