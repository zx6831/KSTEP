"""Drop an actual WS reply after the isolated core has journalled a command."""
import json

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from ai_quant_factors.bitget.server.api import create_app
from test_paper_server import server, eventually


def test_lost_ws_reply_reconnect_queries_original_id_without_second_execution(server):
    command=server.request('strategy.create','ws_recover',class_name='PaperHeartbeatStrategy')
    before=server.snapshot()['registry_version']
    app=create_app(root=server.root,core_url=server.core_url)
    dropped=[]

    class DropReply:
        async def __call__(self,scope,receive,send):
            async def guarded(message):
                if scope['type']=='websocket' and message['type']=='websocket.send':
                    packet=json.loads(message.get('text','{}'))
                    if packet.get('type')=='response' and packet.get('id')=='lost_reply':
                        assert packet['status']==200
                        dropped.append(packet['data']['command_id'])
                        await send(dict(type='websocket.close',code=1013))
                        return
                await send(message)
            await app(scope,receive,guarded)

    headers=dict(server.headers,Origin='http://127.0.0.1:8875')
    url='ws://127.0.0.1:8875/v1/stream'
    def result(ws,identity,method,path,body=None):
        ws.send_json(dict(type='request',id=identity,method=method,path=path,body=body))
        while True:
            message=ws.receive_json()
            if message['type']=='response':
                assert message['id']==identity and message['status']==200
                return message['data']

    with TestClient(DropReply(),base_url='http://127.0.0.1:8875') as client:
        with client.websocket_connect(url,headers=headers) as ws:
            assert ws.receive_json()['type']=='snapshot'
            with pytest.raises(WebSocketDisconnect):
                result(ws,'lost_reply','POST','/v1/commands',command)
        saved=eventually(lambda:server.result(command['command_id']))
        assert saved['state']=='succeeded' and dropped==[command['command_id']]
        with client.websocket_connect(url,headers=headers) as ws:
            assert ws.receive_json()['type']=='snapshot'
            recovered=result(ws,'recover','GET','/v1/commands/'+command['command_id'])
            duplicate=result(ws,'same_id','POST','/v1/commands',command)
        assert recovered==duplicate==saved
        after=eventually(lambda:server.snapshot() if server.snapshot()['registry_version']>before else None)
        assert after['registry_version']==before+1
        assert [s['name'] for s in after['strategies']].count('ws_recover')==1
