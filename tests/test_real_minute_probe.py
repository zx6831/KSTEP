"""Finite live strategy tests: injected fakes, no secrets or network."""
from copy import deepcopy
from decimal import Decimal
import pytest
from ai_quant_factors.bitget.server.real_minute_probe import RealMinuteOrderProbe,cases,DEFAULTS,minimum_quantity


class Exchange:
    def __init__(self):self.calls=[];self.orders={};self.config_status='confirmed';self.cancel_pending=False
    def prepare(self,s,t):
        self.calls.append(('preview_leverage',t));return dict(quote_id='config',before='20',expected=t['value'],preview={},payload={},confirmation_token='fake')
    def commit(self,*a,**kw):self.calls.append(('leverage',None));return dict(status=self.config_status,message='fake configuration')
    def preview(self,s,t):
        identity=str(len(self.orders)+1);payload=dict(qty=t['quantity'],price=t['price'],marginMode=t['mode'],side=t['side'],timeInForce=t['time_in_force'],clientOid='fake-'+identity)
        q=dict(quote_id=identity,payload=payload,confirmation_token='fake',phase='prepared',exchange_order=dict(cumExecQty='0'))
        self.orders[identity]=q;return deepcopy(q)
    def place(self,identity,*a,**kw):self.calls.append(('place',identity));self.orders[identity].update(phase='live',order_id=identity);return deepcopy(self.orders[identity])
    def status(self,identity,*a):self.calls.append(('read',identity));return deepcopy(self.orders[identity])
    def refresh_for_probe(self,s):self.calls.append(('refresh_private',None));return s
    def cancel(self,identity,*a,**kw):
        self.calls.append(('cancel',identity))
        if not self.cancel_pending:self.orders[identity]['phase']='cancelled'
        return deepcopy(self.orders[identity])


@pytest.fixture
def fixture(tmp_path):
    clock=[1800000000.0] # exact minute boundary
    def snapshot():
        minute=int(clock[0]//60)*60
        return dict(server_id='s',engine_epoch='e',market_source='BITGET_PUBLIC',market_fresh=True,generated_at=clock[0],
            charts={'1m':[dict(time=minute-120),dict(time=minute-60),dict(time=minute)]},
            bids=[dict(price=65000)],asks=[dict(price=65001)],instrument_specs={'BTCUSDT':dict(minOrderAmount='5',minOrderQty='.0001',quantityMultiplier='.0001',priceMultiplier='.1',maxLeverage='125')},
            real_account=dict(account_id='real-fake',status='READY',received_at=clock[0],positions=[],orders=[],settings=dict(holdMode='hedge_mode')))
    exchange=Exchange();probe=RealMinuteOrderProbe(tmp_path,snapshot,exchange,exchange,worker=False,clock=lambda:clock[0])
    yield probe,exchange,clock,snapshot
    probe.close()


def start(f):
    p,x,c,s=f;p.control('init',s());q=p.preview_start(s());p.control('start',s(),confirmed=True,quote_id=q['quote_id'],confirmation_token=q['confirmation_token'])


def minute(f):
    p,x,c,s=f;c[0]=int(c[0]//60)*60+60;p.tick(s());c[0]+=1;p.tick(s())


def test_stopped_install_init_and_historical_bars_never_write(fixture):
    p,x,c,s=fixture
    for _ in range(3):minute(fixture)
    p.control('init',s());p.tick(s())
    assert not x.calls and p.snapshot()['state']['status']=='stopped'
    with pytest.raises(ValueError):p.control('start',s())
    start(fixture);p.tick(s());assert not x.calls


def test_exact_twenty_case_sequence_and_next_close_cancel(fixture):
    p,x,c,s=fixture;start(fixture)
    for _ in range(21):minute(fixture)
    assert p.state['status']=='completed'
    placed=[v for k,v in x.calls if k=='place'];cancelled=[v for k,v in x.calls if k=='cancel']
    assert len(placed)==len(cancelled)==20 and len(set(placed))==20
    for index,case in enumerate(cases(DEFAULTS)):
        q=x.orders[str(index+1)]
        assert q['payload']['price']==case['price'] and q['payload']['marginMode']==case['mode'] and q['payload']['timeInForce']=='post_only'
        assert Decimal(q['payload']['qty'])== (Decimal(5) if case['side']=='long' else Decimal('.0001'))
    records=p.records(limit=500)
    assert sum(e['kind']=='order_receipt' for e in records)==20
    assert sum(e['kind']=='cancel_receipt' for e in records)==20
    assert all(next(e['time'] for e in records if e['kind']=='cancel_requested' and e['quote_id']==i)>=next(e['time'] for e in records if e['kind']=='order_prepared' and e['quote_id']==i)+59 for i in placed)


def test_cancel_ack_is_not_final_and_unknown_does_not_repeat(fixture):
    p,x,c,s=fixture;start(fixture);minute(fixture);x.cancel_pending=True;minute(fixture)
    for _ in range(4):minute(fixture)
    assert len([a for a in x.calls if a[0]=='place'])==1
    assert len([a for a in x.calls if a[0]=='cancel'])==1
    assert p.state['active']
    x.orders['1']['phase']='cancelled';minute(fixture)
    assert len([a for a in x.calls if a[0]=='place'])==2


def test_partial_fill_cancels_remainder_and_stops_without_hedge(fixture):
    p,x,c,s=fixture;start(fixture);minute(fixture)
    x.orders['1'].update(phase='partially_filled',has_fill=True,exchange_order=dict(cumExecQty='0.1'))
    c[0]+=2;p.tick(s());c[0]+=1;p.tick(s())
    assert p.state['status']=='stopped' and p.state['filled_qty']==.1
    assert len([a for a in x.calls if a[0]=='place'])==1 and len([a for a in x.calls if a[0]=='cancel'])==1


def test_repeated_ticks_and_stale_or_gapped_bars_never_replay_orders(fixture):
    p,x,c,s=fixture;start(fixture);minute(fixture)
    for _ in range(10):p.tick(s())
    assert len([a for a in x.calls if a[0]=='place'])==1
    c[0]+=180;p.tick(s());c[0]+=1;p.tick(s())
    assert len([a for a in x.calls if a[0]=='place'])==2


def test_unknown_leverage_halts_before_order(fixture):
    p,x,c,s=fixture;start(fixture);x.config_status='unknown';minute(fixture)
    assert p.state['status']=='blocked' and not [a for a in x.calls if a[0]=='place']


def test_restarts_pause_with_owned_order_and_never_resume(fixture,tmp_path):
    p,x,c,s=fixture;start(fixture);minute(fixture);p.close()
    newer=RealMinuteOrderProbe(tmp_path,s,x,x,worker=False,clock=lambda:c[0])
    try:
        before=len(x.calls);c[0]+=60;newer.tick(s())
        assert newer.state['status']=='recovery_required' and len(x.calls)==before
        newer.control('stop',s(),confirmed=True);newer.tick(s());c[0]+=1;newer.tick(s())
        assert newer.state['status']=='stopped' and len([a for a in x.calls if a[0]=='place'])==1
    finally:newer.close()
    # The fixture already closed its original instance.
    p.close=lambda:None


def test_only_one_api_instance_owns_execution(fixture,tmp_path):
    p,x,c,s=fixture;other=RealMinuteOrderProbe(tmp_path,s,x,x,worker=False,clock=lambda:c[0])
    try:
        assert not other.leader
        with pytest.raises(ValueError):other.control('start',s(),confirmed=True)
        start(fixture);minute(fixture);other.tick(s())
        assert len([a for a in x.calls if a[0]=='place'])==1
    finally:other.close()


def test_start_quote_expiry_and_parameter_changes_never_authorize(fixture):
    p,x,c,s=fixture;p.control('init',s());q=p.preview_start(s());c[0]+=31
    with pytest.raises(ValueError):p.control('start',s(),confirmed=True,quote_id=q['quote_id'],confirmation_token=q['confirmation_token'])
    q=p.preview_start(s());p.control('edit',s(),dict(DEFAULTS,max_leverage=2));p.control('init',s())
    with pytest.raises(ValueError):p.control('start',s(),confirmed=True,quote_id=q['quote_id'],confirmation_token=q['confirmation_token'])
    assert not x.calls


def test_start_quote_cannot_be_reused_for_another_run(fixture):
    p,x,c,s=fixture;p.control('init',s());q=p.preview_start(s())
    p.control('start',s(),confirmed=True,quote_id=q['quote_id'],confirmation_token=q['confirmation_token'])
    p.control('stop',s(),confirmed=True);p.tick(s())
    with pytest.raises(ValueError,match='已使用'):p.control('start',s(),confirmed=True,quote_id=q['quote_id'],confirmation_token=q['confirmation_token'])
    assert not x.calls


def test_stop_while_queued_for_rest_lock_is_checked_at_transport_boundary():
    import threading
    from types import SimpleNamespace
    from ai_quant_factors.bitget.private import BitgetPrivateClient,PrivateWriteCancelled
    from ai_quant_factors.bitget.server.real_operations import probe_authorization
    c=BitgetPrivateClient('fake','fake','fake');sent=[];errors=[];stop=threading.Event();entered=threading.Event()
    c.session=SimpleNamespace(request=lambda *a,**kw:sent.append(True),close=lambda:None)
    c.lock.acquire()
    def submit():
        with probe_authorization('fake-run',lambda:not stop.is_set()):
            entered.set()
            try:c.place_order(dict(symbol='BTCUSDT'))
            except Exception as e:errors.append(e)
    thread=threading.Thread(target=submit);thread.start();assert entered.wait(1)
    stop.set();c.lock.release();thread.join(3)
    assert not thread.is_alive() and not sent and len(errors)==1 and isinstance(errors[0],PrivateWriteCancelled)
    c.close()


def test_stop_during_leverage_readback_does_not_place(fixture):
    p,x,c,s=fixture;start(fixture)
    original=x.commit
    def stop_inside(*a,**kw):p.control('stop',s(),confirmed=True);return original(*a,**kw)
    x.commit=stop_inside;minute(fixture)
    assert not [a for a in x.calls if a[0]=='place'] and p.state['status']=='stopped'


def test_cancelled_with_fills_still_stops_and_never_opens_next(fixture):
    p,x,c,s=fixture;start(fixture);minute(fixture)
    x.orders['1'].update(phase='cancelled',exchange_order=dict(cumExecQty='.1'))
    minute(fixture)
    assert p.state['status']=='stopped' and len([a for a in x.calls if a[0]=='place'])==1


def test_fill_after_cancel_ack_is_irreversible_and_does_not_advance(fixture):
    p,x,c,s=fixture;start(fixture);minute(fixture);x.cancel_pending=True;minute(fixture)
    x.orders['1'].update(phase='cancelled',exchange_order=dict(cumExecQty='.1'))
    c[0]+=1;p.tick(s())
    assert p.state['status']=='stopped' and p.state['fill_seen']
    x.orders['1']['exchange_order']['cumExecQty']='0';minute(fixture)
    assert p.state['status']=='stopped' and len([a for a in x.calls if a[0]=='place'])==1


def test_late_bar_and_minimum_above_cap_are_not_executed(fixture):
    p,x,c,s=fixture;start(fixture);c[0]+=80;p.tick(s());assert not [a for a in x.calls if a[0]=='place']
    assert any(e['kind']=='stale_bar_skipped' for e in p.records())
    p.control('stop',s(),confirmed=True);p.tick(s());p.control('edit',s(),dict(DEFAULTS,max_notional_usdt='4'));p.control('init',s());q=p.preview_start(s())
    with pytest.raises(ValueError,match='最小委托'):p.control('start',s(),confirmed=True,quote_id=q['quote_id'],confirmation_token=q['confirmation_token'])


def test_post_leverage_private_refresh_and_failed_budget_do_not_place(fixture):
    p,x,c,s=fixture;start(fixture);seen=[]
    def fresh(snapshot):
        seen.append(True);snapshot['real_account']['account']=dict(available=0);return snapshot
    def refuse(snapshot,ticket):
        assert seen and snapshot['real_account']['account']['available']==0
        raise ValueError('新保证金不足')
    x.refresh_for_probe=fresh;x.preview=refuse;minute(fixture)
    assert not [a for a in x.calls if a[0]=='place']
    assert any(e['kind']=='case_rejected' and '保证金' in e['error'] for e in p.records())


def test_api_install_is_stopped_and_rejects_paper_namespace(tmp_path):
    import json
    from test_live_acceptance import state
    from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge
    from fastapi import HTTPException
    (tmp_path/'manual_trading.json').write_text(json.dumps(dict(enabled=True,max_notional_usdt=10)))
    s=state();bridge=ReadOnlyBridge(lambda *a:s,tmp_path,tmp_path)
    try:
        base=dict(server_id='s',engine_epoch='e',environment='REAL',account_id=s['real_account']['account_id'],view='REAL',action='real.probe.status')
        assert bridge('POST','/v1/query',base)['state']['status']=='stopped'
        assert bridge.trading.client is None and bridge.management.client is None
        with pytest.raises(HTTPException):bridge('POST','/v1/query',dict(base,environment='PAPER',account_id='SIM'))
        with pytest.raises(HTTPException):bridge('POST','/v1/query',dict(base,action='real.probe.start'))
    finally:bridge.close()


def test_process_crash_after_send_leaves_run_paused_without_new_send(tmp_path):
    import os,subprocess,sys
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    script=r'''
import os,sys
from test_real_minute_probe import Exchange
from ai_quant_factors.bitget.server.real_minute_probe import RealMinuteOrderProbe
clock=[1800000000.0]
def source():
 m=int(clock[0]//60)*60
 return dict(server_id='s',engine_epoch='e',market_source='BITGET_PUBLIC',market_fresh=True,generated_at=clock[0],charts={'1m':[dict(time=m-60),dict(time=m)]},bids=[dict(price=65000)],asks=[dict(price=65001)],instrument_specs={'BTCUSDT':dict(minOrderAmount='5',minOrderQty='.0001',quantityMultiplier='.0001',priceMultiplier='.1')},real_account=dict(account_id='real-fake',status='READY',received_at=clock[0],positions=[],orders=[],settings=dict(holdMode='hedge_mode')))
class DiesAfterSend(Exchange):
 def place(self,*a,**k):
  super().place(*a,**k)
  os._exit(17)
x=DiesAfterSend();p=RealMinuteOrderProbe(sys.argv[1],source,x,x,worker=False,clock=lambda:clock[0]);p.control('init',source());q=p.preview_start(source());p.control('start',source(),confirmed=True,quote_id=q['quote_id'],confirmation_token=q['confirmation_token']);clock[0]+=60;p.tick(source())
'''
    env=dict(os.environ,PYTHONPATH=str(root/'src')+os.pathsep+str(root/'tests'))
    child=subprocess.run([sys.executable,'-c',script,str(tmp_path)],env=env,capture_output=True,text=True,timeout=30)
    assert child.returncode==17,child.stderr
    x=Exchange();p=RealMinuteOrderProbe(tmp_path,lambda:{},x,x,worker=False)
    try:
        assert p.state['status']=='recovery_required' and p.state['active']['quote_id']=='1'
        p.tick({});assert not x.calls
    finally:p.close()


def test_unknown_order_is_only_read_then_cancelled_once_when_found(fixture):
    p,x,c,s=fixture;start(fixture);minute(fixture);x.orders['1']['phase']='unknown'
    minute(fixture);assert not [a for a in x.calls if a[0]=='cancel']
    x.orders['1']['phase']='live';c[0]+=1;p.tick(s());c[0]+=1;p.tick(s())
    assert len([a for a in x.calls if a[0]=='cancel'])==1


def test_real_controllers_are_reused_with_fake_private_transport(tmp_path,monkeypatch):
    import hashlib,time
    from ai_quant_factors.bitget.server.manual_trading import ManualTrading
    from ai_quant_factors.bitget.server.real_management import RealManagement
    clock=[1800000000.0];monkeypatch.setattr(time,'time',lambda:clock[0])
    class Private:
        key='fake-only'
        def __init__(self):self.orders={};self.cross='20';self.long='20';self.short='20';self.setters=[];self.on_estimate=None
        def get_account_settings(self):return dict(uid='fake',holdMode='hedge_mode',symbolConfigList=[dict(category='USDT-FUTURES',symbol='BTCUSDT',marginMode='crossed',leverage=self.cross),dict(category='USDT-FUTURES',symbol='BTCUSDT',marginMode='isolated',longLeverage=self.long,shortLeverage=self.short)])
        def get_positions(self,*a):return dict(list=[])
        def get_unfilled_orders(self,*a):return dict(list=[o for o in self.orders.values() if o['orderStatus']=='live'])
        def get_account_assets(self):return dict(accountEquity='20',usdtEquity='20',assets=[dict(coin='USDT',available='20',balance='20')])
        def get_account_info(self):return dict(permissions=['uta_mgt'],permType='read-and-write')
        def preview_leverage(self,p):return dict(requiredMargin='0',marginChange='0')
        def set_leverage(self,p):
            self.setters.append(p)
            if p['marginMode']=='crossed':self.cross=p['leverage']
            elif p['posSide']=='long':self.long=p['leverage']
            else:self.short=p['leverage']
        def get_max_open_available(self,p):
            if self.on_estimate:self.on_estimate()
            leverage=self.cross if p['marginMode']=='crossed' else self.long if p['side']=='buy' else self.short
            cost=Decimal(p['price'])*Decimal(p['size'])/Decimal(leverage)
            return dict(available='20',buyOpenCost=str(cost) if p['side']=='buy' else '',sellOpenCost=str(cost) if p['side']=='sell' else '',maxBuyOpen='100',maxSellOpen='100')
        def place_order(self,p):
            i=str(len(self.orders)+1);self.orders[i]=dict(p,orderId=i,orderStatus='live',cumExecQty='0');return dict(orderId=i)
        def get_order_info(self,client_oid=None,**kw):return next(deepcopy(o) for o in self.orders.values() if o['clientOid']==client_oid)
        def cancel_order(self,client_oid=None,**kw):
            row=next(o for o in self.orders.values() if o['clientOid']==client_oid);row['orderStatus']='cancelled';return dict(orderId=row['orderId'])
        def close(self):pass
    (tmp_path/'manual_trading.json').write_text('{"enabled":true,"max_notional_usdt":10}')
    private=Private();trading=ManualTrading(tmp_path,client_factory=lambda:private);management=RealManagement(tmp_path,client_factory=lambda:private)
    def snapshot():
        minute=int(clock[0]//60)*60
        return dict(server_id='s',engine_epoch='e',market_source='BITGET_PUBLIC',market_fresh=True,generated_at=clock[0],charts={'1m':[dict(time=minute-60),dict(time=minute)]},
            bids=[dict(price=65000)],asks=[dict(price=65001)],instrument_specs={'BTCUSDT':dict(minOrderAmount='5',minOrderQty='.0001',quantityMultiplier='.0001',priceMultiplier='.1',maxLeverage='125')},
            real_account=dict(account_id='REAL_'+hashlib.sha256(private.key.encode()).hexdigest()[:12],status='READY',received_at=clock[0],positions=[],orders=[],account=dict(available=20),settings=private.get_account_settings()))
    p=RealMinuteOrderProbe(tmp_path,snapshot,trading,management,worker=False,clock=lambda:clock[0])
    try:
        f=(p,private,clock,snapshot);start(f);minute(f);minute(f)
        assert len(private.orders)==2 and len(private.setters)==2
        assert private.orders['1']['orderStatus']=='cancelled' and private.orders['2']['marginMode']=='isolated'
        assert all(o['timeInForce']=='post_only' for o in private.orders.values())
        audit=p.records(limit=500)
        assert next(e for e in audit if e['kind']=='order_prepared')['estimate']['cost']=='5'
        assert next(e for e in audit if e['kind']=='order_receipt')['submission_estimate']['cost']=='5'
        assert next(e for e in audit if e['kind']=='leverage_receipt')['readback']['leverages']==['1']
        q=trading.preview(snapshot(),dict(price='60000',quantity='.0001',side='long'))
        with pytest.raises(ValueError,match='测试策略'):trading.place(q['quote_id'],snapshot(),confirmed=True,confirmation_token=q['confirmation_token'])
        # Pin STOP between the last fresh estimate and actual place_order I/O.
        p.control('stop',snapshot(),confirmed=True);clock[0]+=1;p.tick(snapshot());clock[0]+=1;p.tick(snapshot())
        assert p.state['status']=='stopped'
        import threading
        entered=threading.Event();release=threading.Event();estimates=[0]
        def barrier():
            estimates[0]+=1
            if estimates[0]==2:entered.set();assert release.wait(3)
        private.on_estimate=barrier;before_orders=len(private.orders);start(f);clock[0]=int(clock[0]//60)*60+60
        worker=threading.Thread(target=lambda:p.tick(snapshot()));worker.start()
        try:
            assert entered.wait(2)
            p.control('stop',snapshot(),confirmed=True);release.set();worker.join(3)
            assert not worker.is_alive() and len(private.orders)==before_orders
            clock[0]+=1;p.tick(snapshot());assert p.state['status']=='stopped'
            assert any(e['kind']=='order_receipt' and e['phase']=='expired' for e in p.records(limit=500))
        finally:release.set();worker.join(3)
    finally:p.close();trading.close();management.close()
