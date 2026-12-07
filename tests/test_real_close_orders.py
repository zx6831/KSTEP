"""Manual REAL close and immutable order tags, fake exchange only."""
from copy import deepcopy
from decimal import Decimal
import pytest
from test_manual_real_trading import controller
from test_live_acceptance import state
from ai_quant_factors.bitget.server.real_account import order_views

def close_state(hold,mode,side):
    s=state();s['real_account']['settings']['holdMode']=hold
    s['real_account']['account']['available']=0
    p=dict(id='REAL|USDT-FUTURES|BTCUSDT|'+mode+'|'+side,category='USDT-FUTURES',symbol='BTCUSDT',
           native='BITGET_USDT-FUTURES_BTCUSDT',mode=mode,side=side,qty=.002,available=.0015,leverage=2,entry=60000)
    s['real_account']['positions']=[p];s['real_account']['orders']=[]
    return s,p

@pytest.mark.parametrize('hold',['one_way_mode','hedge_mode'])
@pytest.mark.parametrize('mode',['crossed','isolated'])
@pytest.mark.parametrize('side',['long','short'])
@pytest.mark.parametrize('kind',['limit','market'])
def test_close_uses_position_not_opening_margin(tmp_path,hold,mode,side,kind):
    c,client=controller(tmp_path);s,p=close_state(hold,mode,side)
    try:
        q=c.preview(s,dict(operation='close',positionId=p['id'],mode=mode,side=side,type=kind,price='60000',quantity='.001'))
        payload=q['payload'];assert payload['side']==('sell' if side=='long' else 'buy')
        assert payload['marginMode']==mode and payload['qty']=='0.001'
        if hold=='one_way_mode':assert payload['reduceOnly']=='yes' and 'posSide' not in payload
        else:assert payload['posSide']==side
        assert ('price' in payload)==(kind=='limit') and ('timeInForce' in payload)==(kind=='limit')
        assert not client.previews,'Closing must never query opening cost'
        assert not client.sent
        client.get_account_settings=lambda:s['real_account']['settings']
        client.get_positions=lambda category:dict(list=[dict(category=category,symbol='BTCUSDT',marginMode=mode,posSide=side,total='.002',available='.0015',leverage='2')])
        client.get_unfilled_orders=lambda category:dict(list=[])
        result=c.place(q['quote_id'],s,True,q['confirmation_token'])
        assert result['phase']=='live' and client.sent==[q['payload']]
        c.place(q['quote_id'],s,True,q['confirmation_token']);assert len(client.sent)==1
    finally:c.close()

def test_close_scope_and_available_are_checked(tmp_path):
    c,client=controller(tmp_path);s,p=close_state('hedge_mode','isolated','long')
    ticket=dict(operation='close',positionId=p['id'],mode='isolated',side='long',type='limit',price='60000',quantity='.001')
    try:
        for change in [dict(positionId='stale'),dict(mode='crossed'),dict(side='short'),dict(quantity='.0016')]:
            with pytest.raises(ValueError):c.preview(s,dict(ticket,**change))
        assert not client.sent
    finally:c.close()

def test_hedge_close_order_mapping_and_five_metadata_fields():
    row=order_views([dict(orderId='fake',category='USDT-FUTURES',symbol='BTCUSDT',marginMode='isolated',
        side='sell',posSide='long',orderType='market',qty='.001',orderStatus='new',leverage='2',marginCoin='USDT')])[0]
    assert row['close'] and row['positionSide']=='long'
    assert row['orderType']=='market' and row['leverage']==2 and row['marginCoin']=='USDT'

def test_close_form_quotes_selected_position_and_percentage(tmp_path):
    c,client=controller(tmp_path);s,p=close_state('hedge_mode','isolated','short')
    try:
        f=c.form(s,dict(operation='close',positionId=p['id'],mode='isolated',side='short',type='market',quantity='',percentage=50))
        assert f['form']['quantity']=='0.0007'
        assert list(f['quotes'])==['short'] and f['form']['sellEnabled']
        assert not client.previews and not client.sent
    finally:c.close()

@pytest.mark.parametrize('hold',['one_way_mode','hedge_mode'])
def test_close_place_rereads_position_and_is_idempotent(tmp_path,hold):
    from ai_quant_factors.bitget.server.real_account import position_views
    c,client=controller(tmp_path);s,p=close_state(hold,'isolated','long')
    raw=dict(symbol='BTCUSDT',category='USDT-FUTURES',marginMode='isolated',posSide='long',total='.002',available='.0015',leverage='2')
    p['id']=position_views([raw])[0]['id'];reads=[]
    client.get_account_settings=lambda:s['real_account']['settings']
    client.get_positions=lambda category:reads.append('positions') or dict(list=[raw])
    client.get_unfilled_orders=lambda category:dict(list=[])
    t=dict(operation='close',positionId=p['id'],mode='isolated',side='long',type='market',quantity='.001')
    try:
        q=c.preview(s,t);raw['available']='.0005'
        with pytest.raises(ValueError,match='可平仓位'):c.place(q['quote_id'],s,True,q['confirmation_token'])
        assert reads and not client.sent
        raw['available']='.0015'
        first=c.place(q['quote_id'],s,True,q['confirmation_token']);assert first['phase']=='live'
        c.place(q['quote_id'],s,True,q['confirmation_token']);assert len(client.sent)==1
        assert c.activity(s)['orders'][0]['close']
    finally:c.close()

def test_directional_errors_do_not_disable_valid_short_quote(tmp_path):
    c,client=controller(tmp_path);s=state()
    def estimate(p):
        return dict(available='6',buyOpenCost='3.22',sellOpenCost='3.22',maxBuyOpen='.0001',maxSellOpen='.0004')
    client.get_max_open_available=estimate
    try:
        result=c.form(s,dict(operation='open',type='limit',mode='crossed',price='80000',quantity='.0002'))
        assert not result['form']['buyEnabled'] and result['form']['sellEnabled']
        assert result['form']['costSell']==3.22
        assert '开多：数量超过交易所最大可开' in result['form']['previewError']
        assert '保证金不足' not in result['form']['previewError'] and 'short' not in result['errors']
    finally:c.close()

@pytest.mark.parametrize('side',['long','short'])
def test_isolated_direction_field_survives_real_private_json_transport(side):
    import json
    from types import SimpleNamespace
    from ai_quant_factors.bitget.private import BitgetPrivateClient
    from ai_quant_factors.bitget.server.real_management import RealManagement
    from ai_quant_factors.bitget.margin_management import ManagementScope
    payload=RealManagement.leverage_payload(ManagementScope('BTCUSDT','isolated',side),Decimal(5),dict(holdMode='hedge_mode',symbolConfigList=[dict(category='USDT-FUTURES',symbol='BTCUSDT',marginMode='isolated',longLeverage='2',shortLeverage='7')]))
    c=BitgetPrivateClient('fake-key','fake-secret','fake-pass');bodies=[]
    def request(method,url,**kw):
        bodies.append(json.loads(kw['data']));return SimpleNamespace(status_code=200,raise_for_status=lambda:None,json=lambda:dict(code='00000',data='success'))
    c.session=SimpleNamespace(request=request,close=lambda:None)
    try:
        c.set_leverage(payload)
        assert len(bodies)==1 and bodies[0][side+'Leverage']=='5' and bodies[0]['leverage']=='5'
        assert bodies[0]['posSide']==side and bodies[0]['shortLeverage' if side=='long' else 'longLeverage']==('7' if side=='long' else '2')
    finally:c.close()
