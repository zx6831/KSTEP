"""Client-only login recovery; all HTTP sessions and credentials are fake."""
import time
from types import SimpleNamespace

import pytest
import requests
from PySide6 import QtCore, QtNetwork, QtWidgets

from ai_quant_factors.bitget.client_autologin import LoopbackAutoLogin


@pytest.fixture(scope='module')
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wait(app, predicate):
    end = time.monotonic() + 3
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError('Client login recovery timed out')


class CookieStore(QtCore.QObject):
    cookieAdded = QtCore.Signal(object)
    cookieRemoved = QtCore.Signal(object)

    def __init__(self, acknowledge=True):
        super().__init__()
        self.acknowledge = acknowledge
        self.cookies = []

    def setCookie(self, cookie, url):
        cookie.setDomain(url.host())
        self.cookies.append(cookie)
        if self.acknowledge:
            QtCore.QTimer.singleShot(0, lambda: self.cookieAdded.emit(cookie))


def session_factory(outcomes, calls):
    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, url, **kwargs):
            assert self.trust_env is False
            calls.append((url, kwargs))
            result = outcomes.pop(0)
            if isinstance(result, Exception):
                raise result
            return SimpleNamespace(headers={'set-cookie': result}, raise_for_status=lambda: None)

    return Session


def test_one_startup_timeout_retries_and_authenticates_without_user_input(app):
    store = CookieStore()
    calls, ready, messages = [], [], []
    login = LoopbackAutoLogin(store, 'http://127.0.0.1:18765', 'fake-token',
        session_factory=session_factory([
            requests.Timeout('Bearer fake-token must not appear in UI'),
            'paper_session=fake-cookie; Path=/; HttpOnly',
        ], calls), retry_ms=1)
    login.ready.connect(lambda: ready.append(True))
    login.retrying.connect(messages.append)
    try:
        login.start()
        wait(app, lambda: bool(ready))
        assert len(calls) == 2 and ready == [True]
        assert login.authenticated
        assert all(url.endswith('/v1/session') for url, _ in calls)
        assert all(row['headers']['Authorization'] == 'Bearer fake-token' for _, row in calls)
        assert messages and all('fake-token' not in message for message in messages)
    finally:
        login.stop()


def test_cookie_write_acknowledgement_precedes_page_readiness(app):
    store = CookieStore(acknowledge=False)
    ready, calls = [], []
    login = LoopbackAutoLogin(store, 'http://127.0.0.1:18765', 'fake-token',
        session_factory=session_factory(['paper_session=expected; Path=/'], calls))
    login.ready.connect(lambda: ready.append(True))
    try:
        login.start()
        wait(app, lambda: bool(store.cookies))
        assert ready == [] and not login.authenticated
        wrong = QtNetwork.QNetworkCookie(b'paper_session', b'unrelated')
        wrong.setDomain('127.0.0.1')
        store.cookieAdded.emit(wrong)
        assert ready == []
        store.cookieAdded.emit(store.cookies[0])
        assert ready == [True] and login.authenticated
    finally:
        login.stop()


def test_close_cancels_queued_retry(app):
    store = CookieStore()
    calls = []
    login = LoopbackAutoLogin(store, 'http://127.0.0.1:18765', 'fake-token',
        session_factory=session_factory([requests.Timeout('fake')], calls), retry_ms=100)
    try:
        login.start()
        wait(app, lambda: login.timer.isActive())
        login.stop()
        assert not login.timer.isActive()
        login.start()
        assert len(calls) == 1
    finally:
        login.stop()


@pytest.mark.parametrize('url', ['https://other.test', 'http://127.0.0.1/?token=x',
                                'http://user:pass@localhost', 'http://localhost/path'])
def test_existing_token_is_never_sent_to_another_destination(app, url):
    with pytest.raises(ValueError):
        LoopbackAutoLogin(CookieStore(), url, 'fake-token')
