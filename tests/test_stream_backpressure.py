"""A blocked ASGI network send must not hold the shared publisher/other viewer."""
import asyncio
import json
import time

from fastapi import FastAPI,WebSocketDisconnect

from ai_quant_factors.bitget.server import stream
from ai_quant_factors.bitget.stream_protocol import apply


def test_blocked_socket_is_closed_while_other_viewer_keeps_receiving(monkeypatch):
    monkeypatch.setattr(stream, 'SEND_TIMEOUT_SECONDS', 1.0)
    monkeypatch.setattr(stream, 'HEARTBEAT_INTERVAL_SECONDS', 0.25)

    async def scenario():
        counter=0
        idle=False
        history=[dict(id=str(i)) for i in range(5000)]
        def core(*args):
            nonlocal counter
            if not idle:counter+=1
            return dict(server_id='s',engine_epoch='e',engine_generation=1,snapshot_seq=counter,
                generated_at=time.time(),fills=history)
        app=FastAPI()
        stream.install_stream(app,core=core,valid_host=lambda h:True,same_origin=lambda w:True,
            bearer=lambda w:True,session_valid=lambda w:False)
        endpoint=next(r.endpoint for r in app.routes if getattr(r,'path',None)=='/v1/stream')
        class Socket:
            def __init__(self,blocked=False):
                self.headers={};self.frames=[];self.blocked=blocked;self.closed=None;self.inbox=asyncio.Queue()
            async def accept(self):pass
            async def send_text(self,text):
                if self.blocked:await asyncio.Future()
                self.frames.append(json.loads(text))
            async def send_json(self,value):self.frames.append(value)
            async def receive_text(self):
                value=await self.inbox.get()
                if value is None:raise WebSocketDisconnect(code=self.closed or 1000)
                return value
            async def close(self,code=1000):
                self.closed=code;await self.inbox.put(None)
        slow=Socket(True);normal=Socket()
        tasks=[asyncio.create_task(endpoint(slow)),asyncio.create_task(endpoint(normal))]
        try:
            end=time.monotonic()+4
            while (not slow.closed or len(normal.frames)<3) and time.monotonic()<end:await asyncio.sleep(.05)
            assert slow.closed==1013
            assert counter>=3
            idle=True
            normal.frames[:] = [p for p in normal.frames if p['type'] != 'ping']
            end=time.monotonic()+2
            while normal.frames[-1]['type']!='ping' and time.monotonic()<end:await asyncio.sleep(.05)
            assert normal.frames[-1]['type']=='ping'
            assert normal.closed is None
            state=None
            for packet in normal.frames:
                assert isinstance(packet['server_time'],float)
                if packet['type']!='ping':state=apply(state,packet)
            assert len(state['fills'])==5000 and state['snapshot_seq']>=3
            assert not slow.frames
            assert app.state.snapshot_hub.task is not None
        finally:
            await normal.close()
            await asyncio.wait_for(asyncio.gather(*tasks),3)
        assert app.state.snapshot_hub.task is None
    asyncio.run(scenario())
