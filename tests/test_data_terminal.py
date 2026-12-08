"""Tests for the WebEngine DataTerminal host wrapping DataWorkspace."""
import json
import time
from types import SimpleNamespace

from PySide6 import QtWidgets

from ai_quant_factors.bitget.data_terminal import DataTerminal
from ai_quant_factors.bitget.data_workspace import DataWorkspace
from ai_quant_factors.bitget.local_history import HistoryCache
from ai_quant_factors.bitget.local_research import LocalData
from test_bitget_local_sync import seed
from test_data_workspace import add_rows, workspace


def wait(app, predicate, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("DataTerminal timed out")


def test_data_terminal_snapshot_and_source_switching(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path = tmp_path / "existing.sqlite"
    seed(path)
    public = HistoryCache(tmp_path / "cache.sqlite", seed_paths=[path])
    personal = HistoryCache(tmp_path / "personal.sqlite", seed_paths=[])
    backend = SimpleNamespace(
        cache=public,
        server_cache=public,
        personal_cache=personal,
        thread=None,
        write_log=lambda text: None,
    )
    backend.select_dataset = lambda personal_mode=False: setattr(
        backend, "cache", personal if personal_mode else public
    )
    data = LocalData(backend)

    def query(action):
        assert action == "data.overview"
        return dict(
            database=[
                dict(
                    symbol="BITGET_USDT-FUTURES_BTCUSDT",
                    interval="1m",
                    count=98765,
                    start="2023-11-12 02:35:00",
                    end="2026-11-16 19:58:00",
                )
            ]
        )

    from vnpy_datamanager.ui.widget import ManagerWidget

    widget = ManagerWidget(SimpleNamespace(get_engine=lambda name: data), None)
    widget.local_data_controller = DataWorkspace(widget, SimpleNamespace(query=query))
    terminal = DataTerminal(widget)
    snapshots = []
    terminal.bridge.snapshot.connect(lambda payload: snapshots.append(json.loads(payload)))
    terminal.ready()

    try:
        wait(app, lambda: not terminal.controller.busy and any(s["count"] == 199 for s in snapshots))
        latest = snapshots[-1]
        assert latest["mode"] == 0
        assert "hasPersonal" not in latest
        assert len(latest["rows"]) == 2
        assert len(latest["preview"]) == 199

        # Personal CSV mode is removed; select_source(1) is ignored.
        terminal.select_source(1)
        assert snapshots[-1]["mode"] == 0

        # Switching to read-only Server Overview fetches metadata only.
        terminal.select_source(2)
        wait(app, lambda: not terminal.controller.busy and snapshots[-1]["mode"] == 2 and snapshots[-1]["count"] == 98765)
        assert snapshots[-1]["server"] is True
        assert snapshots[-1]["preview"] == []
    finally:
        terminal.close()
        app.processEvents()


def test_multi_symbol_webchannel_snapshot_picker_and_row_actions(workspace, monkeypatch):
    app, widget, controller, _ = workspace
    add_rows(controller.backend.get_cache('ETHUSDT'), 4)
    widget.local_data_controller = controller
    terminal = DataTerminal(widget)
    row_calls = []
    sync_calls = []
    monkeypatch.setattr(widget, 'show_data', lambda *args: row_calls.append(('view', args[0])))
    monkeypatch.setattr(widget, 'output_data', lambda *args: row_calls.append(('export', args[0])))
    monkeypatch.setattr(terminal, 'start_sync',
                        lambda symbols, days=None, **kwargs: sync_calls.append((symbols, days, kwargs)))
    market = SimpleNamespace(get=lambda *_: [{'symbol': 'ADAUSDT', 'status': 'online'}], close=lambda: None)
    monkeypatch.setattr('ai_quant_factors.bitget.history.PublicMarket', lambda: market)

    def javascript(code):
        result = []
        terminal.page.runJavaScript(code, result.append)
        wait(app, lambda: bool(result))
        return result[0]

    try:
        terminal.set_favorite_symbols(['XRPUSDT'])
        terminal.set_initial_symbol('ETHUSDT')
        terminal.show()
        wait(app, lambda: terminal._connected and not controller.busy)
        snapshot = terminal._build_snapshot()
        assert snapshot['symbol'] == 'ETHUSDT' and 'hasPersonal' not in snapshot
        assert {row['symbol'] for row in snapshot['datasets']} == {'BTCUSDT', 'ETHUSDT', 'XRPUSDT'}
        assert {'symbol': 'XRPUSDT', 'favorite': True} in snapshot['catalogSymbols']
        assert javascript("document.querySelector('#importBtn') === null && document.querySelector('#sourceTab1') === null")

        terminal.sync_homepage_symbol('BTCUSDT')
        controller.sync_progress = dict(symbol='ETHUSDT', index=2, total=3, done=1, total_bars=10,
                                        percent=37, results={})
        assert terminal._build_snapshot()['syncProgress']['batchIndex'] == 2
        assert terminal._build_snapshot()['syncProgress']['batchTotal'] == 3
        controller.sync_progress = None
        terminal._emit_snapshot()

        assert javascript("document.querySelector('#datasetsBody tr[data-symbol=ETHUSDT] [data-dataset-action=view]').click(); true")
        wait(app, lambda: row_calls == [('view', 'BITGET_USDT-FUTURES_ETHUSDT')])
        assert javascript("document.querySelector('#inventoryBody [data-row-action=export]').click(); true")
        wait(app, lambda: len(row_calls) == 2)
        assert row_calls[-1] == ('export', 'BITGET_USDT-FUTURES_ETHUSDT')
        terminal.bridge.viewData('1m')
        assert row_calls[-1] == ('view', 'BITGET_USDT-FUTURES_ETHUSDT')

        assert javascript("""
            document.querySelector('#openAddModalBtn').click();
            document.querySelector('#scopeFilter [data-scope=favorite]').click();
            document.querySelector('#lookbackFilter [data-days="90"]').click();
            document.querySelector('#symbolPickerList input[value=XRPUSDT]').click();
            document.querySelector('#confirmAddModalBtn').click();
            true
        """)
        wait(app, lambda: len(sync_calls) == 1)
        assert sync_calls[0] == (['XRPUSDT'], 90, {'add': True})
        wait(app, lambda: 'ADAUSDT' in controller._exchange_symbols)
        assert {'symbol': 'ADAUSDT', 'favorite': False} in terminal._build_snapshot()['catalogSymbols']
        terminal.bridge.syncRange('ETHUSDT', 365)
        terminal.bridge.syncBatch('["BTCUSDT", "ETHUSDT"]')
        assert sync_calls[1:] == [(['ETHUSDT'], 365, {}), (['BTCUSDT', 'ETHUSDT'], None, {})]

        terminal.bridge.deleteSymbol('ETHUSDT', 'local')
        assert controller.backend.get_cache('ETHUSDT').overview()[2] == 0
    finally:
        terminal.close()
        app.processEvents()
