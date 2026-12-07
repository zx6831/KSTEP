"""REAL acceptance uses an injected fake exchange only; never credentials/network."""
import json
import time
from types import SimpleNamespace

import pytest
from ai_quant_factors.bitget.private import OrderOutcomeUnknown


def state():
    return dict(server_id='s',engine_epoch='e',market_fresh=True,generated_at=time.time(),
        bids=[dict(price=65000)],asks=[dict(price=65001)],instrument_specs=dict(BTCUSDT=dict(
            priceMultiplier='.1',quantityMultiplier='.0001',minOrderQty='.0001',minOrderAmount='5')),
        real_account=dict(status='READY',received_at=time.time(),account_id='real_test',
            account=dict(available=100),positions=[],orders=[],settings=dict(holdMode='one_way_mode')))


def controller(tmp_path,unknown=False):
    from ai_quant_factors.bitget.server.live_acceptance import LiveAcceptance
    (tmp_path/'live_acceptance.json').write_text(json.dumps(dict(enabled=True,max_notional_usdt=10)))
    class Client:
        def __init__(self):self.placed=[];self.cancelled=[];self.status='live'
        def place_order(self,payload):
            self.placed.append(payload)
            if unknown:raise OrderOutcomeUnknown('injected unknown')
            return dict(orderId='one')
        def get_order_info(self,**kwargs):return dict(orderId='one',clientOid=self.placed[0]['clientOid'],symbol='BTCUSDT',category='USDT-FUTURES',orderStatus=self.status,cumExecQty='0')
        def cancel_order(self,**kwargs):self.cancelled.append(kwargs);self.status='cancelled';return dict(orderId='one')
        def close(self):pass
    client=Client();return LiveAcceptance(tmp_path,client_factory=lambda:client),client


def test_preview_is_nonmutating_minimum_quantity_and_hard_cap(tmp_path):
    c,client=controller(tmp_path)
    quote=c.preview(state(),{})
    assert not client.placed and not client.cancelled
    assert quote['notional_usdt']<=10 and quote['payload']['timeInForce']=='post_only'
    assert float(quote['payload']['price'])<65000*.98 and quote['payload']['qty']=='0.0001'
    with pytest.raises(ValueError):c.preview(state(),dict(price=64999))
    with pytest.raises(ValueError):c.preview(state(),dict(price=61000,quantity='.01'))
    with pytest.raises(ValueError):c.place(quote['quote_id'],state(),confirmed=False)
    assert not client.placed
    c.close()


def test_same_ticket_one_order_and_only_owned_ticket_can_cancel(tmp_path):
    c,client=controller(tmp_path);s=state();q=c.preview(s,{})
    result=c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    assert result['phase']=='live' and len(client.placed)==1
    assert c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])['phase']=='live' and len(client.placed)==1
    with pytest.raises(ValueError):c.cancel('unowned',s,confirmed=True)
    assert not client.cancelled
    assert c.cancel(q['quote_id'],s,confirmed=True)['phase']=='cancelled'
    assert len(client.cancelled)==1 and client.cancelled[0]['client_oid']==q['payload']['clientOid']
    c.close()


def test_unknown_submission_never_resends_and_epoch_change_blocks(tmp_path):
    c,client=controller(tmp_path,unknown=True);s=state();q=c.preview(s,{})
    assert c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])['phase']=='unknown'
    assert c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])['phase']=='unknown' and len(client.placed)==1
    assert c.status(q['quote_id'],s)['phase']=='live' and len(client.placed)==1
    other=state();other['engine_epoch']='new'
    with pytest.raises(ValueError):c.cancel(q['quote_id'],other,confirmed=True)
    c.close()


def test_no_live_operation_when_disabled_or_private_state_stale(tmp_path):
    from ai_quant_factors.bitget.server.live_acceptance import LiveAcceptance
    c=LiveAcceptance(tmp_path,client_factory=lambda:(_ for _ in ()).throw(AssertionError('Network attempted')))
    with pytest.raises(ValueError):c.preview(state(),{})
    c.close()
    c,client=controller(tmp_path);s=state();s['real_account']['received_at']=time.time()-30
    with pytest.raises(ValueError):c.preview(s,{})
    assert not client.placed;c.close()


def test_two_api_instances_reserve_only_one_active_real_ticket(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from ai_quant_factors.bitget.server.live_acceptance import LiveAcceptance
    first,client=controller(tmp_path);second=LiveAcceptance(tmp_path,client_factory=lambda:client)
    s=state();a=first.preview(s,{});b=second.preview(s,{})
    def place(args):
        c,q=args
        try:return c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])['phase']
        except ValueError:return 'blocked'
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(place,[(first,a),(second,b)]))
    assert sorted(results)==['blocked','live'] and len(client.placed)==1
    first.close();second.close()


def test_changed_cap_nonfinite_balance_and_expired_quote_never_write(tmp_path,monkeypatch):
    c,client=controller(tmp_path);s=state();q=c.preview(s,{})
    (tmp_path/'live_acceptance.json').write_text(json.dumps(dict(enabled=True,max_notional_usdt=5)))
    with pytest.raises(ValueError):c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    s['real_account']['account']['available']='NaN'
    with pytest.raises(ValueError):c.preview(s,{})
    assert not client.placed;c.close()


def test_api_uses_explicit_real_context_and_separate_write_route(tmp_path,monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from ai_quant_factors.bitget.server.api import create_app
    c,exchange=controller(tmp_path)
    for name in ('api_token','core_token','session_key'):(tmp_path/name).write_text('fake-token')
    class Core:
        def request(self,*a,**k):return httpx.Response(200,json=state())
        def close(self):pass
    monkeypatch.setattr('ai_quant_factors.bitget.server.api.httpx.Client',lambda **k:Core())
    monkeypatch.setattr('ai_quant_factors.bitget.server.live_acceptance.LiveAcceptance',lambda root:c)
    app=create_app(root=tmp_path,core_url='http://127.0.0.1:9999')
    base=dict(server_id='s',engine_epoch='e',environment='PAPER',account_id='SIM',view='REAL',request_id='req')
    with TestClient(app,base_url='http://127.0.0.1:8875') as api:
        headers=dict(Authorization='Bearer fake-token')
        preview=api.post('/v1/query',headers=headers,json=dict(base,action='real.acceptance.preview',ticket={}))
        assert preview.status_code==200 and not exchange.placed
        body=dict(base,action='real.acceptance.place',quote_id=preview.json()['quote_id'],confirmation_token=preview.json()['confirmation_token'],confirmed=True,expires_at=time.time()+30)
        assert api.post('/v1/query',headers=headers,json=body).status_code==403
        assert api.post('/v1/commands',headers=headers,json=dict(body,view='PAPER')).status_code==403
        assert not exchange.placed
        placed=api.post('/v1/commands',headers=headers,json=body)
        assert placed.status_code==200 and placed.json()['phase']=='live' and len(exchange.placed)==1


def test_stale_api_response_cannot_overwrite_terminal_and_partial_cancel_blocks_new_order(tmp_path):
    from ai_quant_factors.bitget.server.live_acceptance import LiveAcceptance
    a,client=controller(tmp_path);b=LiveAcceptance(tmp_path,client_factory=lambda:client)
    s=state();q=a.preview(s,{});a.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    stale=b._get(q['quote_id'],s)
    original=client.get_order_info
    client.get_order_info=lambda **k:dict(original(**k),cumExecQty='.00001')
    assert a.cancel(q['quote_id'],s,confirmed=True)['phase']=='cancelled'
    stale['phase']='live'
    assert b._save(stale)['phase']=='cancelled'
    second=b.preview(s,{})
    with pytest.raises(ValueError):b.place(second['quote_id'],s,confirmed=True,confirmation_token=second['confirmation_token'])
    assert len(client.placed)==1
    a.close();b.close()


def test_transport_allows_only_fixed_exchange_paths_without_redirects():
    from ai_quant_factors.bitget.server.live_acceptance import AcceptanceTransport
    class Delegate:
        status=200
        calls=[]
        def request(self,*a,**kw):self.calls.append((a,kw));return SimpleNamespace(status_code=self.status)
        def close(self):pass
    d=Delegate();t=AcceptanceTransport(d)
    for method,url in [('POST','https://api.bitget.com/api/v3/account/set-leverage'),
        ('POST','https://evil.example/api/v3/trade/place-order'),('POST','http://api.bitget.com/api/v3/trade/place-order')]:
        with pytest.raises(ValueError):t.request(method,url)
    assert not d.calls
    t.request('POST','https://api.bitget.com/api/v3/trade/place-order')
    assert d.calls[-1][1]['allow_redirects'] is False
    d.status=302
    with pytest.raises(RuntimeError):t.request('POST','https://api.bitget.com/api/v3/trade/cancel-order')


def test_bad_numeric_preview_never_constructs_private_client(tmp_path):
    c,client=controller(tmp_path)
    with pytest.raises(ValueError):c.preview(state(),dict(price='not-a-number'))
    assert c.client is None and not client.placed
    c.close()


def test_same_ticket_two_apis_and_confirmation_and_spec_changes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from ai_quant_factors.bitget.server.live_acceptance import LiveAcceptance
    a,client=controller(tmp_path);b=LiveAcceptance(tmp_path,client_factory=lambda:client)
    s=state();q=a.preview(s,{})
    with pytest.raises(ValueError):a.place(q['quote_id'],s,confirmed=True)
    changed=state();changed['real_account']['settings']['holdMode']='hedge_mode'
    with pytest.raises(ValueError):a.place(q['quote_id'],changed,confirmed=True,confirmation_token=q['confirmation_token'])
    changed=state();changed['instrument_specs']['BTCUSDT']['quantityMultiplier']='.001'
    with pytest.raises(ValueError):a.place(q['quote_id'],changed,confirmed=True,confirmation_token=q['confirmation_token'])
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(lambda c:c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token']),[a,b]))
    assert all(r['phase'] in {'submitting','live'} for r in result) and len(client.placed)==1
    a.close();b.close()


@pytest.mark.parametrize('after_send',[False,True])
def test_process_crash_keeps_reservation_and_never_resubmits(tmp_path,after_send):
    import os,subprocess,sys
    from pathlib import Path
    from ai_quant_factors.bitget.server.live_acceptance import LiveAcceptance
    c,client=controller(tmp_path);s=state();q=c.preview(s,{});c.close()
    (tmp_path/'fixture.json').write_text(json.dumps(dict(state=s,quote=q)))
    code='''import json,os,sys,time
from pathlib import Path
from ai_quant_factors.bitget.server.live_acceptance import LiveAcceptance
root=Path(sys.argv[1]);data=json.loads((root/'fixture.json').read_text())
data['state']['generated_at']=time.time();data['state']['real_account']['received_at']=time.time()
class Client:
 def place_order(self,payload):
  (root/'fake-exchange-received').write_text(payload['clientOid'])
  os._exit(23)
def factory():
 if sys.argv[2]=='False':os._exit(23)
 return Client()
c=LiveAcceptance(root,client_factory=factory)
q=data['quote'];c.place(q['quote_id'],data['state'],confirmed=True,confirmation_token=q['confirmation_token'])
'''
    env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parents[1]/'src'))
    process=subprocess.run([sys.executable,'-c',code,str(tmp_path),str(after_send)],env=env,capture_output=True,timeout=20)
    assert process.returncode==23,process.stderr.decode(errors='replace')
    reopened=LiveAcceptance(tmp_path,client_factory=lambda:(_ for _ in ()).throw(AssertionError('resubmitted')))
    assert reopened.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])['phase']=='submitting'
    result=reopened.status(q['quote_id'],s)
    assert result['phase']=='submitting' and result['error']
    assert (tmp_path/'fake-exchange-received').exists() is after_send
    reopened.close()


def test_expired_account_change_and_cancel_ack_with_fill(tmp_path):
    c,client=controller(tmp_path);s=state();q=c.preview(s,{})
    q['expires_at']=time.time()-1;c._save(q)
    with pytest.raises(ValueError):c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    q=c.preview(s,{})
    wrong=state();wrong['real_account']['account_id']='other'
    with pytest.raises(ValueError):c.place(q['quote_id'],wrong,confirmed=True,confirmation_token=q['confirmation_token'])
    c.place(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    client.cancel_order=lambda **k:dict(orderId='one')
    assert c.cancel(q['quote_id'],s,confirmed=True)['phase']=='live'
    client.get_order_info=lambda **k:dict(orderId='one',clientOid=q['payload']['clientOid'],symbol='BTCUSDT',category='USDT-FUTURES',orderStatus='filled',cumExecQty='.0001')
    result=c.status(q['quote_id'],s)
    assert result['phase']=='filled' and result['has_fill'] and len(client.placed)==1
    c.close()
