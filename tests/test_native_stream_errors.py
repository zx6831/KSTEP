"""Native read-only history remains usable when its push connection resyncs."""
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from ai_quant_factors.bitget.remote_client import RemoteSession, ViewEvents
from ai_quant_factors.bitget.remote_stream import RemoteStream
from ai_quant_factors.bitget.stream_protocol import frame


def snapshot(**values):
    return dict(server_id="s", engine_epoch="e", engine_generation=1, snapshot_seq=1,
                environment="PAPER", protocol_version=1, generated_at=time.time(),
                real_account={"account_id": "REAL_test"}, **values)


def test_deferred_stream_starts_only_once(monkeypatch):
    calls = []
    monkeypatch.setattr(RemoteStream, "run", lambda stream: calls.append(stream))
    session = RemoteSession("http://localhost", defer_stream=True)
    try:
        assert session.thread is None
        assert calls == []

        session.start_stream()
        worker = session.thread
        assert worker.name == "remote-view-state"
        assert worker.daemon
        worker.join(timeout=2)
        assert calls == [session.stream]

        session.start_stream()
        assert session.thread is worker
    finally:
        session.close()


@pytest.mark.parametrize("read", ["refresh", "_wait_stream"])
def test_read_starts_deferred_stream(monkeypatch, read):
    def run(stream):
        stream.receive(snapshot())
        stream.ready.set()

    monkeypatch.setattr(RemoteStream, "run", run)
    session = RemoteSession("http://localhost", defer_stream=True)
    try:
        assert getattr(session, read)()["snapshot_seq"] == 1
        assert session.thread is not None
    finally:
        session.close()


def test_closed_deferred_session_cannot_start_stream(monkeypatch):
    session = RemoteSession("http://localhost", defer_stream=True)
    session.close()

    session.start_stream()
    assert session.thread is None


def test_transport_preserves_the_reason_for_a_rejected_snapshot(monkeypatch):
    state = snapshot()
    state["generated_at"] -= 120
    transport = RemoteStream("http://localhost", httpx.Client(), lambda _: None, lambda _: None)

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            transport.stop.set()

        def recv(self, **_):
            return json.dumps({"type": "snapshot", "snapshot": state})

    monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.connect", lambda *a, **kw: Socket())
    try:
        transport.run()
        assert "状态陈旧" in transport.last_error
        assert not transport.ready.is_set()
    finally:
        transport.http.close()


@pytest.mark.parametrize("action", ["real.v13.progress", "cta.trigger_progress"])
def test_bulk_history_can_read_a_fresh_http_context_while_stream_reconnects(action):
    requests = []
    state = snapshot()

    def handle(request):
        requests.append(request)
        if request.url.path == "/v1/snapshot":
            return httpx.Response(200, json=state)
        body = json.loads(request.content)
        return httpx.Response(200, json={"points": [{"time": 1, "score": 42}],
                                        "context": {"request_id": body["request_id"],
                                                    "engine_epoch": state["engine_epoch"]}})

    session = RemoteSession.__new__(RemoteSession)
    session.http = httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(handle))
    session.snapshot = state
    session.stream = SimpleNamespace(ready=threading.Event(), last_error="WebSocket连接中断：ValueError")
    session.lock = threading.RLock()
    session.events = ViewEvents()
    # Match the reported failure without an eight-second wait on each test.
    session._wait_stream = lambda: (_ for _ in ()).throw(httpx.ReadError(session.stream.last_error))
    try:
        result = session.query(action, view="REAL" if action.startswith("real.") else "PAPER")
        assert result["points"][0]["score"] == 42
        assert [request.url.path for request in requests] == ["/v1/snapshot", "/v1/query"]
        assert session.snapshot is state  # HTTP history never promotes a disconnected push transport.
        assert not session.stream.ready.is_set()
    finally:
        session.http.close()


@pytest.mark.parametrize("problem, expected", [
    ("stale", "陈旧"), ("epoch", "代次"), ("account", "账户"), ("protocol", "协议"),
])
def test_history_fallback_rejects_stale_or_changed_identity(problem, expected):
    initial = snapshot()
    changed = dict(initial)
    if problem == "stale":
        changed["generated_at"] -= 120
    elif problem == "epoch":
        changed["engine_epoch"] = "new"
    elif problem == "account":
        changed["real_account"] = {"account_id": "another"}
    else:
        changed["protocol_version"] = 2
    paths = []

    def handle(request):
        paths.append(request.url.path)
        return httpx.Response(200, json=changed)

    session = RemoteSession.__new__(RemoteSession)
    session.snapshot = initial
    session.stream = SimpleNamespace(ready=threading.Event())
    session.http = httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(handle))
    try:
        with pytest.raises((httpx.ReadError, RuntimeError), match=expected):
            session.query("real.v13.progress", view="REAL")
        assert paths == ["/v1/snapshot"]
        assert not session.stream.ready.is_set()
    finally:
        session.http.close()


def test_control_query_still_waits_for_stream_and_never_uses_history_fallback():
    session = RemoteSession.__new__(RemoteSession)
    session.snapshot = snapshot()
    session.refresh = lambda: (_ for _ in ()).throw(httpx.ReadError("控制已暂停"))
    session.request = lambda *a, **kw: pytest.fail("Disconnected controls must not send requests")
    with pytest.raises(httpx.ReadError, match="控制已暂停"):
        session.query("ticket.preview")


def test_transport_calibrates_server_clock_offset_from_handshake_date(monkeypatch):
    from email.utils import formatdate

    received = []
    transport = RemoteStream("http://localhost", httpx.Client(), received.append, lambda _: None)
    server_now = time.time() - 60.0
    state = snapshot()
    state["generated_at"] = server_now - 2.0

    class Socket:
        response = SimpleNamespace(headers={"Date": formatdate(server_now, usegmt=True)})

        def __enter__(self):
            return self

        def __exit__(self, *_):
            transport.stop.set()

        def recv(self, **_):
            transport.stop.set()
            return json.dumps({"type": "snapshot", "snapshot": state})

    monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.connect", lambda *a, **kw: Socket())
    try:
        transport.run()
        assert len(received) == 1
        assert transport.last_error == ""
        assert transport.clock_offset == pytest.approx(60.0, abs=1.5)
    finally:
        transport.http.close()


def test_transport_drains_buffered_initial_snapshot_without_delivering_stale_frame(monkeypatch):
    now = time.time()
    initial = snapshot()
    initial["generated_at"] = now - 40.0
    fresh = dict(initial, snapshot_seq=2, generated_at=now - 0.5)
    frames = iter([
        json.dumps({"type": "snapshot", "snapshot": initial}),
        json.dumps(frame(initial, fresh)),
    ])
    received = []
    transport = RemoteStream("http://localhost", httpx.Client(), received.append, lambda _: None)

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            transport.stop.set()

        def recv(self, **_):
            try:
                return next(frames)
            except StopIteration:
                transport.stop.set()
                raise TimeoutError()

    monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.connect", lambda *a, **kw: Socket())
    try:
        transport.run()
        assert len(received) == 1
        assert received[0]["snapshot_seq"] == 2
        assert transport.last_error == ""
    finally:
        transport.http.close()


def test_deleted_signal_handler_is_removed_without_interrupting_stream(monkeypatch):
    events = ViewEvents()
    calls = []
    delivered = []
    state = snapshot()
    newer = dict(state, snapshot_seq=2)
    frames = iter((frame(None, state), frame(state, newer)))

    def deleted_signal(event):
        calls.append(event.data)
        raise RuntimeError("The SignalInstance object was already deleted")

    events.register("update", deleted_signal)
    events.register("update", lambda event: delivered.append(event.data))
    with httpx.Client() as http:
        transport = RemoteStream("http://localhost", http,
                                 lambda data: events.put(SimpleNamespace(type="update", data=data)),
                                 lambda _: None)

        class Socket:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                transport.stop.set()

            def recv(self, **_):
                message = next(frames)
                if message["type"] == "delta":
                    transport.stop.set()
                return json.dumps(message)

        monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.connect", lambda *a, **kw: Socket())
        transport.run()
        assert transport.last_error == ""
    assert calls == [state]
    assert delivered == [state, newer]
    assert deleted_signal not in events.handlers["update"]


def test_transport_updates_clock_from_frames_and_heartbeats_without_handshake_date(monkeypatch):
    now = time.time()
    monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.time", SimpleNamespace(
        time=lambda: now, monotonic=time.monotonic,
    ))
    state = snapshot()
    state["generated_at"] = now - 61
    newer = dict(state, snapshot_seq=2, generated_at=now - 121)
    frames = iter((
        dict(frame(None, state), server_time=now - 60),
        {"type": "ping", "server_time": now - 120},
        frame(state, newer),
    ))
    readings = []
    with httpx.Client() as http:
        transport = RemoteStream("http://localhost", http,
                                 lambda data: readings.append((data, transport.clock_offset)),
                                 lambda _: None)

        class Socket:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                transport.stop.set()

            def recv(self, **_):
                message = next(frames)
                if message["type"] == "delta":
                    transport.stop.set()
                return json.dumps(message)

        monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.connect", lambda *a, **kw: Socket())
        transport.run()
        assert transport.last_error == ""
    assert [data for data, _ in readings] == [state, newer]
    assert [offset for _, offset in readings] == pytest.approx([60, 120], abs=1)


@pytest.mark.parametrize("initial_snapshot", [False, True])
def test_heartbeats_cannot_extend_the_native_snapshot_deadline(monkeypatch, initial_snapshot):
    wall = time.time()
    clock = SimpleNamespace(elapsed=0, pending_snapshot=initial_snapshot)
    monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.time", SimpleNamespace(
        time=lambda: wall + clock.elapsed, monotonic=lambda: clock.elapsed,
    ))
    delivered = []
    with httpx.Client() as http:
        transport = RemoteStream("http://localhost", http, delivered.append, lambda _: None)
        state = dict(snapshot(), generated_at=wall - 60)

        class Socket:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                transport.stop.set()

            def recv(self, **_):
                if clock.pending_snapshot:
                    clock.pending_snapshot = False
                    return json.dumps(dict(frame(None, state), server_time=wall-60))
                if clock.elapsed == 30:
                    assert not transport.ready.is_set()
                assert clock.elapsed < 40
                clock.elapsed += 5
                return json.dumps(dict(type="ping", server_time=wall-60+clock.elapsed))

        monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.connect", lambda *a, **kw: Socket())
        transport.run()
        assert ("状态已陈旧" if initial_snapshot else "初始状态接收超时") in transport.last_error
        assert not transport.ready.is_set()
        assert transport.clock_offset == pytest.approx(60)
        assert delivered == ([state] if initial_snapshot else [])
