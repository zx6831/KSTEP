"""Desktop presentation of the approved KSTEP brand."""
import ctypes
import sys
from pathlib import Path

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

from .appearance import colors

PRODUCT_NAME = "KSTEP 刻阶"
APP_USER_MODEL_ID = "KSTEP.Workbench"
ASSETS = Path(__file__).with_name("web_terminal")


def window_title(section, *, local_test=False):
    title = f"{PRODUCT_NAME} · {section}"
    return f"{title} · 本地测试" if local_test else title


def set_taskbar_identity():
    if sys.platform == "win32":
        set_app_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes = [ctypes.c_wchar_p]
        set_app_id.restype = ctypes.c_long
        set_app_id(APP_USER_MODEL_ID)


def set_app_brand(app):
    app.setApplicationName(PRODUCT_NAME)
    app.setApplicationDisplayName("")
    app.setWindowIcon(QtGui.QIcon(str(Path(__file__).with_name("assets") / "kstep-app.ico")))


class BrandLockup(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setAccessibleName(PRODUCT_NAME)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.mark = QtWidgets.QLabel()
        self.mark.setFixedSize(24, 24)
        self.english = QtWidgets.QLabel("KSTEP")
        self.chinese = QtWidgets.QLabel("刻阶")
        self.english.setObjectName("workbenchBrand")
        self.chinese.setObjectName("workbenchBrandChinese")
        for widget in (self.mark, self.english, self.chinese):
            row.addWidget(widget)
        controller = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
        if controller is not None:
            controller.changed.connect(self.apply_theme)
            self.destroyed.connect(lambda *_: self._disconnect_theme(controller))
        self.apply_theme()

    def _disconnect_theme(self, controller):
        try:
            controller.changed.disconnect(self.apply_theme)
        except (RuntimeError, TypeError):
            pass

    def apply_theme(self, theme=None):
        dark = colors(theme)["bg"] != "#FFFFFF"
        variant = "dark" if dark else "light"
        renderer = QtSvg.QSvgRenderer(str(ASSETS / f"kstep-mark-{variant}.svg"))
        ratio = self.devicePixelRatioF()
        size = round(24 * ratio)
        mark = QtGui.QPixmap(size, size)
        mark.setDevicePixelRatio(ratio)
        mark.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(mark)
        renderer.render(painter, QtCore.QRectF(0, 0, 24, 24))
        painter.end()
        self.mark.setPixmap(mark)
        ink, secondary = ("#E7EDF5", "#8D99A8") if dark else ("#171A20", "#697586")
        self.english.setStyleSheet(
            f"font-family:Inter,'Segoe UI'; font-size:16px; font-weight:700; color:{ink};"
        )
        self.chinese.setStyleSheet(
            f"font-family:'Noto Sans SC','Microsoft YaHei UI'; font-size:13px; font-weight:500; color:{secondary};"
        )
