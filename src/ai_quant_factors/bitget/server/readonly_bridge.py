"""Keep cloud exchange credentials in the API process, outside the PAPER core."""
from contextlib import closing
import json
from pathlib import Path
import logging
import math
import sqlite3
from threading import Lock
import time
from urllib.parse import urlsplit
from fastapi import HTTPException
from ..market_storage import list_runtime_archives
from ..private import PrivateRequestRejected
from .real_v13_view import discover_hosted_strategies, hosted_v13
from .real_v13_control import change as change_v13, fetch as fetch_control
from .real_v13_fills import RealV13FillHistory, fill_log


class ReadOnlyBridge:
    def __init__(self,upstream,root,source_root,reader_factory=None):
        self.upstream=upstream;self.reader=None
        self.root = Path(root)
        self._hosted_scan_lock = Lock()
        self._hosted_control_lock = Lock()
        self._hosted_scan_until = float('-inf')
        self._discovered_strategies = ()
        self.real_fill_history = RealV13FillHistory(self.root)
        self.v14_fill_history = RealV13FillHistory(self.root, strategy='v14')
        self._hosted_fill_histories = {'v13': self.real_fill_history, 'v14': self.v14_fill_history}
        self.v14_trigger_history = None
        self.real_trigger_history = None
        self._hosted_trigger_histories = {}
        try:
            from .real_v13_progress import RealTriggerHistory
        except ModuleNotFoundError:
            pass
        else:
            self.v14_trigger_history = RealTriggerHistory(self.root, strategy='v14')
            self._hosted_trigger_histories['v14'] = self.v14_trigger_history
            if (self.root / 'real_v13.sqlite').is_file():
                self.real_trigger_history = RealTriggerHistory(self.root)
                self._hosted_trigger_histories['v13'] = self.real_trigger_history
        from .strategy_logs import StrategyLogStore
        self.log_history=StrategyLogStore(root)
        self.trigger_history=None
        self.acceptance=None;self.transfers=None;self.trading=None;self.management=None;self.probe=None
        if (Path(root)/'secret_manager_readonly.json').is_file():
            if reader_factory is None:
                from .real_account import RealAccountReader
                reader_factory=RealAccountReader
            self.reader=reader_factory(root,source_root)
            self.reader.connect('secret_manager')
        if (Path(root)/'live_acceptance.json').is_file():
            from .live_acceptance import LiveAcceptance
            self.acceptance=LiveAcceptance(root)
        if (Path(root)/'account_transfers.json').is_file():
            from .account_transfers import AccountTransfers
            self.transfers=AccountTransfers(root)
        if (Path(root)/'manual_trading.json').is_file():
            from .manual_trading import ManualTrading
            self.trading=ManualTrading(root)
            from .real_management import RealManagement
            self.management=RealManagement(root)
            from .real_minute_probe import RealMinuteOrderProbe
            self.probe=RealMinuteOrderProbe(root,self._probe_source,self.trading,self.management)
        if (self.root / 'archive').is_dir() or list_runtime_archives(self.root, data_root=Path(source_root) / 'data/bitget'):
            from .trigger_history import TriggerHistory
            try:self.trigger_history=TriggerHistory(root,lambda: self.upstream('GET','/v1/snapshot'))
            except (OSError,sqlite3.Error):
                logging.getLogger(__name__).exception('CTA trigger history is unavailable')

    def _probe_source(self, symbol=None):
        if symbol and symbol != 'BTCUSDT':
            from urllib.parse import urlencode
            path = '/v1/snapshot?' + urlencode({'symbol': symbol})
        else:
            path = '/v1/snapshot'
        state=self.upstream('GET',path)
        return dict(state,real_account=self.reader.snapshot()) if self.reader else state

    @staticmethod
    def _real_context(body,state):
        return bool(body.get('account_id')) and body.get('environment')=='REAL' and body.get('account_id')==state.get('real_account',{}).get('account_id') and body.get('view')=='REAL'

    def _hosted_strategy_ids(self):
        return sorted({'v13', 'v14'} | set(self._discover_hosted_strategies()))

    def _discover_hosted_strategies(self):
        with self._hosted_scan_lock:
            now = time.monotonic()
            if now >= self._hosted_scan_until:
                self._discovered_strategies = tuple(discover_hosted_strategies(self.root))
                self._hosted_scan_until = now + 2
            return self._discovered_strategies

    def _get_fill_history(self, strategy):
        if strategy not in self._hosted_fill_histories:
            self._hosted_fill_histories[strategy] = RealV13FillHistory(self.root, strategy=strategy)
        return self._hosted_fill_histories[strategy]

    def _get_trigger_history(self, strategy):
        try:
            from .real_v13_progress import RealTriggerHistory
        except ModuleNotFoundError:
            return None
        if strategy == 'v13':
            if self.real_trigger_history is None and (self.root / 'real_v13.sqlite').is_file():
                self.real_trigger_history = RealTriggerHistory(self.root)
            return self.real_trigger_history
        if strategy not in self._hosted_trigger_histories and (self.root / f'real_{strategy}.sqlite').is_file():
            self._hosted_trigger_histories[strategy] = RealTriggerHistory(self.root, strategy=strategy)
        return self._hosted_trigger_histories.get(strategy)

    def __call__(self,method,path,body=None):
        action=body.get('action','') if isinstance(body,dict) else ''
        if method == 'POST' and isinstance(action, str) and action.startswith('real.'):
            parts = action.split('.')
            if len(parts) == 3 and parts[1] in set(self._hosted_strategy_ids()) and parts[2] in {'progress', 'fills', 'start', 'stop'}:
                return self._v13_request(action, path, body)
        if action=='cta.trigger_progress' and method=='POST' and path=='/v1/query':
            if (body.get('environment'),body.get('account_id'),body.get('view'))!=('PAPER','SIM','PAPER'):
                raise HTTPException(403,'触发进度需要 PAPER 模拟账户上下文')
            state=self.upstream('GET','/v1/snapshot')
            if any(body.get(key)!=state.get(key) for key in ('server_id','engine_epoch')):
                raise HTTPException(409,'后台运行代次已变化，请重新同步')
            strategy=next((row for row in state.get('strategies',[]) if row['name']==body.get('strategy')),None)
            if strategy is None:
                raise HTTPException(404,'策略实例不存在')
            if self.trigger_history is None:
                result=dict(status='unsupported',message='服务器未配置行情归档',points=[],has_more=False)
            else:
                try:
                    before=body.get('before')
                    result=self.trigger_history.page(strategy,before=before)
                except (OSError,sqlite3.Error) as exc:
                    raise HTTPException(503,'触发进度暂不可用，请重试') from exc
                except (ValueError,TypeError,KeyError) as exc:
                    raise HTTPException(400,str(exc)) from None
            return dict(result,context=dict(server_id=state['server_id'],engine_epoch=state['engine_epoch'],
                environment='PAPER',account_id='SIM',request_id=body.get('request_id')))
        if action=='cta.logs' and method=='POST' and path=='/v1/query':
            state=self('GET','/v1/snapshot')
            if any(body.get(k)!=state.get(k) for k in ('server_id','engine_epoch')):
                raise HTTPException(409,'后台代次已变化')
            view=body.get('view')
            if view=='REAL':
                if not self._real_context(body,state):raise HTTPException(403,'实盘日志账户上下文无效')
                account=state['real_account']['account_id']
            elif view=='PAPER' and body.get('environment')=='PAPER' and body.get('account_id')=='SIM':
                account='SIM'
            else:raise HTTPException(403,'日志账户上下文无效')
            try:
                error = (state['real_account'].get('cta_log_error') if view == 'REAL' else None) or state.get('cta_log_error')
                if error:raise HTTPException(503,error)
                self.log_history.sync(state,force=True)
                result=self.log_history.page(view,account,before=body.get('before'),limit=body.get('limit',200),strategy=body.get('strategy'), symbol=body.get('symbol'))
            except (ValueError,TypeError,KeyError) as exc:raise HTTPException(400,str(exc)) from None
            return dict(result,context=dict(server_id=state['server_id'],engine_epoch=state['engine_epoch'],
                environment=view,account_id=account,request_id=body.get('request_id')))
        if isinstance(action,str) and action.startswith('real.probe.') and method=='POST' and path in {'/v1/query','/v1/commands'}:
            if self.probe is None:raise HTTPException(403,'实盘测试策略尚未接入')
            state=self._probe_source(self.probe._probe_symbol())
            if any(body.get(k)!=state.get(k) for k in ('server_id','engine_epoch')):raise HTTPException(409,'后台代次已变化')
            if not self._real_context(body,state):raise HTTPException(403,'实盘测试需要REAL账户上下文')
            verb=action.removeprefix('real.probe.')
            if (path=='/v1/commands')!=(verb in {'init','start','stop','edit'}):raise HTTPException(403,'测试策略读写接口不匹配')
            try:
                if verb=='status':result=self.probe.snapshot()
                elif verb=='preview_start':result=self.probe.preview_start(state)
                elif verb=='records':result=dict(records=self.probe.records(body.get('after',0),body.get('limit',200),body.get('run_id')))
                else:
                    expiry=body.get('expires_at')
                    if not isinstance(expiry,(int,float)) or not math.isfinite(expiry) or not __import__('time').time()<expiry<=__import__('time').time()+60:raise ValueError('测试策略请求已过期')
                    if body.get('strategy_id')!='real_minute_order_probe':raise ValueError('实盘策略身份不匹配')
                    result=self.probe.control(verb,state,body.get('parameters'),confirmed=body.get('confirmed') is True,quote_id=body.get('quote_id'),confirmation_token=body.get('confirmation_token'))
            except (ValueError,TypeError,KeyError) as exc:raise HTTPException(400,str(exc)) from None
            return dict(result,context=dict(server_id=state['server_id'],engine_epoch=state['engine_epoch'],environment='REAL',account_id=state['real_account']['account_id'],request_id=body.get('request_id')))
        if isinstance(action,str) and action.startswith('real.margin.') and method=='POST' and path in {'/v1/query','/v1/commands'}:
            if self.management is None:raise HTTPException(403,'实盘配置尚未启用')
            state=self.upstream('GET','/v1/snapshot')
            if self.reader:state=dict(state,real_account=self.reader.snapshot())
            if any(body.get(k)!=state.get(k) for k in ('server_id','engine_epoch')):raise HTTPException(409,'后台代次已变化')
            if not self._real_context(body,state):raise HTTPException(403,'实盘配置账户上下文无效')
            verb=action.removeprefix('real.margin.')
            if (path=='/v1/commands')!=(verb=='commit'):raise HTTPException(403,'实盘配置读写接口不匹配')
            try:
                if verb=='preview':result=self.management.prepare(state,body.get('ticket',{}))
                elif verb=='status':result=self.management.status(body.get('quote_id'),state)
                elif verb=='list':result=dict(tickets=self.management.list(state))
                elif verb=='commit':
                    expiry=body.get('expires_at')
                    if not isinstance(expiry,(int,float)) or not math.isfinite(expiry) or not __import__('time').time()<expiry<=__import__('time').time()+60:raise ValueError('配置请求已过期')
                    result=self.management.commit(body.get('quote_id'),state,confirmed=body.get('confirmed') is True,confirmation_token=body.get('confirmation_token'))
                    if self.reader:self.reader.request_refresh()
                else:raise ValueError('未知配置操作')
                if self.reader and verb in {'commit','status'}:
                    self.reader.publish_management_readback(result)
            except (ValueError,TypeError,KeyError,PrivateRequestRejected) as exc:raise HTTPException(400,str(exc)) from None
            return dict(result,context=dict(server_id=state['server_id'],engine_epoch=state['engine_epoch'],environment='REAL',account_id=state['real_account']['account_id'],request_id=body.get('request_id')))
        if isinstance(action,str) and action.startswith('real.transfer.') and method=='POST' and path in {'/v1/query','/v1/commands'}:
            if self.transfers is None:raise HTTPException(403,'人工划转尚未启用')
            state=self.upstream('GET','/v1/snapshot')
            if self.reader:state=dict(state,real_account=self.reader.snapshot())
            if any(body.get(k)!=state.get(k) for k in ('server_id','engine_epoch')):raise HTTPException(409,'后台代次已变化')
            if not self._real_context(body,state):raise HTTPException(403,'划转需要明确选择实盘账户')
            verb=action.removeprefix('real.transfer.')
            if (path=='/v1/commands')!=(verb=='commit'):raise HTTPException(403,'划转读写接口不匹配')
            try:
                if verb=='preview':result=self.transfers.preview(state,body.get('ticket',{}))
                elif verb=='list':result=dict(tickets=self.transfers.list(state))
                elif verb=='status':result=self.transfers.status(body.get('quote_id'),state)
                elif verb=='commit':
                    expiry=body.get('expires_at')
                    if not isinstance(expiry,(int,float)) or not math.isfinite(expiry) or not __import__('time').time()<expiry<=__import__('time').time()+60:raise ValueError('划转请求已过期')
                    result=self.transfers.commit(body.get('quote_id'),state,confirmed=body.get('confirmed') is True,confirmation_token=body.get('confirmation_token'))
                    if self.reader:self.reader.request_refresh()
                else:raise ValueError('未知划转操作')
            except (ValueError,TypeError,KeyError) as exc:raise HTTPException(400,str(exc)) from None
            return dict(result,context=dict(server_id=state['server_id'],engine_epoch=state['engine_epoch'],environment='REAL',account_id=state['real_account']['account_id'],request_id=body.get('request_id')))
        if isinstance(action,str) and action.startswith(('real.acceptance.','real.order.')) and method=='POST' and path in {'/v1/query','/v1/commands'}:
            controller=self.trading if action.startswith('real.order.') else self.acceptance
            if controller is None:raise HTTPException(403,'实盘下单尚未启用')
            verb=action.removeprefix('real.order.' if action.startswith('real.order.') else 'real.acceptance.')
            if (path=='/v1/commands')!=(verb in {'place','cancel'}):raise HTTPException(403,'验收读写接口不匹配')
            ticket=body.get('ticket') if isinstance(body.get('ticket'),dict) else {}
            snap_sym=None
            if verb in {'form','preview','place'}:
                if body.get('quote_id') and controller is self.trading and hasattr(controller,'ticket_symbol'):
                    snap_sym=controller.ticket_symbol(body.get('quote_id'))
                if not snap_sym:
                    snap_sym=ticket.get('symbol')
                if not snap_sym and ticket.get('operation')=='close' and ticket.get('positionId') and self.reader:
                    pos=next((p for p in (self.reader.snapshot().get('positions') or []) if p.get('id')==ticket.get('positionId')),None)
                    if pos and pos.get('symbol'):
                        snap_sym=pos['symbol']
            snap_path='/v1/snapshot'
            if snap_sym:
                from ..gateway import api_symbol
                from urllib.parse import urlencode
                try:snap_path='/v1/snapshot?'+urlencode({'symbol':api_symbol(str(snap_sym))})
                except ValueError as exc:raise HTTPException(400,str(exc)) from None
            state=self.upstream('GET',snap_path)
            if self.reader:state=dict(state,real_account=self.reader.snapshot())
            if body.get('server_id')!=state.get('server_id') or body.get('engine_epoch')!=state.get('engine_epoch'):
                raise HTTPException(409,'后台代次已变化，请重新核对')
            legacy=action.startswith('real.acceptance.') and body.get('environment')=='PAPER' and body.get('account_id')=='SIM' and body.get('view')=='REAL'
            if not self._real_context(body,state) and not legacy:
                raise HTTPException(403,'实盘验收需要明确切换至REAL视图')
            try:
                if verb=='form' and controller is self.trading:result=controller.form(state,body.get('ticket',{}))
                elif verb=='preview':result=controller.preview(state,body.get('ticket',{}))
                elif verb=='list':result=dict(tickets=controller.list(state))
                elif verb=='status':result=controller.status(body.get('quote_id'),state)
                elif verb in {'place','cancel'}:
                    if not isinstance(body.get('expires_at'),(int,float)) or not math.isfinite(body['expires_at']) or not __import__('time').time()<body['expires_at']<=__import__('time').time()+60:raise ValueError('操作请求已过期或有效期无效')
                    extra=dict(confirmation_token=body.get('confirmation_token')) if verb=='place' else {}
                    identity=body.get('quote_id')
                    if verb=='cancel' and controller is self.trading and not identity:identity=controller.ticket_for_order(body.get('order_id'),state)
                    result=getattr(controller,verb)(identity,state,confirmed=body.get('confirmed') is True,**extra)
                    if self.reader:self.reader.request_refresh()
                else:raise ValueError('未知验收操作')
            except (ValueError,TypeError,KeyError) as exc:raise HTTPException(400,str(exc)) from None
            result=dict(result,context=dict(server_id=state['server_id'],engine_epoch=state['engine_epoch'],
                environment='REAL',account_id=state['real_account']['account_id'],request_id=body.get('request_id')))
            return result
        if method=='POST' and path=='/v1/commands' and isinstance(body,dict) and body.get('action')=='job.start':
            from .research_limits import validate_research_job
            try:validate_research_job(body.get('job'))
            except (ValueError,TypeError,OverflowError) as exc:raise HTTPException(400,str(exc)) from None
        if self.reader and method=='POST' and path=='/v1/query' and isinstance(body,dict) and body.get('action') in {'real.connect','real.status','real.refresh'}:
            state=self.upstream('GET','/v1/snapshot')
            state=dict(state,real_account=self.reader.snapshot())
            if body.get('server_id')!=state.get('server_id') or body.get('engine_epoch')!=state.get('engine_epoch'):
                raise HTTPException(409,'后台运行代次已变化，请重新同步')
            if not self._real_context(body,state) and not (body.get('environment')=='PAPER' and body.get('account_id')=='SIM' and body.get('view','PAPER')=='PAPER'):
                raise HTTPException(403,'只读账户查询上下文无效')
            try:result=dict(message=self.reader.connect(body.get('source'))) if body['action']=='real.connect' else dict(message=self.reader.request_refresh()) if body['action']=='real.refresh' else self.reader.snapshot()
            except ValueError as exc:raise HTTPException(400,str(exc)) from None
            result['context']=dict(server_id=state['server_id'],engine_epoch=state['engine_epoch'],
                environment=body.get('view','PAPER'),account_id=body['account_id'],request_id=body.get('request_id'))
            return result
        result=self.upstream(method,path,body)
        v13_logs = []
        is_snapshot = method=='GET' and urlsplit(path).path=='/v1/snapshot'
        if self.reader and is_snapshot:
            real=self.reader.snapshot()
            real['manual_acceptance']=self.acceptance.config() if self.acceptance else dict(enabled=False,max_notional_usdt=10)
            real['manual_transfers']=self.transfers.config() if self.transfers else dict(enabled=False)
            real['manual_trading']=self.trading.config() if self.trading else dict(enabled=False)
            if self.probe:
                probe=self.probe.snapshot();real.update(probe=probe,strategies=probe['strategies'],templates=probe['templates'])
            strategy_ids = self._discover_hosted_strategies()
            try:
                hosted = [
                    row
                    for sid in strategy_ids
                    for row in (hosted_v13(self.root, real, report_read_failure=True, strategy=sid),)
                    if row
                ]
            except (OSError, sqlite3.Error):
                hosted = []
            else:
                real['hosted_strategies'] = hosted
                real['strategies'] = [*hosted, *real.get('strategies', [])]
                real['hosted_templates'] = [{'class_name': row['className'], 'strategy': row['name'],
                                            'defaults': row['parameters']} for row in hosted]
            if self.trading:
                try:
                    activity=self.trading.activity(dict(result,real_account=real))
                    rows={o['id']:o for o in activity['orders']}
                    for o in real.get('order_history',[])+real.get('orders',[]):
                        saved=rows.get(o['id'],{});merged=dict(saved,**o)
                        for key in ('leverage','positionSide','orderType','marginCoin'):
                            if saved.get(key) is not None:merged[key]=saved[key]
                        rows[o['id']]=merged
                    real['orders']=list(rows.values());real['logs']=activity['logs']
                except ValueError:real['logs']=[]
            if self.probe:
                real['logs']+= [dict(time=e['time'],level='ERROR' if e['kind'] in {'blocked','case_rejected'} else 'INFO',source='BITGET',strategy='real_minute_order_probe',
                    message='实盘分钟测试 · '+e['kind']+' · '+str(e.get('message') or e.get('error') or e.get('phase') or e.get('case') or '')) for e in probe['events']]
            try:
                v13_logs = []
                for sid in (strategy_ids or ('v13', 'v14')):
                    rows = self._get_fill_history(sid).read(real.get('account_id')) or []
                    v13_logs.extend(dict(fill_log(fill, strategy=sid.upper()), symbol=fill['symbol']) for fill in rows)
                real['logs'] = [*real.get('logs', []), *v13_logs[-300:]]
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                real['cta_log_error'] = '实盘策略成交日志暂不可用'
            result=dict(result,real_account=real)
        if is_snapshot:
            try:self.log_history.sync(result, v13_logs=v13_logs)
            except (OSError,ValueError,sqlite3.Error):
                result=dict(result,cta_log_error='历史日志同步暂不可用，行情与策略继续运行')
            result=dict(result,cta_logs=self.log_history.page('PAPER','SIM',limit=300)['logs'])
            if result.get('real_account',{}).get('account_id'):
                real=dict(result['real_account'])
                real['cta_logs']=self.log_history.page('REAL',real['account_id'],limit=300)['logs']
                result['real_account']=real
        return result

    def _v13_request(self, action, path, body):
        strategy = action.split('.')[1]
        name = strategy.upper()
        history = self._get_trigger_history(strategy)
        fills_history = self._get_fill_history(strategy)
        verb = action.rsplit('.', 1)[1]
        if (path != ('/v1/query' if verb in {'progress', 'fills'} else '/v1/commands')
                or body.get('strategy_id') != name):
            raise HTTPException(403, f'实盘 {name} 操作路径或实例身份无效')
        state = self._probe_source()
        if any(body.get(key) != state.get(key) for key in ('server_id', 'engine_epoch')):
            raise HTTPException(409, '后台代次已变化，请刷新后再操作')
        if not self._real_context(body, state):
            raise HTTPException(403, f'实盘 {name} 账户上下文无效')
        real = state['real_account']
        try:
            if verb == 'progress':
                if history is None or not (self.root / f'real_{strategy}.sqlite').is_file():
                    raise HTTPException(404, '此账户未部署实盘 ' + name)
                result = history.page(real['account_id'], body.get('before'))
            elif verb == 'fills':
                fills = fills_history.read(real['account_id'])
                if fills is None:
                    raise HTTPException(404, f'此账户未部署实盘 {name}')
                result = {'fills': fills}
            else:
                expires = body.get('expires_at')
                now = time.time()
                if (body.get('confirmed') is not True or not isinstance(expires, (int, float))
                        or not now < expires <= now + 60):
                    raise HTTPException(403, '实盘托管确认无效或已过期')
                row = hosted_v13(self.root, real) if strategy == 'v13' else hosted_v13(self.root, real, strategy=strategy)
                if not row or not row.get('control') or row['variables']['service_status'] != 'running':
                    raise HTTPException(409, f'实盘 {name} 控制服务尚未就绪')
                if verb == 'start' and (row['variables']['pos'] is None or row['variables']['execution_blocked']):
                    raise HTTPException(409, '请等待账户与委托核对')
                account = real['account_id']
                with self._hosted_control_lock:
                    if verb == 'start':
                        self._check_hosted_peers(account, strategy)
                    args = (self.root, account, verb, body.get('revision'), body.get('request_id'))
                    result = change_v13(*args) if strategy == 'v13' else change_v13(*args, strategy=strategy)
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(503, f'实盘 {name} 状态暂不可用') from exc
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(409, str(exc)) from None
        return dict(result, context={'server_id': state['server_id'], 'engine_epoch': state['engine_epoch'],
                                    'environment': 'REAL', 'account_id': real['account_id'],
                                    'request_id': body.get('request_id')})

    def _check_hosted_peers(self, account, strategy):
        for peer in discover_hosted_strategies(self.root):
            if peer == strategy:
                continue
            path = self.root / f'real_{peer}.sqlite'
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
                db.execute('BEGIN')
                row = db.execute('SELECT document FROM state WHERE id=1').fetchone()
                state = json.loads(row[0]) if row else {}
                if state.get('live') is not True or (state.get('binding') or {}).get('account_id') != account:
                    continue
                table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='control'").fetchone()
                control = fetch_control(db) if table else None
            runtime = state.get('runtime') or {}
            if (any(state.get(key) for key in ('can_open', 'pending', 'earn_op', 'fault'))
                    or runtime.get('core_qty') or runtime.get('tactical_qty')
                    or control and control['desired'] == 'running'):
                raise ValueError(f'{peer.upper()} 正在管理此实盘子账户，请先停止并核对仓位和未决委托')

    def close(self):
        if self.trigger_history:self.trigger_history.close()
        if self.probe and self.probe.close() is False:return
        if self.management:self.management.close()
        if self.trading:self.trading.close()
        if self.transfers:self.transfers.close()
        if self.acceptance:self.acceptance.close()
        if self.reader:self.reader.close()
        self.log_history.close()
