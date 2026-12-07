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
        assert latest["hasPersonal"] is False
        assert len(latest["rows"]) == 2
        assert len(latest["preview"]) == 199

        # Switching to empty Personal CSV renders empty state without mutating server_cache.
        terminal.select_source(1)
        assert snapshots[-1]["mode"] == 1
        assert snapshots[-1]["count"] == 0
        assert snapshots[-1]["rows"] == []

        # Switching to read-only Server Overview fetches metadata only.
        terminal.select_source(2)
        wait(app, lambda: not terminal.controller.busy and snapshots[-1]["mode"] == 2 and snapshots[-1]["count"] == 98765)
        assert snapshots[-1]["server"] is True
        assert snapshots[-1]["preview"] == []
    finally:
        terminal.close()
        app.processEvents()
