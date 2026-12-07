"""Authenticated push/RPC in the API process; no trading-thread network waits."""
import asyncio
from contextlib import suppress
import json
import time
from urllib.parse import urlencode, urlsplit

from fastapi import HTTPException,WebSocket,WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from ..gateway import api_symbol
from ..stream_protocol import frame
from .store import ID


STALE_SNAPSHOT_SECONDS = 30.0
INITIAL_SNAPSHOT_TIMEOUT_SECONDS = 25.0
SEND_TIMEOUT_SECONDS = 20.0
HEARTBEAT_INTERVAL_SECONDS = 5.0


def _snapshot_identity(snapshot):
    return tuple(snapshot.get(k) for k in ('server_id', 'engine_epoch', 'engine_generation', 'symbol'))


def _is_newer_snapshot(prev, incoming):
    if not isinstance(prev, dict) or not isinstance(incoming, dict):
        return incoming is not None
    if _snapshot_identity(prev) != _snapshot_identity(incoming):
        return True
    try:
        return int(incoming.get('snapshot_seq', 0)) > int(prev.get('snapshot_seq', 0))
    except (TypeError, ValueError):
        return False


def _can_use_transition_base(previous, current):
    if previous is None:
        return False
    previous_seq = previous.get('snapshot_seq')
    current_seq = current.get('snapshot_seq')
    return (
        type(previous_seq) is int and type(current_seq) is int and current_seq > previous_seq
        and all(key in previous and key in current and previous[key] == current[key]
                for key in ('server_id', 'engine_epoch', 'engine_generation'))
    )


def _new_channel():
    return dict(latest=None, serial=0, wakes=set(), error=None)


def _encode_frame(previous, current):
    return json.dumps(frame(previous, current),ensure_ascii=False,separators=(',',':'),allow_nan=False)


class SnapshotHub:
    """One cached-core reader; each client has only a latest-state wakeup."""
    def __init__(self,core):
        self.core=core;self.latest=None;self.serial=0;self.listeners=set();self.task=None
        self.channels={None:_new_channel()}
        self.wake_symbol={}
        self._symbol_epochs={}
        self._symbol_errors={}
        self._symbol_success_epoch={}
        self._poll_wake=None

    async def encode(self, channel, previous, previous_serial, current, current_serial):
        if channel.get('encoded_serial') != current_serial:
            channel['encoded_serial'] = current_serial
            channel['encoded'] = {}
        encoded = channel['encoded']
        key = (previous_serial, current_serial)
        if key not in encoded:
            if len(encoded) >= 17:
                encoded.pop(next(iter(encoded)))
            encoded[key] = asyncio.create_task(run_in_threadpool(_encode_frame, previous, current))
        return await asyncio.shield(encoded[key])

    def join(self,wake,symbol=None):
        self.listeners.add(wake)
        self.wake_symbol[wake]=symbol
        self.channels.setdefault(symbol,_new_channel())['wakes'].add(wake)
        if self.task is None:
            self._poll_wake=asyncio.Event()
            self.task=asyncio.create_task(self.run())
        elif self._poll_wake is not None:
            self._poll_wake.set()

    def set_symbol(self,wake,symbol=None):
        old=self.wake_symbol.get(wake)
        if old==symbol:return
        old_channel=self.channels.get(old)
        if old_channel:
            old_channel['wakes'].discard(wake)
            if old is not None and not old_channel['wakes']:
                self.channels.pop(old,None)
                self._symbol_epochs[old]=self._symbol_epochs.get(old,0)+1
        self.wake_symbol[wake]=symbol
        channel=self.channels.setdefault(symbol,_new_channel())
        channel['wakes'].add(wake)
        if self._poll_wake is not None:
            self._poll_wake.set()
        wake.set()

    async def leave(self,wake):
        self.listeners.discard(wake)
        sym=self.wake_symbol.pop(wake,None)
        channel=self.channels.get(sym)
        if channel:
            channel['wakes'].discard(wake)
            if sym is not None and not channel['wakes']:
                self.channels.pop(sym,None)
                self._symbol_epochs[sym]=self._symbol_epochs.get(sym,0)+1
        if not self.listeners and self.task:
            task=self.task
            self.task=None;self.latest=None;self._poll_wake=None
            self.channels={None:_new_channel()}
            task.cancel()
            with suppress(asyncio.CancelledError):await task

    async def run(self):
        while True:
            if self._poll_wake is not None:
                self._poll_wake.clear()
            for sym in list(self.channels.keys()):
                channel=self.channels.get(sym)
                if not channel or (sym is not None and not channel['wakes']):
                    continue
                before_serial=channel['serial']
                poll_start_epoch=self._symbol_epochs.get(sym,0)
                path='/v1/snapshot' if sym is None else '/v1/snapshot?'+urlencode({'symbol':sym})
                try:
                    data=await run_in_threadpool(self.core,'GET',path)
                    current_ch=self.channels.get(sym)
                    if current_ch is not channel or current_ch['serial']!=before_serial:
                        continue
                    current_ch['error']=None
                    succ_epoch=self._symbol_epochs.get(sym,0)+1
                    self._symbol_epochs[sym]=succ_epoch
                    self._symbol_success_epoch[sym]=succ_epoch
                    self._symbol_errors.pop(sym,None)
                    if _is_newer_snapshot(current_ch['latest'], data):
                        current_ch['latest']=data;current_ch['serial']+=1
                        if sym is None:
                            self.latest=data;self.serial=current_ch['serial']
                        for wake in list(current_ch['wakes']):wake.set()
                except HTTPException as exc:
                    current_ch=self.channels.get(sym)
                    err=(exc.status_code, exc.detail)
                    if current_ch is None:
                        if self._symbol_success_epoch.get(sym,-1)<=poll_start_epoch:
                            err_epoch=self._symbol_epochs.get(sym,0)+1
                            self._symbol_epochs[sym]=err_epoch
                            self._symbol_errors[sym]=(err_epoch, err)
                        continue
                    if current_ch is not channel:
                        if current_ch['latest'] is None and current_ch['serial']==0 and self._symbol_success_epoch.get(sym,-1)<=poll_start_epoch:
                            err_epoch=self._symbol_epochs.get(sym,0)+1
                            self._symbol_epochs[sym]=err_epoch
                            self._symbol_errors[sym]=(err_epoch, err)
                            current_ch['error']=err
                            current_ch['serial']+=1
                        continue
                    if current_ch['serial']!=before_serial:
                        continue
                    current_ch['latest']=None
                    current_ch['error']=err
                    current_ch['serial']+=1
                    err_epoch=self._symbol_epochs.get(sym,0)+1
                    self._symbol_epochs[sym]=err_epoch
                    self._symbol_errors[sym]=(err_epoch, err)
                    if sym is None:
                        self.latest=None;self.serial=current_ch['serial']
                    for wake in list(current_ch['wakes']):wake.set()
            if self._poll_wake is not None:
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._poll_wake.wait(),.2)
            else:
                await asyncio.sleep(.2)


def install_stream(app,*,core,valid_host,same_origin,bearer,session_valid):
    hub=SnapshotHub(core);app.state.snapshot_hub=hub

    @app.websocket('/v1/stream')
    async def stream(ws:WebSocket):
        authorized=lambda:bearer(ws) or session_valid(ws)
        if not valid_host(ws.headers.get('host','')) or not same_origin(ws) or not authorized():
            await ws.close(code=1008);return
        if len(hub.listeners)>=16:
            await ws.close(code=1013);return
        raw_symbol=getattr(ws,'query_params',{}).get('symbol')
        initial_symbol=None
        if raw_symbol:
            try:initial_symbol=api_symbol(raw_symbol)
            except ValueError:await ws.close(code=1008);return
        await ws.accept()
        wake=asyncio.Event();responses=asyncio.Queue(maxsize=8)
        sent_state={'confirmed':None,'pending':None,'transitioned':False,'seq_symbols':{}}
        hub.join(wake,symbol=initial_symbol)

        async def send():
            previous=None;serial=-1;active_sym=initial_symbol;connected_at=time.monotonic()
            previous_channel=None;last_sent=None
            last_wire_at=connected_at
            try:
                while True:
                    if not authorized():await ws.close(code=1008);return
                    wanted_sym=hub.wake_symbol.get(wake)
                    if wanted_sym!=active_sym:
                        previous=None;serial=-1;active_sym=wanted_sym;connected_at=time.monotonic()
                        sent_state['confirmed']=None;sent_state['pending']=None
                        sent_state['transitioned']=False;sent_state['seq_symbols'].clear()
                    channel=hub.channels.get(active_sym) or {}
                    if previous_channel is not channel:
                        previous=None;serial=-1;previous_channel=channel
                    current=channel.get('latest')
                    channel_serial=channel.get('serial',-1)
                    if current and time.time()-current.get('generated_at',0)>STALE_SNAPSHOT_SECONDS:
                        await ws.close(code=1013);return
                    if current is None and time.monotonic()-connected_at>INITIAL_SNAPSHOT_TIMEOUT_SECONDS:
                        await ws.close(code=1013);return
                    behind_switch=(current is not None and last_sent is not None and previous is None
                                   and _snapshot_identity(last_sent)==_snapshot_identity(current)
                                   and _is_newer_snapshot(current,last_sent))
                    if not responses.empty():message=responses.get_nowait()
                    elif current is not None and serial!=channel_serial and not behind_switch:
                        sending_serial=channel_serial
                        if previous is None and _can_use_transition_base(last_sent, current):
                            # The base belongs to this connection. Channel serials cannot identify it.
                            encoded_msg=await run_in_threadpool(_encode_frame,last_sent,current)
                        else:
                            encoded_msg=await hub.encode(channel,previous,serial,current,sending_serial)
                        if hub.wake_symbol.get(wake)!=active_sym or hub.channels.get(active_sym) is not channel:
                            continue
                        if not authorized():await ws.close(code=1008);return
                        if time.time()-current.get('generated_at',0)>STALE_SNAPSHOT_SECONDS:
                            await ws.close(code=1013);return
                        frame_sym=current.get('symbol')
                        if active_sym is None and sent_state['confirmed'] is not None and frame_sym is not None and frame_sym!=sent_state['confirmed']:
                            sent_state['transitioned']=True
                        snap_seq=current.get('snapshot_seq')
                        if frame_sym is not None and snap_seq is not None:
                            seq_map=sent_state['seq_symbols']
                            seq_map[(current.get('server_id'),current.get('engine_epoch'),snap_seq)]=frame_sym
                            if len(seq_map)>256:
                                seq_map.pop(next(iter(seq_map)))
                        sent_state['pending']=frame_sym
                        # The encoded delta can be shared by viewers. Sample the clock for this send.
                        wire_frame = encoded_msg[:-1] + f',"server_time":{time.time()}' + '}'
                        await asyncio.wait_for(ws.send_text(wire_frame),SEND_TIMEOUT_SECONDS)
                        last_wire_at=time.monotonic()
                        sent_state['confirmed']=frame_sym
                        sent_state['pending']=None
                        previous=current;last_sent=current;serial=sending_serial
                        continue
                    else:
                        heartbeat_due=HEARTBEAT_INTERVAL_SECONDS-(time.monotonic()-last_wire_at)
                        if heartbeat_due>0:
                            with suppress(asyncio.TimeoutError):
                                await asyncio.wait_for(wake.wait(),min(1,heartbeat_due))
                            wake.clear();continue
                        message=dict(type='ping',server_time=time.time())
                    await asyncio.wait_for(ws.send_json(message),SEND_TIMEOUT_SECONDS)
                    last_wire_at=time.monotonic()
            except (asyncio.TimeoutError,WebSocketDisconnect,RuntimeError,ValueError,TypeError):
                with suppress(Exception):await ws.close(code=1013)

        sender=asyncio.create_task(send())
        try:
            while True:
                raw=await ws.receive_text()
                if len(raw.encode('utf-8'))>32768:await ws.close(code=1009);break
                try:
                    message=json.loads(raw)
                    if not isinstance(message,dict):
                        raise ValueError('WebSocket请求格式无效')
                    if not authorized():await ws.close(code=1008);break
                    if message.get('type')=='subscribe':
                        req_id=message.get('id') if isinstance(message.get('id'),str) and ID.fullmatch(message['id']) else None
                        target=message.get('symbol')
                        try:
                            sym=api_symbol(str(target)) if target else None
                        except ValueError:
                            err=dict(type='response',id=req_id,status=400,data=dict(detail='不支持的合约代码')) if req_id else dict(type='error',detail='不支持的合约代码')
                            try:responses.put_nowait(err)
                            except asyncio.QueueFull:await ws.close(code=1013);break
                            wake.set();continue
                        if sym is not None:
                            before_epoch=hub._symbol_epochs.get(sym,0)
                            before_ch=hub.channels.get(sym)
                            before_serial=before_ch['serial'] if before_ch is not None else None
                            try:
                                pre=await run_in_threadpool(core,'GET','/v1/snapshot?'+urlencode({'symbol':sym}))
                            except HTTPException as exc:
                                err=dict(type='response',id=req_id,status=exc.status_code,data=dict(detail=exc.detail)) if req_id else dict(type='error',symbol=sym,detail=exc.detail)
                                try:responses.put_nowait(err)
                                except asyncio.QueueFull:await ws.close(code=1013);break
                                wake.set();continue
                            ch=hub.channels.get(sym)
                            err_info=hub._symbol_errors.get(sym)
                            can_seed=ch is None or (before_ch is ch and ch['serial']==before_serial) or (ch['latest'] is None and ch['serial']==0)
                            rejected_during_pre=err_info is not None and err_info[0]>before_epoch and (ch is None or ch['latest'] is None)
                            if rejected_during_pre or (not can_seed and ch is not None and ch['latest'] is None):
                                status_code,detail=(err_info[1] if err_info is not None else (ch.get('error') if ch else None) or (503,'该币种状态暂不可用，请重试'))
                                err=dict(type='response',id=req_id,status=status_code,data=dict(detail=detail)) if req_id else dict(type='error',symbol=sym,detail=detail)
                                try:responses.put_nowait(err)
                                except asyncio.QueueFull:await ws.close(code=1013);break
                                wake.set();continue
                            if ch is None:
                                succ_epoch=hub._symbol_epochs.get(sym,0)+1
                                hub._symbol_epochs[sym]=succ_epoch
                                hub._symbol_success_epoch[sym]=succ_epoch
                                hub._symbol_errors.pop(sym,None)
                                ch=hub.channels.setdefault(sym,_new_channel())
                                ch['latest']=pre
                                ch['error']=None
                                ch['serial']+=1
                            elif can_seed and _is_newer_snapshot(ch['latest'], pre):
                                succ_epoch=hub._symbol_epochs.get(sym,0)+1
                                hub._symbol_epochs[sym]=succ_epoch
                                hub._symbol_success_epoch[sym]=succ_epoch
                                hub._symbol_errors.pop(sym,None)
                                ch['latest']=pre
                                ch['error']=None
                                ch['serial']+=1
                                for w in list(ch['wakes']):
                                    w.set()
                        old_wake_sym=hub.wake_symbol.get(wake)
                        hub.set_symbol(wake,sym)
                        if sym!=old_wake_sym:
                            sent_state['confirmed']=sym;sent_state['pending']=None
                            sent_state['transitioned']=False;sent_state['seq_symbols'].clear()
                        if req_id:
                            response=dict(type='response',id=req_id,status=200,data=dict(symbol=sym))
                            try:responses.put_nowait(response)
                            except asyncio.QueueFull:await ws.close(code=1013);break
                            wake.set()
                        continue
                    if message.get('type')!='request' or not isinstance(message.get('id'),str) or not ID.fullmatch(message['id']):
                        raise ValueError('WebSocket请求格式无效')
                    active_sym=hub.wake_symbol.get(wake)
                    current=(hub.channels.get(active_sym) or {}).get('latest')
                    if current is None or time.time()-current.get('generated_at',0)>STALE_SNAPSHOT_SECONDS:
                        raise HTTPException(503,'核心状态暂不可用，控制已暂停')
                    method=message.get('method');path=message.get('path');body=message.get('body')
                    is_post_dict=method=='POST' and isinstance(body,dict)
                    action=body.get('action') if is_post_dict else None
                    ticket=body.get('ticket') if is_post_dict else None
                    needs_ticket_sym=(
                        action in {'manual.order','ticket.preview','real.order.form','real.order.preview'}
                        and (ticket is None or (isinstance(ticket,dict) and not ticket.get('symbol') and not (ticket.get('operation')=='close' and ticket.get('positionId'))))
                    )
                    needs_body_sym=action in {'margin.preview','manual.cancel_all'} and is_post_dict and not body.get('symbol')
                    raw_eff=active_sym
                    if (needs_ticket_sym or needs_body_sym) and active_sym is None:
                        if body.get('snapshot_seq') is not None:
                            raw_eff=sent_state['seq_symbols'].get((body.get('server_id'),body.get('engine_epoch'),body.get('snapshot_seq')))
                            if raw_eff is None:
                                raise HTTPException(409,'请求引用的行情序号无效或已过期，请刷新后重试')
                        elif sent_state['transitioned'] or (
                            sent_state['confirmed'] is not None
                            and sent_state['pending'] is not None
                            and sent_state['pending']!=sent_state['confirmed']
                        ):
                            raise HTTPException(409,'默认频道合约已切换，请显式指定合约或携带行情序号后再操作')
                        else:
                            raw_eff=sent_state['confirmed'] or sent_state['pending'] or current.get('symbol')
                    try:
                        effective_sym=api_symbol(str(raw_eff)) if raw_eff else None
                    except ValueError:
                        effective_sym=None
                    if effective_sym is not None and is_post_dict:
                        if needs_ticket_sym:
                            if ticket is None:
                                body=dict(body,ticket=dict(symbol=effective_sym))
                            elif isinstance(ticket,dict):
                                body=dict(body,ticket=dict(ticket,symbol=effective_sym))
                        elif needs_body_sym:
                            body=dict(body,symbol=effective_sym)
                    if method=='POST' and path in {'/v1/query','/v1/commands'}:
                        data=await run_in_threadpool(core,method,path,body)
                    elif method=='GET' and isinstance(path,str) and urlsplit(path).path.startswith('/v1/commands/') and ID.fullmatch(urlsplit(path).path.rsplit('/',1)[-1]):
                        data=await run_in_threadpool(core,method,path)
                    else:raise HTTPException(403,'WebSocket不允许该接口')
                    response=dict(type='response',id=message['id'],status=200,data=data)
                except HTTPException as exc:
                    response=dict(type='response',id=message['id'],status=exc.status_code,data=dict(detail=exc.detail))
                except (ValueError,TypeError,KeyError):
                    await ws.close(code=1008);break
                except Exception:
                    # A backend/REST failure is an RPC failure, not a reason to
                    # destroy the unrelated market stream. Never echo private
                    # transport objects or imply that a write can be retried.
                    response=dict(type='response',id=message['id'],status=502,
                        data=dict(detail='后台接口请求失败；若操作已提交，请核对原记录'))
                try:responses.put_nowait(response)
                except asyncio.QueueFull:await ws.close(code=1013);break
                wake.set()
        except (WebSocketDisconnect,RuntimeError):pass
        finally:
            sender.cancel()
            with suppress(asyncio.CancelledError):await sender
            await hub.leave(wake)
