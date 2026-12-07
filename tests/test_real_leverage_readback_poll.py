from copy import deepcopy
from types import SimpleNamespace
import pytest
from ai_quant_factors.bitget.remote_client import RemoteRealManagement
from test_live_acceptance import state

def manager_case(statuses):
    calls=[];s=state();s['real_account']['generation']=1
    q=dict(token='q',quote_id='q',confirmation_token='t',scope=dict(symbol='BTCUSDT',margin_mode='isolated',pos_side='long'))
    def query(action,**kw):
        calls.append(action);return dict(q,status=statuses.pop(0) if len(statuses)>1 else statuses[0],account_id=s['real_account']['account_id'],server_id=s['server_id'],engine_epoch=s['engine_epoch'])
    session=SimpleNamespace(snapshot=s,on_update=[],refresh=lambda:deepcopy(s),query=query,_pause=lambda n:None)
    session.request=lambda *args:calls.append('write') or dict(q,status='confirming')
    m=RemoteRealManagement(session);m.quote=deepcopy(q);m.identity='q'
    return m,session,calls

def test_native_commit_automatically_reads_lagging_configuration_without_resubmission():
    m,s,calls=manager_case(['unknown','confirmed']);events=[];m.on_changed.append(events.append)
    result=m.commit('q',True)
    assert result['status']=='confirmed'
    assert calls==['write','real.margin.status','real.margin.status']
    assert len(events)==1 and events[0]['status']=='confirmed'

def test_unknown_readback_is_bounded_and_keeps_original_record():
    m,s,calls=manager_case(['unknown'])
    result=m.commit('q',True)
    assert result['status']=='unknown' and m.identity=='q' and m.blocking
    assert calls.count('write')==1 and 1<=calls.count('real.margin.status')<=4

def test_explicit_rejection_is_not_polled_or_changed_to_success():
    m,s,calls=manager_case(['confirmed'])
    s.request=lambda *args:calls.append('write') or dict(status='failed',message='rejected')
    assert m.commit('q',True)['status']=='failed'
    assert calls==['write']

def test_authoritative_direction_row_with_null_optional_key_is_read_back(tmp_path):
    from ai_quant_factors.bitget.server.real_management import RealManagement
    from ai_quant_factors.bitget.margin_management import ManagementScope
    from test_real_management_remote import Client
    client=Client();client.get_positions=lambda category:dict(list=[])
    client.get_account_settings=lambda:dict(uid='fake',holdMode='hedge_mode',symbolConfigList=[dict(
        category='USDT-FUTURES',symbol='BTCUSDT',marginMode='isolated',posSide='long',leverage='5',longLeverage=None,shortLeverage=None)])
    m=RealManagement(tmp_path,client_factory=lambda:client)
    try:
        _,_,values,_=m._read(ManagementScope('BTCUSDT','isolated','long'))
        assert values==['5']
    finally:m.close()

def test_preserved_peer_change_invalidates_old_configuration_quote(tmp_path):
    from ai_quant_factors.bitget.server.real_management import RealManagement
    from ai_quant_factors.bitget.margin_management import ManagementScope
    from test_real_management_remote import Client
    (tmp_path/'manual_trading.json').write_text('{"enabled":true}')
    client=Client();s=client.get_account_settings();client.get_account_settings=lambda:deepcopy(s)
    m=RealManagement(tmp_path,client_factory=lambda:client)
    try:
        q=m.prepare(state(),dict(scope=ManagementScope('BTCUSDT','isolated','long').to_dict(),operation='leverage',value='5'))
        s['symbolConfigList'][1]['shortLeverage']='9'
        with pytest.raises(ValueError,match='配置或仓位已变化'):m.commit(q['quote_id'],state(),True,q['confirmation_token'])
        assert not client.sent
    finally:m.close()

def test_unknown_peer_cannot_be_filled_with_crossed_leverage():
    from ai_quant_factors.bitget.server.real_management import RealManagement
    from ai_quant_factors.bitget.margin_management import ManagementScope
    from decimal import Decimal
    with pytest.raises(ValueError,match='另一侧逐仓倍率'):
        RealManagement.leverage_payload(ManagementScope('BTCUSDT','isolated','long'),Decimal(5),dict(holdMode='hedge_mode',symbolConfigList=[dict(category='USDT-FUTURES',symbol='BTCUSDT',marginMode='crossed',leverage='5')]))
