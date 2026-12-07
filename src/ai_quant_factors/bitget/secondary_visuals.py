"""Qt/PyQtGraph components shared by the research and account windows."""
import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .appearance import NUMERIC_FONT, colors
from .secondary_theme import accent


def style_plot(plot):
    c = colors()
    plot.showGrid(x=True, y=True, alpha=.35)
    axes = ('bottom', 'left', 'right')
    for axis in axes:
        item = plot.getAxis(axis)
        if axis == 'right' and not item.isVisible():
            continue
        item.setPen(c['line'])
        item.setTextPen(c['secondary'])
        item.setTickPen(c['line'])
        item.setStyle(tickLength=-4, tickFont=QtGui.QFont(NUMERIC_FONT, 9))
    plot.getAxis('left').setWidth(57)
    if plot.getAxis('right').isVisible():
        plot.getAxis('right').setWidth(61)
    plot.getAxis('bottom').setHeight(25)


class CurveLabels(QtCore.QObject):
    """Format the native research chart's endpoint and crosshair."""

    def __init__(self, view, plot, curve, format_x, format_y, line_color, baseline=None):
        super().__init__(view)
        self.view, self.plot, self.curve = view, plot, curve
        self.format_x, self.format_y = format_x, format_y
        self.line_color, self.baseline = line_color, baseline
        self.label = pg.TextItem(anchor=(1, .5), color='white')
        plot.addItem(self.label, ignoreBounds=True)
        self.crosshair = pg.InfiniteLine(angle=90, movable=False)
        plot.addItem(self.crosshair, ignoreBounds=True)
        self.crosshair.hide()
        self.curve.sigPlotChanged.connect(self.refresh)
        self.proxy = pg.SignalProxy(view.scene().sigMouseMoved, rateLimit=30, slot=self._hover)
        view.viewport().installEventFilter(self)
        self.refresh()

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Type.Leave:
            self.crosshair.hide()
        return super().eventFilter(obj, event)

    def restyle(self):
        style_plot(self.plot)
        c = colors()
        stroke = self.line_color()
        self.curve.setPen(pg.mkPen(stroke, width=2))
        fill = QtGui.QColor(stroke)
        fill.setAlpha(35)
        self.curve.setFillBrush(fill)
        self.crosshair.setPen(pg.mkPen(c['muted'], style=QtCore.Qt.PenStyle.DashLine))
        self.label.setColor(c['bg'])
        self.label.fill = pg.mkBrush(stroke)
        self.label.border = pg.mkPen(stroke)
        self.label.textItem.setFont(QtGui.QFont(NUMERIC_FONT, 10, QtGui.QFont.Weight.DemiBold))
        self.refresh()

    def refresh(self, *_):
        x, y = self.curve.getData()
        finite = np.flatnonzero(np.isfinite(y)) if y is not None else ()
        self.label.setVisible(bool(len(finite)))
        if not len(finite):
            return
        index = finite[-1]
        low, high = float(np.min(y[finite])), float(np.max(y[finite]))
        self.label.setAnchor((1, 0 if y[index] >= (low + high) / 2 else 1))
        self.label.setText('  ' + self.format_y(float(y[index])) + '  ')
        self.label.setPos(float(x[index]), float(y[index]))
        base = self.baseline if self.baseline is not None else low
        if self.curve.opts['fillLevel'] != base:
            self.curve.setFillLevel(base)

    def _hover(self, event):
        pos = event[0]
        viewport = self.plot.getViewBox()
        if not self.plot.isVisible() or not viewport.sceneBoundingRect().contains(pos):
            self.crosshair.hide()
            return
        x, y = self.curve.getData()
        if x is None or not len(x):
            return
        target = viewport.mapSceneToView(pos).x()
        index = int(np.argmin(np.abs(x - target)))
        if not math.isfinite(y[index]):
            self.crosshair.hide()
            return
        self.crosshair.setPos(float(x[index]))
        self.crosshair.show()
        text = f'{self.format_x(float(x[index]))} · {self.format_y(float(y[index]))}'
        QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), text, self.view)


class CoverageRail(QtWidgets.QWidget):
    """Plot actual coverage and gap positions on a compact date ruler."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(48)
        self.setMaximumHeight(48)
        self.span = None

    def set_span(self, first, last, gaps):
        self.span = (first, last, gaps) if first is not None and last is not None else None
        self.setVisible(self.span is not None)
        self.update()

    def paintEvent(self, event):
        if self.span is None:
            return
        first, last, gaps = self.span
        end = last + 60000
        scale = (self.width() - 4) / max(60000, end - first)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        c = colors()
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(accent()))
        painter.drawRoundedRect(QtCore.QRectF(2, 5, self.width()-4, 10), 4, 4)
        painter.setBrush(QtGui.QColor(c['warning']))
        for left, right in gaps:
            painter.drawRect(QtCore.QRectF(2+(left-first)*scale, 5, max(2, (right-left)*scale), 10))
        painter.setPen(QtGui.QColor(c['secondary']))
        painter.setFont(QtGui.QFont(NUMERIC_FONT, 9))
        tz = timezone(timedelta(hours=8))
        for index in range(5):
            fraction = index / 4
            x = 2 + (self.width() - 4) * fraction
            stamp = datetime.fromtimestamp((first+(last-first)*fraction)/1000, tz)
            label = stamp.strftime('%Y-%m-%d' if last-first >= 86400000 else '%H:%M')
            width = painter.fontMetrics().horizontalAdvance(label)
            painter.drawLine(round(x), 17, round(x), 22)
            painter.drawText(round(max(2, min(self.width()-width-2, x-width/2))), 38, label)
