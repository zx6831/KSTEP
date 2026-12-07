"""Exercise history selection through the real Qt WebChannel page."""
import json
import time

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

    @QtCore.Slot()
    def ready(self):
        self.configuration.emit(json.dumps({'strategies': [], 'values': {}}))
        self.history.emit(json.dumps([{'job_id': 'job1', 'strategy': '测试策略', 'interval': '1m',
                                       'start': '2024-01-01', 'end': '2024-02-01', 'finished_at': 1700000000}]))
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
        pass

    @QtCore.Slot(str)
    def exportCsv(self, mode):
        pass


def test_history_click_reaches_local_bridge():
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
            if query("document.querySelectorAll('#historyList button').length") == 1:
                break
            time.sleep(.05)
        else:
            raise AssertionError('History list did not render')
        assert '测试策略' in query("document.querySelector('#historyList button').textContent")
        query("document.querySelector('#historyList button').click(); true")
        deadline = time.monotonic() + 5
        while bridge.selected is None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert bridge.selected == 'job1'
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
