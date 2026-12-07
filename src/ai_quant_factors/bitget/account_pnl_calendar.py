"""Render the supplied calendar using account ledger records."""

import json
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWebEngineWidgets import QWebEngineView

from .account_analysis_data import calendar_records as calendar_records
from .appearance import colors


class AccountPnlCalendar(QWebEngineView):
    rendered = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumWidth(250)
        self._ready = False
        self._theme = None
        self._payload = None
        self.loadStarted.connect(self._loading)
        self.loadFinished.connect(self._loaded)
        self.apply_chart_theme()
        path = Path(__file__).with_name("web_terminal") / "account_pnl_calendar.html"
        url = QtCore.QUrl.fromLocalFile(str(path.resolve()))
        url.setQuery(f"theme={self._theme or 'light'}")
        self.load(url)

    def _loading(self):
        self._ready = False

    def _loaded(self, ok):
        self._ready = ok
        self._render()

    def set_records(self, records, *, today, start, end):
        payload = records, dict(today=today, start=start, end=end)
        if payload != self._payload:
            self._payload = payload
            self._render()

    def apply_chart_theme(self):
        if not hasattr(self, "_theme"):
            return
        app = QtWidgets.QApplication.instance()
        theme = "dark" if app.property("terminalTheme") == "dark" else "light"
        if theme != self._theme:
            self._theme = theme
            self.page().setBackgroundColor(QtGui.QColor(colors(theme)["bg"]))
            self._render()

    def _render(self):
        if self._ready and self._payload is not None:
            rows, options = self._payload
            data = json.dumps(rows, allow_nan=False)
            settings = json.dumps(dict(options, theme=self._theme))
            self.page().runJavaScript(
                f"renderAccountCalendar({data}, {settings})",
                lambda _res: self.rendered.emit(),
            )
