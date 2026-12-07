import time
from types import SimpleNamespace
from PySide6 import QtCore,QtWidgets
from ai_quant_factors.bitget.backtest_terminal import BacktestTerminal
from ai_quant_factors.bitget.local_history import HistoryCache


def test_overview_reuses_file_version_and_observes_external_commit(tmp_path,monkeypatch):
    cache=HistoryCache(tmp_path/'history.sqlite',seed_paths=[])
    original=cache.db
    with original() as db:db.execute('INSERT INTO candles VALUES(60000,1,2,1,2,3,4)')
    calls=[]
    def counted():calls.append(True);return original()
    monkeypatch.setattr(cache,'db',counted)
    assert cache.overview()==(60000,60000,1)
    assert cache.overview()==(60000,60000,1)
    assert len(calls)==1,'Repeated overview reruns a whole-table query without data changes'
    with original() as db:db.execute('INSERT INTO candles VALUES(120000,1,2,1,2,3,4)')
    assert cache.overview()==(60000,120000,2) and len(calls)==2


class Bridge(QtCore.QObject):
    history=QtCore.Signal(str)
    message=QtCore.Signal(str)


def test_backtest_history_loading_does_not_hold_gui_thread(tmp_path):
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    host=QtCore.QObject();host._connected=True;host.bridge=Bridge(host)
    def slow():time.sleep(.3);return []
    host.engine=SimpleNamespace(root=tmp_path,backtest_history=slow)
    payloads=[];host.bridge.history.connect(payloads.append)
    start=time.perf_counter();BacktestTerminal._send_history(host)
    assert time.perf_counter()-start<.1,'Opening the page synchronously parses all archived result files'
    ticks=[];timer=QtCore.QTimer();timer.setInterval(5);timer.timeout.connect(lambda:ticks.append(True));timer.start()
    end=time.monotonic()+10
    while not payloads and time.monotonic()<end:app.processEvents();time.sleep(.005)
    timer.stop()
    assert payloads==['[]'] and ticks
    if hasattr(host,'_history_loader'):host._history_loader.close()


def test_overview_invalidates_uncheckpointed_wal_commit(tmp_path):
    cache=HistoryCache(tmp_path/'wal.sqlite',seed_paths=[])
    with cache.db() as db:
        db.execute('PRAGMA journal_mode=WAL');db.execute('INSERT INTO candles VALUES(60000,1,2,1,2,3,4)')
    writer=cache.db()
    try:
        assert cache.overview()==(60000,60000,1)
        writer.execute('INSERT INTO candles VALUES(120000,1,2,1,2,3,4)');writer.commit()
        assert cache.overview()==(60000,120000,2)
    finally:writer.close()
