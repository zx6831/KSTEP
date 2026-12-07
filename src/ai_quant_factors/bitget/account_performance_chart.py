"""Embed the shared CTA performance chart in the native account window."""

import json
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWebEngineWidgets import QWebEngineView

from .appearance import colors


class AccountPerformanceChart(QWebEngineView):
    rendered = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(200)
        self.setAccessibleName("账户权益（USDT）与回撤（%）双轴曲线")
        self._points = []
        self._options = {}
        self._loaded = False
        self._theme = None
        self.loadStarted.connect(self._start_load)
        self.loadFinished.connect(self._finish_load)
        self.apply_chart_theme()
        path = Path(__file__).with_name("web_terminal") / "account_performance_chart.html"
        url = QtCore.QUrl.fromLocalFile(str(path.resolve()))
        url.setQuery(f"theme={self._theme or 'light'}")
        self.load(url)

    def _start_load(self):
        self._loaded = False

    def _finish_load(self, ok):
        self._loaded = ok
        self._render()

    def set_samples(self, points, *, options=None):
        opts = dict(options or {})
        if points == self._points and opts == self._options:
            return
        self._points = points
        self._options = opts
        self._render()

    def apply_chart_theme(self):
        if not hasattr(self, "_theme"):
            return
        app = QtWidgets.QApplication.instance()
        theme = "dark" if app.property("terminalTheme") == "dark" else "light"
        if theme != self._theme:
            self._theme = theme
            self.page().setBackgroundColor(QtGui.QColor(colors(theme)["bg"]))
            if self._loaded:
                self.page().runJavaScript(
                    f"(() => {{ const r = document.documentElement; r.dataset.themeFading = 'true'; "
                    f"r.dataset.theme = {json.dumps(theme)}; clearTimeout(window.__kstepThemeFade); "
                    f"window.__kstepThemeFade = setTimeout(() => delete r.dataset.themeFading, 260); }})()"
                )

    def _render(self):
        if self._loaded:
            payload = json.dumps(self._points, allow_nan=False)
            if self._options:
                options = json.dumps(self._options, allow_nan=False)
                script = f"renderAccountPerformance({payload}, {json.dumps(self._theme)}, {options})"
            else:
                script = f"renderAccountPerformance({payload}, {json.dumps(self._theme)})"
            self.page().runJavaScript(script, lambda _res: self.rendered.emit())
