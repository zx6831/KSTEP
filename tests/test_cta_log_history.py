"""History reaches the original CTA window even after updates/reopening."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from copy import deepcopy
from types import SimpleNamespace
import time

import httpx
import pytest
from PySide6 import QtWidgets

from ai_quant_factors.bitget.cta_ui import BitgetCtaManager
from ai_quant_factors.bitget.remote_client import RemoteCta, RemoteSession, ViewEvents
from ai_quant_factors.bitget.real_probe_client import RealProbeMain


@pytest.fixture
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wait(app, predicate):
    until = time.monotonic() + 2
    while time.monotonic() < until:
        app.processEvents()
        if predicate():
            return
        time.sleep(.005)
    assert predicate()


class Session:
    def __init__(self):
        self.events = ViewEvents()
        self.on_update = []
        self.queries = []
        row = dict(name='V13', className='BtcUsdtV13StrictStrategy',
            symbol='BITGET_USDT-FUTURES_BTCUSDT.GLOBAL', parameters={},
            variables=dict(inited=True, trading=True, pos=-.0007))
        self.paper_log = dict(id='p1', time=1794915000., strategy='V13',
            message='历史开空成交 0.0007 BTC', source='CtaStrategy', level='INFO')
        self.real_log = dict(id='r1', time=1794915060., strategy='real_minute_order_probe',
            message='真实测试历史委托', source='BITGET', level='INFO')
        self.snapshot = dict(server_id='s', engine_epoch='e', strategies=[row],
            templates=[], cta_logs=[self.paper_log], logs=[self.paper_log],
            real_account=dict(account_id='real-a', cta_logs=[self.real_log],
                probe=dict(strategies=[dict(row, name='real_minute_order_probe')],
                    templates=[], events=[])))

    def query(self, action, **kw):
        self.queries.append((action, kw))
        return dict(logs=[dict(self.real_log if kw.get('view') == 'REAL' else self.paper_log,
                              id='older', time=1794828600., message='更早的历史日志')], has_more=False)


@pytest.mark.parametrize('view', ['PAPER', 'REAL'])
def test_original_window_history_reopen_dedup_and_original_timestamp(app, view):
    session = Session()
    if view == 'REAL':
        main = RealProbeMain(SimpleNamespace(session=session,
            get_gateway=lambda _: SimpleNamespace(live_trading_enabled=True)))
    else:
        main = SimpleNamespace(event_engine=session.events, cta=RemoteCta(session),
            get_gateway=lambda _: SimpleNamespace(live_trading_enabled=False),
            get_contract=lambda _: SimpleNamespace(gateway_name='PAPER'))
        main.get_engine = lambda _: main.cta
    # Server updates arrive while the native window is closed.
    main.cta.update(session.snapshot)
    for _ in range(2):
        widget = BitgetCtaManager(main, main.event_engine)
        try:
            wait(app, lambda: widget.log_monitor.rowCount() == 1)
            text = ' '.join(widget.log_monitor.item(0, c).text()
                for c in range(widget.log_monitor.columnCount()))
            assert '2026-11-17' in text and '19:3' in text
            assert ('历史开空成交' in text) == (view == 'PAPER')
            assert ('真实测试历史委托' in text) == (view == 'REAL')
            main.cta.update(deepcopy(session.snapshot))
            app.processEvents()
            assert widget.log_monitor.rowCount() == 1
        finally:
            widget.close()
            widget.deleteLater()
            app.processEvents()


def test_repeated_read_requests_never_create_a_progress_popup(app, monkeypatch):
    made = []
    original = QtWidgets.QProgressDialog
    def track(*args, **kwargs):
        made.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(QtWidgets, 'QProgressDialog', track)
    session = RemoteSession.__new__(RemoteSession)
    session.http = httpx.Client(base_url='http://127.0.0.1:18765',
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=dict(ok=True))))
    try:
        for _ in range(5):
            assert session.request('POST', '/v1/query', dict(action='cta.logs'))['ok']
        assert not made, 'Background reads repeatedly open the modal sync popup'
    finally:
        session.http.close()


def test_pagination_is_quiet_clear_does_not_resurrect_and_account_change_drops_old_page(app):
    import threading
    session=Session()
    main=RealProbeMain(SimpleNamespace(session=session,get_gateway=lambda _:SimpleNamespace(live_trading_enabled=True)))
    widget=BitgetCtaManager(main,main.event_engine)
    try:
        wait(app,lambda:widget.log_monitor.rowCount()==1)
        widget.log_monitor.history_button.click()
        wait(app,lambda:widget.log_monitor.rowCount()==2)
        assert session.queries[-1][0]=='cta.logs' and session.queries[-1][1]['view']=='REAL'
        assert not [w for w in app.topLevelWidgets() if isinstance(w,QtWidgets.QProgressDialog) and w.isVisible()]
        widget.log_monitor.clear_visible()
        session.snapshot['real_account']['cta_logs'].append(dict(session.real_log,id='r2',message='新日志'))
        main.cta.update(session.snapshot)
        wait(app,lambda:widget.log_monitor.rowCount()==1)
        assert widget.log_monitor.item(0,1).text().endswith('新日志')
        started=threading.Event();release=threading.Event()
        def delayed(*a,**kw):
            started.set();release.wait(3)
            return dict(logs=[dict(session.real_log,id='foreign',message='旧账户延迟日志')],has_more=False)
        session.query=delayed
        widget.log_monitor.history_button.click()
        assert started.wait(1)
        session.snapshot['real_account']=dict(session.snapshot['real_account'],account_id='real-b',cta_logs=[])
        main.cta.update(session.snapshot)
        wait(app,lambda:widget.log_monitor.rowCount()==0)
        release.set();wait(app,lambda:not widget.log_monitor.loading)
        assert widget.log_monitor.rowCount()==0
    finally:
        widget.close();widget.deleteLater();app.processEvents()


def test_slow_failed_read_keeps_qt_alive_and_does_not_show_error_popup(app,monkeypatch):
    from PySide6 import QtCore
    def forbidden(*a,**kw):raise AssertionError('Automatic read displayed a modal popup')
    monkeypatch.setattr(QtWidgets,'QProgressDialog',forbidden)
    monkeypatch.setattr(QtWidgets.QMessageBox,'warning',forbidden)
    beats=[];timer=QtCore.QTimer();timer.timeout.connect(lambda:beats.append(1));timer.start(10)
    def handle(request):
        time.sleep(.12)
        raise httpx.ReadTimeout('injected read timeout',request=request)
    session=RemoteSession.__new__(RemoteSession)
    session.http=httpx.Client(base_url='http://127.0.0.1:18765',transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(httpx.ReadTimeout):session.request('POST','/v1/query',dict(action='cta.logs'))
        assert len(beats)>=3
    finally:timer.stop();session.http.close()


def test_log_paging_passes_visible_strategy_and_symbol(app):
    session = Session()
    session.snapshot["strategies"][0]["symbol"] = "BITGET_USDT-FUTURES_ETHUSDT.GLOBAL"
    session.paper_log.update(symbol="ETHUSDT", cursor={"time": 1794915000., "sequence": 7})
    cta = RemoteCta(session)
    main = SimpleNamespace(get_engine=lambda _: cta, get_gateway=lambda _: None,
                           get_contract=lambda _: SimpleNamespace(gateway_name="PAPER"))
    widget = BitgetCtaManager(main, session.events)
    try:
        widget.symbol_filter.setCurrentText("ETHUSDT")
        widget._log_cur_btn.click()
        assert "[ETHUSDT]" in widget.log_monitor.item(0, 1).text()
        widget.log_monitor.load_older()
        wait(app, lambda: not widget.log_monitor.loading)
        assert session.queries[-1] == ("cta.logs", dict(
            view="PAPER", before=session.paper_log["cursor"], limit=200, strategy="V13", symbol="ETHUSDT"))
    finally:
        widget.close()
        widget.deleteLater()
        app.processEvents()
