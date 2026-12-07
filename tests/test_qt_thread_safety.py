"""Exercise GUI delivery with local Qt objects and fake network traffic."""

import json
import threading
import time
import traceback
from types import SimpleNamespace

import pytest
import requests
from PySide6 import QtCore, QtNetwork, QtWidgets
from PySide6.QtWebChannel import QWebChannel, QWebChannelAbstractTransport
from vnpy.event import Event
from vnpy.trader.object import LogData

from ai_quant_factors.bitget.client_autologin import LoopbackAutoLogin
from ai_quant_factors.bitget.client_chart_history import ChartPages
from ai_quant_factors.bitget.cta_log_monitor import CtaHistoryLogMonitor
from ai_quant_factors.bitget.remote_desktop import DesktopBridge
from ai_quant_factors.bitget.secondary_theme import AccountPill


@pytest.fixture
def qt(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    warnings = []

    def handler(_kind, _context, message):
        if "QBasicTimer" in message or message.startswith(("QObject::startTimer", "QObject::killTimer")):
            warnings.append(f"{threading.current_thread().name}: {message}\n{''.join(traceback.format_stack())}")

    previous = QtCore.qInstallMessageHandler(handler)
    try:
        yield app, warnings
    finally:
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        app.processEvents()
        QtCore.qInstallMessageHandler(previous)


def wait_for(app, condition):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(0.005)
    pytest.fail("Timed out waiting for Qt delivery")


def test_chart_pages_publishes_from_its_owning_thread(qt, monkeypatch):
    app, warnings = qt
    pages = ChartPages([])
    threads = {}
    delivered = []
    receiver = QtCore.QObject()
    timer = QtCore.QBasicTimer()

    def read(*args, **kwargs):
        threads["read"] = threading.current_thread().name
        return {"bars": []}

    def on_ready(payload):
        # Direct observation checks the publisher's thread instead of letting
        # AutoConnection hide a worker-thread emission.
        timer.start(1000, receiver)
        threads["ready"] = QtCore.QThread.currentThread()
        delivered.append(json.loads(payload))

    monkeypatch.setattr(pages.history, "read", read)
    pages.ready.connect(on_ready, QtCore.Qt.ConnectionType.DirectConnection)
    try:
        pages.request(json.dumps({"period": "15m", "request_id": "page"}))
        wait_for(app, lambda: delivered)
        assert not warnings, "\n".join(warnings)
        assert timer.isActive()
        assert threads == {"read": "client-chart-history", "ready": app.thread()}
        assert delivered == [{"bars": [], "request_id": "page", "symbol": "BTCUSDT"}]
    finally:
        timer.stop()
        pages.close()


class ChannelTransport(QWebChannelAbstractTransport):
    def __init__(self):
        super().__init__()
        self.sent = []

    def sendMessage(self, message):
        self.sent.append((QtCore.QThread.currentThread(), message))

    def receive(self, message):
        self.messageReceived.emit(message, self)


class Theme(QtCore.QObject):
    changed = QtCore.Signal(str)
    theme = "dark"


def test_stream_delivers_updates_to_native_widgets_and_webchannel(qt, monkeypatch, tmp_path):
    from ai_quant_factors.bitget.remote_desktop import ConnectionGuard

    app, warnings = qt
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app, "terminal_theme", Theme(), raising=False)
    bridge = DesktopBridge("http://127.0.0.1:1", parent=app, offline_chart=True, defer_stream=True)
    session = bridge.session
    guard = ConnectionGuard(bridge, app)
    session.on_connection.append(guard.changed.emit)
    app.installEventFilter(guard)

    class Window(QtWidgets.QWidget):
        def __init__(self):
            super().__init__()
            self.changes = []

        def changeEvent(self, event):
            if event.type() == QtCore.QEvent.Type.EnabledChange:
                self.changes.append((QtCore.QThread.currentThread(), self.isEnabled()))
            super().changeEvent(event)

    window = bridge._register_window("sample", Window())
    exempt = bridge._register_window("local", Window())
    exempt.setProperty("localResearch", True)
    pill = AccountPill(parent=window, main_engine=bridge.main)
    logs = CtaHistoryLogMonitor(bridge.main, session.events, bridge.main.cta)
    logs.history_button = QtWidgets.QPushButton(logs)
    logs.history_status = QtWidgets.QLabel(logs)
    log_thread = []
    logs.rows_changed.connect(
        lambda *_: log_thread.append(QtCore.QThread.currentThread()),
        QtCore.Qt.ConnectionType.DirectConnection,
    )
    channel = QWebChannel()
    channel.registerObject("desktop", bridge)
    transport = ChannelTransport()
    channel.connectTo(transport)
    transport.receive({"type": 3, "id": 1})
    transport.receive({"type": 4})
    for signal in ("chart_history(QString)", "management_changed(QString)"):
        index = bridge.metaObject().indexOfSignal(signal)
        assert index >= 0
        transport.receive({"type": 7, "object": "desktop", "signal": index})

    release_socket = threading.Event()
    stream_threads = []

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            session.stream.stop.set()

        def recv(self, **_):
            if not stream_threads:
                stream_threads.append(threading.current_thread().name)
                return json.dumps({
                    "type": "snapshot",
                    "snapshot": {
                        "server_id": "test", "engine_epoch": "test", "engine_generation": 1,
                        "snapshot_seq": 1, "environment": "PAPER", "protocol_version": 1,
                        "generated_at": time.time(), "account_id": "SIM_TEST",
                        "account_name": "Thread test",
                    },
                })
            if not release_socket.wait(5):
                raise TimeoutError
            raise OSError("test disconnect")

    def publish(snapshot):
        bridge.main.management._changed(snapshot)
        session.events.put(Event(logs.event_type, LogData(msg="worker log", gateway_name="PAPER")))

    session.on_update.append(publish)
    monkeypatch.setattr("ai_quant_factors.bitget.remote_stream.connect", lambda *a, **kw: Socket())

    def read_chart(*args, **kwargs):
        return {"bars": []}

    monkeypatch.setattr(bridge.chart_pages.history, "read", read_chart)
    monkeypatch.setattr(bridge.main.cta, "load_log_history", lambda _: {"logs": []})
    window.show()
    exempt.show()
    try:
        assert not window.isEnabled()
        assert exempt.isEnabled()
        logs.load_older()
        bridge.load_chart_history(json.dumps({"period": "15m", "request_id": "channel"}))
        assert session.start_stream()
        wait_for(app, lambda: window.isEnabled() and logs.rowCount() == 1 and logs.has_loaded
                 and len(transport.sent) >= 4)
        assert stream_threads == ["remote-view-state"]
        assert pill.text() == "Thread test"
        assert bridge.paper_account == "SIM_TEST"
        assert logs.item(0, 1).text() == "worker log"
        assert log_thread == [app.thread()]
        assert all(thread == app.thread() for thread, _ in transport.sent)
        messages = [message for _, message in transport.sent]
        signals = [json.loads(message["args"][0]) for message in messages if message["type"] == 1]
        assert any(payload.get("request_id") == "channel" for payload in signals)
        assert any(payload.get("server_id") == "test" for payload in signals)
        assert any(message["type"] == 2 for message in messages)

        release_socket.set()
        wait_for(app, lambda: not window.isEnabled())
        assert window.changes == [(app.thread(), False), (app.thread(), True), (app.thread(), False)]
        assert exempt.isEnabled()
        assert not warnings, "\n".join(warnings)
    finally:
        release_socket.set()
        app.removeEventFilter(guard)
        bridge.close()
        if session.thread is not None:
            session.thread.join(5)
        logs.close()
        logs.deleteLater()
        bridge.deleteLater()


def test_autologin_retry_and_cookie_ack_run_on_gui_thread(qt):
    app, warnings = qt
    requests_on = []
    callbacks = []
    ready = []

    class CookieStore(QtCore.QObject):
        cookieAdded = QtCore.Signal(QtNetwork.QNetworkCookie)
        cookieRemoved = QtCore.Signal(QtNetwork.QNetworkCookie)

        def setCookie(self, cookie, url):
            callbacks.append(QtCore.QThread.currentThread())
            cookie.setDomain(url.host())
            worker = threading.Thread(target=self.cookieAdded.emit, args=(cookie,), name="test-cookie-store")
            worker.start()
            worker.join()

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def post(self, *_args, **_kwargs):
            requests_on.append(threading.current_thread().name)
            if len(requests_on) == 1:
                raise requests.Timeout()
            return SimpleNamespace(status_code=200, headers={"set-cookie": "paper_session=fake; Path=/"},
                                   raise_for_status=lambda: None)

    login = LoopbackAutoLogin(CookieStore(), "http://127.0.0.1:1", "fake",
                              session_factory=Session, retry_ms=1)
    login.retrying.connect(lambda _: callbacks.append(QtCore.QThread.currentThread()),
                           QtCore.Qt.ConnectionType.DirectConnection)
    login.ready.connect(lambda: ready.append(QtCore.QThread.currentThread()),
                        QtCore.Qt.ConnectionType.DirectConnection)
    try:
        login.start()
        wait_for(app, lambda: ready)
        assert login.authenticated
        assert not login.timer.isActive()
        assert requests_on == ["client-autologin", "client-autologin"]
        assert callbacks == [app.thread(), app.thread()]
        assert ready == [app.thread()]
        assert not warnings, "\n".join(warnings)
    finally:
        login.stop()
