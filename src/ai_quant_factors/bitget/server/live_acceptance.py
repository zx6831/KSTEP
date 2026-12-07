"""Bounded human-operated REAL test ticket; separate from every PAPER/CTA route."""
from decimal import Decimal,InvalidOperation,ROUND_CEILING,ROUND_FLOOR
import json
import hashlib
import secrets
from pathlib import Path
import sqlite3
import threading
import time
import uuid
from urllib.parse import urlsplit

from ..private import BitgetPrivateClient,PrivateRequestRejected
from .real_account import READ_PATHS


class AcceptanceTransport:
    def __init__(self,delegate):self.delegate=delegate
    def request(self,method,url,**kwargs):
        parsed=urlsplit(url);method=method.upper()
        allowed=(method=='GET' and parsed.path in READ_PATHS) or (method=='POST' and parsed.path in {'/api/v3/trade/place-order','/api/v3/trade/cancel-order'})
        if not allowed or parsed.scheme!='https' or parsed.hostname!='api.bitget.com' or parsed.port not in {None,443} or parsed.username or parsed.password:
            raise ValueError('实盘验收通道拒绝该接口')
        result=self.delegate.request(method,url,allow_redirects=False,**kwargs)
        if 300<=result.status_code<400:raise RuntimeError('验收通道拒绝重定向')
        return result
    def close(self):self.delegate.close()


class LiveAcceptance:
    JOURNAL='live_acceptance.sqlite'
    ACTIVE={'submitting','live','new','partially_filled','filled','unknown','cancel_requested','cancel_unknown'}
    def __init__(self,root,client_factory=None):
        self.root=Path(root);self.lock=threading.RLock();self.client=None
        self.db=sqlite3.connect(self.root/self.JOURNAL,check_same_thread=False,isolation_level=None)
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY, document TEXT NOT NULL, phase TEXT NOT NULL)')
        self.db.execute("UPDATE tickets SET document=json_set(document,'$._revision',1) WHERE json_extract(document,'$._revision') IS NULL")
        self.client_factory=client_factory or self._make_client
    def config(self):
        try:data=json.loads((self.root/'live_acceptance.json').read_text())
        except (OSError,ValueError):return dict(enabled=False,max_notional_usdt=10)
        limit=Decimal(str(data.get('max_notional_usdt',10)))
        if not limit.is_finite() or not 0<limit<=10:raise ValueError('验收名义额上限必须在0到10USDT之间')
        return dict(enabled=data.get('enabled') is True,max_notional_usdt=float(limit))
    def _make_client(self):
        from .secret_credentials import load_secret_credentials
        client=BitgetPrivateClient(*load_secret_credentials(self.root/'secret_manager_readonly.json'))
        client.base_url='https://api.bitget.com';client.session=AcceptanceTransport(client.session)
        return client
    def _client(self):
        if self.client is None:self.client=self.client_factory()
        return self.client
    def _guard(self,s,opening=False):
        r=s.get('real_account',{})
        if opening:
            if not self.config()['enabled']:raise ValueError('实盘人工验收未启用')
            if not s.get('market_fresh') or time.time()-s.get('generated_at',0)>5:raise ValueError('公共行情已陈旧')
            if r.get('status') not in {'READY','SYNCING'} or time.time()-r.get('received_at',0)>15:raise ValueError('实盘账户状态未就绪或陈旧')
            if r.get('positions') or r.get('orders'):raise ValueError('实盘已有持仓或委托，本验收仅允许空账户上的单笔限价测试')
        if not r.get('account_id') or r['account_id']=='BITGET_REAL':raise ValueError('未识别真实账户身份')
        return r
    def _get(self,identity,s):
        row=self.db.execute('SELECT document FROM tickets WHERE id=?',(identity,)).fetchone()
        if not row:raise ValueError('验收单不存在，不允许操作其他委托')
        data=json.loads(row[0]);r=self._guard(s)
        if data['account_id']!=r['account_id'] or data['server_id']!=s['server_id'] or data['engine_epoch']!=s['engine_epoch']:
            raise ValueError('账户或运行代次已变化，请人工核对旧验收单')
        return data
    def _save(self,data):
        # Compare-and-swap prevents an older API response from overwriting a
        # concurrent cancellation, fill, or another persisted transition.
        revision=data.get('_revision',0)
        saved=dict(data,_revision=revision+1)
        document=json.dumps(saved,ensure_ascii=False,allow_nan=False)
        if not revision:
            self.db.execute('INSERT INTO tickets VALUES(?,?,?)',(data['quote_id'],document,data['phase']))
        else:
            changed=self.db.execute("UPDATE tickets SET document=?,phase=? WHERE id=? AND COALESCE(json_extract(document,'$._revision'),0)=?",
                (document,data['phase'],data['quote_id'],revision)).rowcount
            if not changed:
                current=self.db.execute('SELECT document FROM tickets WHERE id=?',(data['quote_id'],)).fetchone()
                return json.loads(current[0])
        data.update(saved)
        return data
    def list(self,s):
        r=self._guard(s)
        return [json.loads(row[0]) for row in self.db.execute('SELECT document FROM tickets ORDER BY rowid DESC LIMIT 30') if json.loads(row[0])['account_id']==r['account_id']]
    def _terms(self,s,ticket):
        r=self._guard(s,opening=True);spec=s['instrument_specs'].get('BTCUSDT',{})
        def number(value):
            try:value=Decimal(str(value))
            except InvalidOperation:raise ValueError('价格、数量和合约规格必须为数字') from None
            if not value.is_finite() or value<=0:raise ValueError('价格、数量和合约规格必须为有限正数')
            return value
        bid=number(s['bids'][0]['price']);price_step=number(spec['priceMultiplier']);qty_step=number(spec['quantityMultiplier'])
        price=(number(ticket.get('price') or bid*Decimal('.95'))/price_step).to_integral_value(rounding=ROUND_FLOOR)*price_step
        if not bid*Decimal('.5')<=price<bid*Decimal('.98'):raise ValueError('测试买价须低于买一至少2%，且不低于买一的50%')
        required=max(number(spec['minOrderQty']),number(spec['minOrderAmount'])/price)
        minimum=(required/qty_step).to_integral_value(rounding=ROUND_CEILING)*qty_step
        qty=number(ticket.get('quantity') or minimum)
        if qty<minimum or qty%qty_step:raise ValueError('数量不符合真实合约最小数量、金额或步长')
        value=qty*price
        if value>number(self.config()['max_notional_usdt']) or value>10:raise ValueError('验收单名义金额超过10USDT上限')
        available_value=(r.get('account') or {}).get('available')
        if available_value is None:raise ValueError('实盘未返回可用USDT余额，无法核对验收保证金')
        available=Decimal(str(available_value))
        if not available.is_finite() or available<value*Decimal('1.01'):raise ValueError('实盘统一交易账户可用USDT余额不足；资金账户余额未计入本次验收保证金')
        hold=r.get('settings',{}).get('holdMode')
        if hold not in {'one_way_mode','hedge_mode'}:raise ValueError('无法确认实盘持仓模式，请先核对账户设置')
        payload=dict(category='USDT-FUTURES',symbol='BTCUSDT',side='buy',orderType='limit',timeInForce='post_only',
            qty=format(qty,'f'),price=format(price,'f'),reduceOnly='no',stpMode='cancel_taker')
        if hold=='hedge_mode':payload['posSide']='long'
        return r,payload,value
    def preview(self,s,ticket):
        r,payload,value=self._terms(s,ticket)
        identity=uuid.uuid4().hex;payload['clientOid']='gui_test_'+identity[:24]
        data=dict(quote_id=identity,phase='prepared',server_id=s['server_id'],engine_epoch=s['engine_epoch'],account_id=r['account_id'],
            expires_at=time.time()+30,payload=payload,notional_usdt=float(value),max_notional_usdt=10,
            confirmation_token=secrets.token_urlsafe(32),request_sha256=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest(),
            notice='真实订单可能成交；Post-only不保证未来不成交。请亲自提交并及时核对、撤单。')
        with self.lock:return self._save(data)
    def place(self,identity,s,confirmed=False,confirmation_token=None):
        if confirmed is not True:raise ValueError('需要用户明确确认真实发单')
        with self.lock:
            data=self._get(identity,s)
            if data['phase']!='prepared':return data
            if not isinstance(confirmation_token,str) or not secrets.compare_digest(confirmation_token,data.get('confirmation_token','')):
                raise ValueError('缺少本次预览的一次性确认令牌，请重新预览')
            _,current,_=self._terms(s,dict(price=data['payload']['price'],quantity=data['payload']['qty']))
            if any(data['payload'].get(k)!=v for k,v in current.items()) or ('posSide' in data['payload'])!=('posSide' in current):
                raise ValueError('合约规格或账户持仓模式已变化，请重新预览')
            if Decimal(data['payload']['price'])*Decimal(data['payload']['qty'])>Decimal(str(self.config()['max_notional_usdt'])):
                raise ValueError('验收上限已变化，请重新预览')
            if time.time()>data['expires_at']:raise ValueError('预览已过期，请重新预览')
            if Decimal(data['payload']['price'])>=Decimal(str(s['bids'][0]['price']))*Decimal('.98'):raise ValueError('市价已接近测试价格，请重新预览')
            self.db.execute('BEGIN IMMEDIATE')
            try:
                # Re-read under the cross-process SQLite reservation (both APIs share it).
                data=self._get(identity,s)
                if data['phase']!='prepared':self.db.execute('COMMIT');return data
                active=self.db.execute("SELECT 1 FROM tickets WHERE phase IN ("+','.join('?' for _ in self.ACTIVE)+") OR json_extract(document,'$.has_fill')=1 LIMIT 1",tuple(self.ACTIVE)).fetchone()
                if active:raise ValueError('已有未结束或结果未知的实盘验收单，请先核对原单')
                data['phase']='submitting';self._save(data);self.db.execute('COMMIT')
            except Exception:self.db.execute('ROLLBACK');raise
            try:
                result=self._client().place_order(dict(data['payload']))
                data.update(phase='live',order_id=str(result.get('orderId','')))
                if not data['order_id']:data['phase']='unknown'
            except PrivateRequestRejected:data.update(phase='rejected',error='交易所明确拒绝验收单，请核对交易权限和限价范围')
            except Exception:data.update(phase='unknown',error='发单结果未知，只按原clientOid查询，禁止换号重发')
            return self._save(data)
    def status(self,identity,s):
        with self.lock:
            data=self._get(identity,s)
            if data['phase'] in {'prepared','expired','rejected','filled','cancelled'}:return data
            try:
                order=self._client().get_order_info(client_oid=data['payload']['clientOid'])
                expected_symbol=str(data.get('payload',{}).get('symbol') or 'BTCUSDT').upper()
                if order.get('clientOid')!=data['payload']['clientOid'] or order.get('symbol')!=expected_symbol or order.get('category')!='USDT-FUTURES':raise ValueError('交易所委托归属不匹配')
                phase=order.get('orderStatus')
                if phase not in {'live','new','partially_filled','filled','cancelled'}:raise ValueError('未知交易所委托状态')
                filled=Decimal(str(order.get('cumExecQty','0')))
                if not filled.is_finite() or filled<0:raise ValueError('非法累计成交数量')
                data.update(phase=phase,exchange_order=order,has_fill=data.get('has_fill',False) or filled>0);data.pop('error',None)
            except Exception:data['error']='委托状态暂未核对成功；保留原clientOid，不重复下单'
            return self._save(data)
    def cancel(self,identity,s,confirmed=False):
        if confirmed is not True:raise ValueError('需要用户明确确认撤单')
        with self.lock:
            data=self._get(identity,s)
            if data['phase'] in {'cancelled','filled','rejected','prepared','expired'}:return data
            if data['phase'] in {'unknown','submitting','cancel_unknown','cancel_requested'}:return self.status(identity,s)
            # Claim the cancellation before I/O, across API processes as well.
            data['phase']='cancel_requested';saved=self._save(data)
            if saved is not data:return saved
            try:self._client().cancel_order(client_oid=data['payload']['clientOid'])
            except Exception:data.update(phase='cancel_unknown',error='撤单结果未知，请查询原委托终态');return self._save(data)
            return self.status(identity,s)
    def close(self):
        if self.client:self.client.close()
        self.db.close()
