"""Exercise the same commands/query seam used by the retained HTML terminal."""
import requests
import time

from test_paper_server import RunningServer,eventually


def query(host,action,**values):
    snap=host.snapshot()
    body=dict(action=action,environment='PAPER',account_id='SIM',server_id=snap['server_id'],
              engine_epoch=snap['engine_epoch'],view='PAPER',**values)
    response=requests.post(host.url+'/v1/query',headers=host.headers,json=body,timeout=8)
    response.raise_for_status()
    return response.json()


def wb_command(host,action,**values):
    snap=host.snapshot()
    request=host.request('strategy.create','unused')
    version=snap['registry_version'] if action in {'job.start','job.cancel','market.reconnect'} else snap['position_version']
    request.update(action=action,strategy_id=None,expected_version=version,view='PAPER',**values)
    return host.send(request)


def test_paper_manual_management_account_and_real_view_isolation(tmp_path):
    host=RunningServer(tmp_path)
    try:
        eventually(lambda:host.snapshot()['market_fresh'])
        preview=query(host,'ticket.preview',ticket={'mode':'isolated','type':'market','operation':'open','quantity':'.001'})
        assert preview['form']['enabled'] and preview['form']['maxBuy']>0
        quote=query(host,'margin.preview',mode='isolated',side='long',operation='leverage',value=5)
        result=wb_command(host,'margin.commit',token=quote['token'],confirmed=True)
        assert result['state']=='succeeded',result
        opened=wb_command(host,'manual.order',ticket={'mode':'isolated','type':'market','operation':'open','quantity':'.001','side':'long'})
        assert opened['state']=='succeeded',opened
        positioned=eventually(lambda:host.snapshot() if host.snapshot()['positions'] else None)
        assert positioned['positions'][0]['leverage']==5
        position=positioned['positions'][0]
        analysis=query(host,'account.analysis')
        assert len(analysis['ledger']['fills'])==1
        closed=wb_command(host,'manual.order',ticket={'positionId':position['id'],'mode':'isolated',
            'type':'market','operation':'close','sizing':'percent','percentage':100,'side':'long'})
        assert closed['state']=='succeeded',closed
        eventually(lambda:not host.snapshot()['positions'])
        assert len(host.snapshot()['fills'])==2
        assert host.snapshot()['real_account']['status']=='DISCONNECTED'
        bad=host.request('strategy.create','unused')
        bad.update(action='manual.order',strategy_id=None,view='REAL',expected_version=host.snapshot()['position_version'],ticket={})
        response=requests.post(host.url+'/v1/commands',headers=host.headers,json=bad,timeout=5)
        assert response.status_code==403
        assert len(host.snapshot()['fills'])==2
    finally:
        host.stop()


def test_history_import_query_backtest_are_real_independent_jobs(tmp_path):
    host=RunningServer(tmp_path)
    try:
        eventually(lambda:host.snapshot()['market_fresh'])
        csv='datetime,open,high,low,close,volume\n'+''.join(
            f'2026-11-15T{(i//60):02d}:{i%60:02d}:00+08:00,{70000+i},{70001+i},{69999+i},{70000+i},1\n'
            for i in range(120))
        imported=wb_command(host,'job.start',job={'kind':'data.import','csv':csv,'interval':'1m'})
        assert imported['state']=='succeeded',imported
        def last_job():
            jobs=host.snapshot()['jobs']
            if not jobs or jobs[0]['state'] in {'running','finishing'}:return None
            response=requests.get(host.url+'/v1/jobs/'+jobs[0]['id'],headers=host.headers,timeout=4)
            response.raise_for_status()
            return response.json()
        job=eventually(last_job,25)
        assert job['state']=='succeeded',job
        assert job['result']['imported']==120
        overview=eventually(lambda:query(host,'data.overview') if query(host,'data.overview')['database'] else None)
        assert overview['database'][0]['count']==120
        before=host.snapshot()['tick_count']
        parameters=dict(fast_window=3,slow_window=5,fixed_size=.001)
        launched=wb_command(host,'job.start',job={'kind':'backtest','class_name':'DoubleMaStrategy','parameters':parameters,
            'start':'2026-11-14T16:00:00.000Z','end':'2026-11-14T18:00:00.000Z','interval':'1m','capital':10000})
        assert launched['state']=='succeeded',launched
        job=eventually(last_job,25)
        assert job['state']=='succeeded',job
        assert job['result']['history_count']==120
        state=host.snapshot()['jobs'][0]
        assert (state['symbol'], state['vt_symbol'], state['class_name'], state['interval']) == (
            'BTCUSDT', 'BITGET_USDT-FUTURES_BTCUSDT.GLOBAL', 'DoubleMaStrategy', '1m',
        )
        assert state['start'] and state['end'] and 'progress' in state
        assert host.snapshot()['tick_count']>before
        assert not host.snapshot()['fills']
    finally:host.stop()


def test_hosted_batch_sync_uses_runtime_archive_and_keeps_per_symbol_progress(tmp_path):
    from test_market_storage import seed
    from ai_quant_factors.bitget.market_storage import runtime_archive_write_path

    path = runtime_archive_write_path(tmp_path, 'XRPUSDT')
    seed(path, 'XRPUSDT')
    host = RunningServer(tmp_path)
    try:
        launched = wb_command(host, 'job.start', job={'kind':'data.sync_batch', 'symbols':['XRPUSDT','SOLUSDT']})
        assert launched['state'] == 'succeeded', launched

        def settled():
            jobs = host.snapshot()['jobs']
            return jobs[0] if jobs and jobs[0]['state'] in {'succeeded', 'failed'} else None

        job = eventually(settled, 30)
        assert job['state'] == 'succeeded', job
        progress = job['progress']
        assert progress['done'] == progress['total'] == 2 and progress['current'] is None
        assert progress['results']['XRPUSDT']['written'] == 122
        assert progress['results']['SOLUSDT']['status'] == 'error'
        overview = eventually(lambda: query(host,'data.overview',symbol='XRPUSDT')['database'])
        assert {row['symbol'] for row in overview} == {'BITGET_USDT-FUTURES_XRPUSDT'}
        assert query(host,'data.overview',symbol='XRPUSDT')['archives'] == {'XRPUSDT':dict(path=str(path),exists=True)}
        listing = next(row for row in host.snapshot()['symbols'] if row['symbol'] == 'XRPUSDT')
        assert (listing['row_count'], listing['first_ms'], listing['last_ms']) == (120, 0, 119 * 60_000)
    finally:
        host.stop()


def test_desktop_data_window_initializes_research_before_construction(monkeypatch):
    import json
    from types import SimpleNamespace
    from vnpy_datamanager.ui import widget as native_data
    from ai_quant_factors.bitget import data_terminal, local_research_ui
    from ai_quant_factors.bitget.remote_desktop import DesktopBridge

    calls = []

    class DataPage:
        def set_favorite_symbols(self, symbols):
            calls.append(('favorites', symbols))

        def set_initial_symbol(self, symbol):
            calls.append(('initial', symbol))

        def sync_homepage_symbol(self, symbol):
            calls.append(('sync', symbol))

        def show(self): pass
        def raise_(self): pass
        def activateWindow(self): pass

    class Bridge:
        main = SimpleNamespace(event_engine=object())
        session = SimpleNamespace(snapshot={'symbol': 'SOLUSDT'})
        windows = {}
        favorite_symbols = ['ETHUSDT', 'SOLUSDT']

        @property
        def research(self):
            self.main.data = SimpleNamespace(backtester=object())
            calls.append('research')
            return self.main.data.backtester

        def _register_window(self, key, widget):
            self.windows[key] = widget

    def make_manager(main, events):
        assert main.data.backtester is not None
        calls.append('manager')
        return DataPage()

    monkeypatch.setattr(native_data, 'ManagerWidget', make_manager)
    monkeypatch.setattr(local_research_ui, 'configure_local_data', lambda *args: None)
    monkeypatch.setattr(data_terminal, 'DataTerminal', lambda native: native)
    bridge = Bridge()
    DesktopBridge.open(bridge, json.dumps(dict(action='nav', page='data', symbol='ETHUSDT')))
    DesktopBridge.open(bridge, json.dumps(dict(action='nav', page='data')))
    assert calls == [
        'research', 'manager', ('favorites', ['ETHUSDT', 'SOLUSDT']), ('initial', 'ETHUSDT'),
        ('favorites', ['ETHUSDT', 'SOLUSDT']), ('sync', 'SOLUSDT'),
    ]


def test_data_query_preserves_full_range_beyond_ten_thousand_rows(tmp_path):
    from datetime import datetime,timedelta,timezone
    host=RunningServer(tmp_path)
    try:
        start=datetime(2026,11,1,tzinfo=timezone.utc);count=12020
        csv='datetime,open,high,low,close,volume\n'+''.join(
            f'{(start+timedelta(minutes=i)).isoformat()},{[70000,70100,70000,69900][i%4]},{[70001,70101,70001,69901][i%4]},{[69999,70099,69999,69899][i%4]},{[70000,70100,70000,69900][i%4]},1\n' for i in range(count))
        def run(spec):
            result=wb_command(host,'job.start',job=spec)
            assert result['state']=='succeeded',result
            identity=result['result']['message'].rsplit('：',1)[-1]
            def finished():
                response=requests.get(host.url+'/v1/jobs/'+identity,headers=host.headers,timeout=8)
                response.raise_for_status();data=response.json()
                return data if data['state'] not in {'running','finishing'} else None
            job=eventually(finished,30)
            assert job['state']=='succeeded',job
            return job['result']
        upload=requests.post(host.url+'/v1/imports',headers=dict(host.headers,**{'Content-Type':'text/csv'}),data=csv.encode('utf-8'),timeout=8)
        upload.raise_for_status()
        assert run(dict(kind='data.import',interval='1m',upload_id=upload.json()['upload_id']))['imported']==count
        result=run(dict(kind='data.query',interval='1m',start=start.isoformat(),end=(start+timedelta(minutes=count)).isoformat()))
        assert result['count']==len(result['bars'])==count
        assert result['bars'][0]['time']==start.timestamp()
        assert result['bars'][-1]['time']==(start+timedelta(minutes=count-1)).timestamp()
        ticks=host.snapshot()['tick_count']
        result=run(dict(kind='backtest',class_name='DoubleMaStrategy',parameters=dict(fast_window=2,slow_window=3),
            interval='1m',start=start.isoformat(),end=(start+timedelta(minutes=count)).isoformat(),
            rate=0,slippage=0,slippage_rate=.0002,size=1,capital=1000000))
        assert len(result['bars'])==result['history_count']==count
        assert len(result['orders'])>10000
        from ai_quant_factors.bitget.remote_client import RemoteBacktester
        facade=RemoteBacktester(None);facade.result=result
        assert len(facade.get_history_data())==count
        assert len(facade.get_all_orders())==len(result['orders'])
        import subprocess,sys,json
        import pytest
        from test_paper_server import ROOT
        backtest_job=host.snapshot()['jobs'][0]['id']
        job_spec = json.loads((tmp_path / 'jobs' / backtest_job / 'request.json').read_text(encoding='utf-8'))['spec']
        assert job_spec['contract_spec'] == dict(quantity_step=.0001,min_qty=.0001,min_notional=5,price_step=.1)
        assert sum(row['slippage'] for row in result['daily']) == pytest.approx(
            sum(row['turnover'] for row in result['daily']) * .0002)
        report=tmp_path/'large-native-ui.json'
        ui=subprocess.run([sys.executable,str(ROOT/'tests/native_remote_ui_probe.py'),host.url,str(tmp_path),str(report),
            '--large-result-job',backtest_job],cwd=ROOT,capture_output=True,text=True,timeout=90,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        data=json.loads(report.read_text(encoding='utf-8')) if report.exists() else {}
        assert ui.returncode==0,(data,ui.stderr[-3000:])
        assert data['large_order_rows']==len(result['orders']) and data['large_history_bars']==count
        assert host.snapshot()['tick_count']>ticks
    finally:host.stop()


def test_readonly_transport_enforces_allowlist_before_outbound_io():
    from ai_quant_factors.bitget.server.real_account import ReadOnlySession
    calls=[]
    class Transport:
        def request(self,*args,**kwargs):calls.append((args,kwargs));return type('Response',(),{'status_code':200})()
        def close(self):pass
    session=ReadOnlySession(Transport(),[])
    import pytest
    for method,url in [('POST','https://api.bitget.com/api/v3/trade/place-order'),
                       ('GET','https://evil.test/api/v3/account/assets'),
                       ('GET','https://api.bitget.com/api/v3/account/assets/evil'),
                       ('GET','https://api.bitget.com/api/v3/account/set-leverage')]:
        with pytest.raises(RuntimeError):session.request(method,url)
    assert calls==[]
    session.request('GET','https://api.bitget.com/api/v3/account/assets')
    assert len(calls)==1 and calls[0][1]['allow_redirects'] is False


def test_retained_frontend_workbench_actions_are_wired(tmp_path):
    import subprocess,sys,json
    from test_paper_server import ROOT
    host=RunningServer(tmp_path)
    report=tmp_path/'full-workbench-ui.json'
    try:
        child=subprocess.run([sys.executable,str(ROOT/'tests/paper_remote_ui_probe.py'),host.url,
            str(tmp_path),str(report),'--full'],cwd=ROOT,capture_output=True,text=True,timeout=120,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        data=json.loads(report.read_text(encoding='utf-8')) if report.exists() else {}
        assert child.returncode==0,child.stdout+child.stderr+str(data)
        assert report.exists(),('GUI probe exited without a report',child.stdout,child.stderr)
        assert data['passed'] and all(data['workbench'].values()),data
        assert not data['console_errors'],data
    finally:host.stop()


def test_manual_and_strategy_scopes_and_database_lock_are_isolated(tmp_path):
    host=RunningServer(tmp_path)
    try:
        eventually(lambda:host.snapshot()['market_fresh'])
        assert wb_command(host,'manual.order',ticket={'mode':'isolated','type':'market','operation':'open',
                          'quantity':'.001','side':'short'})['state']=='succeeded'
        manual=eventually(lambda:next((p for p in host.snapshot()['positions'] if p['owner']=='MANUAL'),None))
        assert host.send(host.request('strategy.create','owner',class_name='PaperHeartbeatStrategy',
            parameters={'hold_seconds':60,'flat_seconds':1,'max_round_trips':1}))['state']=='succeeded'
        assert host.send(host.request('strategy.init','owner'))['state']=='succeeded'
        assert host.send(host.request('strategy.start','owner'))['state']=='succeeded'
        owned=eventually(lambda:next((p for p in host.snapshot()['positions'] if p['owner']=='CtaStrategy_owner'),None))
        assert host.send(host.request('strategy.create','eth_idle',class_name='PaperHeartbeatStrategy',
            symbol='ETHUSDT',parameters={}))['state']=='succeeded'
        assert host.send(host.request('strategy.edit','eth_idle',parameters={'hold_seconds':90}))['state']=='succeeded'
        forbidden=wb_command(host,'manual.order',ticket={'positionId':owned['id'],'mode':owned['mode'],
            'type':'market','operation':'close','sizing':'percent','percentage':100,'side':owned['side']})
        assert forbidden['state']=='failed'
        allowed=wb_command(host,'manual.order',ticket={'positionId':manual['id'],'mode':manual['mode'],
            'type':'market','operation':'close','sizing':'percent','percentage':100,'side':manual['side']})
        assert allowed['state']=='succeeded',allowed
        remaining=eventually(lambda:host.snapshot()['positions'] if len(host.snapshot()['positions'])==1 else None)
        assert remaining[0]['owner']=='CtaStrategy_owner' and remaining[0]['qty']==owned['qty']
        from ai_quant_factors.bitget.file_lock import exclusive_file_lock
        before=host.snapshot()['tick_count']
        with exclusive_file_lock(tmp_path/'history-write.lock'):
            started=wb_command(host,'job.start',job={'kind':'data.import','csv':'datetime,open,high,low,close,volume\n2026-11-15T00:00:00+08:00,1,1,1,1,1'})
            assert started['state']=='succeeded'
            time.sleep(1)
            assert host.snapshot()['tick_count']>before
            assert host.snapshot()['strategies'][0]['variables']['trading']
        assert host.snapshot()['positions'][0]['owner']=='CtaStrategy_owner'
    finally:host.stop()


def test_leverage_probe_start_checks_actual_on_start_not_default_block_flag(tmp_path):
    host=RunningServer(tmp_path)
    try:
        eventually(lambda:host.snapshot()['market_fresh'])
        assert host.send(host.request('strategy.create','leverage_probe',class_name='MarginCandleProbeStrategy',
            parameters={'margin_mode':'isolated','expected_leverage':5,'entry_side':'long'}))['state']=='succeeded'
        assert host.send(host.request('strategy.init','leverage_probe'))['state']=='succeeded'
        initialized=host.snapshot()['strategies'][0]
        assert initialized['variables']['execution_blocked'] is False
        result=host.send(host.request('strategy.start','leverage_probe'))
        assert result['state']=='succeeded',result
        running=host.snapshot()['strategies'][0]
        assert running['variables']['trading'] is True and running['variables']['execution_blocked'] is False
        time.sleep(.6)
        assert host.send(host.request('strategy.stop','leverage_probe'))['state']=='succeeded'
        restarted=host.send(host.request('strategy.start','leverage_probe'))
        assert restarted['state']=='succeeded',restarted
        assert host.snapshot()['strategies'][0]['variables']['test_run_count']==2
    finally:host.stop()
