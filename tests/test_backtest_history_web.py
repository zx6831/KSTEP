"""Exercise history selection through the real Qt WebChannel page."""
import json
import time
from datetime import datetime, timedelta, timezone

from PySide6 import QtCore, QtWidgets
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView

from ai_quant_factors.bitget.backtest_terminal import PAGE


class ResearchStub(QtCore.QObject):
    configuration = QtCore.Signal(str)
    report = QtCore.Signal(str)
    history = QtCore.Signal(str)
    task = QtCore.Signal(bool, str)
    message = QtCore.Signal(str)
    theme = QtCore.Signal(str)
    replayPageReady = QtCore.Signal(int, str)

    def __init__(self):
        super().__init__()
        self.selected = None
        self.submitted = None
        self.symbols = ["BTCUSDT", "PEPEUSDT"]

    @QtCore.Slot()
    def refreshConfig(self):
        first = int(datetime(2024, 1, 1, tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000)
        end = first + 2 * 86400000 - 60000
        self.configuration.emit(json.dumps({
            "strategies": ["测试策略"], "symbols": self.symbols,
            "values": {"contract": "BTCUSDT", "tick": "0.1", "dataSource": "local",
                       "startDate": "2023-01-01", "endDate": "2023-01-02"},
            "symbolMeta": {
                "BTCUSDT": {"price_step": 0.1, "coverage": {}},
                "PEPEUSDT": {"price_step": 1e-8, "quantity_step": 0.001, "coverage": {
                    "first_ms": first, "last_ms": end, "has_personal": True,
                    "personal_first_ms": first + 86400000, "personal_last_ms": end,
                }},
            },
        }))

    @QtCore.Slot()
    def ready(self):
        self.refreshConfig()
        older = {'job_id': 'job1', 'strategy': '测试策略', 'interval': '1m',
                 'start': '2024-01-01', 'end': '2024-02-01', 'finished_at': 1700000000}
        self.history.emit(json.dumps([older, dict(older, job_id="job2", symbol="PEPEUSDT")]))
        self.report.emit(json.dumps({"job": "job2", "metrics": {}, "config": {"contract": "BTCUSDT"}}))
        self.task.emit(False, '')

    @QtCore.Slot(str)
    def restoreHistory(self, job):
        self.selected = job
        self.message.emit('已加载')

    @QtCore.Slot()
    def restoreLatest(self):
        pass

    @QtCore.Slot()
    def cancel(self):
        pass

    @QtCore.Slot('QVariantMap')
    def run(self, values):
        self.submitted = values

    @QtCore.Slot(str)
    def exportCsv(self, mode):
        pass


def test_history_filter_and_contract_controls_reach_local_bridge():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    view = QWebEngineView()
    channel = QWebChannel(view.page())
    bridge = ResearchStub()
    channel.registerObject('research', bridge)
    view.page().setWebChannel(channel)
    view.load(QtCore.QUrl.fromLocalFile(str(PAGE)))
    view.show()

    def query(js):
        result = []
        view.page().runJavaScript(js, lambda value: result.append(value))
        deadline = time.monotonic() + 10
        while not result and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert result, 'JavaScript callback timed out'
        return result[0]

    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if query("document.querySelectorAll('#historyList button').length") == 2:
                break
            time.sleep(.05)
        else:
            raise AssertionError('History list did not render')
        assert '测试策略' in query("document.querySelector('#historyList button').textContent")
        assert query("Array.from(document.querySelectorAll('.history-symbol'), node=>node.textContent).join(',')") == "BTCUSDT,PEPEUSDT"
        assert query("document.querySelector('#dataSource') === null && document.querySelector('#contractCoverage') === null && document.querySelector('#fillCoverage') === null && document.querySelector('#refreshCoverage') === null")
        assert query("""const contract = document.querySelector('#contract');
            contract.value='PEPEUSDT';contract.dispatchEvent(new Event('change'));
            Number(document.querySelector('#tick').value)""") == 1e-8
        assert '参数已修改' in query("document.querySelector('#configStatus').textContent")
        assert query("TradeReplay.formatPrice(0.00000623,1e-8)") == "0.00000623"
        assert query("TradeReplay.formatPrice(0.12345,1e-5)") == "0.12345"
        query("document.querySelector('#startBtn').click(); true")
        deadline = time.monotonic() + 5
        while bridge.submitted is None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert bridge.submitted["contract"] == "PEPEUSDT"
        assert "dataSource" not in bridge.submitted
        assert query("""{
            const filter=document.querySelector('#historySymbolFilter');
            filter.value='PEPEUSDT';filter.dispatchEvent(new Event('change'));
            document.querySelectorAll('#historyList button').length;
        }""") == 1
        query("document.querySelector('#historyList button').click(); true")
        deadline = time.monotonic() + 5
        while bridge.selected is None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert bridge.selected == 'job2'
        bridge.task.emit(True, '运行中')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if query("document.querySelector('#historyList button').disabled"):
                break
        else:
            raise AssertionError('History selection remained enabled while running')
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()
