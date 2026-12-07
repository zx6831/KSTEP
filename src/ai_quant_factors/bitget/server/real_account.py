"""Explicitly enabled REAL account view. This transport cannot issue a write."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import threading
import time
import hashlib
import sqlite3
from urllib.parse import urlsplit

from ..private import BitgetPrivateClient, fill_account_amounts, is_closing_trade_side, parse_actual_account, private_list_rows
from ..margin import optional_number
from ..real_accounting import decimal_amount
from ..position_data import REAL_POSITION_MAX_AGE, exchange_position_fields, real_position_valid_until

# Captured before the PAPER runtime installs its process-wide constructor trap.
_INITIALIZE = BitgetPrivateClient.__init__
_REQUEST = BitgetPrivateClient.request
READ_PATHS = frozenset({
    '/api/v3/account/assets','/api/v3/account/funding-assets','/api/v3/account/info','/api/v3/account/settings',
    '/api/v3/position/current-position','/api/v3/position/history-position','/api/v3/trade/unfilled-orders',
    '/api/v3/trade/fills','/api/v3/trade/order-info','/api/v3/trade/history-orders',
    '/api/v3/account/financial-records',
})
FUTURES_CATEGORIES=('USDT-FUTURES','USDC-FUTURES','COIN-FUTURES')
FINANCIAL_CATEGORIES=('SPOT','MARGIN','USDT-FUTURES','COIN-FUTURES','USDC-FUTURES','OTHER')
CASH_CHANGE_EPS=Decimal('0.000001')
CASH_RECONCILE_TOLERANCE=Decimal('0.01')
CASH_RECONCILE_TIMEOUT_S=20.0
CASH_RECONCILE_RETRY_S=3.0


def usdt_cash_flow_total(rows):
    total=Decimal(0)
    for row in rows if isinstance(rows,(list,tuple)) else ():
        if not isinstance(row,dict) or row.get('coin')!='USDT':
            continue
        amount=decimal_amount(row.get('amount'))
        if amount is not None:
            total+=amount
    return total


def reconcile_cash_flow_state(current_cash,cash_flows,cash_flow_status,*,
                              last_cash,last_flow_sum,reconciling,deadline,now_mono):
    """Verify whether observed USDT cash changes match fetched financial records."""
    if current_cash is None:
        return last_cash,last_flow_sum,reconciling,deadline,None
    if cash_flow_status!='READY':
        changed=last_cash is not None and abs(current_cash-last_cash)>CASH_CHANGE_EPS
        if changed or reconciling:
            next_deadline=deadline if reconciling else now_mono+CASH_RECONCILE_TIMEOUT_S
            if now_mono<next_deadline:
                return last_cash,last_flow_sum,True,next_deadline,CASH_RECONCILE_RETRY_S
            return current_cash,last_flow_sum,False,0.0,None
        return last_cash,last_flow_sum,False,0.0,None
    flow_sum=usdt_cash_flow_total(cash_flows)
    if last_cash is None:
        return current_cash,flow_sum,False,0.0,None
    changed=abs(current_cash-last_cash)>CASH_CHANGE_EPS
    if not changed and not reconciling:
        return last_cash,last_flow_sum,False,0.0,None
    if abs((current_cash-last_cash)-(flow_sum-last_flow_sum))<=CASH_RECONCILE_TOLERANCE:
        return current_cash,flow_sum,False,0.0,None
    next_deadline=deadline if reconciling else now_mono+CASH_RECONCILE_TIMEOUT_S
    if now_mono<next_deadline:
        return last_cash,last_flow_sum,True,next_deadline,CASH_RECONCILE_RETRY_S
    return current_cash,flow_sum,False,0.0,None


def account_view(data):
    account=parse_actual_account(data);usdt=account.coin_asset('USDT')
    # This endpoint explicitly omits zero-balance coins. A missing assets field
    # or a missing available within an existing coin remains unknown.
    omitted=usdt is None and isinstance(data.get('assets'),list)
    return dict(equity=account.equity,available=usdt.available if usdt else 0.0 if omitted else None,
        cash=usdt.balance if usdt else 0.0 if omitted else None,pnl=account.unrealized_pnl,
        pnl_usdt=account.usdt_unrealized_pnl,
        used=account.initial_margin,reserved=None,maintenance=account.maintenance_margin,
        effective=account.effective_equity,marginEnabled=True,currency='USD',
        display_equity=optional_number(data.get('usdtEquity')),equity_raw=account.usdt_equity_raw,
        unrealized_usdt_raw=account.usdt_unrealized_pnl_raw,display_currency='USDT',
        available_source='coin_available' if usdt and usdt.available is not None else 'omitted_zero_balance' if omitted else 'unknown')


def position_views(positions):
    result = []
    for row in positions:
        fields = exchange_position_fields(row)
        if not fields["qty"]:
            continue
        category = row.get("category", "USDT-FUTURES")
        symbol = row.get("symbol")
        side = row.get("posSide") or "net"
        if category not in FUTURES_CATEGORIES or not isinstance(symbol, str) or not symbol:
            raise ValueError("持仓身份无效")
        identity = "|".join(("REAL", category, symbol, str(fields["mode"]), side))
        result.append(dict(fields, id=identity, category=category, symbol=symbol,
                           native=f"BITGET_{category}_{symbol}", owner="REAL"))
    return result


def financial_record_rows(client, start_ms, end_ms):
    """Fetch a bounded UTA financial-record window using its read-only cursor API."""
    rows={}
    window_start=start_ms
    while window_start<end_ms:
        window_end=min(window_start+30*24*60*60*1000,end_ms)
        for category in FINANCIAL_CATEGORIES:
            cursor=None
            seen_cursors=set()
            while True:
                payload=client.get_financial_records(category,window_start,window_end,cursor)
                page=private_list_rows(payload,'财务流水')
                for row in page:
                    identity=row.get('id')
                    coin=row.get('coin')
                    stamp=row.get('ts')
                    amount=row.get('amount')
                    if not all(isinstance(value,str) and value for value in (identity,coin,str(stamp or ''),str(amount or ''))):
                        raise ValueError('财务流水缺少唯一编号、币种、时间或金额')
                    key=(category,identity)
                    normalized=dict(id=identity,category=category,coin=coin,type=row.get('type'),
                                    amount=str(amount),fee=str(row.get('fee')) if row.get('fee') is not None else None,
                                    ts=str(stamp),symbol=row.get('symbol'))
                    if key in rows and rows[key]!=normalized:
                        raise ValueError('财务流水编号重复但内容不一致')
                    rows[key]=normalized
                next_cursor=payload.get('cursor')
                if not next_cursor:
                    break
                next_cursor=str(next_cursor)
                if next_cursor in seen_cursors:
                    raise ValueError('财务流水游标重复，未完成历史读取')
                seen_cursors.add(next_cursor)
                cursor=next_cursor
        window_start=window_end
    return sorted(rows.values(),key=lambda row:(int(row['ts']),row['category'],row['id']))


def position_history_rows(client, start_ms, end_ms):
    """Fetch UTA closed positions over bounded 30-day windows (API retains 90 days)."""
    if start_ms >= end_ms:
        raise ValueError('历史仓位时间范围无效')
    rows={}
    window_start=start_ms
    while window_start<end_ms:
        window_end=min(window_start+30*24*60*60*1000,end_ms)
        for category in FUTURES_CATEGORIES:
            cursor=None
            seen_cursors=set()
            while True:
                payload=client.get_position_history(category,window_start,window_end,cursor)
                page=private_list_rows(payload,'历史仓位')
                for row in page:
                    identity=row.get('positionId')
                    coin=row.get('marginCoin')
                    updated=row.get('updatedTime')
                    if not isinstance(identity,str) or not identity or not isinstance(coin,str) or not coin:
                        raise ValueError('历史仓位缺少唯一编号或保证金币种')
                    try:
                        updated_ms=int(updated)
                    except (TypeError,ValueError):
                        raise ValueError('历史仓位更新时间无效') from None
                    if not window_start<=updated_ms<=window_end:
                        raise ValueError('历史仓位返回时间超出查询范围')
                    normalized=dict(row,category=category,positionId=identity,marginCoin=coin,
                                    updatedTime=str(updated_ms))
                    key=(category,identity)
                    if key in rows and rows[key]!=normalized:
                        raise ValueError('历史仓位编号重复但内容不一致')
                    rows[key]=normalized
                next_cursor=payload.get('cursor')
                if not next_cursor:
                    break
                next_cursor=str(next_cursor)
                if next_cursor in seen_cursors:
                    raise ValueError('历史仓位游标重复，未完成读取')
                seen_cursors.add(next_cursor)
                cursor=next_cursor
        window_start=window_end
    return sorted(rows.values(),key=lambda row:(int(row['updatedTime']),row['category'],row['positionId']))


def fill_history_rows(client, start_ms, end_ms):
    """Fetch every USDT futures fill in a bounded 90-day range using cursor pages."""
    if start_ms >= end_ms:
        raise ValueError('成交历史时间范围无效')
    rows = {}
    window_start = start_ms
    while window_start < end_ms:
        window_end = min(window_start + 30 * 24 * 60 * 60 * 1000, end_ms)
        cursor = None
        seen_cursors = set()
        while True:
            payload = client.get_fills('USDT-FUTURES', window_start, window_end, cursor)
            page = private_list_rows(payload, '成交历史')
            for row in page:
                identity = row.get('execId')
                stamp = row.get('createdTime') or row.get('updatedTime')
                if not isinstance(identity, str) or not identity:
                    raise ValueError('成交记录缺少唯一成交编号')
                try:
                    timestamp = int(stamp)
                except (TypeError, ValueError):
                    raise ValueError('成交记录时间无效') from None
                if not window_start <= timestamp <= window_end:
                    raise ValueError('成交记录时间超出查询范围')
                normalized = dict(row, category='USDT-FUTURES', createdTime=str(timestamp))
                if identity in rows and rows[identity] != normalized:
                    raise ValueError('成交编号重复但内容不一致')
                rows[identity] = normalized
            next_cursor = payload.get('cursor')
            if not next_cursor:
                break
            next_cursor = str(next_cursor)
            if next_cursor in seen_cursors:
                raise ValueError('成交历史游标重复，未完成读取')
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        window_start = window_end
    return sorted(rows.values(), key=lambda row: (int(row['createdTime']), row['execId']))


FUNDING_RECORD_SIGNS = {
    'CONTRACT_MAIN_SETTLE_FEE_USER_IN': 1,
    'CONTRACT_MAIN_SETTLE_FEE_USER_OUT': -1,
    'MARGIN_SETTLE_FEE_USER_IN': 1,
    'MARGIN_SETTLE_FEE_USER_OUT': -1,
    'FIXED_SETTLE_FEE_USER_IN': 1,
    'FIXED_SETTLE_FEE_USER_OUT': -1,
}


def daily_trade_metrics(fills, financial_records, *, coverage_start_ms, end_ms,
                        fills_complete, funding_complete):
    """Aggregate USDT futures executions and funding settlements by UTC+8 day."""
    if coverage_start_ms is None or coverage_start_ms >= end_ms:
        return {}
    tz = timezone(timedelta(hours=8))
    first = datetime.fromtimestamp(coverage_start_ms / 1000, timezone.utc).astimezone(tz).date()
    midnight = datetime.combine(first, datetime.min.time(), tzinfo=tz)
    if coverage_start_ms > int(midnight.timestamp() * 1000):
        first += timedelta(days=1)
    last = datetime.fromtimestamp(end_ms / 1000, timezone.utc).astimezone(tz).date()
    if first > last:
        return {}
    daily = {}
    day = first
    while day <= last:
        key = day.isoformat()
        daily[key] = dict(realized=Decimal(0), fees=Decimal(0), trades=0, turnover=Decimal(0),
                          funding_fee=Decimal(0), _realized_complete=bool(fills_complete),
                          _fees_complete=bool(fills_complete), _turnover_complete=bool(fills_complete),
                          _funding_complete=bool(funding_complete))
        day += timedelta(days=1)

    seen_fills = {}
    for fill in fills if isinstance(fills, (list, tuple)) else ():
        if not isinstance(fill, dict):
            continue
        if fill.get('category') not in (None, 'USDT-FUTURES'):
            continue
        identity = fill.get('execId')
        if not isinstance(identity, str) or not identity:
            continue
        if identity in seen_fills:
            if seen_fills[identity] != fill:
                continue
            continue
        seen_fills[identity] = fill
        try:
            stamp = int(fill.get('createdTime') or fill.get('execTime') or fill.get('updatedTime'))
        except (TypeError, ValueError):
            continue
        if not coverage_start_ms <= stamp <= end_ms:
            continue
        key = datetime.fromtimestamp(stamp / 1000, timezone.utc).astimezone(tz).date().isoformat()
        item = daily.get(key)
        if item is None:
            continue
        item['trades'] += 1
        is_close = is_closing_trade_side(fill.get('tradeSide'))
        if is_close:
            realized = decimal_amount(fill.get('execPnl'))
            if realized is None:
                item['_realized_complete'] = False
            else:
                item['realized'] += realized
        turnover = decimal_amount(fill.get('execValue'))
        if turnover is None:
            item['_turnover_complete'] = False
        else:
            item['turnover'] += abs(turnover)
        details = fill.get('feeDetail')
        if not isinstance(details, list):
            item['_fees_complete'] = False
            continue
        for detail in details:
            if not isinstance(detail, dict) or detail.get('feeCoin') != 'USDT':
                item['_fees_complete'] = False
                continue
            fee = decimal_amount(detail.get('fee'))
            if fee is None:
                item['_fees_complete'] = False
            else:
                # Bitget: positive fee is charged; negative fee is a rebate.
                item['fees'] += fee

    seen_flows = set()
    for record in financial_records if isinstance(financial_records, (list, tuple)) else ():
        if not isinstance(record, dict):
            continue
        kind = record.get('type')
        sign = FUNDING_RECORD_SIGNS.get(kind)
        if sign is None or record.get('category') != 'USDT-FUTURES':
            continue
        try:
            stamp = int(record.get('ts'))
        except (TypeError, ValueError):
            continue
        if not coverage_start_ms <= stamp <= end_ms:
            continue
        key = (record.get('category'), record.get('id'))
        if key in seen_flows:
            continue
        seen_flows.add(key)
        day_key = datetime.fromtimestamp(stamp / 1000, timezone.utc).astimezone(tz).date().isoformat()
        item = daily.get(day_key)
        if item is None:
            continue
        amount = decimal_amount(record.get('amount'))
        if record.get('coin') != 'USDT' or amount is None:
            item['_funding_complete'] = False
        else:
            item['funding_fee'] += abs(amount) * sign

    result = {}
    for key, item in daily.items():
        realized = item['realized'] if item['_realized_complete'] else None
        fees = item['fees'] if item['_fees_complete'] else None
        turnover = item['turnover'] if item['_turnover_complete'] else None
        funding = item['funding_fee'] if item['_funding_complete'] else None
        settled = realized - fees + funding if None not in (realized, fees, funding) else None
        result[key] = dict(realized=float(realized) if realized is not None else None,
                           fees=float(fees) if fees is not None else None, trades=item['trades'],
                           turnover=float(turnover) if turnover is not None else None,
                           funding_fee=float(funding) if funding is not None else None,
                           daily_settled_change=float(settled) if settled is not None else None)
    return result


def order_views(rows):
    from datetime import datetime,timezone
    result=[]
    for o in rows:
        category=o.get('category','USDT-FUTURES');symbol=o.get('symbol','');status=o.get('orderStatus','unknown')
        stamp=o.get('createdTime')
        buy=o.get('side')=='buy';side=o.get('positionSide') or o.get('posSide')
        close=o.get('close') is True or str(o.get('reduceOnly')).lower()=='yes' or o.get('tradeSide')=='close' or (side in {'long','short'} and buy==(side=='short'))
        if side not in {'long','short'}:side=('short' if buy else 'long') if close else ('long' if buy else 'short')
        result.append(dict(id='REAL.'+str(o.get('orderId') or o.get('clientOid')),symbol=symbol,category=category,
            native='BITGET_'+category+'_'+symbol,mode=o.get('marginMode'),buy=buy,positionSide=side,
            close=close,orderType=o.get('orderType'),leverage=optional_number(o.get('leverage')),marginCoin=o.get('marginCoin') or ('USDT' if category=='USDT-FUTURES' else 'USDC' if category=='USDC-FUTURES' else None),
            price=optional_number(o.get('price')),qty=optional_number(o.get('qty')),status=status,
            active=status in {'live','new','partially_filled','submitting','unknown','cancel_requested','cancel_unknown'},
            time=datetime.fromtimestamp(int(stamp)/1000,timezone.utc).isoformat() if stamp else None,
            updated_time=datetime.fromtimestamp(int(o['updatedTime'])/1000,timezone.utc).isoformat() if o.get('updatedTime') else None))
    return result


def funding_view(data):
    if not isinstance(data,list):raise ValueError('资金账户资产列表无效')
    rows=[];seen=set()
    for row in data:
        if not isinstance(row,dict) or not isinstance(row.get('coin'),str) or not row['coin'] or row['coin'] in seen:
            raise ValueError('资金账户币种身份无效')
        seen.add(row['coin'])
        rows.append(dict(coin=row['coin'],available=optional_number(row.get('available')),
            balance=optional_number(row.get('balance')),frozen=optional_number(row.get('frozen'))))
    usdt=next((r for r in rows if r['coin']=='USDT'),None)
    return dict(status='READY',received_at=time.time(),assets=rows,usdt_available=usdt['available'] if usdt else 0.0,
        notice='资金账户余额独立于统一交易账户，未计入交易保证金')


class ReadOnlySession:
    def __init__(self, delegate, audit):
        self.delegate,self.audit=delegate,audit

    def request(self, method, url, **kwargs):
        parsed=urlsplit(url)
        if method.upper()!='GET' or parsed.scheme!='https' or parsed.hostname!='api.bitget.com' or parsed.port not in {None,443} or parsed.username or parsed.password or parsed.path not in READ_PATHS:
            raise RuntimeError('REAL只读传输拒绝交易性出站请求')
        event=dict(method='GET',path=parsed.path,time=time.time(),status='pending')
        self.audit.append(event)
        try:
            kwargs['allow_redirects']=False
            result=self.delegate.request(method,url,**kwargs)
            event['status']=result.status_code
            if 300<=result.status_code<400:
                raise RuntimeError('REAL只读传输拒绝重定向')
            return result
        except Exception:
            event['status']='network_error'
            raise

    def close(self):
        self.delegate.close()


class ReadOnlyClient(BitgetPrivateClient):
    def __init__(self,key,secret,passphrase,audit):
        _INITIALIZE(self,key,secret,passphrase,demo=False)
        self.base_url='https://api.bitget.com'
        self.session=ReadOnlySession(self.session,audit)

    def request(self,method,path,**kwargs):
        if method.upper()!='GET' or path not in READ_PATHS:
            raise RuntimeError('REAL账户仅支持读取，拒绝下单/撤单/账户变更')
        return _REQUEST(self,method,path,**kwargs)


class RealAccountReader:
    def __init__(self,root,source_root):
        self.root,self.source_root=Path(root),Path(source_root)
        self.lock=threading.Lock()
        self.stop=threading.Event()
        self.wake=threading.Event()
        self.refresh_aux=threading.Event()
        self.refresh_cash_flows=threading.Event()
        self.audit=deque(maxlen=150)
        self.client=None
        self.source=None
        self.generation=0
        self.equity_history = None
        self.state=dict(environment='REAL',account_id='BITGET_REAL',status='DISCONNECTED',
                        received_at=0,account=None,positions=[],orders=[],fills=[],settings={},error='',
                        funding_account=dict(status='DISCONNECTED'),account_identity={},positions_by_category={},logs=[],order_history=[],
                        cash_flows=[],cash_flow_status='DISCONNECTED',cash_flow_received_at=0,cash_flow_coverage_start_ms=None,
                        cash_flow_reconciling=False,
                        trade_daily={},trade_history_status='DISCONNECTED',trade_history_received_at=0,
                        trade_history_coverage_start_ms=None)
        self.thread=threading.Thread(target=self._run,name='real-readonly-account',daemon=True)
        self.thread.start()

    def connect(self,source):
        if source!='secret_manager':
            raise ValueError('服务器仅接受Secret Manager凭证')
        with self.lock:
            self.source=source;self.generation+=1
            self.state.update(status='CONNECTING',received_at=0,account=None,positions=[],orders=[],fills=[],
                              error='',generation=self.generation,funding_account=dict(status='DISCONNECTED'),account_identity={},positions_by_category={},logs=[],order_history=[],
                              cash_flows=[],cash_flow_status='PENDING',cash_flow_received_at=0,cash_flow_coverage_start_ms=None,
                              cash_flow_reconciling=False,
                              trade_daily={},trade_history_status='PENDING',trade_history_received_at=0,
                              trade_history_coverage_start_ms=None)
        self.wake.set()
        return 'REAL只读连接请求已提交；以账户实际同步状态为准'

    def request_refresh(self):
        self.refresh_aux.set();self.refresh_cash_flows.set();self.wake.set()
        return '已请求刷新两个账户的余额'

    def publish_management_readback(self,result):
        """Publish authoritative configuration reads without freshening old balances."""
        if not isinstance(result.get('settings_readback'),dict):return False
        with self.lock:
            if result.get('account_id')!=self.state.get('account_id') or result.get('generation')!=self.state.get('generation'):return False
            self.state['settings']=deepcopy(result['settings_readback'])
            scope=result['scope']
            def matches(p):
                return p.get('symbol')==scope['symbol'] and p.get('category','USDT-FUTURES')==scope['category'] and p.get('mode')==scope['margin_mode'] and (scope['pos_side']=='both' or p.get('side')==scope['pos_side'])
            rows=[dict(row,category=scope['category']) for row in result.get('positions_readback',[])]
            self.state['positions']=[p for p in self.state.get('positions',[]) if not matches(p)]+position_views(rows)
            self.state['settings_received_at']=result['readback']['received_at']
            self._management_revision=getattr(self,'_management_revision',0)+1
            return True

    def _publish_snapshot(self,expected_generation,revision,**values):
        with self.lock:
            if expected_generation!=self.generation:return False
            if revision!=getattr(self,'_management_revision',0):
                self.wake.set();return False
            self.state.update(values)
            if values.get('status') == 'READY':
                self._record_equity()
            return True

    def _record_equity(self):
        from ..real_equity_history import RealEquityHistory

        account_id = self.state.get('account_id')
        if not account_id or account_id == 'BITGET_REAL':
            return
        history = getattr(self, 'equity_history', None)
        if history is None or history.identity != account_id:
            history = RealEquityHistory(account_id, self.root / 'real-account-equity.sqlite')
            self.equity_history = history
        account = self.state.get('account') or {}
        sample = dict(self.state, identity=account_id, fresh=True,
                      received=self.state['received_at'], equity=account.get('display_equity'),
                      equity_raw=account.get('equity_raw'), unrealized_usdt=account.get('pnl_usdt'),
                      unrealized_usdt_raw=account.get('unrealized_usdt_raw'))
        try:
            rows = history.read(sample)
        except (OSError, sqlite3.Error):
            self.state['equity_history_error'] = '权益历史保存暂未成功，正在重试'
        else:
            self.state.update(equity_history=rows, equity_history_account_id=account_id,
                              equity_history_error='')

    def snapshot(self):
        with self.lock:
            result=deepcopy(self.state)
        result['audit']=list(self.audit)
        result['read_only']=True
        result['analysis_baseline']=dict(date='2026-11-19',equity='100',currency='USDT',source='user_provided')
        result['credential_sources']={
            'secret_manager':(self.root/'secret_manager_readonly.json').is_file(),
        }
        if result['received_at'] and time.time()-result['received_at']>=REAL_POSITION_MAX_AGE:
            result['status']='STALE'
        result['positions_valid_until']=real_position_valid_until(result)
        funding=result.get('funding_account',{})
        if funding.get('received_at') and time.time()-funding['received_at']>45:funding['status']='STALE'
        return result

    def _credentials(self,source):
        if source!='secret_manager':raise ValueError('服务器仅接受Secret Manager凭证')
        from .secret_credentials import load_secret_credentials
        return load_secret_credentials(self.root/'secret_manager_readonly.json')

    def _run(self):
        current=None;metadata_at=0;identity={};funding=dict(status='DISCONNECTED');history=[];history_error=''
        cash_flows=[];cash_flow_coverage_start_ms=None;cash_flow_at=0;cash_flow_status='PENDING';cash_flow_received_at=0
        last_reconciled_cash=None;last_reconciled_flow_sum=None;cash_flow_reconciling=False;reconcile_deadline=0.0
        fill_history={};fill_history_coverage_start_ms=None;fill_history_at=0;fill_history_status='PENDING';fill_history_received_at=0
        closed_positions=[];position_history_at=0;position_history_status='PENDING';position_history_received_at=0;position_history_coverage_start_ms=None
        while not self.stop.is_set():
            self.wake.wait(3)
            self.wake.clear()
            if self.stop.is_set():return
            if not self.source:continue
            source,generation=self.source,self.generation
            revision=getattr(self,'_management_revision',0)
            try:
                if current!=(source,generation) or self.client is None:
                    if self.client:self.client.close()
                    self.client=ReadOnlyClient(*self._credentials(source),self.audit)
                    current=(source,generation);metadata_at=0;identity={};funding=dict(status='DISCONNECTED');history=[]
                    cash_flows=[];cash_flow_coverage_start_ms=None;cash_flow_at=0;cash_flow_status='PENDING';cash_flow_received_at=0
                    last_reconciled_cash=None;last_reconciled_flow_sum=None;cash_flow_reconciling=False;reconcile_deadline=0.0
                    fill_history={};fill_history_coverage_start_ms=None;fill_history_at=0;fill_history_status='PENDING';fill_history_received_at=0
                    closed_positions=[];position_history_at=0;position_history_status='PENDING';position_history_received_at=0;position_history_coverage_start_ms=None
                with self.lock:self.state['status']='SYNCING'
                assets=self.client.get_account_assets()
                info=self.client.get_account_settings()
                by_category={category:private_list_rows(self.client.get_positions(category),'持仓') for category in FUTURES_CATEGORIES}
                positions=[dict(p,category=category) for category,rows in by_category.items() for p in rows]
                orders=[dict(o,category=category) for category in FUTURES_CATEGORIES
                    for o in private_list_rows(self.client.get_unfilled_orders(category),'委托')]
                fills=private_list_rows(self.client.get_fills('USDT-FUTURES'),'成交')
                risk=account_view(assets)
                current_cash=decimal_amount(risk.get('cash'))
                cash_changed=(last_reconciled_cash is not None and current_cash is not None
                              and abs(current_cash-last_reconciled_cash)>CASH_CHANGE_EPS)
                force_flows=self.refresh_cash_flows.is_set()
                if force_flows:
                    self.refresh_cash_flows.clear()
                scheduled_flows=time.monotonic()>=cash_flow_at
                if scheduled_flows or force_flows or (cash_changed and not cash_flow_reconciling):
                    now_ms=int(time.time()*1000)
                    try:
                        if cash_flow_coverage_start_ms:
                            incremental_only=(not scheduled_flows) or cash_flow_reconciling
                            window_ms=60*60*1000 if incremental_only else 30*24*60*60*1000
                            lower=max(cash_flow_coverage_start_ms,now_ms-window_ms)
                        else:
                            lower=now_ms-90*24*60*60*1000
                        if lower>=now_ms:
                            lower=now_ms-1000
                        updates=financial_record_rows(self.client,lower,now_ms)
                        merged={(row['category'],row['id']):row for row in cash_flows}
                        merged.update({(row['category'],row['id']):row for row in updates})
                        cash_flows=sorted(merged.values(),key=lambda row:(int(row['ts']),row['category'],row['id']))
                        cash_flow_coverage_start_ms=cash_flow_coverage_start_ms or now_ms-90*24*60*60*1000
                        cash_flow_status='READY'
                        cash_flow_received_at=time.time()
                    except Exception:
                        cash_flow_status='ERROR'
                    cash_flow_at=time.monotonic()+60
                last_reconciled_cash,last_reconciled_flow_sum,cash_flow_reconciling,reconcile_deadline,retry_in=reconcile_cash_flow_state(
                    current_cash,cash_flows,cash_flow_status,
                    last_cash=last_reconciled_cash,last_flow_sum=last_reconciled_flow_sum,
                    reconciling=cash_flow_reconciling,deadline=reconcile_deadline,now_mono=time.monotonic(),
                )
                if retry_in is not None:
                    cash_flow_at=min(cash_flow_at,time.monotonic()+retry_in)
                if time.monotonic() >= fill_history_at:
                    now_ms=int(time.time()*1000)
                    rolling_start=now_ms-90*24*60*60*1000
                    lower=max(fill_history_coverage_start_ms or 0,now_ms-30*24*60*60*1000) if fill_history_coverage_start_ms else rolling_start
                    try:
                        updates=fill_history_rows(self.client,lower,now_ms)
                        merged=dict(fill_history)
                        merged.update({row['execId']:row for row in updates})
                        fill_history={key:row for key,row in merged.items()
                                      if rolling_start<=int(row['createdTime'])<=now_ms}
                        fill_history_coverage_start_ms=rolling_start
                        fill_history_status='READY'
                        fill_history_received_at=time.time()
                    except Exception:
                        fill_history_status='ERROR'
                    fill_history_at=time.monotonic()+60
                if time.monotonic() >= position_history_at:
                    now_ms=int(time.time()*1000)
                    lower=now_ms-90*24*60*60*1000
                    try:
                        updates=position_history_rows(self.client,lower,now_ms)
                        merged={(row['category'],row['positionId']):row for row in closed_positions}
                        merged.update({(row['category'],row['positionId']):row for row in updates})
                        closed_positions=sorted(merged.values(),key=lambda row:(int(row['updatedTime']),row['category'],row['positionId']))
                        position_history_coverage_start_ms=lower
                        position_history_status='READY'
                        position_history_received_at=time.time()
                    except Exception:
                        position_history_status='ERROR'
                    position_history_at=time.monotonic()+60
                if self.refresh_aux.is_set() or time.monotonic()-metadata_at>30:
                    self.refresh_aux.clear()
                    try:
                        details=self.client.get_account_info()
                        identity=dict(is_subaccount=(str(details.get('parentId') or '') not in {'','0'}) if 'parentId' in details else None,
                            permission_type=details.get('permType'),permissions=[v for v in details.get('permissions',[]) if v in {'uta_trade','uta_mgt','withdraw'}],status='READY')
                    except Exception:identity=dict(status='ERROR',error='账户归属信息暂未核对成功')
                    try:funding=funding_view(self.client.get_funding_assets())
                    except Exception:funding=dict(status='ERROR',error='资金账户查询暂未核对成功',usdt_available=None,received_at=0)
                    try:
                        history=order_views([dict(o,category=category) for category in FUTURES_CATEGORIES
                            for o in private_list_rows(self.client.get_order_history(category),'历史委托')]);history_error=''
                    except Exception:history_error='历史委托查询暂未完成，保留终端持久记录'
                    metadata_at=time.monotonic()
                def value(row,*fields):
                    for field in fields:
                        if row.get(field) not in (None,''):return float(row[field])
                    return None
                ps=position_views(positions)
                def stamp(row,*keys):
                    raw=next((row.get(k) for k in keys if row.get(k)),None)
                    if raw is None:return None
                    from datetime import datetime,timezone
                    return datetime.fromtimestamp(int(raw)/1000,timezone.utc).isoformat()
                os=order_views(orders)
                fs=[dict(id='REAL.'+str(f.get('execId') or f.get('tradeId')),symbol=f.get('symbol'),
                         native='BITGET_USDT-FUTURES_'+f.get('symbol',''),buy=f.get('side')=='buy',
                         price=value(f,'execPrice'),qty=value(f,'execQty'),time=stamp(f,'execTime','createdTime'),
                         **fill_account_amounts(f)) for f in fills]
                trade_daily=daily_trade_metrics(
                    list(fill_history.values()),cash_flows,
                    coverage_start_ms=fill_history_coverage_start_ms,
                    end_ms=int(time.time()*1000),
                    fills_complete=fill_history_status=='READY',
                    funding_complete=(cash_flow_status=='READY' and cash_flow_coverage_start_ms is not None),
                )
                self._publish_snapshot(generation,revision,status='READY',received_at=time.time(),account=risk,positions=ps,orders=os,fills=fs,
                                      settings=info,error='',source=source,generation=generation,order_history=history,history_error=history_error,
                                      funding_account=funding,account_identity=identity,
                                      cash_flows=cash_flows,cash_flow_status=cash_flow_status,
                                      cash_flow_received_at=cash_flow_received_at,
                                      cash_flow_coverage_start_ms=cash_flow_coverage_start_ms,
                                      cash_flow_reconciling=cash_flow_reconciling,
                                      trade_daily=trade_daily,trade_history_status=fill_history_status,
                                      trade_history_received_at=fill_history_received_at,
                                      trade_history_coverage_start_ms=fill_history_coverage_start_ms,
                                      closed_positions=closed_positions,
                                      position_history_status=position_history_status,
                                      position_history_received_at=position_history_received_at,
                                      position_history_coverage_start_ms=position_history_coverage_start_ms,
                                      positions_by_category={k:sum(p['category']==k for p in ps) for k in by_category},
                                      account_id='REAL_'+hashlib.sha256(self.client.key.encode()).hexdigest()[:12])
            except Exception as exc:
                # Never return request headers, credentials or raw transport request objects.
                message=str(exc) if isinstance(exc,(RuntimeError,ValueError)) else type(exc).__name__+'：只读账户连接失败'
                if source=='secret_manager':
                    from .secret_credentials import CloudCredentialError
                    message=str(exc) if isinstance(exc,CloudCredentialError) else '云只读账户查询失败（'+type(exc).__name__+'）'
                with self.lock:
                    if revision!=getattr(self,'_management_revision',0):self.wake.set();continue
                    if generation==self.generation:self.state.update(status='ERROR',error=message,received_at=0,account=None,positions=[],orders=[],fills=[])
                if source=='secret_manager':self.wake.wait(30)

    def close(self):
        self.stop.set();self.wake.set()
        if self.client:self.client.close()
