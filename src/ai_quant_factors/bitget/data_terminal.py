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

    @QtCore.Slot(str, int)
    def addSymbol(self, symbol, lookbackDays):
        self.parent().start_sync([symbol], lookbackDays, add=True)

    @QtCore.Slot(str, int)
    def syncRange(self, symbol, lookbackDays):
        self.parent().start_sync([symbol], lookbackDays or None)

    @QtCore.Slot(str)
    def syncBatch(self, symbolsJson):
        try:
            symbols = json.loads(symbolsJson)
        except (TypeError, ValueError):
            symbols = None
        if not isinstance(symbols, list) or not all(isinstance(symbol, str) for symbol in symbols):
            self.toast.emit("请选择要同步的合约")
            return
        self.parent().start_sync(symbols)

    @QtCore.Slot()
    def refreshCatalog(self):
        self.parent().controller.refresh_catalog()
        self.parent()._emit_snapshot()

    @QtCore.Slot(str, str)
    def deleteSymbol(self, symbol, scope):
        self.parent().controller.delete_symbol(symbol, scope)
        self.parent()._emit_snapshot()

    @QtCore.Slot()
    def cancelSync(self):
        self.parent().cancel_sync()

    @QtCore.Slot(str)
    def selectPeriod(self, period):
        self.parent().select_period(period)

    @QtCore.Slot(str)
    @QtCore.Slot(str, str)
    def viewData(self, interval, symbol=""):
        self.parent().row_action("show_data", interval, symbol)

    @QtCore.Slot(str)
    @QtCore.Slot(str, str)
    def exportData(self, interval, symbol=""):
        self.parent().row_action("output_data", interval, symbol)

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
        self._selected_period = "1m"
        self._pending_row_action = None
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

        queued = QtCore.Qt.ConnectionType.QueuedConnection
        self.controller.finished.connect(self._on_finished, queued)
        self.controller.message.connect(self._on_message, queued)
        self.controller.progressed.connect(self._on_progress, queued)
        self.controller.context_changed.connect(self._emit_snapshot)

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
        if self._theme is not None:
            try:
                self._theme.changed.disconnect(self._apply_theme)
            except (RuntimeError, TypeError):
                pass
        self.loading_overlay.finish()
        self.controller.shutdown()
        self.native.close()
        super().closeEvent(event)

    @QtCore.Slot(str)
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

    def set_initial_symbol(self, symbol):
        self.controller.set_initial_symbol(symbol)

    def sync_homepage_symbol(self, symbol):
        self.controller.sync_homepage_symbol(symbol)

    def set_favorite_symbols(self, symbols):
        self.controller.set_favorite_symbols(symbols)

    def _build_snapshot(self):
        c = self.controller
        symbol = c.symbol
        datasets = c.datasets_overview()
        progress = self._sync_progress(c.sync_progress)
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
            "symbols": c.available_symbols(),
            "datasets": datasets,
            "catalogSymbols": c.catalog_symbols(),
            "catalogLoading": c._catalog_loading,
            "busy": bool(c.busy),
            "loading": c._loading,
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
            "progress": progress,
            "syncProgress": progress,
        }

    @staticmethod
    def _sync_progress(item):
        return dict(item, batchIndex=item['index'], batchTotal=item['total']) if item else None

    @QtCore.Slot()
    def _emit_snapshot(self):
        if not self._connected:
            return
        payload = json.dumps(self._build_snapshot(), ensure_ascii=False, allow_nan=False)
        self.bridge.snapshot.emit(payload)

    @QtCore.Slot(int, object, object)
    def _on_finished(self, _generation=0, _value=None, _error=None):
        QtCore.QTimer.singleShot(0, self._finish_view)

    @QtCore.Slot()
    def _finish_view(self):
        self._emit_snapshot()
        c = self.controller
        if c._loading or not self._pending_row_action:
            return
        method, interval, symbol, mode = self._pending_row_action
        self._pending_row_action = None
        if (c.symbol, c.mode) == (symbol, mode):
            self.row_action(method, interval, symbol)

    @QtCore.Slot(str)
    def _on_message(self, text):
        stamp = datetime.now().strftime("%H:%M:%S")
        self._logs.append({"time": stamp, "text": text})
        if len(self._logs) > 2000:
            self._logs = self._logs[-2000:]
        if self._connected:
            self.bridge.logLine.emit(stamp, text)

    @QtCore.Slot(dict)
    def _on_progress(self, item):
        if self._connected:
            self.bridge.progress.emit(json.dumps(self._sync_progress(item), ensure_ascii=False, allow_nan=False))

    def select_source(self, mode):
        self.controller.select_source(mode)
        self._emit_snapshot()

    def select_symbol(self, symbol):
        self.controller.select_symbol(symbol)
        self._emit_snapshot()

    def refresh(self):
        self.controller.refresh()
        self._emit_snapshot()

    def sync_latest(self):
        self.controller.sync()
        self._emit_snapshot()

    def start_sync(self, symbols, lookback_days=None, *, add=False):
        c = self.controller
        started = c.add_symbol_sync(symbols[0], lookback_days) if add else c.sync_batch(symbols, lookback_days)
        if not started:
            self.bridge.toast.emit("无法启动同步，请确认合约和回溯天数，或等待当前操作完成")
        self._emit_snapshot()

    def cancel_sync(self):
        self.controller.cancel()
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

    def row_action(self, method_name, interval, symbol=""):
        c = self.controller
        if c.mode == 2:
            self.bridge.toast.emit("服务器概况只读，不提供明细查看、导出或删除")
            return
        target = c._safe_api_symbol(symbol) if symbol else c.symbol
        if not target:
            return
        if target != c.symbol:
            c.select_symbol(target)
        if target != c.symbol:
            return
        row = next((r for r in c.rows if r.interval.value == interval and self._row_matches_symbol(r, target)), None)
        if row is None:
            if c._loading:
                self._pending_row_action = (method_name, interval, target, c.mode)
            else:
                self.bridge.toast.emit(f"{target} 暂无可查看的 {interval} 数据")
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
        row = next((r for r in c.rows if r.interval.value == "1m" and self._row_matches_symbol(r, active_sym)), None)
        if row is not None:
            c._delete_minutes(row)
        self._emit_snapshot()
