"""Persistent native WebSocket transport; never owns an execution engine."""
from email.utils import parsedate_to_datetime
import json
import logging
import math
import threading
import time
import uuid

import httpx
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from .stream_protocol import apply

logger = logging.getLogger(__name__)

FRAME_STALE_SECONDS = 30.0
CATCHUP_MAX_AGE_SECONDS = 90.0
CATCHUP_WINDOW_SECONDS = 12.0
IDLE_PAUSE_SECONDS = 25.0
WIRE_IDLE_TIMEOUT_SECONDS = 30.0


def _http_clock_offset(headers, now=None):
    if not headers:
        return None
    raw = headers.get('date') or headers.get('Date')
    if not raw:
        return None
    try:
        server_ts = parsedate_to_datetime(raw).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None
    return (time.time() if now is None else now) - server_ts


class SnapshotError(ValueError):
    """A public, non-sensitive reason for rejecting a stream frame."""


class RemoteStream:
    def __init__(self,url,http,receive,status):
        self.url=url.replace('https://','wss://',1).replace('http://','ws://',1)+'/v1/stream'
        self.origin=url;self.http=http;self.receive=receive;self.status=status
        self.stop=threading.Event();self.ready=threading.Event()
        self.socket=None;self.lock=threading.RLock();self.send_lock=threading.Lock();self.pending={}
        self.snapshot=None;self.last_error='WebSocket尚未连接'
        self.clock_offset=0.0
        self.stats=dict(full_frames=0,delta_frames=0,delta_bytes=0,full_bytes=0)

    def server_now(self):
        return time.time() - self.clock_offset

    def disconnected(self):
        self.ready.clear();self.status(False)
        with self.lock:
            for waiter in self.pending.values():waiter['error']=httpx.ReadError('WebSocket连接中断；请按原命令ID核对');waiter['done'].set()

    def run(self):
        while not self.stop.is_set():
            try:
                headers={}
                auth=self.http.headers.get('authorization')
                if auth:headers['Authorization']=auth
                cookie='; '.join(c.name+'='+c.value for c in self.http.cookies.jar if c.name=='paper_session')
                if cookie:headers['Cookie']=cookie
                logger.info('Native stream connecting: url=%s auth=%s cookie=%s', self.url, bool(auth), bool(cookie))
                t_connect=time.monotonic()
                with connect(self.url,origin=self.origin,additional_headers=headers,proxy=None,
                    compression='deflate',open_timeout=12,close_timeout=2,max_size=32*1024*1024,max_queue=32,
                    ping_interval=15,ping_timeout=15) as socket:
                    self.socket=socket;self.snapshot=None
                    resp_headers=getattr(getattr(socket,'response',None),'headers',None)
                    offset=_http_clock_offset(resp_headers)
                    clock_calibrated=False
                    if offset is not None:self.clock_offset=offset
                    ext=resp_headers.get('sec-websocket-extensions') if resp_headers else None
                    logger.info('Native stream opened: open_ms=%.0f ext=%s offset=%.3fs',
                        (time.monotonic()-t_connect)*1000, ext or 'none', self.clock_offset)
                    catchup_started=None;catchup_gen=None;catchup_frames=0;first_ready_logged=False
                    opened_at=last_wire_at=time.monotonic()
                    while not self.stop.is_set():
                        now_mono=time.monotonic()
                        if now_mono-last_wire_at>WIRE_IDLE_TIMEOUT_SECONDS:
                            raise SnapshotError('WebSocket消息接收超时')
                        if self.snapshot is None and now_mono-opened_at>WIRE_IDLE_TIMEOUT_SECONDS:
                            raise SnapshotError('WebSocket初始状态接收超时')
                        if catchup_started is not None and now_mono-catchup_started>CATCHUP_WINDOW_SECONDS:
                            age=self.server_now()-self.snapshot.get('generated_at',0)
                            logger.warning('Stale snapshot catch-up timed out: frames=%d age=%.3fs offset=%.3fs seq=%s',
                                catchup_frames, age, self.clock_offset, self.snapshot.get('snapshot_seq'))
                            raise SnapshotError('状态陈旧，正在重新同步')
                        if self.snapshot is not None and catchup_started is None:
                            age=self.server_now()-self.snapshot.get('generated_at',0)
                            if age>FRAME_STALE_SECONDS:
                                raise SnapshotError('WebSocket行情状态已陈旧')
                            if age>IDLE_PAUSE_SECONDS and self.ready.is_set():
                                logger.warning('Native stream paused while waiting for next frame: age=%.3fs seq=%s',
                                               age, self.snapshot.get('snapshot_seq'))
                                self.disconnected()
                        try:raw=socket.recv(timeout=2)
                        except TimeoutError:continue
                        last_wire_at=time.monotonic()
                        message=json.loads(raw)
                        server_time=message.get('server_time')
                        if (message['type'] in {'ping','snapshot','delta'} and
                                type(server_time) in (int,float) and math.isfinite(server_time)):
                            sample_offset=time.time()-server_time
                            if not clock_calibrated or message['type']=='ping' or sample_offset<self.clock_offset:
                                self.clock_offset=sample_offset
                            clock_calibrated=True
                        if message['type'] in {'snapshot','delta'}:
                            kind='full' if message['type']=='snapshot' else 'delta'
                            self.stats[kind+'_frames']+=1;self.stats[kind+'_bytes']+=len(raw.encode('utf-8')) if isinstance(raw,str) else len(raw)
                            try:self.snapshot=apply(self.snapshot,message)
                            except ValueError as exc:raise SnapshotError(str(exc)) from exc
                            if self.snapshot.get('environment')!='PAPER' or self.snapshot.get('protocol_version')!=1:raise SnapshotError('环境或协议错误')
                            gen_at=self.snapshot.get('generated_at',0)
                            age=self.server_now()-gen_at
                            if age>FRAME_STALE_SECONDS:
                                # Drain buffered deltas while their snapshot timestamps advance.
                                now_mono=time.monotonic()
                                if age<=CATCHUP_MAX_AGE_SECONDS and (catchup_started is None or
                                        (now_mono-catchup_started<=CATCHUP_WINDOW_SECONDS and gen_at>catchup_gen)):
                                    if catchup_started is None:
                                        catchup_started=now_mono
                                        if self.ready.is_set():
                                            self.disconnected()
                                        logger.info('Draining buffered frames to catch up: kind=%s bytes=%s age=%.3fs offset=%.3fs seq=%s',
                                            kind, len(raw), age, self.clock_offset, self.snapshot.get('snapshot_seq'))
                                    catchup_gen=gen_at
                                    catchup_frames+=1
                                    continue
                                logger.warning('Stale snapshot detail: kind=%s bytes=%s age=%.3fs offset=%.3fs seq=%s catchup_frames=%d',
                                    kind, len(raw), age, self.clock_offset, self.snapshot.get('snapshot_seq'), catchup_frames)
                                raise SnapshotError('状态陈旧，正在重新同步')
                            if catchup_started is not None:
                                logger.info('Native stream caught up: seq=%s age=%.3fs drained=%d elapsed_ms=%.0f',
                                    self.snapshot.get('snapshot_seq'), age, catchup_frames, (time.monotonic()-catchup_started)*1000)
                                catchup_started=None;catchup_gen=None;catchup_frames=0
                            if not first_ready_logged:
                                first_ready_logged=True
                                logger.info('Native stream ready: seq=%s age=%.3fs bytes=%s offset=%.3fs',
                                    self.snapshot.get('snapshot_seq'), age, len(raw), self.clock_offset)
                            self.receive(self.snapshot);self.last_error='';self.ready.set();self.status(True)
                        elif message['type']=='response':
                            with self.lock:
                                waiter=self.pending.get(message['id'])
                                if waiter:waiter['response']=message;waiter['done'].set()
            except Exception as exc:
                if self.stop.is_set() and isinstance(exc,(OSError,ConnectionClosed)):break
                reason=str(exc) if isinstance(exc,SnapshotError) else type(exc).__name__
                error='WebSocket连接中断：'+reason
                if error!=self.last_error:
                    expected=isinstance(exc,(OSError,httpx.HTTPError,ConnectionClosed))
                    logger.warning('Native stream disconnected (%s); reconnecting', type(exc).__name__, exc_info=not expected)
                self.last_error=error
            finally:self.socket=None;self.disconnected()
            self.stop.wait(.5)

    def request(self,method,path,body=None,timeout=15):
        if not self.ready.is_set() or self.socket is None:raise httpx.ReadError('WebSocket尚未连接；控制已暂停')
        identity=uuid.uuid4().hex;waiter=dict(done=threading.Event())
        with self.lock:self.pending[identity]=waiter
        try:
            with self.send_lock:
                socket=self.socket
                if socket is None:raise httpx.ReadError('WebSocket已断开')
                socket.send(json.dumps(dict(type='request',id=identity,method=method,path=path,body=body),ensure_ascii=False,separators=(',',':')))
            if not waiter['done'].wait(timeout):raise httpx.ReadTimeout('WebSocket响应未确认；请按原命令ID核对')
            if waiter.get('error'):raise waiter['error']
            return waiter['response']
        except (httpx.HTTPError,ValueError):raise
        except Exception as exc:raise httpx.ReadError('WebSocket请求未确认') from exc
        finally:
            with self.lock:self.pending.pop(identity,None)

    def close(self):
        self.stop.set()
        if self.socket:
            try:self.socket.close()
            except Exception:pass
        self.disconnected()
