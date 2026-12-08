"""Native GUI adapters. Own HTTP state and UI events, never a trading engine."""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime,timezone,timedelta
import csv
import inspect
import io
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import uuid
from functools import wraps
from .gateway import api_symbol, native_symbol
from .position_data import real_account_fresh, real_position_rows
from .paper_accounts import project_account, selected_account
from .remote_stream import FRAME_STALE_SECONDS

import httpx
from vnpy.event import Event
from vnpy.trader.constant import Direction,Exchange,Interval,Offset,Status
from vnpy.trader.object import BarData,LogData,OrderData,TradeData

HISTORY_QUERIES = frozenset({'account.analysis', 'cta.trigger_progress'})


def _is_history_query(action):
    return isinstance(action, str) and (
        action in HISTORY_QUERIES or (action.startswith('real.') and action.endswith(('.progress', '.fills')))
    )


def native_wait(function=None, *, progress=True, report_errors=True):
    """Compatibility for original widgets requiring a synchronous return.

    Work runs on a worker; a scoped modal progress dialog prevents reentrant
    actions while Qt continues repainting and consuming remote state signals.
    No application-wide processEvents polling or local execution engine.
    """
    if function is None:
        return lambda target: native_wait(target, progress=progress, report_errors=report_errors)
    @wraps(function)
    def wrapped(*args,**kwargs):
        from PySide6 import QtCore,QtWidgets
        app=QtWidgets.QApplication.instance()
        if not app or QtCore.QThread.currentThread()!=app.thread():return function(*args,**kwargs)
        result=[]
        if progress:
            dialog=QtWidgets.QProgressDialog('正在与后台同步，请稍候…',None,0,0)
            dialog.setWindowTitle('远程工作台')
            dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
            dialog.setWindowFlag(QtCore.Qt.WindowType.WindowCloseButtonHint,False)
            dialog.setMinimumDuration(0)
        else:
            dialog=QtCore.QEventLoop()
        def work():
            try:result.append((function(*args,**kwargs),None))
            except Exception as exc:result.append((None,exc))
        threading.Thread(target=work,name='native-remote-operation',daemon=True).start()
        timer=QtCore.QTimer(dialog)
        timer.timeout.connect(lambda:(dialog.accept() if progress else dialog.quit()) if result else None)
        timer.start(20)
        dialog.exec();timer.stop()
        if not result:raise RuntimeError('操作结果尚未确认，请核对后台任务')
        value,error=result[0]
        if error:
            if report_errors:QtWidgets.QMessageBox.warning(None,'后台操作失败',str(error))
            raise error
        return value
    return wrapped


def date(value):
    parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    return parsed.replace(tzinfo=timezone(timedelta(hours=8))) if parsed.tzinfo is None else parsed


class ViewEvents:
    """Only forwards server updates into the existing Qt signal handlers."""
    def __init__(self):self.handlers=defaultdict(list);self.lock=threading.RLock()
    def register(self,name,handler):
        with self.lock:
            if handler not in self.handlers[name]:self.handlers[name].append(handler)
    def unregister(self,name,handler):
        with self.lock:
            if handler in self.handlers[name]:self.handlers[name].remove(handler)
    def put(self,event):
        with self.lock:handlers=list(self.handlers.get(event.type,[]))
        for handler in handlers:
            try:
                handler(event)
            except RuntimeError as exc:
                if 'deleted' in str(exc).lower():
                    self.unregister(event.type, handler)
                    continue
                raise


class RemoteHttpError(RuntimeError):
    def __init__(self,message,status_code):
        super().__init__(message);self.status_code=status_code


class RemoteSession:
    local_execution_created=False
    def __init__(self,url,token=None,*,defer_stream=False):
        self.url=url.rstrip('/')
        headers={'Origin':self.url,'X-Paper-Client':'terminal-v1'}
        if token:headers['Authorization']='Bearer '+token
        self.http=httpx.Client(base_url=self.url,headers=headers,trust_env=False,timeout=8)
        self.events=ViewEvents();self.snapshot={};self.stop=threading.Event()
        self.raw_snapshot={};self.paper_account_id='SIM'
        self.lock=threading.RLock();self.command_lock=threading.RLock()
        self.on_update=[];self.last_error=''
        self.on_connection=[];self.connected=False
        from .remote_stream import RemoteStream
        self.stream=RemoteStream(self.url,self.http,self._received,self._connection)
        self.thread = None
        self._stream_started = False
        if not defer_stream:
            self.start_stream()

    def start_stream(self):
        """Start the native stream once and report whether it was started here."""
        with self.lock:
            if self.stop.is_set() or self._stream_started:
                return False
            self.thread = threading.Thread(target=self._poll, name='remote-view-state', daemon=True)
            self.thread.start()
            self._stream_started = True
            return True

    def _server_now(self):
        stream=getattr(self,'stream',None)
        if stream is not None and hasattr(stream,'server_now'):
            return stream.server_now()
        return time.time()-getattr(self,'_clock_offset',0.0)

    @native_wait(progress=False, report_errors=False)
    def request(self,method,path,body=None):
        stream=getattr(self,'stream',None)
        bulk=path=='/v1/query' and body and _is_history_query(body.get('action'))
        if stream and not bulk and (path in {'/v1/query','/v1/commands'} or path.startswith('/v1/commands/')):
            response=stream.request(method,path,body)
            if response['status']>=400:raise RemoteHttpError(str(response['data'].get('detail','后台请求失败')),response['status'])
            return response['data']
        response=self.http.request(method,path,json=body)
        from .remote_stream import _http_clock_offset
        offset=_http_clock_offset(getattr(response,'headers',None))
        if offset is not None:
            self._clock_offset=offset
        data=response.json()
        if response.status_code>=400:raise RemoteHttpError(str(data.get('detail','后台请求失败')),response.status_code)
        return data

    def refresh(self):
        if getattr(self,'stream',None):
            if not getattr(self, '_stream_started', True):
                self.start_stream()
            if not self.stream.ready.is_set():return self._wait_stream()
            if self._server_now()-self.snapshot.get('generated_at',0)>FRAME_STALE_SECONDS:raise httpx.ReadError('WebSocket状态已陈旧，控制暂停')
            return self.snapshot
        raw=self.request('GET','/v1/snapshot')
        data=project_account(raw,getattr(self,'paper_account_id','SIM'))
        with self.lock:
            old=self.snapshot
            if old.get('server_id')==data.get('server_id'):
                if data.get('engine_generation',0)<old.get('engine_generation',0):return old
                if data.get('engine_epoch')==old.get('engine_epoch') and data['snapshot_seq']<old['snapshot_seq']:return old
            self.raw_snapshot=raw;self.snapshot=data
        return data

    @native_wait(progress=False, report_errors=False)
    def _wait_stream(self):
        if getattr(self, 'stream', None) is not None and not getattr(self, '_stream_started', True):
            self.start_stream()
        if not self.stream.ready.wait(8):raise httpx.ReadError(self.stream.last_error)
        return self.snapshot

    def _received(self,data):
        with self.lock:
            old=self.snapshot
            if old.get('server_id')==data.get('server_id') and (data.get('engine_generation',0)<old.get('engine_generation',0)
                or old.get('engine_epoch')==data.get('engine_epoch') and data['snapshot_seq']<old['snapshot_seq']):return
            self.raw_snapshot=data
            data=project_account(data,getattr(self,'paper_account_id','SIM'))
            self.snapshot=data;self.last_error=''
        for callback in list(self.on_update):
            try:
                callback(data)
            except RuntimeError as exc:
                if 'deleted' in str(exc).lower():
                    with self.lock:
                        if callback in self.on_update:self.on_update.remove(callback)
                    continue
                raise

    def select_paper_account(self, account_id):
        if not self.command_lock.acquire(blocking=False):
            raise RuntimeError('当前账户操作尚未结束，请先等待结果')
        try:
            with self.lock:
                data=project_account(getattr(self,'raw_snapshot',None) or self.snapshot,account_id)
                self.paper_account_id=account_id
                self.snapshot=data
            for callback in list(self.on_update):
                try:
                    callback(data)
                except RuntimeError as exc:
                    if 'deleted' in str(exc).lower():
                        with self.lock:
                            if callback in self.on_update:self.on_update.remove(callback)
                        continue
                    raise
            return data
        finally:
            self.command_lock.release()

    @native_wait
    def create_paper_account(self,name,balance=100.):
        with self.command_lock:
            state=self.refresh()
            pending=getattr(self,'pending_account_create',None)
            if pending and (pending['name'],pending['balance'])!=(name,balance):
                raise RuntimeError('上一个账户创建结果仍待核对，请先刷新列表')
            request=dict(action='paper.account.create',name=name,balance=balance,
                request_id=pending['request_id'] if pending else uuid.uuid4().hex,
                environment='PAPER',view='PAPER',account_id=selected_account(state),
                server_id=state['server_id'],engine_epoch=state['engine_epoch'],expires_at=self._server_now()+90)
            if 'paper_epoch' in state:request['paper_epoch']=state['paper_epoch']
            self.pending_account_create=request
            created=self.request('POST','/v1/commands',request)['account']
            self.pending_account_create=None
            deadline=time.monotonic()+15
            while created['id'] not in getattr(self,'raw_snapshot',{}).get('paper_snapshots',{}):
                if time.monotonic()>deadline:
                    raise RuntimeError('账户已创建，列表同步仍在等待；请勿重复创建')
                self._pause(.1)
            return created

    def _connection(self,connected):
        if self.connected==connected:return
        self.connected=connected
        if not connected:self.last_error=self.stream.last_error
        for callback in list(self.on_connection):
            try:
                callback(connected)
            except RuntimeError as exc:
                if 'deleted' in str(exc).lower():
                    with self.lock:
                        if callback in self.on_connection:self.on_connection.remove(callback)
                    continue
                raise

    @native_wait(progress=False, report_errors=False)
    def _history_context(self):
        """Read history through HTTP during resync; never enable push controls."""
        stream=getattr(self,'stream',None)
        if not stream or (stream.ready.is_set() and
                          self._server_now()-self.snapshot.get('generated_at',0)<=FRAME_STALE_SECONDS):
            return self.refresh()
        previous=self.snapshot
        state=project_account(self.request('GET','/v1/snapshot'),getattr(self,'paper_account_id','SIM'))
        if (not isinstance(state,dict) or not state.get('server_id') or not state.get('engine_epoch')
                or state.get('environment')!='PAPER' or state.get('protocol_version')!=1):
            raise httpx.ReadError('历史查询的环境或协议无效')
        stamp=state.get('generated_at')
        http_offset=getattr(self,'_clock_offset',None)
        now=self._server_now() if http_offset is None else time.time()-http_offset
        if not isinstance(stamp,(int,float)) or not -2<=now-stamp<=FRAME_STALE_SECONDS:
            raise httpx.ReadError('后台状态陈旧，历史查询等待重新同步')
        if previous and any(previous.get(key)!=state.get(key)
                            for key in ('server_id','engine_epoch')):
            raise httpx.ReadError('后台运行代次已变化，请等待重新同步')
        return state

    def query(self,action,**values):
        previous=self.snapshot
        s=self._history_context() if _is_history_query(action) else self.refresh()
        identity=uuid.uuid4().hex
        view=values.pop('view','PAPER')
        account=s.get('real_account',{}).get('account_id') if view=='REAL' else selected_account(s)
        if view=='REAL' and (not account or previous and
                previous.get('real_account',{}).get('account_id')!=account):
            raise RuntimeError('实盘账户已变化，请重新选择策略')
        if view=='PAPER' and previous and (selected_account(previous)!=account or previous.get('paper_epoch')!=s.get('paper_epoch')):
            raise RuntimeError('模拟账户已切换，请重新查询')
        if view=='PAPER' and 'paper_epoch' in s:values['paper_epoch']=s['paper_epoch']
        result=self.request('POST','/v1/query',dict(action=action,server_id=s['server_id'],engine_epoch=s['engine_epoch'],
            environment=view,account_id=account,view=view,request_id=identity,**values))
        context=result.get('context',{})
        expected={'request_id':identity,'engine_epoch':s['engine_epoch'],'server_id':s['server_id'],
                  'environment':view,'account_id':account}
        current=self.snapshot
        changed=bool(current and any(current.get(key)!=s.get(key)
                                    for key in ('server_id','engine_epoch')))
        if view=='REAL' and current:
            changed=changed or current.get('real_account',{}).get('account_id')!=account
        if view=='PAPER' and current:
            changed=changed or selected_account(current)!=account or current.get('paper_epoch')!=s.get('paper_epoch')
        if changed or context and (context.get('request_id')!=identity or
                context.get('engine_epoch')!=s['engine_epoch'] or
                any(context[key]!=expected[key] for key in expected if key in context)):
            raise RuntimeError('查询上下文已变化，请刷新')
        return result

    def command(self,action,name=None,*,_account_context=None,**values):
        snapshot=self.snapshot
        context=_account_context or (selected_account(snapshot),snapshot.get('paper_epoch'))
        return self._command_scoped(action,name,context,**values)

    @native_wait
    def _command_scoped(self,action,name,account_context,**values):
        with self.command_lock:
            s=self.refresh()
            if account_context!=(selected_account(s),s.get('paper_epoch')):
                raise RuntimeError('命令提交前模拟账户已切换，请在原账户重新核对')
            version=s['registry_version'] if action in {'strategy.create','job.start','job.cancel','market.reconnect'} else s['position_version']
            if action.startswith('strategy.') and action!='strategy.create':
                version=next(row['version'] for row in s['strategies'] if row['name']==name)
            request=dict(command_id=uuid.uuid4().hex,server_id=s['server_id'],engine_epoch=s['engine_epoch'],
                environment='PAPER',account_id=selected_account(s),view='PAPER',expires_at=self._server_now()+90,
                expected_version=version,action=action,strategy_id=name,**values)
            if 'paper_epoch' in s:request['paper_epoch']=s['paper_epoch']
            def status_path():
                path='/v1/commands/'+request['command_id']
                return path+('?paper_account='+request['account_id'] if request['account_id']!='SIM' else '')
            try:record=self.request('POST','/v1/commands',request)
            except (httpx.HTTPError,ValueError):
                # A timed-out POST may still be in flight. Reconcile by its
                # original ID; only an authoritative 404 permits resubmitting
                # the identical request to the same epoch before its expiry.
                record=None
                while record is None:
                    try:record=self.request('GET',status_path())
                    except RemoteHttpError as exc:
                        if exc.status_code!=404:raise
                        current=self.refresh()
                        if (current.get('server_id')!=request['server_id'] or current.get('engine_epoch')!=request['engine_epoch']
                            or self._server_now()>=request['expires_at']):
                            raise RuntimeError('原命令尚未找到且上下文已变化/过期，请核对：'+request['command_id']) from None
                        try:record=self.request('POST','/v1/commands',request)
                        except (httpx.HTTPError,ValueError):self._pause(.3)
                    except (httpx.HTTPError,ValueError):
                        if self._server_now()>=request['expires_at']:raise RuntimeError('命令结果未确认，请按原ID核对：'+request['command_id']) from None
                        self._pause(.3)
            deadline=time.monotonic()+90
            while record['state'] in {'accepted','running'}:
                if time.monotonic()>deadline:raise RuntimeError('命令尚未确认：'+request['command_id']+'，请按原ID核对，禁止重发')
                self._pause(.1)
                record=self.request('GET',status_path())
            # A terminal command record can arrive before the API's snapshot
            # cache. Do not expose success alongside the pre-command book.
            versions=record.get('result',{}).get('result_version',{})
            while True:
                current=self.refresh()
                if current.get('engine_epoch')!=request['engine_epoch']:
                    raise RuntimeError('后台已重启，请重新核对命令：'+request['command_id'])
                if selected_account(current)!=request['account_id'] or current.get('paper_epoch')!=request.get('paper_epoch'):
                    raise RuntimeError('模拟账户或运行代次已变化，请在原账户核对命令：'+request['command_id'])
                actual={row['name']:row['version'] for row in current.get('strategies',[])}
                if (current.get('position_version',0)>=versions.get('position_version',0)
                    and current.get('registry_version',0)>=versions.get('registry_version',0)
                    and all(actual.get(key,version)>=version for key,version in versions.get('strategies',{}).items())):
                    break
                if time.monotonic()>deadline:raise RuntimeError('命令已结束，状态仍待同步：'+request['command_id'])
                self._pause(.1)
            if record['state']!='succeeded':raise RuntimeError(record.get('result',{}).get('message') or record['state'])
            return record

    @staticmethod
    def _pause(seconds):
        from PySide6.QtCore import QCoreApplication,QThread
        app=QCoreApplication.instance()
        if app and QThread.currentThread()==app.thread():app.processEvents()
        time.sleep(seconds)

    def job(self,spec,wait=True,*,_account_context=None):
        state=self.snapshot
        context=_account_context or (selected_account(state),state.get('paper_epoch'))
        return self._job_scoped(spec,wait,context)

    @native_wait
    def _job_scoped(self,spec,wait,account_context):
        result=self.command('job.start',job=spec,_account_context=account_context)
        identity=result['result']['message'].rsplit('：',1)[-1]
        if not wait:return identity
        deadline=time.monotonic()+1800
        while time.monotonic()<deadline:
            result=self.request('GET','/v1/jobs/'+identity+'?paper_account='+account_context[0])
            if result['state'] not in {'running','finishing'}:
                if result['state']!='succeeded':raise RuntimeError(result.get('error') or result['state'])
                return result['result']
            self._pause(.1)
        raise RuntimeError('后台任务仍运行，请在任务列表核对：'+identity)

    def _poll(self):
        self.stream.run()

    def close(self):
        with self.lock:
            self.stop.set()
        self.stream.close();self.http.close()


class RemoteCta:
    def __init__(self,session):
        self.session=session;self.strategies={};self.classes={}
        self._last_emitted = {}
        from .cta_log_history import CtaLogHistory
        self.log_history=CtaLogHistory(session,session.events,'PAPER')
        session.on_update.append(self.update)
    def update(self,snapshot,*,force=False):
        from vnpy_ctastrategy.base import EVENT_CTA_STRATEGY
        scope=(selected_account(snapshot),snapshot.get('paper_epoch'),snapshot.get('engine_epoch'))
        names={row['name'] for row in snapshot.get('strategies',[])}
        scope_changed = getattr(self, 'scope', scope) != scope
        removed=set(self.strategies) if scope_changed else set(self.strategies)-names
        if scope_changed or force:
            self._last_emitted.clear()
        for name in removed:
            self._last_emitted.pop(name, None)
            self.session.events.put(Event(EVENT_CTA_STRATEGY,dict(strategy_name=name,removed=True)))
        self.scope=scope
        self.log_history.update(snapshot)
        self.classes={r['class_name']:r for r in snapshot.get('templates',[])}
        self.strategies={}
        for row in snapshot.get('strategies',[]):
            data=dict(strategy_name=row['name'],class_name=row['className'],vt_symbol=row['symbol'],
                      parameters=row['parameters'],variables=row['variables'],author='远程后台')
            self.strategies[row['name']]=SimpleNamespace(**row['variables'],strategy_name=row['name'],vt_symbol=row['symbol'])
            if self._last_emitted.get(row['name']) != data:
                self._last_emitted[row['name']] = deepcopy(data)
                self.session.events.put(Event(EVENT_CTA_STRATEGY,data))
    def init_engine(self):self.update(self.session.snapshot,force=True)
    def get_log_history(self):return self.log_history.get()
    def load_log_history(self, before=None, *, strategy=None, symbol=None):
        return self.log_history.page(before, strategy=strategy, symbol=symbol)
    def load_trigger_progress(self,strategy,before=None):
        return self.session.query('cta.trigger_progress',strategy=strategy,before=before)
    def get_all_strategy_class_names(self):return list(self.classes)
    def get_strategy_class_parameters(self,name):return deepcopy(self.classes[name]['defaults'])
    def get_strategy_parameters(self,name):return deepcopy(next(s['parameters'] for s in self.session.snapshot['strategies'] if s['name']==name))
    def _send(self,action,name=None,**values):
        try:
            result=self.session.command(action,name,**values)
            self.update(self.session.snapshot)
            self.write_log(result['result']['message']);return True
        except Exception as exc:self.write_log(str(exc));return False
    def write_log(self,message):
        from vnpy_ctastrategy.base import EVENT_CTA_LOG
        self.session.events.put(Event(EVENT_CTA_LOG,LogData(msg=message,gateway_name='REMOTE')))
    def add_strategy(self,cls,name,vt_symbol,setting):return self._send('strategy.create',name,class_name=cls,symbol=vt_symbol,parameters=setting)
    def init_strategy(self,name):return self._send('strategy.init',name)
    def start_strategy(self,name):return self._send('strategy.start',name)
    def stop_strategy(self,name):return self._send('strategy.stop',name)
    def edit_strategy(self,name,setting):return self._send('strategy.edit',name,parameters=setting)
    def remove_strategy(self,name):return self._send('strategy.remove',name)
    def init_all_strategies(self):
        for name in list(self.strategies):self.init_strategy(name)
    def start_all_strategies(self):
        for name in list(self.strategies):self.start_strategy(name)
    def stop_all_strategies(self):
        for name in list(self.strategies):self.stop_strategy(name)


class RemoteManagement:
    running=False
    blocking=False
    clock=staticmethod(time.monotonic)
    def __init__(self,session):
        self.session=session;self.state={};self.quote=None;self.on_changed=[]
        self.gateway=SimpleNamespace(server='PAPER',private_client=SimpleNamespace(simulated=True),
            live_trading_enabled=True,private_state_ready=True,live_generation=0,instrument_specs={},
            live_positions={},account_settings={'symbolConfigList':[]},margin_management=self)
        session.on_update.append(self.update)
        self.update(session.snapshot)
    def update(self,snapshot):
        scope=(selected_account(snapshot),snapshot.get('paper_epoch'))
        if getattr(self,'scope',scope)!=scope:
            self.quote=None;self.state={}
        self.scope=scope
        self.gateway.live_generation=snapshot.get('position_version',0)
        self.gateway.instrument_specs=snapshot.get('instrument_specs',{'BTCUSDT':{}})
        self.gateway.live_positions={p['id']:SimpleNamespace(symbol=p['native']) for p in snapshot.get('positions',[])}
        self.gateway.account_settings=snapshot.get('paper_management',{}).get('settings',{'symbolConfigList':[]})
        self.gateway.private_state_ready=bool(snapshot.get('market_fresh'))
    def bind(self,main):pass
    def invalidate_preview(self):self.quote=None
    def _changed(self,context):
        event={key:context.get(key) for key in ('server_id','engine_epoch','view','account_id')}
        event.update(status=self.state.get('status'),scope=self.state.get('scope'))
        for callback in list(self.on_changed):callback(event)
    def prepare(self,scope,action,value):
        self.running=True
        try:
            quote=self.session.query('margin.preview',mode=scope.margin_mode,side=scope.pos_side,operation=action,value=value)
            self.update(self.session.refresh())
            quote['server_created_at']=quote['created_at'];quote['created_at']=time.monotonic()
            self.quote=quote;self.state=deepcopy(quote);return deepcopy(quote)
        finally:self.running=False
    def commit(self,token,confirmed=False):
        self.running=True
        try:
            if not self.quote or token!=self.quote['token']:raise RuntimeError('请重新预览')
            context={k:self.session.snapshot.get(k) for k in ('server_id','engine_epoch')}
            context.update(view='PAPER',account_id=selected_account(self.session.snapshot))
            record=self.session.command('margin.commit',token=token,confirmed=confirmed)
            self.state=dict(self.quote,status='confirmed',message=record['result']['message'])
            self.quote=None;self.update(self.session.refresh());self._changed(context);return deepcopy(self.state)
        finally:self.running=False
    def reconcile(self):return deepcopy(self.state)


class RemoteRealManagement(RemoteManagement):
    """Original native dialog backed exclusively by REAL configuration RPC."""
    def __init__(self,session):
        super().__init__(session)
        self.gateway.server='REAL';self.gateway.private_client=SimpleNamespace(simulated=False)
        self.identity=None
    def update(self,snapshot):
        real=snapshot.get('real_account',{})
        self.gateway.live_generation=real.get('generation',0)
        self.gateway.instrument_specs=snapshot.get('instrument_specs',{})
        now=time.time()
        rows=real_position_rows(snapshot, now)
        self.gateway.live_positions={p['id']:SimpleNamespace(symbol=p['native']) for p in (rows or [])}
        self.gateway.account_settings=real.get('settings',{})
        self.gateway.private_state_ready=real_account_fresh(snapshot, now)
        self.gateway.live_trading_enabled=bool(real.get('manual_trading',{}).get('enabled'))
    @property
    def blocking(self):return self.running or self.state.get('status') in {'submitting','confirming','unknown'}
    def prepare(self,scope,action,value):
        self.running=True
        try:
            records=self.session.query('real.margin.list',view='REAL').get('tickets',[])
            pending=next((r for r in records if r.get('status') in {'submitting','confirming','unknown'}),None)
            if pending:
                self.identity=pending['quote_id'];self.state=deepcopy(pending);self.quote=None
                raise RuntimeError('上次实盘配置结果尚未确认，请点击重新核对')
            quote=self.session.query('real.margin.preview',view='REAL',ticket=dict(scope=scope.to_dict(),operation=action,value=value))
            quote['server_created_at']=quote['created_at'];quote['created_at']=time.monotonic()
            self.quote=quote;self.identity=quote['quote_id'];self.state=deepcopy(quote);return deepcopy(quote)
        finally:self.running=False
    def commit(self,token,confirmed=False):
        self.running=True
        try:
            if not self.quote or token!=self.quote['token']:raise RuntimeError('请重新预览')
            q=self.quote;s=self.session.refresh()
            payload=dict(action='real.margin.commit',server_id=s['server_id'],engine_epoch=s['engine_epoch'],environment='REAL',
                account_id=s['real_account']['account_id'],view='REAL',request_id=uuid.uuid4().hex,expires_at=self.session._server_now()+30,
                quote_id=q['quote_id'],confirmation_token=q['confirmation_token'],confirmed=confirmed)
            try:self.state=self.session.request('POST','/v1/commands',payload)
            except Exception:self.state=dict(q,status='unknown',message='结果待核对，请读取原配置记录')
            self.quote=None
            # Exchange reads can lag an accepted change. Poll only the original
            # durable record, never repeat its mutating request.
            self.identity=q['quote_id']
            for attempt in range(4):
                if self.state.get('status') not in {'submitting','confirming','unknown'}:break
                current=self.session.snapshot
                if any(current.get(k)!=payload[k] for k in ('server_id','engine_epoch')) or current.get('real_account',{}).get('account_id')!=payload['account_id']:break
                stop=getattr(self.session,'stop',None)
                if stop is not None and stop.is_set():break
                if attempt:getattr(self.session,'_pause',time.sleep)(.25)
                try:self.state=self.session.query('real.margin.status',view='REAL',quote_id=self.identity)
                except Exception:break
            if self.state.get('status')=='confirmed':
                self.update(self.session.refresh());self._changed(dict(payload,view='REAL'))
            return deepcopy(self.state)
        finally:self.running=False
    def reconcile(self):
        if self.identity:self.state=self.session.query('real.margin.status',view='REAL',quote_id=self.identity)
        if self.state.get('status')=='confirmed':
            self.update(self.session.refresh());self._changed(dict(self.state,view='REAL'))
        return deepcopy(self.state)


class RemoteLedger:
    def __init__(self,session):self.session=session;self.data=None;self.loaded_at=0;self.data_scope=None
    def analysis_scope(self):
        snapshot=self.session.snapshot
        return (snapshot.get('server_id'),snapshot.get('engine_epoch'),selected_account(snapshot),
                snapshot.get('paper_epoch') or snapshot.get('engine_epoch'))
    def read(self):
        scope=self.analysis_scope()
        if self.data is None or scope!=self.data_scope or time.monotonic()-self.loaded_at>1:
            data=self.session.query('account.analysis')
            current=self.analysis_scope()
            if all(scope) and scope!=current:
                raise RuntimeError('账户查询期间后台已切换')
            self.data=data;self.data_scope=current;self.loaded_at=time.monotonic()
        return self.data
    def read_analysis(self):
        try:
            data=self.read()
        except httpx.HTTPError as exc:
            raise RuntimeError('账户数据等待同步') from exc
        if not isinstance(data,dict):
            raise ValueError('账户查询返回无效')
        return data.get('ledger'),data.get('summary')
    def snapshot(self):return deepcopy(self.read()['ledger'])
    def summary(self):return deepcopy(self.read()['summary'])
    def account(self,unrealized):return SimpleNamespace(balance=self.read()['risk']['cash'])
    @property
    def fee_rate(self):return self.read()['ledger']['fee_rate']


class RemoteAccount:
    accounting_error=''
    busy=False
    def __init__(self,session):
        self.session=session;self.ledger=RemoteLedger(session)
        self.paper=SimpleNamespace(trade_slippage=0,timer_interval=1)
    def refresh(self):
        settings=self.ledger.read()['ledger']['matching_settings']
        self.paper.trade_slippage=settings.get('trade_slippage',0);self.paper.timer_interval=settings.get('timer_interval',1)
    def request(self,values):
        if self.busy:raise RuntimeError('账户操作尚在处理')
        context=(selected_account(self.session.snapshot),self.session.snapshot.get('paper_epoch'))
        self.busy=True
        def work():
            from .paper_account import RESULT_EVENT
            try:
                result=self.session.command('account.configure',values=values,confirmed=bool(values.get('reset')),_account_context=context)
                self.ledger.data=None;self.refresh();data=dict(ok=True,message=result['result']['message'])
            except Exception as exc:data=dict(ok=False,message=str(exc))
            self.busy=False;self.session.events.put(Event(RESULT_EVENT,data))
        threading.Thread(target=work,name='remote-account-command',daemon=True).start()


def bar_objects(rows,interval=Interval.MINUTE,symbol='BITGET_USDT-FUTURES_BTCUSDT'):
    sym = native_symbol(api_symbol(str(symbol or 'BTCUSDT')))
    return [BarData(gateway_name='REMOTE',symbol=sym,exchange=Exchange.GLOBAL,
        interval=interval,datetime=datetime.fromtimestamp(row['time'],timezone.utc),
        open_price=row['open'],high_price=row['high'],low_price=row['low'],close_price=row['close'],volume=row['volume']) for row in rows]


def direction(value):
    return Direction.LONG if str(value).lower() in {'long','多','buy'} else Direction.SHORT


def offset(value):
    return Offset.OPEN if str(value).lower() in {'open','开','开仓'} else Offset.CLOSE


class RemoteBacktester:
    def __init__(self,session):
        self.session=session;self.result={};self.thread=None;self.job_id=None
    def init_engine(self):pass
    def get_strategy_class_names(self):return [r['class_name'] for r in self.session.snapshot.get('templates',[])]
    def get_default_setting(self,name):return deepcopy(next(r['defaults'] for r in self.session.snapshot['templates'] if r['class_name']==name))
    def write_log(self,msg):
        from vnpy_ctabacktester.engine import EVENT_BACKTESTER_LOG
        self.session.events.put(Event(EVENT_BACKTESTER_LOG,str(msg)))
    def _result_symbol(self):
        manifest=self.result.get('research_manifest') or {}
        params=manifest.get('parameters') or {}
        raw_sym=self.result.get('symbol') or params.get('vt_symbol') or params.get('symbol') or 'BTCUSDT'
        try:
            return native_symbol(api_symbol(str(raw_sym)))
        except ValueError:
            return 'BITGET_USDT-FUTURES_BTCUSDT'
    def _start(self,spec,finished_event=None):
        if self.thread and self.thread.is_alive():self.write_log('已有后台任务在运行');return False
        self.job_id=None
        state=self.session.snapshot
        self.job_context=(selected_account(state),state.get('paper_epoch'))
        context=self.job_context
        def work():
            try:
                self.job_id=self.session.job(spec,wait=False,_account_context=context)
                while not self.session.stop.is_set():
                    job=self.session.request('GET','/v1/jobs/'+self.job_id+'?paper_account='+context[0])
                    if job['state'] not in {'running','finishing'}:
                        if job['state']!='succeeded':raise RuntimeError(job.get('error') or job['state'])
                        self.result=job['result']
                        for row in self.result.get('logs',[]):self.write_log(row)
                        self.write_log('远程后台任务完成')
                        if finished_event:self.session.events.put(Event(finished_event,dict(job_id=self.job_id)))
                        return
                    self.session.stop.wait(.25)
            except Exception as exc:self.write_log(str(exc))
        self.thread=threading.Thread(target=work,name='remote-research-result',daemon=True);self.thread.start();return True
    @staticmethod
    def spec(kind,vt_symbol,interval,start,end,**values):
        text=str(vt_symbol or '')
        if '.' in text and not text.endswith('.GLOBAL'):
            raise ValueError('仅支持 Bitget USDT-FUTURES (.GLOBAL) 合约')
        try:
            sym=api_symbol(text.removesuffix('.GLOBAL'))
        except ValueError as exc:
            raise ValueError('不支持的合约代码：'+text) from exc
        return dict(kind=kind,symbol=sym,vt_symbol=f'{native_symbol(sym)}.GLOBAL',
                    interval='1h' if interval in {Interval.HOUR,Interval.HOUR.value,'1H'} else '1m',
                    start=start.isoformat(),end=end.isoformat(),**values)
    def start_backtesting(self,cls,symbol,interval,start,end,rate,slippage,size,pricetick,capital,setting):
        from vnpy_ctabacktester.engine import EVENT_BACKTESTER_BACKTESTING_FINISHED
        self.result={}
        spec=self.spec('backtest',symbol,interval,start,end,class_name=cls,rate=rate,slippage=slippage,
                       pricetick=pricetick,capital=capital,size=size,parameters=setting)
        return self._start(spec,EVENT_BACKTESTER_BACKTESTING_FINISHED)
    def start_optimization(self,cls,symbol,interval,start,end,rate,slippage,size,pricetick,capital,setting,use_ga,max_workers):
        from vnpy_ctabacktester.engine import EVENT_BACKTESTER_OPTIMIZATION_FINISHED
        spec=self.spec('optimization',symbol,interval,start,end,class_name=cls,rate=rate,slippage=slippage,
            pricetick=pricetick,capital=capital,size=size,optimization=dict(target=setting.target_name,
            parameters=setting.params),use_ga=use_ga,max_workers=max_workers)
        return self._start(spec,EVENT_BACKTESTER_OPTIMIZATION_FINISHED)
    def start_downloading(self,symbol,interval,start,end):return self._start(self.spec('data.download',symbol,interval,start,end))
    def get_result_statistics(self):return deepcopy(self.result.get('statistics',{}))
    def get_result_values(self):return self.result.get('optimization_results',[])
    def get_result_df(self):
        import pandas as pd
        rows=self.result.get('daily',[])
        if not rows:return None
        df=pd.DataFrame(rows);df['date']=pd.to_datetime(df['date']).dt.date
        return df.set_index('date')
    def get_all_trades(self):
        sym=self._result_symbol()
        return [TradeData(gateway_name='REMOTE',symbol=sym,exchange=Exchange.GLOBAL,
            tradeid=str(row['id']),orderid=str(row.get('orderid',row['id'])),datetime=date(row['time']),
            direction=direction(row['direction']),offset=offset(row['offset']),price=row['price'],volume=row['volume']) for row in self.result.get('trades',[])]
    def get_all_orders(self):
        sym=self._result_symbol()
        return [OrderData(gateway_name='REMOTE',symbol=sym,exchange=Exchange.GLOBAL,
            orderid=str(row['id']),datetime=date(row['time']) if row.get('time') else None,
            direction=direction(row['direction']),offset=offset(row['offset']),price=row['price'],volume=row['volume'],
            status=next((s for s in Status if s.value==row['status']),Status.ALLTRADED)) for row in self.result.get('orders',[])]
    def get_all_daily_results(self):
        return [SimpleNamespace(**dict(row,date=date(row['date']).date())) for row in self.result.get('daily',[])]
    def get_history_data(self):return bar_objects(self.result.get('bars',[]),Interval(self.result.get('interval','1m')),symbol=self._result_symbol())
    def get_strategy_class_file(self,name):
        from .server.jobs import load_classes
        return inspect.getfile(load_classes(Path(__file__).resolve().parents[3])[name])
    def reload_strategy_class(self):self.session.refresh()
    def cancel(self):
        if self.job_id:return self.session.command('job.cancel',job_id=self.job_id,_account_context=self.job_context)


class RemoteData:
    def __init__(self,session):self.session=session
    def get_bar_overview(self):
        from vnpy.trader.database import BarOverview
        rows=self.session.snapshot.get('data_overview',{}).get('database',[])
        return [BarOverview(symbol=r['symbol'],exchange=Exchange(r['exchange']),interval=Interval(r['interval']),
            count=r['count'],start=date(r['start']),end=date(r['end'])) for r in rows]
    def load_bar_data(self,symbol,exchange,interval,start,end):
        spec=RemoteBacktester.spec('data.query',symbol+'.'+exchange.value,interval,start,end)
        result=self.session.job(spec)
        return bar_objects(result['bars'],interval,symbol=result.get('symbol') or symbol)
    def delete_bar_data(self,symbol,exchange,interval):
        result=self.session.job(dict(kind='data.delete',symbol=api_symbol(str(symbol).removesuffix('.GLOBAL')),interval=interval.value,confirmed=True))
        return result['deleted']
    @native_wait
    def import_data_from_csv(self,file_path,symbol,exchange,interval,tz_name,datetime_head,open_head,high_head,
                             low_head,close_head,volume_head,turnover_head,open_interest_head,datetime_format):
        from zoneinfo import ZoneInfo
        state=self.session.snapshot
        context=(selected_account(state),state.get('paper_epoch'))
        with open(file_path,encoding='utf-8-sig') as source:rows=list(csv.DictReader(source))
        output=io.StringIO()
        has_symbol=any((row.get('symbol') or '').strip() for row in rows)
        fieldnames=['symbol','datetime','open','high','low','close','volume'] if has_symbol else ['datetime','open','high','low','close','volume']
        writer=csv.DictWriter(output,fieldnames=fieldnames)
        writer.writeheader();stamps=[]
        zone = ZoneInfo(tz_name)
        for row in rows:
            value = row[datetime_head]
            stamp = (datetime.strptime(value, datetime_format) if datetime_format
                     else datetime.fromisoformat(value.replace('Z', '+00:00')))
            stamp = stamp.astimezone(zone) if stamp.tzinfo is not None else stamp.replace(tzinfo=zone)
            stamps.append(stamp)
            payload_row=dict(datetime=stamp.isoformat(),open=row[open_head],high=row[high_head],
                low=row[low_head],close=row[close_head],volume=row[volume_head])
            if has_symbol:
                payload_row['symbol']=(row.get('symbol') or '').strip()
            writer.writerow(payload_row)
        response=self.session.http.post('/v1/imports',params={'paper_account':context[0]},
            content=output.getvalue().encode('utf-8'),headers={'Content-Type':'text/csv'})
        response.raise_for_status()
        result=self.session.job(dict(kind='data.import',symbol=api_symbol(str(symbol).removesuffix('.GLOBAL')),interval=interval.value,upload_id=response.json()['upload_id']),
            _account_context=context)
        return min(stamps),max(stamps),result['imported']
    @native_wait
    def output_data_to_csv(self,file_path,symbol,exchange,interval,start,end):
        bars=self.load_bar_data(symbol,exchange,interval,start,end)
        with open(file_path,'w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=['symbol','exchange','datetime','open','high','low','close','volume','turnover','open_interest'])
            writer.writeheader()
            for bar in bars:writer.writerow(dict(symbol=bar.symbol,exchange=bar.exchange.value,datetime=bar.datetime.isoformat(),
                open=bar.open_price,high=bar.high_price,low=bar.low_price,close=bar.close_price,volume=bar.volume,turnover=bar.turnover,open_interest=bar.open_interest))
        return True
    def download_bar_data(self,symbol,exchange,interval,start,output,end=None):
        result=self.session.job(RemoteBacktester.spec('data.download',symbol+'.'+exchange.value,interval,start,end or datetime.now(timezone.utc)))
        output('后台下载完成：'+str(result['downloaded'])+'根');return result['downloaded']
    def download_tick_data(self,*args):raise RuntimeError('Bitget当前数据模块提供真实K线历史；未实现历史逐笔下载')


class RemoteMain:
    local_execution_created=False
    def __init__(self,session):
        self.session=session;self.event_engine=session.events
        self.cta=RemoteCta(session);self.backtester=RemoteBacktester(session);self.data=RemoteData(session)
        self.management=RemoteManagement(session)
        self.paper_margin_service=SimpleNamespace(gateway=self.management.gateway)
        self.paper_account_service=RemoteAccount(session)
        self.real_management=RemoteRealManagement(session)
        self.gateway=self.real_management.gateway
    def get_engine(self,name):
        return {'CtaStrategy':self.cta,'CtaBacktester':self.backtester,'DataManager':self.data,'PaperAccount':self.paper_account_service.paper}.get(name)
    def get_gateway(self,name):return self.gateway if name=='BITGET' else self.management.gateway
    def get_contract(self,symbol):return SimpleNamespace(gateway_name='PAPER',vt_symbol=symbol)
    def get_all_contracts(self):return []
    def write_log(self,message,*args):self.cta.write_log(message)
    def close(self):self.session.close()
