"""Retry an existing loopback session login without blocking the Qt client."""
import logging
import threading
import time
from urllib.parse import urlparse

import requests
from PySide6 import QtCore, QtNetwork

logger = logging.getLogger(__name__)


class LoopbackAutoLogin(QtCore.QObject):
    ready = QtCore.Signal()
    retrying = QtCore.Signal(str)
    completed = QtCore.Signal(object, object)

    def __init__(self, cookie_store, url, token, parent=None, *,
                 session_factory=requests.Session, retry_ms=1000, timeout=8):
        super().__init__(parent)
        target = urlparse(url)
        if (target.scheme not in {'http', 'https'}
                or target.hostname not in {'127.0.0.1', 'localhost'}
                or target.username or target.password or target.query or target.fragment
                or target.path not in {'', '/'}):
            raise ValueError('自动认证仅用于已有本机后台连接')
        self.store = cookie_store
        self.url = url.rstrip('/')
        self.host = target.hostname
        self.token = token
        self.session_factory = session_factory
        self.retry_ms = retry_ms
        self.timeout = timeout
        self.attempts = 0
        self.busy = False
        self.authenticated = False
        self.stopped = False
        self.pending_cookie = None
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.start)
        self.completed.connect(self._completed, QtCore.Qt.ConnectionType.QueuedConnection)
        self.store.cookieAdded.connect(self._cookie_added)
        self.store.cookieRemoved.connect(self._cookie_removed)

    def start(self):
        if self.stopped or self.busy or self.authenticated:
            return
        self.busy = True
        self.pending_cookie = None
        self.attempts += 1

        def request():
            started = time.monotonic()
            try:
                with self.session_factory() as session:
                    session.trust_env = False
                    response = session.post(
                        self.url + '/v1/session', json={},
                        headers={'Authorization': 'Bearer ' + self.token},
                        timeout=self.timeout,
                    )
                    response.raise_for_status()
                    header = response.headers.get('set-cookie', '')
                logger.info('Loopback auto-login HTTP succeeded: attempt=%d status=%s elapsed_ms=%.0f',
                            self.attempts, getattr(response, 'status_code', None),
                            (time.monotonic() - started) * 1000)
                result = (header, None)
            except Exception as exc:
                # Transport errors can contain request headers. Keep them out of UI/logs.
                logger.warning('Loopback auto-login attempt %d failed (%s, elapsed_ms=%.0f); retrying',
                               self.attempts, type(exc).__name__, (time.monotonic() - started) * 1000)
                result = (None, '自动连接暂未完成，正在重试…')
            try:
                self.completed.emit(*result)
            except RuntimeError:
                pass  # Client already closed while this bounded request was running.

        threading.Thread(target=request, name='client-autologin', daemon=True).start()

    @QtCore.Slot(object, object)
    def _completed(self, header, error):
        if self.stopped:
            return
        self.busy = False
        if error:
            self._retry()
            return
        cookies = QtNetwork.QNetworkCookie.parseCookies(header.encode('utf-8'))
        cookie = next((item for item in cookies if bytes(item.name()) == b'paper_session'), None)
        if cookie is None:
            self._retry()
            return
        self.pending_cookie = bytes(cookie.value())
        # setCookie is asynchronous: navigation waits for cookieAdded below.
        self.timer.start(2000)
        self.store.setCookie(cookie, QtCore.QUrl(self.url))

    def _retry(self):
        self.retrying.emit('自动连接暂未完成，正在重试…')
        self.timer.start(min(self.retry_ms * 2 ** min(self.attempts - 1, 4), 5000))

    def _cookie_added(self, cookie):
        if (self.stopped or self.pending_cookie is None
                or bytes(cookie.name()) != b'paper_session'
                or cookie.domain().lstrip('.') != self.host
                or bytes(cookie.value()) != self.pending_cookie):
            return
        self.timer.stop()
        self.pending_cookie = None
        self.authenticated = True
        self.ready.emit()

    def _cookie_removed(self, cookie):
        if (self.stopped or bytes(cookie.name()) != b'paper_session'
                or cookie.domain().lstrip('.') != self.host):
            return
        self.authenticated = False
        if not self.busy:
            self.timer.start(0)

    def stop(self):
        self.stopped = True
        self.timer.stop()
