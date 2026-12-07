"""Home-page real routes use only a fake exchange in tests."""
import json,time
import pytest
from ai_quant_factors.bitget.server.manual_trading import ManualTrading
from test_live_acceptance import state


def controller(root):
    (root/'manual_trading.json').write_text(json.dumps(dict(enabled=True,max_notional_usdt=10)))
    class Client:
        def __init__(self):self.sent=[];self.previews=[];self.available='20'
        def get_max_open_available(self,payload):
            from decimal import Decimal
            self.previews.append(payload)
            cost=Decimal(payload.get('price','60000'))*Decimal(payload['size'])/5
            maximum=Decimal(self.available)*5/Decimal(payload.get('price','60000'))
            return dict(available=self.available,buyOpenCost=str(cost) if payload['side']=='buy' else '',
                sellOpenCost=str(cost) if payload['side']=='sell' else '',maxBuyOpen=str(maximum),maxSellOpen=str(maximum))
        def place_order(self,payload):self.sent.append(payload);return dict(orderId='fake-home')
        def get_order_info(self,**k):return dict(orderId='fake-home',clientOid=self.sent[0]['clientOid'],symbol='BTCUSDT',category='USDT-FUTURES',orderStatus='cancelled',cumExecQty='0')
        def cancel_order(self,**k):return dict(orderId='fake-home')
        def close(self):pass
    client=Client();return ManualTrading(root,client_factory=lambda:client),client


def test_home_buy_sell_quotes_and_explicit_confirmation(tmp_path):
    c,client=controller(tmp_path);s=state()
    form=c.form(s,dict(type='limit',mode='isolated',price='60000',quantity='.0001',operation='open'))
    assert form['form']['buyEnabled'] and form['form']['sellEnabled'] and not client.sent
    q=form['quotes']['short'];assert q['payload']['side']=='sell' and q['payload']['marginMode']=='isolated'
    with pytest.raises(ValueError):c.place(q['quote_id'],s)
    assert not client.sent
    result=c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    assert result['order_id']=='fake-home' and len(client.sent)==1
    assert c.place(q['quote_id'],s,confirmed=True)['order_id']=='fake-home' and len(client.sent)==1
    assert c.ticket_for_order('REAL.fake-home',s)==q['quote_id']
    assert c.cancel(q['quote_id'],s,confirmed=True)['phase']=='cancelled'
    c.close()


def test_no_funds_bad_step_wrong_scope_or_missing_confirmation_never_sends(tmp_path):
    c,client=controller(tmp_path);s=state();s['real_account']['account']['available']=0
    result=c.form(s,dict(type='limit',mode='crossed',price='60000',quantity='.0001'))
    assert not result['quotes'] and not result['form']['buyEnabled'] and not client.sent
    s=state()
    for ticket in [dict(side='long',quantity='.0001',price='60000.01'),dict(side='long',quantity='.002',price='60000'),
        dict(side='long',quantity='.0001',price='60000',operation='close')]:
        with pytest.raises(ValueError):c.preview(s,ticket)
    assert not client.sent;c.close()


def test_api_home_route_and_no_file_credentials(tmp_path):
    from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge
    from ai_quant_factors.bitget.server.real_account import RealAccountReader
    c,client=controller(tmp_path);s=state();bridge=ReadOnlyBridge(lambda *a:s,tmp_path,tmp_path)
    bridge.trading.close();bridge.trading=c
    base=dict(server_id='s',engine_epoch='e',environment='REAL',account_id=s['real_account']['account_id'],view='REAL')
    form=bridge('POST','/v1/query',dict(base,action='real.order.form',ticket=dict(price='60000',quantity='.0001')))
    assert form['form']['buyEnabled'] and not client.sent
    q=form['quotes']['long']
    body=dict(base,action='real.order.place',quote_id=q['quote_id'],confirmation_token=q['confirmation_token'],confirmed=True,expires_at=time.time()+30)
    assert bridge('POST','/v1/commands',body)['order_id']=='fake-home'
    assert len(client.sent)==1;bridge.close()
    reader=object.__new__(RealAccountReader)
    for source in ('existing','readonly'):
        with pytest.raises(ValueError):reader._credentials(source)


@pytest.mark.parametrize('mode',['crossed','isolated'])
def test_leveraged_minimum_uses_exchange_margin_not_full_notional(tmp_path,mode):
    c,client=controller(tmp_path);s=state();s['real_account']['account']['available']=1.3;client.available='1.3'
    result=c.form(s,dict(type='limit',mode=mode,price='60000',quantity='.0001'))
    assert result['form']['buyEnabled'] and result['form']['sellEnabled']
    assert result['form']['costBuy']==1.2 and result['form']['costSell']==1.2
    assert all(p['marginMode']==mode for p in client.previews)
    assert not client.sent
    c.close()


def test_percentage_uses_available_margin_not_old_ten_usdt_cap(tmp_path):
    c,client=controller(tmp_path);s=state();client.available='2';s['real_account']['account']['available']=2
    result=c.form(s,dict(type='limit',mode='isolated',price='60000',percentage=100,sizeSide='short'))
    assert result['form']['quantity']=='0.0001' # floor(2*5/60000 / .0001)*.0001
    assert result['form']['costSell']==1.2
    assert result['quotes']['short']['payload']['qty']=='0.0001'
    assert not client.sent;c.close()


def test_cancelled_order_and_lifecycle_log_survive_preview_churn_and_restart(tmp_path):
    c,client=controller(tmp_path);s=state()
    q=c.preview(s,dict(side='long',mode='crossed',price='60000',quantity='.0001'))
    c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    c.cancel(q['quote_id'],s,confirmed=True)
    for _ in range(35):c.preview(s,dict(side='long',mode='isolated',price='60000',quantity='.0001'))
    c.close();c=ManualTrading(tmp_path,client_factory=lambda:client)
    history=c.activity(s)
    assert any(o['id']=='REAL.fake-home' and o['status']=='cancelled' and not o['active'] for o in history['orders'])
    assert {'submitting','live','cancel_requested','cancelled'}<=set(l['phase'] for l in history['logs'])
    assert all(l['source']=='BITGET' for l in history['logs']);c.close()


@pytest.mark.parametrize('cost',['',None,'0','NaN','Infinity'])
def test_unknown_or_invalid_exchange_cost_never_enables_order(tmp_path,cost):
    c,client=controller(tmp_path)
    client.get_max_open_available=lambda p:dict(available='20',buyOpenCost=cost,sellOpenCost=cost,maxBuyOpen='1',maxSellOpen='1')
    f=c.form(state(),dict(price='50000',quantity='.0001'))
    assert not f['quotes'] and not client.sent;c.close()


def test_exact_five_usdt_minimum_and_five_x_margin(tmp_path):
    c,client=controller(tmp_path);s=state();client.available='1';s['real_account']['account']['available']=1
    f=c.form(s,dict(price='50000',quantity='.0001'))
    assert f['form']['buyEnabled'] and f['form']['costBuy']==1
    assert f['quotes']['long']['notional_usdt']==5
    s['real_account']['account']['available']=.99
    assert not c.form(s,dict(price='50000',quantity='.0001'))['quotes']
    c.close()


def test_activity_snapshot_does_not_wait_for_an_inflight_exchange_write(tmp_path):
    import threading
    c,client=controller(tmp_path);s=state();c.activity(s)
    entered=threading.Event();release=threading.Event()
    def writer():
        with c.lock:entered.set();release.wait(3)
    t=threading.Thread(target=writer);t.start();assert entered.wait(1)
    try:
        start=time.monotonic();assert c.activity(s)==dict(orders=[],logs=[])
        assert time.monotonic()-start<.1
    finally:release.set();t.join();c.close()


def test_explicit_http_business_rejection_is_not_unknown_and_redacts_secrets():
    from ai_quant_factors.bitget.private import BitgetPrivateClient,PrivateRequestRejected
    import requests
    from types import SimpleNamespace
    c=BitgetPrivateClient('dummy-key','dummy-secret','dummy-pass')
    def fail():raise requests.HTTPError('400')
    response=SimpleNamespace(status_code=400,raise_for_status=fail,json=lambda:dict(code='400172',msg='bad argument dummy-secret dummy-key dummy-pass'))
    c.session=SimpleNamespace(request=lambda *a,**k:response,close=lambda:None)
    with pytest.raises(PrivateRequestRejected) as e:c.place_order(dict(symbol='BTCUSDT'))
    assert '400172' in str(e.value) and 'dummy-' not in str(e.value)
    c.close()
