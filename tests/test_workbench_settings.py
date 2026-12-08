"""Tests for workbench settings, config editor, sliding nav transitions, warm cache, and SSH args."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from PySide6 import QtCore, QtWidgets  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage  # noqa: E402

import run_quant_gui  # noqa: E402
from ai_quant_factors.bitget.appearance import ThemeController  # noqa: E402
from ai_quant_factors.bitget.loading_skeleton import PageSkeletonSurface  # noqa: E402
from ai_quant_factors.bitget.remote_desktop import DesktopBridge  # noqa: E402
from ai_quant_factors.bitget.secondary_theme import SecondaryHeader  # noqa: E402
from ai_quant_factors.bitget.workbench_settings import (  # noqa: E402
    PAGE_OPEN_NEW_WINDOW,
    PAGE_OPEN_SAME_TAB,
    SSH_MODE_ALIAS,
    SSH_MODE_EXPLICIT,
    load_connection_settings,
    load_workbench_settings,
    resolve_ssh_config_alias,
    save_connection_settings,
    save_workbench_settings,
)
from ai_quant_factors.bitget.workbench_settings_ui import (  # noqa: E402
    ConfigFileEditorDialog,
    WorkbenchSettingsDialog,
)


@pytest.fixture(scope="module")
def qt_app():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    if not hasattr(app, "terminal_theme"):
        app.terminal_theme = ThemeController(app, "")
    return app


def test_workbench_settings_defaults_and_persistence(tmp_path):
    path = tmp_path / "workbench_settings.json"
    loaded = load_workbench_settings(path)
    assert loaded["page_open_mode"] == PAGE_OPEN_SAME_TAB

    saved = save_workbench_settings(path, {"page_open_mode": PAGE_OPEN_NEW_WINDOW})
    assert saved["page_open_mode"] == PAGE_OPEN_NEW_WINDOW
    assert load_workbench_settings(path)["page_open_mode"] == PAGE_OPEN_NEW_WINDOW

    path.write_text(json.dumps({"page_open_mode": "unknown"}), encoding="utf-8")
    assert load_workbench_settings(path)["page_open_mode"] == PAGE_OPEN_SAME_TAB


def test_connection_settings_validation_and_server_id_reset(tmp_path):
    conn_path = tmp_path / ".remote-quant" / "connection.json"
    conn_path.parent.mkdir(parents=True)
    conn_path.write_text(
        json.dumps(
            {
                "backend": "quant",
                "ssh_alias": "quant",
                "local_port": 18765,
                "remote_port": 8770,
                "server_id": "srv-old-1",
                "transport_mode": "auto",
            }
        ),
        encoding="utf-8",
    )

    saved = save_connection_settings(
        conn_path,
        {
            "transport_mode": "ssh",
            "server_host": "47.100.12.34",
            "ssh_user": "ubuntu",
            "ssh_port": "2222",
            "ssh_key_path": str(tmp_path / "id_ed25519"),
            "ssh_alias": "quant",
            "local_port": "18888",
            "remote_port": "8770",
            "cf_host": "",
        },
    )
    assert saved["server_host"] == "47.100.12.34"
    assert saved["ssh_user"] == "ubuntu"
    assert saved["ssh_port"] == 2222
    assert saved["local_port"] == 18888
    raw = json.loads(conn_path.read_text(encoding="utf-8"))
    assert raw["url"] == "http://127.0.0.1:18888"
    assert "server_id" not in raw

    # Keeping host/alias/remote_port/cf_host intact preserves server_id
    raw["server_id"] = "srv-new-2"
    conn_path.write_text(json.dumps(raw), encoding="utf-8")
    save_connection_settings(
        conn_path,
        {
            "transport_mode": "ssh",
            "server_host": "47.100.12.34",
            "ssh_user": "ubuntu",
            "ssh_port": "2222",
            "ssh_key_path": str(tmp_path / "id_ed25519"),
            "ssh_alias": "quant",
            "local_port": "18888",
            "remote_port": "8770",
            "cf_host": "",
        },
    )
    assert json.loads(conn_path.read_text(encoding="utf-8")).get("server_id") == "srv-new-2"

    with pytest.raises(ValueError, match="Cloudflare"):
        save_connection_settings(conn_path, {"transport_mode": "cloudflared", "cf_host": ""})
    with pytest.raises(ValueError, match="空格"):
        save_connection_settings(conn_path, {"server_host": "1.2.3.4 bad"})
    with pytest.raises(ValueError, match="SSH 端口"):
        save_connection_settings(conn_path, {"ssh_mode": SSH_MODE_EXPLICIT, "server_host": "1.2.3.4", "ssh_port": "70000"})

    # Switching back to SSH alias mode clears explicit server_host / ssh_user / ssh_key_path
    reverted = save_connection_settings(
        conn_path,
        {"ssh_mode": SSH_MODE_ALIAS, "ssh_alias": "quant", "transport_mode": "auto"},
    )
    assert reverted["ssh_mode"] == SSH_MODE_ALIAS
    assert reverted["server_host"] == ""
    assert reverted["ssh_key_path"] == ""
    reverted_raw = json.loads(conn_path.read_text(encoding="utf-8"))
    assert "server_host" not in reverted_raw and "ssh_key_path" not in reverted_raw


def test_resolve_ssh_config_alias(tmp_path):
    cfg = tmp_path / "config"
    cfg.write_text(
        """
# comment line
Host quant prod-*
    HostName 47.100.12.34
    User ubuntu
    Port 2222
    IdentityFile "~/.ssh/quant_ed25519"

Host *
    User fallback
""",
        encoding="utf-8",
    )
    hit = resolve_ssh_config_alias("quant", config_path=cfg)
    assert hit.get("matched") == "1"
    assert hit["hostname"] == "47.100.12.34"
    assert hit["user"] == "ubuntu"
    assert hit["port"] == "2222"
    assert hit["identity_file"] == "~/.ssh/quant_ed25519"

    miss = resolve_ssh_config_alias("unknown-host", config_path=cfg)
    assert not miss.get("matched")


def test_ssh_target_args_and_options_from_profile():
    assert run_quant_gui.ssh_target_args("quant") == ["quant"]
    assert run_quant_gui.ssh_target_args(
        "quant",
        server_host="47.100.12.34",
        ssh_user="ubuntu",
        ssh_port=2222,
        ssh_key_path="C:/keys/prod.pem",
    ) == ["-i", str(Path("C:/keys/prod.pem")), "-o", "IdentitiesOnly=yes", "-p", "2222", "ubuntu@47.100.12.34"]
    assert run_quant_gui.ssh_target_args(
        "quant",
        server_host="47.100.12.34",
    ) == ["47.100.12.34"]
    assert run_quant_gui.ssh_target_args(
        "quant",
        ssh_key_path="/home/u/.ssh/id_ed25519",
    ) == ["-i", str(Path("/home/u/.ssh/id_ed25519")), "-o", "IdentitiesOnly=yes", "quant"]

    opts = run_quant_gui.ssh_options_from_profile(
        {
            "server_host": " 10.0.0.5 ",
            "ssh_user": "root",
            "ssh_port": "2200",
            "ssh_key_path": "/keys/k.pem",
        }
    )
    assert opts == {
        "server_host": "10.0.0.5",
        "ssh_user": "root",
        "ssh_port": 2200,
        "ssh_key_path": "/keys/k.pem",
    }
    assert run_quant_gui.ssh_options_from_profile({}) == {}


class _FakeWebPage:
    def __init__(self):
        self._state = QWebEnginePage.LifecycleState.Active
        self.transitions = []

    def lifecycleState(self):
        return self._state

    def setLifecycleState(self, state):
        self._state = state
        self.transitions.append(state)


class _DummySecondaryWidget(QtWidgets.QWidget):
    def __init__(self, page: str):
        super().__init__()
        self.page = page
        self.closed = False
        self.initial_symbol = None
        self.synced_symbols = []
        self.favorites = None
        self._page_ready = True
        self._fake_page = _FakeWebPage()
        self.view = SimpleNamespace(page=lambda: self._fake_page)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(500)
        self.timer.start()
        self.setWindowTitle(f"KSTEP · {page}")

    def set_initial_symbol(self, symbol):
        self.initial_symbol = symbol

    def sync_homepage_symbol(self, symbol):
        self.synced_symbols.append(symbol)

    def set_favorite_symbols(self, symbols):
        self.favorites = list(symbols)

    def closeEvent(self, event):
        self.timer.stop()
        self.closed = True
        super().closeEvent(event)


def _make_stub_bridge(tmp_path, monkeypatch):
    class _FakeSession:
        def __init__(self):
            self.snapshot = {"symbol": "ETHUSDT", "templates": ["V14"], "account_id": "SIM"}
            self.on_update = []
            self.closed = False

        def start_stream(self):
            pass

        def refresh(self):
            return self.snapshot

        def close(self):
            self.closed = True

    class _FakeMain:
        def __init__(self, session):
            self.session = session
            self.event_engine = SimpleNamespace(register=lambda *a, **k: None, unregister=lambda *a, **k: None)
            self.management = SimpleNamespace(on_changed=[])
            self.real_management = SimpleNamespace(on_changed=[])
            self.open_secondary_page = None
            self.open_workbench_settings = None

    client_dir = tmp_path / "client"
    client_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(client_dir)
    monkeypatch.setattr("ai_quant_factors.bitget.remote_desktop.RemoteSession", lambda *a, **k: _FakeSession())
    monkeypatch.setattr("ai_quant_factors.bitget.remote_desktop.RemoteMain", lambda session: _FakeMain(session))
    bridge = DesktopBridge("http://127.0.0.1:18765", "token", offline_chart=True, defer_stream=True)
    return bridge


def _wait_until(app, predicate, timeout_ms=1500):
    timer = QtCore.QElapsedTimer()
    timer.start()
    while not predicate() and timer.elapsed() < timeout_ms:
        app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 20)
    assert predicate()


def test_desktop_bridge_same_tab_animation_skeleton_and_warm_cache(qt_app, tmp_path, monkeypatch):
    bridge = _make_stub_bridge(tmp_path, monkeypatch)
    assert bridge.page_open_mode == PAGE_OPEN_SAME_TAB

    main_win = QtWidgets.QMainWindow()
    main_win.setWindowTitle("KSTEP 刻阶 · 交易工作台")
    main_win.resize(1200, 760)
    stack = QtWidgets.QStackedWidget()
    home = QtWidgets.QWidget()
    stack.addWidget(home)
    main_win.setCentralWidget(stack)
    bridge.attach_main_window(main_win, stack, home)
    main_win.show()
    qt_app.processEvents()

    built = []

    def fake_build(page, *, real_cta=False):
        w = _DummySecondaryWidget("real_cta" if real_cta else page)
        built.append(w)
        return w

    monkeypatch.setattr(bridge, "_build_secondary_widget", fake_build)

    # 1) Open Data Management -> immediately shows transition shell with sliding nav + data skeleton
    bridge.open(json.dumps({"action": "nav", "page": "data", "symbol": "SOLUSDT"}))
    assert stack.currentWidget() is bridge._transition_page
    assert bridge._transition_page.skeleton.mode == "data"
    assert bridge._transition_page.header._indicator_anim is not None
    _wait_until(qt_app, lambda: len(built) == 1 and stack.currentWidget() is built[0])
    data_widget = built[0]
    assert bridge._embedded_key == "data"
    assert main_win.windowTitle() == "KSTEP · data"
    assert data_widget.initial_symbol == "SOLUSDT"

    # 2) Switch to Backtest -> Data is Frozen in warm cache (not destroyed), Backtest mounts after slide
    bridge.open(json.dumps({"action": "nav", "page": "backtest"}))
    assert data_widget.closed is False
    assert data_widget._fake_page.lifecycleState() == QWebEnginePage.LifecycleState.Frozen
    assert not data_widget.timer.isActive()
    assert stack.currentWidget() is bridge._transition_page
    assert bridge._transition_page.skeleton.mode == "backtest"
    _wait_until(qt_app, lambda: len(built) == 2 and stack.currentWidget() is built[1])
    bt_widget = built[1]
    assert bridge._embedded_key == "backtest"

    # 3) Switch BACK to Data -> warm cache HIT (no rebuild!) & resumed to Active
    bridge.open(json.dumps({"action": "nav", "page": "data", "symbol": "BTCUSDT"}))
    _wait_until(qt_app, lambda: stack.currentWidget() is data_widget)
    assert len(built) == 2  # Fast second load reused cached widget!
    assert data_widget._fake_page.lifecycleState() == QWebEnginePage.LifecycleState.Active
    assert data_widget.timer.isActive()
    assert "BTCUSDT" in data_widget.synced_symbols

    # 4) Open 3rd secondary page (CTA) -> LRU cache (cap=2) evicts & closes oldest ('backtest')
    bridge.open(json.dumps({"action": "nav", "page": "cta"}))
    _wait_until(qt_app, lambda: len(built) == 3 and stack.currentWidget() is built[2])
    cta_widget = built[2]
    assert bt_widget.closed is True
    assert "backtest" not in bridge._page_cache
    assert set(bridge._page_cache.keys()) == {"data", "cta"}

    # 5) Return to Homepage -> suspends CTA, slides nav back, restores home_view & title
    bridge.open_secondary_page("trade")
    assert cta_widget._fake_page.lifecycleState() == QWebEnginePage.LifecycleState.Frozen
    _wait_until(qt_app, lambda: stack.currentWidget() is home)
    assert main_win.windowTitle() == "KSTEP 刻阶 · 交易工作台"

    # 6) Switch to new_window mode -> clears warm cache and opens detached window
    bridge.workbench_settings["page_open_mode"] = PAGE_OPEN_NEW_WINDOW
    bridge._apply_page_open_mode(PAGE_OPEN_SAME_TAB)
    assert data_widget.closed is True
    assert cta_widget.closed is True
    assert bridge._page_cache == {}

    bridge.open(json.dumps({"action": "nav", "page": "cta"}))
    assert len(built) == 4
    cta_detached = built[3]
    assert stack.currentWidget() is home
    assert bridge.windows["cta"] is cta_detached

    # Switch back to same_tab closes detached secondary window
    bridge.workbench_settings["page_open_mode"] = PAGE_OPEN_SAME_TAB
    bridge._apply_page_open_mode(PAGE_OPEN_NEW_WINDOW)
    assert cta_detached.closed is True
    assert "cta" not in bridge.windows

    # action='settings' routes to open_workbench_settings
    called = []
    monkeypatch.setattr(bridge, "open_workbench_settings", lambda: called.append(True))
    bridge.open(json.dumps({"action": "settings"}))
    assert called == [True]

    bridge.close()
    main_win.close()


def test_settings_dialog_ui_config_path_editor_and_validation(qt_app, tmp_path):
    settings_path = tmp_path / "workbench_settings.json"
    conn_path = tmp_path / ".remote-quant" / "connection.json"
    key_file = tmp_path / "my_key.pem"
    key_file.write_text("PRIVATE KEY PLACEHOLDER", encoding="utf-8")

    # 1) First row shows active config path + Edit button; defaults to SSH alias mode (explicit fields hidden)
    dlg = WorkbenchSettingsDialog(settings_path, conn_path)
    assert dlg.config_path_edit.text() == str(conn_path)
    assert dlg.config_path_edit.isReadOnly()
    assert dlg.edit_config_btn.text() == "编辑"
    assert dlg.same_tab_radio.isChecked()
    assert dlg.ssh_alias_mode_btn.isChecked()
    assert not dlg.alias_field_box.isHidden()
    assert dlg.server_host_edit.isHidden()
    assert dlg.user_port_box.isHidden()
    assert dlg.key_field_box.isHidden()
    dlg.new_window_radio.setChecked(True)
    dlg._save()
    assert dlg.result() == QtWidgets.QDialog.DialogCode.Accepted
    assert dlg.connection_changed is False
    assert load_workbench_settings(settings_path)["page_open_mode"] == PAGE_OPEN_NEW_WINDOW
    assert not conn_path.exists()
    dlg.deleteLater()

    # 2) Raw config editor writes actual JSON file and dialog reloads fields in Explicit mode
    editor = ConfigFileEditorDialog(conn_path)
    editor.editor.setPlainText(
        json.dumps(
            {
                "backend": "quant",
                "transport_mode": "ssh",
                "transport_preference": "ssh",
                "server_host": "10.20.30.40",
                "ssh_user": "trader",
                "ssh_port": 2201,
                "ssh_alias": "quant",
                "local_port": 18765,
                "remote_port": 8770,
            },
            indent=2,
        )
    )
    editor._save()
    assert editor.saved is True
    editor.deleteLater()

    dlg2 = WorkbenchSettingsDialog(settings_path, conn_path)
    assert dlg2.ssh_explicit_mode_btn.isChecked()
    assert dlg2.alias_field_box.isHidden()
    assert not dlg2.server_host_edit.isHidden()
    assert dlg2.server_host_edit.text() == "10.20.30.40"
    assert dlg2.ssh_user_edit.text() == "trader"
    assert dlg2.ssh_port_edit.text() == "2201"
    assert dlg2.new_window_radio.isChecked()

    # Nonexistent key file is rejected cleanly
    dlg2.same_tab_radio.setChecked(True)
    dlg2.server_host_edit.setText("47.100.12.34")
    dlg2.ssh_user_edit.setText("ubuntu")
    dlg2.ssh_port_edit.setText("2222")
    dlg2.ssh_key_edit.setText(str(tmp_path / "missing.pem"))
    dlg2._save()
    assert dlg2.result() != QtWidgets.QDialog.DialogCode.Accepted
    assert "不存在" in dlg2.feedback.text()

    # Valid key file saves directly back to actual connection.json
    dlg2.ssh_key_edit.setText(str(key_file))
    dlg2._save()
    assert dlg2.result() == QtWidgets.QDialog.DialogCode.Accepted
    assert dlg2.connection_changed is True
    assert load_workbench_settings(settings_path)["page_open_mode"] == PAGE_OPEN_SAME_TAB
    saved_conn = load_connection_settings(conn_path)
    assert saved_conn["ssh_mode"] == SSH_MODE_EXPLICIT
    assert saved_conn["server_host"] == "47.100.12.34"
    assert saved_conn["ssh_user"] == "ubuntu"
    assert saved_conn["ssh_port"] == 2222
    assert saved_conn["ssh_key_path"] == str(key_file)
    dlg2.deleteLater()


def test_skeleton_modes_and_topbar_gear_and_sliding_indicator(qt_app):
    # All 4 page skeleton modes paint cleanly
    skeleton = PageSkeletonSurface(mode="cta")
    skeleton.resize(1280, 760)
    for mode in ("cta", "backtest", "data", "trade"):
        skeleton.set_mode(mode)
        pixmap = skeleton.grab()
        assert not pixmap.isNull()
    skeleton.deleteLater()

    opened = []
    fake_main = SimpleNamespace(
        open_secondary_page=lambda page: None,
        open_workbench_settings=lambda: opened.append(True),
    )
    header = SecondaryHeader(fake_main, "trade")
    header.resize(1200, 54)
    header.show()
    qt_app.processEvents()

    btn = header.findChild(QtWidgets.QToolButton, "workbenchSettings")
    theme_btn = header.findChild(QtWidgets.QToolButton, "themeToggle")
    assert btn is not None and theme_btn is not None
    layout = header.layout()
    assert layout.indexOf(btn) == layout.indexOf(theme_btn) - 1
    btn.click()
    assert opened == [True]

    done = []
    header.set_active_page("backtest", animate_from="trade", duration_ms=60, on_finished=lambda: done.append(True))
    assert header._indicator_anim is not None
    _wait_until(qt_app, lambda: done == [True], timeout_ms=1000)
    assert header._nav_indicator.geometry() == header._indicator_rect_for("backtest")
    header.deleteLater()

    html = (ROOT / "src/ai_quant_factors/bitget/web_terminal/index.html").read_text(encoding="utf-8")
    settings_pos = html.find('id="workbenchSettingsBtn"')
    theme_pos = html.find('id="themeToggle"')
    assert settings_pos != -1 and theme_pos != -1 and settings_pos < theme_pos

    terminal_js = (ROOT / "src/ai_quant_factors/bitget/web_terminal/terminal.js").read_text(encoding="utf-8")
    assert "workbenchSettingsBtn" in terminal_js
    workbench_js = (ROOT / "src/ai_quant_factors/bitget/web_terminal/workbench.js").read_text(encoding="utf-8")
    assert "data.action==='settings'" in workbench_js
