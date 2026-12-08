"""Finite, explicitly user-started REAL order diagnostic. Never auto-resumes."""
from copy import deepcopy
from decimal import Decimal,ROUND_CEILING
import hashlib,json,secrets,sqlite3,threading,time,uuid
from ..margin_management import ManagementJournal,ManagementScope
from .real_operations import probe_authorization

NAME='real_minute_order_probe'
CLASS='RealMinuteOrderProbe'
DEFAULTS=dict(symbol='BTCUSDT',max_leverage=10,buy_limit_price='1',sell_limit_price='80000',max_notional_usdt='10')
RUNNING={'running','stopping'}
TERMINAL={'cancelled','filled','rejected','expired','prepared'}


def parameters(values):
    raw=dict(values or {})
    result=dict(DEFAULTS,**raw)
    if set(result)!=set(DEFAULTS):raise ValueError('测试参数含未知字段')
    from ..gateway import api_symbol
    result['symbol']=api_symbol(str(result['symbol']).upper().removesuffix('.GLOBAL'))
    count=result['max_leverage']
    if isinstance(count,bool) or int(count)!=float(count) or not 1<=int(count)<=10:raise ValueError('测试杠杆范围为1至10倍')
    result['max_leverage']=int(count)
    for key in ('buy_limit_price','sell_limit_price','max_notional_usdt'):
        try:value=Decimal(str(result[key]))
        except Exception:raise ValueError('价格或名义额无效') from None
        if not value.is_finite() or value<=0:raise ValueError('价格或名义额无效')
        if key=='max_notional_usdt' and value>10:raise ValueError('单笔测试名义额不能超过10USDT')
        result[key]=format(value,'f')
    return result


def cases(config):
    return [dict(side=side,mode='crossed' if leverage%2 else 'isolated',leverage=leverage,
        price=config['buy_limit_price' if side=='long' else 'sell_limit_price'])
        for side in ('long','short') for leverage in range(1,config['max_leverage']+1)]


def minimum_quantity(spec,price):
    price=Decimal(str(price));step=Decimal(spec['quantityMultiplier'])
    required=max(Decimal(spec['minOrderQty']),Decimal(spec['minOrderAmount'])/price)
    return format((required/step).to_integral_value(rounding=ROUND_CEILING)*step,'f')


class RealMinuteOrderProbe:
    def __init__(self,root,snapshot,trading,management,*,worker=True,clock=time.time):
        from pathlib import Path
        self.root=Path(root);self.snapshot_source=snapshot;self.trading=trading;self.management=management;self.clock=clock
        self.lock=threading.RLock();self.operation=threading.Lock();self.stop_event=threading.Event();self.user_stop=threading.Event()
        self.db=sqlite3.connect(self.root/'real_minute_probe.sqlite',check_same_thread=False,isolation_level=None)
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY CHECK(id=1),document TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,run_id TEXT,document TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS start_quotes(id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        self.lease=ManagementJournal(self.root/'real_minute_probe_owner.json').lock();self.leader=False
        try:self.lease.__enter__();self.leader=True
        except RuntimeError:pass
        row=self.db.execute('SELECT document FROM state WHERE id=1').fetchone()
        self.state=json.loads(row[0]) if row else dict(status='stopped',inited=False,parameters=dict(DEFAULTS),index=0,active=None,run_id=None,last_boundary=0,attempted_boundary=0,message='未启动')
        if self.leader and self.state['status'] in RUNNING:
            self.state.update(status='recovery_required',message='后台重启，测试已暂停；请先停止并核对原委托',stop_requested=True)
            self._event('restart_paused',message=self.state['message']);self._save()
        self.last_poll=0;self.thread=None
        if worker and self.leader:
            self.thread=threading.Thread(target=self._loop,name='real-minute-order-probe',daemon=True);self.thread.start()
    def _save(self):
        with self.lock:
            self.state['updated_at']=self.clock();doc=json.dumps(self.state,ensure_ascii=False,allow_nan=False)
            self.db.execute('INSERT OR REPLACE INTO state VALUES(1,?)',(doc,))
            if self.state.get('run_id'):self.db.execute('INSERT OR REPLACE INTO runs VALUES(?,?)',(self.state['run_id'],doc))
    def _event(self,kind,**values):
        with self.lock:
            data=dict(time=self.clock(),monotonic_ns=time.monotonic_ns(),kind=kind,index=self.state.get('index',0),strategy=NAME,symbol=self._probe_symbol(),**values)
            cursor=self.db.execute('INSERT INTO events(run_id,document) VALUES(?,?)',(self.state.get('run_id'),json.dumps(data,ensure_ascii=False,allow_nan=False)))
            return dict(data,event_id=cursor.lastrowid,run_id=self.state.get('run_id'))
    def records(self,after=0,limit=200,run_id=None):
        if not isinstance(after,int) or after<0 or not isinstance(limit,int) or not 1<=limit<=500:raise ValueError('记录分页参数无效')
        with self.lock:
            rows=self.db.execute('SELECT id,run_id,document FROM events WHERE id>? AND (? IS NULL OR run_id=?) ORDER BY id LIMIT ?',(after,run_id,run_id,limit)).fetchall()
            return [dict(json.loads(doc),event_id=identity,run_id=run) for identity,run,doc in rows]
    def _probe_symbol(self):
        from ..gateway import api_symbol
        raw=str((self.state.get('parameters') or {}).get('symbol') or 'BTCUSDT')
        try:return api_symbol(raw.removesuffix('.GLOBAL'))
        except ValueError:return 'BTCUSDT'
    def _fetch_snapshot(self):
        sym=self._probe_symbol()
        if sym!='BTCUSDT':
            try:return self.snapshot_source(sym)
            except TypeError:pass
        return self.snapshot_source()
    def snapshot(self):
        with self.lock:
            if not self.leader:
                row=self.db.execute('SELECT document FROM state WHERE id=1').fetchone()
                if row:self.state=json.loads(row[0])
            d=deepcopy(self.state)
            rows=self.db.execute('SELECT id,run_id,document FROM events ORDER BY id DESC LIMIT 150').fetchall()
        records=[dict(json.loads(doc),event_id=i,run_id=r) for i,r,doc in rows]
        active=d.get('active');status=d['status'];trading=status in RUNNING
        sym=self._probe_symbol()
        from ..gateway import native_symbol
        variables=dict(inited=d.get('inited',False),trading=trading,pos=d.get('filled_qty',0),health_status=d.get('message',''),
            execution_blocked=status in {'blocked','recovery_required'} or bool(active and (active.get('cancel_sent') or active.get('phase') in {'unknown','submitting'})),recovery_required=status=='recovery_required',has_active_order=bool(active),
            last_action=d.get('message',''),live_bar_count=d.get('bar_count',0),last_bar_time=d.get('last_boundary',0),
            order_count=d.get('order_count',0),trade_count=d.get('trade_count',0),rejected_count=d.get('rejected_count',0),current_step=d.get('index',0),total_steps=2*d['parameters']['max_leverage'],
            last_reason=d.get('error',''),run_id=d.get('run_id') or '',bound_gateway_name='BITGET',status=status)
        row=dict(name=NAME,className=CLASS,symbol=f'{native_symbol(sym)}.GLOBAL',route='BITGET',state=status,parameters=dict(d['parameters'], symbol=sym),variables=variables,
            blocked=variables['execution_blocked'],version=d.get('updated_at',0),error=d.get('error',''),paused=False,initializing=False)
        unit=sym.removesuffix('USDT') or 'UNIT'
        template=dict(class_name=CLASS,title='实盘 · 分钟挂撤单测试',defaults=dict(DEFAULTS),labels=dict(symbol='交易合约',max_leverage='最大杠杆倍数',buy_limit_price=f'开多限价 USDT/{unit}',sell_limit_price=f'开空限价 USDT/{unit}',max_notional_usdt='单笔名义额上限 USDT'))
        return dict(state=d,strategies=[row],templates=[template],events=records,leader=self.leader)
    @staticmethod
    def _boundary(s,now):
        rows=s.get('charts',{}).get('1m',[])
        valid=[int(b['time'])+60 for b in rows if int(b['time'])%60==0 and int(b['time'])+60<=now]
        return max(valid,default=0)
    def preview_start(self,s):
        r=s.get('real_account',{});config=parameters(self.state['parameters']);plan=cases(config)
        if not r.get('account_id') or r['account_id']=='BITGET_REAL':raise ValueError('实盘账户身份未就绪')
        sym=self._probe_symbol()
        spec=s['instrument_specs'][sym];identity=uuid.uuid4().hex
        q=dict(quote_id=identity,run_id=identity,confirmation_token=secrets.token_urlsafe(32),expires_at=self.clock()+30,
            server_id=s['server_id'],engine_epoch=s['engine_epoch'],account_id=r['account_id'],parameters=config,cases=plan,
            quantities={side:minimum_quantity(spec,config['buy_limit_price' if side=='long' else 'sell_limit_price']) for side in ('long','short')})
        q['case_table_hash']=hashlib.sha256(json.dumps(plan,sort_keys=True).encode()).hexdigest()
        with self.lock:self.db.execute('INSERT INTO start_quotes VALUES(?,?)',(identity,json.dumps(q)))
        return q
    def _context(self,s,*,fresh=False):
        r=s.get('real_account',{})
        if not r.get('account_id') or r['account_id']=='BITGET_REAL':raise ValueError('实盘账户身份未就绪')
        if self.state.get('run_id') and any(self.state.get(k)!=v for k,v in dict(server_id=s.get('server_id'),engine_epoch=s.get('engine_epoch'),account_id=r['account_id']).items()):raise ValueError('运行代次或实盘账户已变化')
        if fresh:
            if s.get('market_source')!='BITGET_PUBLIC' or not s.get('market_fresh') or not 0<=self.clock()-s.get('generated_at',0)<5:raise ValueError('真实行情未就绪或陈旧')
            if r.get('status') not in {'READY','SYNCING'} or not 0<=self.clock()-r.get('received_at',0)<15:raise ValueError('实盘账户陈旧')
        return r
    def control(self,verb,s,values=None,confirmed=False,quote_id=None,confirmation_token=None):
        if not self.leader:raise ValueError('测试执行者在另一API进程，请连接主API')
        values=values or {}
        if verb=='stop':
            if confirmed is not True:raise ValueError('需要确认停止实盘测试并撤销本策略剩余委托')
            with self.lock:
                self._context(s);self.user_stop.set();self.state.update(status='stopping',stop_requested=True,message='停止中，正在核对本策略委托')
                self._event('stop_requested');self._save();return self.snapshot()
        with self.operation:
            if self.state['status'] in RUNNING or self.state.get('active'):raise ValueError('请先停止并核对本策略委托')
            if verb=='edit':
                self.state['parameters']=parameters(values);self.state['inited']=False;self.state['run_id']=None;self._save();return self.snapshot()
            if verb=='init':
                self._context(s,fresh=True);self.state.update(inited=True,message='已初始化，等待用户启动');self._save();return self.snapshot()
            if verb!='start':raise ValueError('此实盘终端仅提供内置分钟测试策略')
            if confirmed is not True or not self.state.get('inited'):raise ValueError('请先初始化，并确认本次实盘测试计划')
            with self.lock:row=self.db.execute('SELECT document FROM start_quotes WHERE id=?',(quote_id,)).fetchone()
            if not row:raise ValueError('请先预览本次实盘测试计划')
            authorization=json.loads(row[0])
            if authorization.get('used'):raise ValueError('此启动计划已使用，请重新预览')
            if not isinstance(confirmation_token,str) or not secrets.compare_digest(confirmation_token,authorization['confirmation_token']):raise ValueError('启动确认令牌无效')
            if self.clock()>authorization['expires_at'] or authorization['parameters']!=self.state['parameters'] or any(authorization[k]!=s[k] for k in ('server_id','engine_epoch')) or authorization['account_id']!=s['real_account']['account_id']:raise ValueError('测试计划或账户已变化，请重新预览')
            for filename in ('manual_orders.sqlite','real_management.sqlite','account_transfers.sqlite'):
                path=self.root/filename
                if path.exists():
                    with sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True) as db:
                        if db.execute("SELECT 1 FROM tickets WHERE phase IN ('submitting','unknown','confirming','cancel_requested','cancel_unknown') LIMIT 1").fetchone():raise ValueError('存在未确认的实盘操作，请先核对原记录')
            # A new explicit start creates a new finite run; no implicit resume.
            old_id=self.state.pop('run_id',None)
            try:r=self._context(s,fresh=True)
            finally:self.state['run_id']=old_id
            sym=self._probe_symbol()
            if any(p.get('symbol')==sym for p in r.get('positions',[])) or any(o.get('symbol')==sym and o.get('active',True) for o in r.get('orders',[])):raise ValueError(f'{sym}已有仓位或委托，请先核对后测试')
            if r.get('settings',{}).get('holdMode') not in {'hedge_mode','one_way_mode'}:raise ValueError('实盘持仓模式未确认')
            boundary=self._boundary(s,self.clock())
            if not boundary or not 0<=self.clock()-boundary<90:raise ValueError('真实1分钟收盘K线未就绪')
            config=parameters(self.state['parameters']);spec=s['instrument_specs'][sym]
            for case in cases(config):
                if Decimal(minimum_quantity(spec,case['price']))*Decimal(case['price'])>Decimal(config['max_notional_usdt']):raise ValueError('最小委托超过测试名义额上限')
            with self.lock:self.db.execute("UPDATE start_quotes SET document=json_set(document,'$.used',1) WHERE id=?",(quote_id,))
            self.user_stop.clear();self.state=dict(status='running',inited=True,parameters=config,index=0,active=None,run_id=authorization['run_id'],case_table_hash=authorization['case_table_hash'],
                server_id=s['server_id'],engine_epoch=s['engine_epoch'],account_id=r['account_id'],last_boundary=boundary,attempted_boundary=boundary,
                pending_boundary=0,bar_count=0,order_count=0,trade_count=0,filled_qty=0,stop_requested=False,message='等待下一根真实1分钟K线收盘')
            self.state['hold_mode']=r['settings']['holdMode']
            self._event('run_started',plan=cases(config),parameters=config);self._save();return self.snapshot()
    def _finish(self,status,message):
        self.state.update(status=status,message=message);self._event(status,message=message);self._save()
    def _inspect_active(self,s,now):
        active=self.state.get('active')
        if not active:return
        if now-self.last_poll<1 and not self.user_stop.is_set() and now<active['cancel_at']:return
        self.last_poll=now;receipt=self.trading.status(active['quote_id'],s)
        phase=receipt['phase'];active['phase']=phase;order=receipt.get('exchange_order',{});filled=Decimal(str(order.get('cumExecQty','0')))
        if receipt.get('has_fill') or filled>0:
            if not self.state.get('fill_seen'):
                self.state.update(fill_seen=True,trade_count=1,filled_qty=float(filled)*(-1 if active['case']['side']=='short' else 1),message='出现成交，结束测试并核对剩余委托')
                self.user_stop.set();self._event('fill_detected',order=order,phase=phase)
            self.state['filled_qty']=float(filled)*(-1 if active['case']['side']=='short' else 1)
        if phase in TERMINAL:
            self._event('order_not_submitted' if phase=='prepared' else 'order_terminal',order=order,phase=phase,quote_id=active['quote_id'],case=active['case'])
            self.state['active']=None;self._save();return
        if (now>=active['cancel_at'] or self.user_stop.is_set()) and not active.get('cancel_sent') and phase in {'live','new','partially_filled'}:
            active['cancel_sent']=True;self._event('cancel_requested',quote_id=active['quote_id'],case=active['case']);self._save()
            result=self.trading.cancel(active['quote_id'],s,confirmed=True)
            self._event('cancel_receipt',quote_id=active['quote_id'],phase=result['phase'],order=result.get('exchange_order'))
            # Reconcile on the next pass; never infer a terminal state from ACK.
        self._save()
    def tick(self,s):
        if self.stop_event.is_set() or not self.leader or not self.operation.acquire(blocking=False):return
        try:
            if self.state['status'] not in RUNNING:return
            now=self.clock();self._context(s)
            boundary=self._boundary(s,now)
            if boundary>self.state.get('last_boundary',0):
                self.state.update(last_boundary=boundary,pending_boundary=boundary,bar_count=self.state.get('bar_count',0)+1)
                self._event('bar_closed',bar_close=boundary);self._save()
            with probe_authorization(self.state['run_id'],lambda:not self.user_stop.is_set() and not self.stop_event.is_set()):self._inspect_active(s,now)
            if self.state.get('active'):return
            if self.user_stop.is_set():self._finish('stopped','测试已停止；不再产生新委托');return
            plan=cases(self.state['parameters'])
            if self.state['index']>=len(plan):self._finish('completed',f"本轮测试结束：挂单{self.state.get('order_count',0)}笔，拒绝{self.state.get('rejected_count',0)}步");return
            due=self.state.get('pending_boundary',0)
            if not due or due<=self.state.get('attempted_boundary',0):return
            self.state['attempted_boundary']=due;self._save()
            if not 0<=now-due<=15:
                self._event('stale_bar_skipped',bar_close=due);return
            self._context(s,fresh=True);case=plan[self.state['index']]
            with probe_authorization(self.state['run_id'],lambda:not self.user_stop.is_set() and not self.stop_event.is_set()):self._execute_case(s,case,due)
        except Exception as exc:
            self.state['error']=str(exc)
            self._finish('blocked','测试已暂停，请核对原操作：'+str(exc))
        finally:self.operation.release()
    def _execute_case(self,s,case,due):
        self.state.update(current_case=case,message=f"准备第{self.state['index']+1}步：{case['mode']} {case['leverage']}倍 {case['side']}")
        self._event('case_started',case=case,bar_close=due);self._save()
        try:
            sym=self._probe_symbol()
            scope=ManagementScope(sym,case['mode'],'both' if case['mode']=='crossed' else case['side'])
            q=self.management.prepare(s,dict(scope=scope.to_dict(),operation='leverage',value=str(case['leverage'])))
            self.state['config_quote_id']=q['quote_id'];self._event('leverage_preview',case=case,before=q['before'],expected=q['expected'],preview=q['preview'],payload=q['payload'],request_sha256=q.get('request_sha256'));self._save()
            if self.user_stop.is_set() or self.stop_event.is_set():return
            result=self.management.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
            self._event('leverage_receipt',case=case,status=result['status'],message=result.get('message'),readback=result.get('readback'))
            if result['status']=='failed':raise ValueError(result.get('message','杠杆修改被拒绝'))
            if result['status']!='confirmed':raise RuntimeError('杠杆结果尚未回读确认')
            current=self.trading.refresh_for_probe(self._fetch_snapshot());private=current['real_account'];self._context(current,fresh=True)
            if current.get('symbol') and str(current['symbol']).upper()!=sym:raise RuntimeError(f'行情快照合约 {current.get("symbol")} 与测试策略 {sym} 不一致')
            if private['settings']['holdMode']!=self.state['hold_mode']:raise RuntimeError('持仓模式已变化，暂停测试')
            if any(p.get('symbol')==sym for p in private.get('positions',[])) or any(o.get('symbol')==sym and o.get('active',True) for o in private.get('orders',[])):raise RuntimeError('发现非本步骤仓位或活动委托，暂停测试')
            if self.user_stop.is_set() or self.stop_event.is_set():return
            if self.clock()-due>15:raise ValueError('当前收盘时点已过期，不补发历史委托')
            ticker_book=(current.get('tickers') or {}).get(sym) or {}
            book_price=ticker_book.get('bid_price_1' if case['side']=='long' else 'ask_price_1')
            if book_price is None:
                if sym!='BTCUSDT' and not current.get('symbol'):raise RuntimeError(f'行情快照缺少 {sym} 盘口报价')
                book_price=current['bids' if case['side']=='long' else 'asks'][0]['price']
            price=Decimal(case['price']);market=Decimal(str(book_price))
            if (case['side']=='long' and price>=market) or (case['side']=='short' and price<=market):raise ValueError('指定限价已触及当前盘口，不改变价格')
            qty=minimum_quantity(current['instrument_specs'][sym],price)
            if price*Decimal(qty)>Decimal(self.state['parameters']['max_notional_usdt']):raise ValueError('最小委托超过测试名义额上限')
            ticket=dict(symbol=sym,mode=case['mode'],side=case['side'],type='limit',operation='open',price=case['price'],quantity=qty,strategy_owner=NAME,time_in_force='post_only')
            order=self.trading.preview(current,ticket)
            self.state['active']=dict(quote_id=order['quote_id'],case=case,cancel_at=due+60,cancel_sent=False)
            self._event('order_prepared',case=case,quote_id=order['quote_id'],payload=order['payload'],estimate=order.get('opening_estimate'),request_sha256=order.get('request_sha256'));self._save()
            if self.user_stop.is_set() or self.stop_event.is_set():self.state['active']=None;self._save();return
            # The only authorization is the finite plan the user explicitly
            # started. Tools/tests must never call start on an actual account.
            receipt=self.trading.place(order['quote_id'],current,confirmed=True,confirmation_token=order['confirmation_token'])
            self._event('order_receipt',case=case,quote_id=order['quote_id'],phase=receipt['phase'],order_id=receipt.get('order_id'),error=receipt.get('error'),submission_estimate=receipt.get('submission_estimate'))
            self.state['index']+=1
            if receipt['phase'] in {'rejected','expired','prepared'}:self.state['active']=None;self.state['rejected_count']=self.state.get('rejected_count',0)+1
            else:self.state['order_count']+=1
            self.state['message']=receipt.get('error') or '委托已提交，等待下一分钟收盘撤单';self._save()
        except ValueError as exc:
            self._event('case_rejected',case=case,error=str(exc));self.state.update(index=self.state['index']+1,message=str(exc),rejected_count=self.state.get('rejected_count',0)+1);self._save()
    def _loop(self):
        while not self.stop_event.wait(.25):
            if self.state['status'] not in RUNNING:continue
            try:self.tick(self._fetch_snapshot())
            except Exception:
                # No retry of a financial request. Preserve original durable
                # controllers and stop scheduling if the core cannot be read.
                with self.lock:self.state.update(status='blocked',message='后台状态不可用，请核对原操作');self._save()
    def close(self):
        self.stop_event.set()
        if self.thread:self.thread.join(timeout=35)
        if self.thread and self.thread.is_alive():return False
        if self.leader:self.lease.__exit__(None,None,None);self.leader=False
        self.db.close()
        return True
