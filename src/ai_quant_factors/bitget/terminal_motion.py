"""Shared motion for native Qt windows and horizontal tabs."""

import ctypes
import sys

from PySide6 import QtCore, QtWidgets


def motion_enabled(app):
    if app.property("terminalReducedMotion") or app.platformName() in {"offscreen", "minimal"}:
        return False
    if sys.platform == "win32":
        enabled = ctypes.c_int()
        # SPI_GETCLIENTAREAANIMATION reads Windows' Animation effects setting.
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
            return bool(enabled.value)
    return True


def easing(x1, y1, x2, y2):
    curve = QtCore.QEasingCurve(QtCore.QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QtCore.QPointF(x1, y1), QtCore.QPointF(x2, y2), QtCore.QPointF(1, 1))
    return curve


class TabIndicator(QtWidgets.QFrame):
    def __init__(self, bar):
        super().__init__(bar)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.animation = QtCore.QPropertyAnimation(self, b"geometry", self)
        self.animation.setDuration(500)
        self.animation.setEasingCurve(easing(.65, 0, .35, 1))
        self.animation.finished.connect(self.hide)
        bar.currentChanged.connect(self.follow)
        self.previous = bar.currentIndex()
        self.hide()

    def follow(self, index):
        bar = self.parentWidget()
        previous, self.previous = self.previous, index
        running = self.animation.state() == QtCore.QAbstractAnimation.State.Running
        self.animation.stop()
        app = QtWidgets.QApplication.instance()
        button_shapes = {QtWidgets.QTabBar.Shape.RoundedNorth, QtWidgets.QTabBar.Shape.TriangularNorth}
        if not motion_enabled(app) or not bar.isVisible() or min(index, previous) < 0 or bar.shape() not in button_shapes:
            self.hide()
            return
        target, origin = bar.tabRect(index), bar.tabRect(previous)
        start = self.geometry() if running else self.underline(origin)
        destination = self.underline(target)
        self.setStyleSheet("background:%s; border:0; border-radius:2px;" % bar.palette().highlight().color().name())
        self.animation.setStartValue(start)
        self.animation.setEndValue(destination)
        self.show()
        self.raise_()
        self.animation.start()

    @staticmethod
    def underline(rect):
        return QtCore.QRect(rect.x(), rect.bottom() - 2, rect.width(), 3)


class TerminalMotion(QtCore.QObject):
    def eventFilter(self, widget, event):
        if event.type() != QtCore.QEvent.Type.Show:
            return False
        if isinstance(widget, QtWidgets.QTabBar) and not hasattr(widget, "_terminal_indicator"):
            widget._terminal_indicator = TabIndicator(widget)
        if (sys.platform != "win32"
                and isinstance(widget, QtWidgets.QWidget) and widget.isWindow() and motion_enabled(self.parent())):
            if (widget.windowType() in {QtCore.Qt.WindowType.Window, QtCore.Qt.WindowType.Dialog}
                    and not any(child.inherits("QWebEngineView") for child in widget.findChildren(QtWidgets.QWidget))):
                self.fade_in(widget)
        return False

    @staticmethod
    def fade_in(widget):
        animation = getattr(widget, "_terminal_fade", None)
        if animation is None:
            if widget.windowOpacity() != 1:
                return
            animation = widget._terminal_fade = QtCore.QPropertyAnimation(widget, b"windowOpacity", widget)
            animation.setDuration(350)
            animation.setEasingCurve(easing(.22, 1, .36, 1))
            animation.setStartValue(.76)
            animation.setEndValue(1.0)
        animation.stop()
        animation.start()


def install_terminal_motion(app):
    if not hasattr(app, "_terminal_motion"):
        app._terminal_motion = TerminalMotion(app)
        app.installEventFilter(app._terminal_motion)
