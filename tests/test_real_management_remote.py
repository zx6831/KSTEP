"""REAL configuration regression; all setters are injected in-memory fakes."""
import json,time
import pytest
from test_live_acceptance import state
from ai_quant_factors.bitget.server.real_management import RealManagement,ManagementTransport
from ai_quant_factors.bitget.margin_management import ManagementScope


class Client:
    def __init__(self):self.sent=[];self.previewed=[];self.leverage='20';self.unknown=False
    def get_account_settings(self):return dict(uid='fake',holdMode='hedge_mode',symbolConfigList=[dict(category='USDT-FUTURES',symbol='BTCUSDT',marginMode='crossed',leverage=self.leverage),dict(category='USDT-FUTURES',symbol='BTCUSDT',marginMode='isolated',longLeverage=self.leverage,shortLeverage='7')])
    def get_positions(self,category):return dict(list=[dict(symbol='BTCUSDT',marginMode='isolated',posSide='long',total='.0001',avgPrice='60000',createdTime='1',positionBalance='1.2',leverage=self.leverage)])
    def get_account_info(self):return dict(permissions=['uta_mgt'],permType='read-and-write')
    def preview_leverage(self,p):
        self.previewed.append(p)
        assert all('.' not in str(p[k]) for k in ('leverage','longLeverage','shortLeverage') if k in p),'Native spinbox decimals must be normalized'
        return dict(requiredMargin='1.2',marginChange='0',estMaxOpen='.001')
    def set_leverage(self,p):
        self.sent.append(p)
        if self.unknown:raise TimeoutError()
        self.leverage=p.get('leverage') or p.get('longLeverage') or p['shortLeverage']
    def close(self):pass


@pytest.mark.parametrize('mode,side',[('crossed','both'),('isolated','long')])
def test_original_dialog_contract_real_leverage_with_open_position(tmp_path,mode,side):
    (tmp_path/'manual_trading.json').write_text(json.dumps(dict(enabled=True,max_notional_usdt=10)))
    client=Client();c=RealManagement(tmp_path,client_factory=lambda:client);s=state()
    q=c.prepare(s,dict(scope=ManagementScope('BTCUSDT',mode,side).to_dict(),operation='leverage',value='5.00000000'))
    assert not client.sent and q['environment']=='REAL' and q['status']=='prepared'
    assert client.previewed[0]['marginMode']==('cross' if mode=='crossed' else 'isolated')
    assert 'posSide' not in client.previewed[0]
    with pytest.raises(ValueError):c.commit(q['quote_id'],s)
    r=c.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    assert r['status']=='confirmed' and len(client.sent)==1
    assert c.commit(q['quote_id'],s,confirmed=True)['status']=='confirmed' and len(client.sent)==1
    if mode=='isolated':assert client.sent[0]['posSide']=='long' and client.sent[0]['leverage']=='5'
    c.close()


def test_unknown_configuration_survives_restart_and_never_reposts(tmp_path):
    (tmp_path/'manual_trading.json').write_text('{"enabled":true}')
    client=Client();c=RealManagement(tmp_path,client_factory=lambda:client);s=state()
    q=c.prepare(s,dict(scope=ManagementScope('BTCUSDT','crossed','both').to_dict(),operation='leverage',value='5'))
    client.unknown=True
    assert c.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])['status']=='unknown'
    c.close();c=RealManagement(tmp_path,client_factory=lambda:client)
    assert c.commit(q['quote_id'],s,confirmed=True)['status']=='unknown' and len(client.sent)==1
    c.close()


def test_management_transport_cannot_place_order_or_transfer():
    t=ManagementTransport(None)
    for path in ('trade/place-order','trade/cancel-order','account/transfer'):
        with pytest.raises(ValueError):t.request('POST','https://api.bitget.com/api/v3/'+path)


def test_real_order_rejects_paper_namespace_and_wrong_account(tmp_path):
    from test_manual_real_trading import controller
    from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge
    from fastapi import HTTPException
    c,client=controller(tmp_path);c.close();s=state();bridge=ReadOnlyBridge(lambda *a:s,tmp_path,tmp_path)
    for environment,account in [('PAPER','SIM'),('REAL','wrong')]:
        with pytest.raises(HTTPException) as exc:
            bridge('POST','/v1/query',dict(action='real.order.form',server_id='s',engine_epoch='e',environment=environment,account_id=account,view='REAL',ticket={}))
        assert exc.value.status_code==403
    bridge.close()


def test_unknown_leverage_blocks_new_order_across_operation_journals(tmp_path):
    from test_manual_real_trading import controller
    orders,order_client=controller(tmp_path);s=state();client=Client()
    c=RealManagement(tmp_path,client_factory=lambda:client)
    q=c.prepare(s,dict(scope=ManagementScope('BTCUSDT','crossed','both').to_dict(),operation='leverage',value='5'))
    client.unknown=True;c.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    order=orders.preview(s,dict(side='long',mode='crossed',price='60000',quantity='.0001'))
    with pytest.raises(ValueError,match='尚未确认'):orders.place(order['quote_id'],s,confirmed=True,confirmation_token=order['confirmation_token'])
    assert not order_client.sent;orders.close();c.close()


def test_unknown_configuration_is_prioritized_over_many_preview_records(tmp_path):
    (tmp_path/'manual_trading.json').write_text('{"enabled":true}')
    client=Client();c=RealManagement(tmp_path,client_factory=lambda:client);s=state()
    ticket=dict(scope=ManagementScope('BTCUSDT','crossed','both').to_dict(),operation='leverage',value='5')
    q=c.prepare(s,ticket);client.unknown=True
    c.commit(q['quote_id'],s,confirmed=True,confirmation_token=q['confirmation_token'])
    for _ in range(35):c.prepare(s,ticket)
    assert c.list(s)[0]['quote_id']==q['quote_id'];c.close()


def test_native_manager_restores_unknown_record_for_readonly_reconciliation():
    from types import SimpleNamespace
    from ai_quant_factors.bitget.remote_client import RemoteRealManagement
    calls=[]
    pending=dict(status='unknown',quote_id='old-id')
    def query(action,**kw):
        calls.append(action)
        return dict(tickets=[pending]) if action=='real.margin.list' else dict(status='confirmed',quote_id='old-id')
    manager=RemoteRealManagement(SimpleNamespace(snapshot=state(),on_update=[],query=query,refresh=lambda:state()))
    with pytest.raises(RuntimeError,match='尚未确认'):manager.prepare(ManagementScope('BTCUSDT','crossed','both'),'leverage','5')
    assert manager.identity=='old-id' and manager.blocking and manager.quote is None
    assert manager.reconcile()['status']=='confirmed' and calls==['real.margin.list','real.margin.status']
