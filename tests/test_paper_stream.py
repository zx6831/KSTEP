import copy
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ai_quant_factors.bitget.server.api import create_app
from ai_quant_factors.bitget.stream_protocol import apply


@pytest.fixture
def client(tmp_path,monkeypatch):
    for name in ('api_token','core_token','session_key'):(tmp_path/name).write_text('test-only-secret')
    class Core:
        def request(self,method,path,json=None,**kwargs):
            if json and json.get('action')=='injected.backend.failure':raise RuntimeError('private-test-payload-not-for-ui')
            if path=='/v1/snapshot':
                stamp=int(time.monotonic()*10)
                return httpx.Response(200,json=dict(server_id='s',engine_epoch='e',engine_generation=1,snapshot_seq=stamp,
                    environment='PAPER',protocol_version=1,generated_at=time.time(),value=stamp,
                    fills=[dict(id=str(i)) for i in range(1000)]))
            return httpx.Response(200,json=dict(echo=json,path=path,method=method))
        def close(self):pass
    monkeypatch.setattr('ai_quant_factors.bitget.server.api.httpx.Client',lambda **kwargs:Core())
    app=create_app(root=tmp_path,core_url='http://127.0.0.1:9999')
    with TestClient(app,base_url='http://127.0.0.1:8875') as c:yield c


def headers(**extra):return dict(Origin='http://127.0.0.1:8875',Authorization='Bearer test-only-secret',**extra)


def test_stream_auth_push_delta_rpc_and_exact_csp(client):
    response=client.get('/')
    assert "ws://127.0.0.1:8875" in response.headers['content-security-policy']
    assert 'live.js' in response.text
    with client.websocket_connect('ws://127.0.0.1:8875/v1/stream',headers=headers()) as ws:
        first=ws.receive_json();assert first['type']=='snapshot'
        latest=first['snapshot'];assert len(latest['fills'])==1000
        packet=ws.receive_json();assert packet['type']=='delta'
        latest=apply(latest,packet);assert len(latest['fills'])==1000
        ws.send_json(dict(type='request',id='request1',method='POST',path='/v1/query',body=dict(action='ticket.preview')))
        while True:
            message=ws.receive_json()
            if message['type']=='response':break
            latest=apply(latest,message)
        assert message['status']==200 and message['data']['echo']['action']=='ticket.preview'
        ws.send_json(dict(type='request',id='request2',method='POST',path='/live/enable',body={}))
        while True:
            message=ws.receive_json()
            if message['type']=='response':break
        assert message['status']==403


def test_backend_failure_returns_rpc_error_without_dropping_market_stream(client):
    with client.websocket_connect('ws://127.0.0.1:8875/v1/stream',headers=headers()) as ws:
        first=ws.receive_json()['snapshot']
        for identity,action,expected in [('bad','injected.backend.failure',502),('good','ticket.preview',200)]:
            ws.send_json(dict(type='request',id=identity,method='POST',path='/v1/query',body=dict(action=action)))
            while True:
                message=ws.receive_json()
                if message['type']=='response':break
            assert message['status']==expected and message['id']==identity
            assert 'private-test-payload' not in json.dumps(message)
        message=ws.receive_json()
        assert message['type'] in {'snapshot','delta'}


@pytest.mark.parametrize('overrides',[dict(Origin='https://evil.test'),dict(Host='evil.test'),dict(Authorization='Bearer wrong'),dict(Origin='')])
def test_stream_rejects_bad_auth_host_and_origin(client,overrides):
    h=headers();h.update(overrides)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect('ws://127.0.0.1:8875/v1/stream',headers=h) as ws:ws.receive_json()


def test_cookie_only_stream_and_frame_limit(client):
    r=client.post('/v1/session',json={},headers=headers());assert r.status_code==200
    assert 'HttpOnly' in r.headers['set-cookie']
    with client.websocket_connect('ws://127.0.0.1:8875/v1/stream',headers={'Origin':'http://127.0.0.1:8875'}) as ws:
        assert ws.receive_json()['type']=='snapshot'
        ws.send_text('x'*32769)
        with pytest.raises(WebSocketDisconnect) as error:
            while True:ws.receive_json()
        assert error.value.code==1009


def test_two_viewers_share_reader_and_paused_reader_does_not_stop_other(client):
    with client.websocket_connect('ws://127.0.0.1:8875/v1/stream',headers=headers()) as slow:
        slow.receive_json()
        hub=client.app.state.snapshot_hub;reader=hub.task
        with client.websocket_connect('ws://127.0.0.1:8875/v1/stream',headers=headers()) as normal:
            first=normal.receive_json()['snapshot']
            assert hub.task is reader and len(hub.listeners)==2
            state=first
            for _ in range(3):state=apply(state,normal.receive_json())
            assert state['snapshot_seq']>first['snapshot_seq']
            assert len(state['fills'])==1000


def test_connected_cookie_session_expiry_closes_stream(client,monkeypatch):
    assert client.post('/v1/session',json={},headers=headers()).status_code==200
    with client.websocket_connect('ws://127.0.0.1:8875/v1/stream',headers={'Origin':'http://127.0.0.1:8875'}) as ws:
        assert ws.receive_json()['type']=='snapshot'
        real_time=time.time
        monkeypatch.setattr('ai_quant_factors.bitget.server.api.time.time',lambda:real_time()+9*3600)
        with pytest.raises(WebSocketDisconnect) as error:
            while True:ws.receive_json()
        assert error.value.code==1008
