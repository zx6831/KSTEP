"""Original Qt manager integration with a fake, isolated REAL session."""
import os,time
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from types import SimpleNamespace
from PySide6 import QtWidgets
from ai_quant_factors.bitget.real_probe_client import RealProbeMain
from ai_quant_factors.bitget.server.real_minute_probe import DEFAULTS,NAME,CLASS,cases
from ai_quant_factors.bitget.cta_ui import BitgetCtaManager, StrategyTemplateDialog


def test_original_cta_real_route_confirm_start_stop_and_export(monkeypatch):
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    class Session:
        def __init__(self):
            self.on_update=[];self.writes=[];self.queries=[]
            self.probe=dict(strategies=[dict(name=NAME,className=CLASS,symbol='BITGET_USDT-FUTURES_BTCUSDT.GLOBAL',parameters=dict(DEFAULTS),variables=dict(inited=False,trading=False,pos=0))],
                templates=[dict(class_name=CLASS,defaults=dict(DEFAULTS))],events=[])
            self.hosted=dict(name='V13',className='BtcUsdtV13StrictStrategy',read_only=True,
                symbol='BITGET_USDT-FUTURES_BTCUSDT.GLOBAL',parameters={'本金上限 (USDT)':100},
                position_pnl=dict(realized=2.125,floating=-.375,total=1.75),
                variables=dict(inited=True,trading=True,pos=-.0006,service_status='running',
                               last_bar_time='2026-11-20 03:45:00',last_reason='维持仓位'))
            self.snapshot=dict(server_id='s',engine_epoch='e',
                real_account=dict(account_id='REAL_fake',probe=self.probe,hosted_strategies=[self.hosted]))
        def refresh(self):return self.snapshot
        def query(self,action,**kw):
            self.queries.append((action,kw))
            if action=='real.probe.preview_start':return dict(parameters=dict(DEFAULTS),cases=cases(DEFAULTS),quantities=dict(long='5',short='.0001'),expires_at=time.time()+30,quote_id='fake-plan',confirmation_token='fake-token')
            if action=='real.probe.records':return dict(records=[dict(event_id=1,kind='fake-only')])
            if action=='real.v13.progress':return dict(status='ready',message='',points=[],source='real')
            if action=='real.v13.fills':return dict(context=dict(environment='REAL',account_id='REAL_fake'),fills=[])
            return self.probe
        def request(self,method,path,body):
            self.writes.append(body)
            v=self.probe['strategies'][0]['variables']
            if body['action']=='real.probe.init':v['inited']=True
            if body['action']=='real.probe.start':v['trading']=True
            if body['action']=='real.probe.stop':v['trading']=False
            return self.probe
    s=Session();base=SimpleNamespace(session=s,get_gateway=lambda name:SimpleNamespace(live_trading_enabled=True))
    main=RealProbeMain(base);widget=BitgetCtaManager(main,main.event_engine);widget.show()
    def wait(fn):
        end=time.monotonic()+6
        while time.monotonic()<end:
            app.processEvents()
            if fn():return
            time.sleep(.01)
        raise AssertionError('Original CTA REAL widget did not update')
    try:
        wait(lambda:widget.strategy_tree.topLevelItemCount()==2)
        assert '实盘' in widget.route_badge.text() and not s.writes
        assert widget.current_strategy_name()=='V13'
        assert widget.state_label.text()=='托管运行中' and widget.position_label.text()=='-0.0006 BTC'
        assert widget.total_label.text()=='+1.75 USDT'
        assert widget.realized_label.text()=='+2.125 USDT'
        assert widget.floating_label.text()=='-0.375 USDT'
        wait(lambda:any(action=='real.v13.fills' for action,_ in s.queries) and not widget.trade_history.busy)
        assert widget.floating_label.text()=='-0.375 USDT'
        s.hosted['position_pnl']={}
        s.hosted['variables']['pos']=None
        main.cta.update(s.snapshot)
        app.processEvents()
        assert widget.total_label.text()=='+1.75 USDT'
        assert widget.realized_label.text()=='+2.125 USDT'
        assert widget.floating_label.text()=='-0.375 USDT'
        assert widget.position_label.text()=='-0.0006 BTC'
        main.cta.update(dict(s.snapshot,real_account=dict(account_id='REAL_fake',probe=s.probe)))
        app.processEvents()
        assert widget.total_label.text()=='+1.75 USDT'
        assert widget._find_item('V13') is not None
        s.hosted['variables']['pos']=-.0006
        s.hosted['position_pnl']=dict(realized=2.125,floating=.375,total=2.5)
        main.cta.update(s.snapshot)
        wait(lambda:widget.total_label.text()=='+2.5 USDT')
        s.hosted['variables']['pos']=0
        s.hosted['position_pnl']=dict(floating=0)
        main.cta.update(s.snapshot)
        wait(lambda:widget.position_label.text()=='0 BTC')
        assert widget.total_label.text()=='—' and widget.floating_label.text()=='0 USDT'
        assert widget.stop_button.isHidden() and widget.instance_actions.isHidden()
        assert main.cta.start_strategy('V13') is False and main.cta.stop_strategy('V13') is False
        assert all(action in {'real.v13.progress','real.v13.fills'} for action,_ in s.queries) and not s.writes
        widget.strategy_tree.setCurrentItem(widget._find_item(NAME))
        assert all(label.text()=='—' for label in (widget.total_label,widget.realized_label,widget.floating_label))
        widget.init_button.click();wait(lambda:widget.start_button.isEnabled())
        monkeypatch.setattr(QtWidgets.QMessageBox,'question',lambda *a,**kw:QtWidgets.QMessageBox.StandardButton.No)
        widget.start_button.click();assert len(s.writes)==1 # no start on declined plan
        monkeypatch.setattr(QtWidgets.QMessageBox,'question',lambda *a,**kw:QtWidgets.QMessageBox.StandardButton.Yes)
        widget.start_button.click();wait(lambda:widget.stop_button.isEnabled())
        request=s.writes[-1];assert request['action']=='real.probe.start' and request['confirmation_token']=='fake-token'
        assert request['environment']=='REAL' and request['account_id']=='REAL_fake' and request['strategy_id']==NAME
        widget.stop_button.click();wait(lambda:not widget.stop_button.isEnabled())
        assert main.cta.collect_records()['records']==[dict(event_id=1,kind='fake-only')]
        assert all(q[1].get('view')=='REAL' for q in s.queries)
        assert all(command['strategy_id']==NAME for command in s.writes)
        s.hosted['control']={'revision':2,'start':False,'stop':True}
        s.snapshot['real_account']['hosted_templates']=[dict(class_name=s.hosted['className'],strategy='V13',defaults={})]
        main.cta.update(s.snapshot)
        def choose_template(dialog):
            dialog.class_combo.setCurrentIndex(dialog.class_combo.findData(s.hosted['className']))
            assert dialog.next_button.text()=='打开实例'
            return dialog.DialogCode.Accepted
        monkeypatch.setattr(StrategyTemplateDialog,'exec_',choose_template)
        widget.add_strategy()
        wait(lambda:widget.current_strategy_name()=='V13' and widget.stop_button.isVisible())
        widget.stop_button.click()
        assert s.writes[-1]['action']=='real.v13.stop' and s.writes[-1]['revision']==2
        assert s.writes[-1]['strategy_id']=='V13' and s.writes[-1]['confirmed'] is True
        s.hosted['control']={'revision':3,'start':True,'stop':False}
        s.hosted['variables'].update(trading=False,management_status='stopped')
        main.cta.update(s.snapshot)
        wait(lambda:widget.start_button.isVisible())
        widget.start_button.click()
        assert s.writes[-1]['action']=='real.v13.start' and s.writes[-1]['revision']==3
        main.cta.update(dict(s.snapshot,real_account=dict(account_id='another-account',probe=s.probe)))
        wait(lambda:widget._find_item('V13') is None)
    finally:widget.close();app.processEvents()
