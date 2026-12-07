import json
import pytest
import requests
from ai_quant_factors.bitget.private import BitgetPrivateClient, OrderOutcomeUnknown


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(requests.Session,'request',lambda *a,**k: (_ for _ in ()).throw(AssertionError('禁止真实网络请求')))


class Response:
    def __init__(self,code='00000',data='success',status=200,invalid=False):
        self.code,self.data,self.status_code,self.invalid=code,data,status,invalid
    def raise_for_status(self):
        if self.status_code>=400:
            error=requests.HTTPError('simulated HTTP failure')
            error.response=self
            raise error
    def json(self):
        if self.invalid: raise ValueError('simulated invalid JSON')
        return dict(code=self.code,msg='simulated',data=self.data)


class Session:
    headers={}
    def __init__(self,response):
        self.response=response
        self.calls=[]
    def request(self,method,url,**kwargs):
        self.calls.append((method,url,kwargs))
        return self.response
    def close(self): pass


@pytest.mark.parametrize('method,endpoint,payload',[
    ('set_leverage','set-leverage',dict(category='USDT-FUTURES',symbol='BTCUSDT',marginMode='isolated',posSide='short',shortLeverage='8')),
    ('set_margin','set-margin',dict(category='USDT-FUTURES',symbol='BTCUSDT',posSide='long',operation='remove',amount='25')),
])
def test_management_uses_signed_post_with_exact_body(method,endpoint,payload):
    client=BitgetPrivateClient('sim-key','sim-secret','sim-pass')
    client.session=Session(Response())
    getattr(client,method)(payload)
    verb,url,kwargs=client.session.calls[0]
    assert verb=='POST' and url.endswith('/api/v3/account/'+endpoint)
    assert json.loads(kwargs['data'].decode('utf-8'))==payload
    assert {'ACCESS-KEY','ACCESS-SIGN','ACCESS-PASSPHRASE','ACCESS-TIMESTAMP'} <= kwargs['headers'].keys()
    client.close()


def test_management_preview_is_get_not_mutation():
    client=BitgetPrivateClient('sim-key','sim-secret','sim-pass',demo=True)
    client.session=Session(Response(data={'requiredMargin':'200'}))
    assert client.preview_leverage(dict(category='USDT-FUTURES',symbol='BTCUSDT',marginMode='cross',leverage='8'))=={'requiredMargin':'200'}
    verb,url,kwargs=client.session.calls[0]
    assert verb=='GET' and '/api/v3/account/pre-set-leverage?' in url and 'marginMode=cross' in url
    assert kwargs['data'] is None
    client.close()


@pytest.mark.parametrize('response',[Response(status=500),Response(status=408),Response(invalid=True),Response(code='40010'),Response(status=400,code='40010')])
def test_ambiguous_management_response_requires_account_readback(response):
    client=BitgetPrivateClient('sim-key','sim-secret','sim-pass')
    client.session=Session(response)
    with pytest.raises(OrderOutcomeUnknown,match='账户设置和仓位'):
        client.set_margin(dict(symbol='BTCUSDT',posSide='long',operation='add',amount='10'))
    assert len(client.session.calls)==1
    client.close()
