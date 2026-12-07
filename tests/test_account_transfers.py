"""Human transfer feature is tested exclusively with a fake exchange."""
import json,time
from concurrent.futures import ThreadPoolExecutor
import pytest
from ai_quant_factors.bitget.server.account_transfers import AccountTransfers,TransferTransport


def state():
    return dict(server_id='s',engine_epoch='e',real_account=dict(account_id='fake',status='READY',received_at=time.time(),
        settings=dict(accountMode='unified'),account_identity=dict(status='READY',permission_type='read_and_write',permissions=['uta_mgt']),
        funding_account=dict(status='READY',received_at=time.time(),usdt_available=20)))


def controller(tmp_path,unknown=False):
    (tmp_path/'account_transfers.json').write_text(json.dumps(dict(enabled=True)))
    class Client:
        sent=[]
        def get_funding_assets(self):return [dict(coin='USDT',available='20',balance='20')]
        def get_account_assets(self):return dict(accountEquity='20',assets=[dict(coin='USDT',available='20',balance='20')])
        def get_max_transferable(self,*a):return dict(coin='USDT',maxTransfer='2',borrowMaxTransfer='100')
        def transfer(self,payload):
            self.sent.append(payload)
            if unknown:raise TimeoutError('injected lost response')
            return dict(transferId='fake-receipt',clientOid=payload['clientOid'])
        def close(self):pass
    c=Client();return AccountTransfers(tmp_path,client_factory=lambda:c),c


def test_preview_exact_own_account_direction_and_no_borrow(tmp_path):
    c,client=controller(tmp_path);s=state()
    q=c.preview(s,dict(fromType='spot',toType='uta',amount='10'))
    assert not client.sent and q['payload']['coin']=='USDT' and q['payload']['allowBorrow']=='no'
    assert 'fromUserId' not in q['payload'] and 'toUserId' not in q['payload']
    for ticket in [dict(fromType='spot',toType='uta',amount='21'),dict(fromType='uta',toType='spot',amount='3'),
        dict(fromType='spot',toType='uta',amount='NaN'),dict(fromType='spot',toType='uta',amount='1',toUserId='other')]:
        with pytest.raises(ValueError):c.preview(s,ticket)
    assert not client.sent;c.close()


def test_confirm_once_receipt_and_two_api_competition(tmp_path):
    a,client=controller(tmp_path);b=AccountTransfers(tmp_path,client_factory=lambda:client);s=state()
    q=a.preview(s,dict(fromType='spot',toType='uta',amount='10'))
    with pytest.raises(ValueError):a.commit(q['quote_id'],s,confirmed=True)
    def submit(c):return c.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    with ThreadPoolExecutor(2) as pool:results=list(pool.map(submit,[a,b]))
    assert len(client.sent)==1 and any(r['phase']=='accepted' for r in results)
    assert a.commit(q['quote_id'],s,confirmed=True)['transfer_id']=='fake-receipt'
    with pytest.raises(ValueError):a.preview(s,dict(fromType='spot',toType='uta',amount='1'))
    a.close();b.close()


def test_unknown_survives_reopen_and_blocks_new_transfer(tmp_path):
    c,client=controller(tmp_path,unknown=True);s=state();q=c.preview(s,dict(fromType='spot',toType='uta',amount='10'))
    assert c.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])['phase']=='unknown'
    c.close();c=AccountTransfers(tmp_path,client_factory=lambda:client)
    assert c.commit(q['quote_id'],s,confirmed=True)['phase']=='unknown' and len(client.sent)==1
    q2=c.preview(s,dict(fromType='spot',toType='uta',amount='1'))
    with pytest.raises(ValueError):c.commit(q2['quote_id'],s,confirmed=True,confirmation_token=q2['confirmation_token'])
    assert len(client.sent)==1;c.close()


def test_expired_wrong_account_and_stale_funding_never_transfer(tmp_path):
    c,client=controller(tmp_path);s=state();q=c.preview(s,dict(fromType='spot',toType='uta',amount='1'))
    changed=state();changed['real_account']['account_id']='other'
    with pytest.raises(ValueError):c.commit(q['quote_id'],changed,confirmed=True,confirmation_token=q['confirmation_token'])
    s['real_account']['funding_account']['received_at']=time.time()-60
    with pytest.raises(ValueError):c.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    s=state();q['expires_at']=time.time()-1;c._save(q)
    with pytest.raises(ValueError):c.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    assert not client.sent;c.close()


def test_transport_does_not_allow_withdrawal_or_subaccount_transfer():
    class Delegate:
        calls=[]
        def request(self,*a,**kw):self.calls.append(a);return type('Response',(),dict(status_code=200))()
    d=Delegate();t=TransferTransport(d)
    for route in ('withdrawal','sub-transfer','sub-master-transfer'):
        with pytest.raises(ValueError):t.request('POST','https://api.bitget.com/api/v3/account/'+route)
    assert not d.calls


def test_api_routes_require_real_context_and_confirmation(tmp_path):
    from fastapi import HTTPException
    from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge
    c,client=controller(tmp_path);s=state()
    bridge=ReadOnlyBridge(lambda *a:s,tmp_path,tmp_path)
    bridge.transfers.close();bridge.transfers=c
    context=dict(server_id='s',engine_epoch='e',environment='REAL',account_id=s['real_account']['account_id'],view='REAL',request_id='test')
    preview=bridge('POST','/v1/query',dict(context,action='real.transfer.preview',ticket=dict(fromType='spot',toType='uta',amount='1')))
    command=dict(context,action='real.transfer.commit',quote_id=preview['quote_id'],confirmation_token=preview['confirmation_token'],confirmed=True,expires_at=time.time()+30)
    for path,body in [('/v1/query',command),('/v1/commands',dict(command,view='PAPER')),('/v1/commands',dict(command,engine_epoch='old')),
        ('/v1/commands',dict(command,confirmed=False))]:
        with pytest.raises(HTTPException):bridge('POST',path,body)
    assert not client.sent
    assert bridge('POST','/v1/commands',command)['phase']=='accepted'
    assert len(client.sent)==1;bridge.close()
