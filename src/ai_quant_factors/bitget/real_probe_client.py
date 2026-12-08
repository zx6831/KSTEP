"""REAL-only adapter for the existing mature CTA manager; no local executor."""
from copy import deepcopy
import json,time,uuid
from types import SimpleNamespace
from .remote_client import ViewEvents,native_wait
from .margin import optional_number
from .strategy_catalog import normalized_strategy_symbol
from vnpy.event import Event
from vnpy.trader.object import LogData


class RealProbeCta:
    builtin_only=True
    def __init__(self,session,events):
        self.session=session;self.events=events;self.strategies={};self.classes={};self.rows=[];self.last_event_id=0
        self.hosted_names = set()
        self.hosted = {}
        self.hosted_display = {}
        self.display_scope = None
        self._last_emitted = {}
        from .cta_log_history import CtaLogHistory
        self.log_history=CtaLogHistory(session,events,'REAL')
        session.on_update.append(self.update)
    def update(self,snapshot,*,force=False):
        from vnpy_ctastrategy.base import EVENT_CTA_STRATEGY
        self.log_history.update(snapshot)
        account = snapshot.get('real_account', {})
        scope = (snapshot.get('server_id'), snapshot.get('engine_epoch'), account.get('account_id'),
                 account.get('generation'))
        scope_changed = scope != self.display_scope
        if scope_changed:
            self.hosted_display.clear()
            self.display_scope = scope
        if scope_changed or force:
            self._last_emitted.clear()
        probe = account.get('probe', {})
        self.classes={t['class_name']:t for t in probe.get('templates',[])};self.rows=probe.get('strategies',[])
        hosted = account.get('hosted_strategies')
        self.hosted = {row['name']: row for row in hosted or ()}
        if isinstance(hosted, list):
            self.hosted_display = {row['name']: self._display_row(row, account) for row in hosted}
        hosted = list(self.hosted_display.values())
        for template in account.get('hosted_templates', []):
            self.classes.setdefault(template['class_name'], template)
        names = {row['name'] for row in hosted}
        for name in self.hosted_names - names:
            self._last_emitted.pop(name, None)
            self.events.put(Event(EVENT_CTA_STRATEGY, {'strategy_name': name, 'removed': True}))
        self.hosted_names = names
        active_names = names.union(row['name'] for row in self.rows)
        for name in self._last_emitted.keys() - active_names:
            self._last_emitted.pop(name, None)
        self.strategies={}
        for row in [*hosted, *self.rows]:
            read_only = row.get('read_only') is True
            variables = dict(row['variables'])
            control = row.get('control')
            if read_only:
                variables.setdefault('management_status', (control or {}).get('status', ''))
                variables['runtime_state'] = json.dumps({'last_when': row['decision_when']}) if row.get('decision_when') else ''
                if row['name'] not in self.hosted:
                    control = None
            self.strategies[row['name']]=SimpleNamespace(**variables,strategy_name=row['name'],vt_symbol=row['symbol'])
            data = dict(strategy_name=row['name'],class_name=row['className'],
                vt_symbol=row['symbol'],parameters=row['parameters'],variables=variables,
                author=row['name'] if read_only else '实盘诊断', read_only=read_only, control=control,
                position_pnl=row.get('position_pnl'), display_pos=row.get('display_pos', variables.get('pos')))
            if self._last_emitted.get(row['name']) != data:
                self._last_emitted[row['name']] = deepcopy(data)
                self.events.put(Event(EVENT_CTA_STRATEGY, data))

    def _display_row(self, row, account):
        previous = self.hosted_display.get(row['name'], {})
        pos = optional_number(row['variables'].get('pos'))
        old_pos = previous.get('display_pos')
        positions = account.get('positions') or ()
        symbol = normalized_strategy_symbol(row.get('symbol'))
        matched = [p for p in positions if symbol and p.get('category', 'USDT-FUTURES') == 'USDT-FUTURES'
                   and normalized_strategy_symbol(p.get('symbol')) == symbol]
        opened = matched[0].get('created_ms') if pos and len(matched) == 1 else None
        old_opened = previous.get('opened')
        same_position = pos is None or (pos and old_pos and (pos > 0) == (old_pos > 0)
                                        and (opened is None or old_opened is None or opened == old_opened))
        pnl = dict(previous.get('position_pnl', {})) if same_position else {}
        pnl.update((key, value) for key, raw in (row.get('position_pnl') or {}).items()
                   if (value := optional_number(raw)) is not None)
        if pos == 0:
            pnl = {'floating': 0.0}
        return dict(row, position_pnl=pnl, display_pos=old_pos if pos is None else pos,
                    opened=(opened or old_opened) if same_position else opened)
    def init_engine(self):self.update(self.session.snapshot,force=True)
    def get_log_history(self):return self.log_history.get()
    def load_log_history(self, before=None, *, strategy=None, symbol=None):
        return self.log_history.page(before, strategy=strategy, symbol=symbol)
    def get_all_strategy_class_names(self):return list(self.classes)
    def get_strategy_class_parameters(self,name):return deepcopy(self.classes[name]['defaults'])
    def existing_strategies_for_template(self, class_name):
        return [name for name, row in self.hosted_display.items() if row.get('className') == class_name]

    def existing_strategy_for_template(self, class_name):
        names = self.existing_strategies_for_template(class_name)
        return names[0] if names else self.classes.get(class_name, {}).get('strategy')
    def load_trigger_progress(self, strategy, before=None):
        return self.session.query(f'real.{strategy.lower()}.progress', view='REAL', strategy_id=strategy, before=before)
    def supports_trade_history(self, name):
        return name in self.hosted_names or name in self.hosted
    def load_trade_history(self, name):
        return self.session.query(f'real.{name.lower()}.fills', view='REAL', strategy_id=name)
    def get_strategy_parameters(self,name):return deepcopy(next(row['parameters'] for row in self.rows if row['name']==name))
    def write_log(self,message):
        from vnpy_ctastrategy.base import EVENT_CTA_LOG
        self.events.put(Event(EVENT_CTA_LOG,LogData(msg=message,gateway_name='BITGET')))
    @native_wait
    def _send(self,verb,name,**extra):
        if not self._is_probe(name):
            return False
        try:
            s=self.session.refresh();body=dict(action='real.probe.'+verb,strategy_id=name,server_id=s['server_id'],engine_epoch=s['engine_epoch'],
                environment='REAL',account_id=s['real_account']['account_id'],view='REAL',expires_at=time.time()+30,request_id=uuid.uuid4().hex,**extra)
            # Never retry a start/stop after transport loss. Read status instead.
            try:result=self.session.request('POST','/v1/commands',body)
            except Exception:
                self.update(dict(s,real_account=dict(s['real_account'],probe=self.session.query('real.probe.status',view='REAL'))));raise
            self.update(dict(s,real_account=dict(s['real_account'],probe=result)));return True
        except Exception as exc:self.write_log(str(exc));return False
    def init_strategy(self,name):return self._send('init',name)
    def start_strategy(self,name):
        if name in self.hosted:
            return self._confirm_hosted(name, 'start')
        if not self._is_probe(name):
            return False
        from PySide6 import QtWidgets
        try:
            q=self.session.query('real.probe.preview_start',view='REAL');p=q['parameters']
            symbol = normalized_strategy_symbol(p.get('symbol')) or normalized_strategy_symbol(
                next(row['symbol'] for row in self.rows if row['name'] == name))
            coin = symbol.removesuffix('USDT')
            text=(f"实盘测试：{len(q['cases'])}步，1至{p['max_leverage']}倍；奇数全仓、偶数逐仓，先多后空。\n"
                f"开多：{q['quantities']['long']} {coin}，限价{p['buy_limit_price']} USDT/{coin}\n"
                f"开空：{q['quantities']['short']} {coin}，限价{p['sell_limit_price']} USDT/{coin}\n"
                f"单笔名义额上限{p['max_notional_usdt']} USDT。下一分钟收盘撤单后继续。\n"
                "限价单仍可能成交；出现成交后停止新单，不自动平仓。确认启动这一轮？")
            answer=QtWidgets.QMessageBox.question(None,'启动实盘测试策略',text,QtWidgets.QMessageBox.StandardButton.Yes|QtWidgets.QMessageBox.StandardButton.No,QtWidgets.QMessageBox.StandardButton.No)
            if answer!=QtWidgets.QMessageBox.StandardButton.Yes:return False
            if time.time()>q['expires_at']:raise RuntimeError('计划预览已过期，请重新启动')
            return self._send('start',name,confirmed=True,quote_id=q['quote_id'],confirmation_token=q['confirmation_token'])
        except Exception as exc:self.write_log(str(exc));return False
    def stop_strategy(self,name):
        if name in self.hosted:
            return self._confirm_hosted(name, 'stop')
        if not self._is_probe(name):
            return False
        from PySide6 import QtWidgets
        answer=QtWidgets.QMessageBox.question(None,'停止实盘测试','停止产生新委托，并撤销本测试尚未结束的委托？',QtWidgets.QMessageBox.StandardButton.Yes|QtWidgets.QMessageBox.StandardButton.No,QtWidgets.QMessageBox.StandardButton.No)
        if answer!=QtWidgets.QMessageBox.StandardButton.Yes:return False
        return self._send('stop',name,confirmed=True)
    def edit_strategy(self,name,setting):return self._send('edit',name,parameters=setting)
    def remove_strategy(self,name):self.write_log('此为内置测试实例，可停止和编辑参数');return False
    def add_strategy(self,*a):self.write_log('实盘测试实例已内置，请直接初始化或编辑参数');return False
    def _is_probe(self, name):
        return any(row['name'] == name for row in self.rows)

    def _confirm_hosted(self, name, verb):
        from PySide6 import QtWidgets

        control = self.hosted[name].get('control') or {}
        if not control.get(verb):
            return False
        snapshot = self.session.snapshot
        if verb == 'start':
            title = f'启动实盘 {name}'
            message = f'确认启动实盘 {name}？策略将从新的 15 分钟收盘起按已绑定的账户和参数执行。'
        else:
            title = f'停止实盘 {name}'
            message = f'确认停止实盘 {name}？策略暂停开仓。已有持仓继续按 15 分钟收盘规则管理至空仓。'
        box = QtWidgets.QMessageBox
        if box.question(None, title, message, box.StandardButton.Yes | box.StandardButton.No,
                        box.StandardButton.No) != box.StandardButton.Yes:
            return False
        return self._send_hosted(verb, name, snapshot, control['revision'])

    @native_wait
    def _send_hosted(self, verb, name, snapshot, revision):
        body = {'action': f'real.{name.lower()}.{verb}', 'strategy_id': name, 'revision': revision, 'confirmed': True,
                'server_id': snapshot['server_id'], 'engine_epoch': snapshot['engine_epoch'],
                'environment': 'REAL', 'view': 'REAL', 'account_id': snapshot['real_account']['account_id'],
                'expires_at': time.time() + 30, 'request_id': uuid.uuid4().hex}
        try:
            self.session.request('POST', '/v1/commands', body)
        except (RuntimeError, OSError, ValueError) as exc:
            self.write_log(f'实盘 {name} 控制结果需核对：{exc}')
            return False
        return True
    def init_all_strategies(self):
        for row in self.rows:self.init_strategy(row['name'])
    def start_all_strategies(self):
        for row in self.rows:self.start_strategy(row['name'])
    def stop_all_strategies(self):
        for row in self.rows:self.stop_strategy(row['name'])
    @native_wait
    def collect_records(self):
        records=[];cursor=0
        while True:
            page=self.session.query('real.probe.records',view='REAL',after=cursor,limit=200)['records']
            records.extend(page)
            if len(page)<200:break
            cursor=page[-1]['event_id']
        return dict(strategies=deepcopy(self.rows),records=records)
    def export_records(self):
        from PySide6 import QtWidgets
        from pathlib import Path
        name,_=QtWidgets.QFileDialog.getSaveFileName(None,'导出实盘测试记录','real-minute-probe.json','JSON (*.json)')
        if name:
            Path(name).write_text(json.dumps(self.collect_records(),ensure_ascii=False,indent=2),encoding='utf-8');self.write_log('测试记录已导出')


class RealProbeMain:
    def __init__(self,base):
        self.base=base;self.session=base.session;self.event_engine=ViewEvents();self.cta=RealProbeCta(self.session,self.event_engine)
    def get_engine(self,name):return self.cta if name=='CtaStrategy' else None
    def get_gateway(self,name):return self.base.get_gateway(name)
    def get_contract(self,symbol):return SimpleNamespace(gateway_name='BITGET',vt_symbol=symbol)
    def get_all_contracts(self):return []
    def write_log(self,message,*a):self.cta.write_log(message)
