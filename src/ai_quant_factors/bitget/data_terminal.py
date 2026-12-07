"""Host the redesigned WebEngine Data Management UI and bind it to DataWorkspace."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView

from .loading_skeleton import WebPageLoadingOverlay
from .secondary_theme import SecondaryHeader, apply_secondary_style
from .branding import window_title

PAGE = Path(__file__).with_name("web_terminal") / "data_terminal.html"
BJ = timezone(timedelta(hours=8))


class DataPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        return super().acceptNavigationRequest(url, navigation_type, is_main_frame) and (
            not is_main_frame
            or (url.isLocalFile() and Path(url.toLocalFile()).resolve() == PAGE.resolve())
        )


class DataChannel(QtCore.QObject):
    snapshot = QtCore.Signal(str)
    progress = QtCore.Signal(str)
    logLine = QtCore.Signal(str, str)
    toast = QtCore.Signal(str)
    theme = QtCore.Signal(str)

    @QtCore.Slot()
    def ready(self):
        self.parent().ready()

    @QtCore.Slot(int)
    def selectSource(self, mode):
        self.parent().select_source(mode)

    @QtCore.Slot(str)
    def selectSymbol(self, symbol):
        self.parent().select_symbol(symbol)

    @QtCore.Slot()
    def refresh(self):
        self.parent().refresh()

    @QtCore.Slot()
    def syncLatest(self):
        self.parent().sync_latest()

    @QtCore.Slot()
    def cancelSync(self):
        self.parent().cancel_sync()

    @QtCore.Slot()
    def importCsv(self):
        self.parent().import_csv()

    @QtCore.Slot(str)
    def selectPeriod(self, period):
        self.parent().select_period(period)

    @QtCore.Slot(str)
    def viewData(self, interval):
        self.parent().row_action("show_data", interval)

    @QtCore.Slot(str)
    def exportData(self, interval):
        self.parent().row_action("output_data", interval)

    @QtCore.Slot(str)
    def deleteMinutes(self, symbol):
        self.parent().delete_minutes(symbol)


def _format_candles(rows):
    formatted = []
    for row in rows or ():
        formatted.append({
            "time": datetime.fromtimestamp(row[0] / 1000, BJ).strftime("%Y-%m-%d %H:%M"),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
            "turnover": float(row[6]),
        })
    return formatted


class DataTerminal(QtWidgets.QWidget):
    """WebEngine host wrapping ManagerWidget + DataWorkspace."""

    def __init__(self, native):
        super().__init__()
        self.native = native
        self.controller = native.local_data_controller
        self._connected = False
        self._empty_personal_view = False
        self._selected_period = "1m"
        self._logs = []
        self._theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)

        native.setParent(self, QtCore.Qt.WindowType.Window)
        self.setObjectName("webDataTerminal")
        self.setWindowTitle(window_title("数据管理"))
        self.setMinimumSize(960, 620)
        self.resize(1360, 860)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(SecondaryHeader(self.controller.main_engine, "data"))
        apply_secondary_style(self)

        self.view = QWebEngineView(self)
        self.page = DataPage(self.view)
        self.view.setPage(self.page)
        self.channel = QWebChannel(self.page)
        self.bridge = DataChannel(self)
        self.channel.registerObject("dataBridge", self.bridge)
        self.page.setWebChannel(self.channel)

        if self._theme is not None:
            self._theme.changed.connect(self._apply_theme)
        init_theme = (
            self._theme.theme if self._theme is not None
            else (QtWidgets.QApplication.instance().property("terminalTheme") or "dark")
        )
        self._apply_theme(init_theme)

        self.controller.finished.connect(self._on_finished)
        self.controller.message.connect(self._on_message)
        self.controller.progressed.connect(self._on_progress)

        root.addWidget(self.view, 1)
        self._page_ready = False
        self._load_finished = False
        self._reveal_timer = QtCore.QTimer(self)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.timeout.connect(self._finish_loading)
        self._fallback_timer = QtCore.QTimer(self)
        self._fallback_timer.setSingleShot(True)
        self._fallback_timer.timeout.connect(self._finish_loading)
        self.loading_overlay = WebPageLoadingOverlay(self.view, mode="data")
        self.view.loadFinished.connect(self._on_load_finished)
        url = QtCore.QUrl.fromLocalFile(str(PAGE))
        url.setQuery(f"theme={init_theme}")
        self.view.load(url)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._page_ready:
            self.loading_overlay._sync_geometry()
            self.loading_overlay.show()
            self.loading_overlay.raise_()
            if not self._fallback_timer.isActive():
                self._fallback_timer.start(1600)

    def _on_load_finished(self, ok):
        self._load_finished = True
        self._maybe_reveal()

    def _maybe_reveal(self):
        if self._page_ready or not (self._connected and self._load_finished):
            return
        if not self._reveal_timer.isActive():
            self._reveal_timer.start(120)

    def _finish_loading(self):
        if self._page_ready:
            return
        self._page_ready = True
        self._reveal_timer.stop()
        self._fallback_timer.stop()
        self.loading_overlay.finish()

    def closeEvent(self, event):
        self._reveal_timer.stop()
        self._fallback_timer.stop()
        self.loading_overlay.finish()
        self.controller.stop.set()
        self.native.close()
        super().closeEvent(event)

    def _apply_theme(self, theme):
        self.page.setBackgroundColor(QtGui.QColor("#f7f9fa" if theme == "light" else "#131820"))
        scripts = self.page.scripts()
        for old in scripts.find("data-theme"):
            scripts.remove(old)
        script = QWebEngineScript()
        script.setName("data-theme")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setSourceCode(f"window.ctaTheme = {json.dumps(theme)};")
        scripts.insert(script)
        if self._connected:
            self.bridge.theme.emit(theme)

    def ready(self):
        self._connected = True
        self.bridge.theme.emit(self._theme.theme if self._theme is not None else "dark")
        self._emit_snapshot()
        self._maybe_reveal()

    def _has_personal(self):
        try:
            c = self.controller
            if hasattr(c, "_has_any_personal"):
                return bool(c._has_any_personal())
            if hasattr(c, "_active_cache") and c._active_cache(personal=True).overview()[2]:
                return True
            if any(cache.overview()[2] for cache in getattr(c.backend, "_personal_caches", {}).values()):
                return True
            return bool(c.backend.personal_cache.overview()[2])
        except Exception:
            return False

    def _symbol_context(self):
        c = self.controller
        symbol = getattr(c, "symbol", "BTCUSDT")
        if hasattr(c, "available_symbols"):
            symbols = c.available_symbols()
        else:
            symbols = [symbol] if symbol else ["BTCUSDT"]
        return symbol, symbols

    def _build_snapshot(self):
        c = self.controller
        has_personal = self._has_personal()
        symbol, symbols = self._symbol_context()
        if self._empty_personal_view and not has_personal:
            return {
                "mode": 1,
                "symbol": symbol,
                "symbols": symbols,
                "hasPersonal": False,
                "busy": False,
                "syncing": False,
                "cancelling": False,
                "status": "个人 CSV 数据集为空，点击“导入 CSV”加载独立历史行情。",
                "statusTone": "",
                "rows": [],
                "selectedPeriod": "1m",
                "count": 0,
                "first": None,
                "last": None,
                "gaps": 0,
                "gapRanges": [],
                "preview": [],
                "hourly": [],
                "server": False,
                "logs": self._logs[-200:],
                "progress": None,
            }

        result = getattr(c, "last_result", None) or {}
        rows = [
            {
                "symbol": r.symbol,
                "interval": r.interval.value,
                "count": int(r.count),
                "start": r.start.strftime("%Y-%m-%d %H:%M"),
                "end": r.end.strftime("%Y-%m-%d %H:%M"),
            }
            for r in (c.rows or [])
        ]
        status_text = c.status.text() if hasattr(c, "status") else ""
        tone = "busy" if c.busy else (
            "error" if "失败" in status_text else (
                "warn" if ("缺" in status_text and "缺少 0" not in status_text) or "取消" in status_text else ""
            )
        )
        return {
            "mode": int(c.mode) if c.mode is not None else 0,
            "symbol": symbol,
            "symbols": symbols,
            "hasPersonal": has_personal,
            "busy": bool(c.busy),
            "syncing": bool(c.syncing),
            "cancelling": bool(c.syncing and not c.cancel_button.isEnabled()),
            "status": status_text,
            "statusTone": tone,
            "rows": rows,
            "selectedPeriod": self._selected_period,
            "count": int(result.get("count") or 0),
            "first": result.get("first"),
            "last": result.get("last"),
            "gaps": result.get("gaps"),
            "gapRanges": [list(pair) for pair in (result.get("gap_ranges") or [])],
            "preview": _format_candles(result.get("preview")),
            "hourly": _format_candles(result.get("hourly")),
            "server": bool(result.get("server", c.mode == 2)),
            "logs": self._logs[-200:],
            "progress": None,
        }

    def _emit_snapshot(self):
        if not self._connected:
            return
        payload = json.dumps(self._build_snapshot(), ensure_ascii=False, allow_nan=False)
        self.bridge.snapshot.emit(payload)

    def _on_finished(self, *_):
        QtCore.QTimer.singleShot(0, self._emit_snapshot)

    def _on_message(self, text):
        stamp = datetime.now().strftime("%H:%M:%S")
        self._logs.append({"time": stamp, "text": text})
        if len(self._logs) > 2000:
            self._logs = self._logs[-2000:]
        if self._connected:
            self.bridge.logLine.emit(stamp, text)

    def _on_progress(self, item):
        if self._connected:
            self.bridge.progress.emit(json.dumps(item, ensure_ascii=False, allow_nan=False))

    def select_source(self, mode):
        c = self.controller
        if c.busy:
            return
        if mode == 1 and not self._has_personal():
            self._empty_personal_view = True
            self._emit_snapshot()
            return
        self._empty_personal_view = False
        idx = c.source.findData(mode)
        if mode == 1 and idx < 0 and self._has_personal():
            c.source.insertItem(1, "导入的 CSV 数据", 1)
            idx = c.source.findData(1)
        if idx >= 0:
            c.source.setCurrentIndex(idx)
            self._emit_snapshot()

    def select_symbol(self, symbol):
        c = self.controller
        if c.busy or not hasattr(c, "select_symbol"):
            return
        self._empty_personal_view = False
        c.select_symbol(symbol)
        self._emit_snapshot()

    def refresh(self):
        if self._empty_personal_view and not self._has_personal():
            self._emit_snapshot()
            return
        self._empty_personal_view = False
        self.controller.refresh()
        self._emit_snapshot()

    def sync_latest(self):
        self._empty_personal_view = False
        self.controller.sync()
        self._emit_snapshot()

    def cancel_sync(self):
        self.controller.cancel()
        self._emit_snapshot()

    def import_csv(self):
        self._empty_personal_view = False
        self.controller._import()
        self._emit_snapshot()

    def select_period(self, period):
        self._selected_period = period
        for idx, row in enumerate(self.controller.rows or []):
            if row.interval.value == period:
                self.controller._choose_period(idx)
                break

    def _row_matches_symbol(self, row, target_symbol):
        if hasattr(self.controller, "_safe_api_symbol"):
            row_sym = self.controller._safe_api_symbol(row.symbol)
            return not row_sym or row_sym == target_symbol
        return True

    def row_action(self, method_name, interval):
        c = self.controller
        if c.mode == 2:
            self.bridge.toast.emit("服务器概况只读，不提供明细查看、导出或删除")
            return
        active_sym = getattr(c, "symbol", "BTCUSDT")
        row = next((r for r in (c.rows or []) if r.interval.value == interval and self._row_matches_symbol(r, active_sym)), None)
        if row is None:
            return
        from vnpy.trader.constant import Exchange
        getattr(self.native, method_name)(row.symbol, Exchange.GLOBAL, row.interval, row.start, row.end)

    def delete_minutes(self, symbol=""):
        c = self.controller
        if c.mode == 2:
            self.bridge.toast.emit("服务器概况只读，不提供删除操作")
            return
        active_sym = getattr(c, "symbol", "BTCUSDT")
        if symbol and hasattr(c, "_safe_api_symbol"):
            req_sym = c._safe_api_symbol(symbol)
            if not req_sym or req_sym != active_sym:
                self.bridge.toast.emit("当前合约已切换，已取消旧合约删除请求")
                return
        row = next((r for r in (c.rows or []) if r.interval.value == "1m" and self._row_matches_symbol(r, active_sym)), None)
        if row is None:
            return
        c._delete_minutes(row)
        self._emit_snapshot()
