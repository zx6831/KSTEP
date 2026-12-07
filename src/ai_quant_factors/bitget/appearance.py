"""Application-wide light/dark surfaces with atomic, local-only preferences."""
import ctypes
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

NUMERIC_FONT = "JetBrains Mono"

# Match the roles in web_terminal/kstep-theme.css.
PALETTES = {
    "light": dict(bg="#FFFFFF", surface="#F4F5F7", soft="#FAFBFC", ink="#171A20",
                  muted="#697586", secondary="#526174", line="#DEE4EC",
                  selection="#E8F6F3", selection_ink="#007F69", accent="#007F69",
                  accent_ink="#FFFFFF", accent_hover="#00A87E", link="#006957",
                  up="#007F69", down="#D92D48", candle_up="#00A87E", candle_down="#F04452",
                  warning="#8A650D", warning_wash="#FFF9DC", risk="#D92D48",
                  ma_7="#A47B17", ma_25="#8175B2", ma_99="#5989AD",
                  grid="#EDF0F4", ask="#FDE8EA", bid="#E8F6F3"),
    "dark": dict(bg="#131820", surface="#202833", soft="#181F29", ink="#E7EDF5",
                 muted="#8795A8", secondary="#ABB6C8", line="#2B3543",
                 selection="#17302C", selection_ink="#44D5AE", accent="#00BE91",
                 accent_ink="#131820", accent_hover="#44D5AE", link="#74E3C5",
                 up="#44D5AE", down="#F04452", candle_up="#44D5AE", candle_down="#F04452",
                 warning="#F5D546", warning_wash="#352D1D", risk="#D92D48",
                 ma_7="#F5D546", ma_25="#A9A0DC", ma_99="#83B1D8",
                 grid="#293342", ask="#302027", bid="#17302C"),
}

# Translate project-owned legacy styles without affecting semantic data values.
ROLE_COLORS = {
    "bg": ["#20252B", "#101722", "#101823", "#111923", "#121A26", "#101722"],
    "surface": ["#2A313A", "#343D48", "#1A2535", "#182337", "#192435", "#152236"],
    "soft": ["#2D353F", "#272D35", "#172337", "#162132"],
    "ink": ["#EDF1F5", "#DCE4EF", "#FFFFFF", "#E8EDF4", "#F5F7FA", "#D6E1F5"],
    "muted": ["#A7B2C0", "#8995A5", "#8D99AA", "#8090A6", "#8493A8"],
    "line": ["#424D5A", "#566273", "#39424D", "#29374C", "#2A3B52"],
    "selection": ["#39465F", "#323D55", "#3D4856", "#253A56"],
    "accent": ["#93A5F3", "#507AB4"],
    "accent_hover": ["#A8B7FA"],
    "link": ["#CCD5FF", "#AFC3F4"],
    "up": ["#62C4AD", "#55C9A5"],
    "down": ["#EB8794", "#F28491"],
    "warning": ["#E5BB76", "#F0CD96"],
    "warning_wash": ["#453C2F"],
}


def colors(theme=None):
    app = QtWidgets.QApplication.instance()
    name = theme or (app.property("terminalTheme") if app else None) or "light"
    return PALETTES.get(name, PALETTES["light"])


_WIN_BG_BRUSHES = {}


def _win_solid_brush(hex_color):
    brush = _WIN_BG_BRUSHES.get(hex_color)
    if brush is not None:
        return brush
    from ctypes import wintypes

    c = QtGui.QColor(hex_color)
    colorref = ctypes.c_uint32(c.red() | (c.green() << 8) | (c.blue() << 16))
    gdi = ctypes.windll.gdi32
    gdi.CreateSolidBrush.argtypes = [wintypes.DWORD]
    gdi.CreateSolidBrush.restype = wintypes.HBRUSH
    brush = gdi.CreateSolidBrush(colorref)
    if brush:
        _WIN_BG_BRUSHES[hex_color] = brush
    return brush


def _win_dwm_set_attr(hwnd, attr, value):
    from ctypes import wintypes

    dwm = ctypes.windll.dwmapi
    set_attr = dwm.DwmSetWindowAttribute
    set_attr.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    set_attr.restype = ctypes.c_long
    return set_attr(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))


def apply_windows_dark_frame(widget, theme):
    """Sync Windows 10/11 DWM titlebar, caption color, and class brush so dark windows never flash light."""
    if sys.platform != "win32" or not isinstance(widget, QtWidgets.QWidget) or not widget.isWindow():
        return
    app = QtWidgets.QApplication.instance()
    if app is not None and app.platformName() in {"offscreen", "minimal"}:
        return
    if not widget.testAttribute(QtCore.Qt.WidgetAttribute.WA_WState_Created):
        return
    try:
        from ctypes import wintypes

        hwnd = int(widget.winId())
        if not hwnd:
            return
        dark = ctypes.c_int(1 if theme == "dark" else 0)
        # DWMWA_USE_IMMERSIVE_DARK_MODE (20 on Win10 2004+/Win11, 19 on earlier Win10 builds)
        if _win_dwm_set_attr(hwnd, 20, dark) != 0:
            _win_dwm_set_attr(hwnd, 19, dark)
        # DWMWA_CAPTION_COLOR (35 on Win11): COLORREF is 0x00BBGGRR
        bg_hex = colors(theme)["bg"]
        c = QtGui.QColor(bg_hex)
        colorref = ctypes.c_uint32(c.red() | (c.green() << 8) | (c.blue() << 16))
        _win_dwm_set_attr(hwnd, 35, colorref)
        # Replace NULL class background brush so Win32 WM_ERASEBKGND never flashes white.
        brush = _win_solid_brush(bg_hex)
        if brush:
            user32 = ctypes.windll.user32
            user32.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            user32.SetClassLongPtrW.restype = ctypes.c_void_p
            user32.SetClassLongPtrW(hwnd, -10, brush)
    except Exception:
        pass


def set_windows_cloak(widget, cloaked):
    """Cloak/uncloak a Win32 top-level window via DWMWA_CLOAK so swapchain init never flashes white."""
    if sys.platform != "win32" or not isinstance(widget, QtWidgets.QWidget) or not widget.isWindow():
        return False
    app = QtWidgets.QApplication.instance()
    if app is not None and app.platformName() in {"offscreen", "minimal"}:
        return False
    if not widget.testAttribute(QtCore.Qt.WidgetAttribute.WA_WState_Created):
        return False
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        flag = ctypes.c_int(1 if cloaked else 0)
        return _win_dwm_set_attr(hwnd, 13, flag) == 0
    except Exception:
        return False


def _uncloak_now(widget, cloaked_windows):
    timer = getattr(widget, "_dwm_uncloak_timer", None)
    if timer is not None:
        timer.stop()
    arm = getattr(widget, "_dwm_arm_timer", None)
    if arm is not None:
        arm.stop()
    widget._dwm_waiting_paint = False
    if getattr(widget, "_dwm_cloaked", False):
        widget._dwm_cloaked = False
        cloaked_windows.discard(id(widget))
        set_windows_cloak(widget, False)


def _arm_uncloak_after_show(widget, cloaked_windows, settle_ms, fallback_ms):
    """Start the uncloak timers AFTER show() returns so slow WebEngine init never expires them early."""
    timer = getattr(widget, "_dwm_uncloak_timer", None)
    if timer is None:
        timer = QtCore.QTimer(widget)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: _uncloak_now(widget, cloaked_windows))
        widget.destroyed.connect(lambda *_, identity=id(widget): cloaked_windows.discard(identity))
        widget._dwm_uncloak_timer = timer
    timer.stop()
    widget._dwm_settle_ms = settle_ms
    widget._dwm_waiting_paint = True

    arm = getattr(widget, "_dwm_arm_timer", None)
    if arm is None:
        arm = QtCore.QTimer(widget)
        arm.setSingleShot(True)

        def _after_show_returned():
            if not getattr(widget, "_dwm_cloaked", False):
                return
            widget.update()
            # Fallback if no Paint arrives (e.g. minimized/offscreen); Paint event shortens this to settle_ms.
            if not timer.isActive():
                timer.start(fallback_ms)

        arm.timeout.connect(_after_show_returned)
        widget._dwm_arm_timer = arm
    # 0ms single-shot fires strictly on the next event-loop turn AFTER synchronous show() finishes.
    arm.start(0)


def _begin_window_reveal(widget, theme, cloaked_windows):
    """Cloak a top-level window across Win32 ShowWindow and Qt6 ANGLE HWND recreation to prevent flash."""
    if sys.platform != "win32":
        return
    if not isinstance(widget, QtWidgets.QWidget) or not widget.isWindow():
        return
    if widget.windowType() in {
        QtCore.Qt.WindowType.Popup,
        QtCore.Qt.WindowType.ToolTip,
        QtCore.Qt.WindowType.SplashScreen,
    }:
        return
    apply_windows_dark_frame(widget, theme)
    has_web = any(
        child.inherits("QWebEngineView") for child in widget.findChildren(QtWidgets.QWidget)
    )
    # In light mode only cloak windows with QWebEngineView (to hide HWND #1 -> ANGLE HWND #2 blink);
    # in dark mode cloak all top-level windows to hide Win32 default white frame + ANGLE swap.
    if theme != "dark" and not has_web:
        return
    if set_windows_cloak(widget, True):
        widget._dwm_cloaked = True
        cloaked_windows.add(id(widget))
        _arm_uncloak_after_show(widget, cloaked_windows,
                                settle_ms=65 if has_web else 30, fallback_ms=320 if has_web else 120)


def translate_style(style, theme):
    palette = colors(theme)
    mapping = {color.upper(): palette[role] for role, values in ROLE_COLORS.items() for color in values}
    return re.sub(r"#[0-9a-fA-F]{6}\b", lambda m: mapping.get(m[0].upper(), m[0]), style)


class ThemePreference:
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        try:
            theme = json.loads(self.path.read_text(encoding="utf-8"))["theme"]
            return theme if theme in PALETTES else "light"
        except (OSError, ValueError, KeyError, TypeError):
            return "light"

    def write(self, theme):
        if theme not in PALETTES:
            raise ValueError("主题无效")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix=".theme-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"theme": theme}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)


class ThemeController(QtCore.QObject):
    changed = QtCore.Signal(str)

    def __init__(self, app, template):
        super().__init__(app)
        self.app, self.template, self.store = app, template, None
        self.theme = "light"
        self._applying = False
        self._restyling=set()
        self._cloaked_windows = set()
        app.installEventFilter(self)

    def set_preference(self, path):
        self.store = ThemePreference(path)
        self.apply(self.store.read(), persist=False)

    def restyle(self, widget):
        if not isinstance(widget, QtWidgets.QWidget):
            return
        identity=id(widget)
        if identity in self._restyling:return
        self._restyling.add(identity)
        try:
            current = widget.styleSheet()
            previous = getattr(widget, "_terminal_applied_style", None)
            if current != previous:
                widget._terminal_base_style = current
            original = getattr(widget, "_terminal_base_style", current)
            new_style = translate_style(original, self.theme)
            widget._terminal_applied_style = new_style
            if new_style != current:
                widget.setStyleSheet(new_style)
            if widget.isWindow():
                bg_color = QtGui.QColor(colors(self.theme)["bg"])
                pal = widget.palette()
                if pal.color(QtGui.QPalette.ColorRole.Window) != bg_color:
                    pal.setColor(QtGui.QPalette.ColorRole.Window, bg_color)
                    pal.setColor(QtGui.QPalette.ColorRole.Base, bg_color)
                    widget.setPalette(pal)
                if not widget.autoFillBackground():
                    widget.setAutoFillBackground(True)
                apply_windows_dark_frame(widget, self.theme)
            callback = getattr(widget, "apply_chart_theme", None)
            if callback:
                callback()
            if widget.isVisible() and hasattr(widget,'setBackground') and (hasattr(widget,'getPlotItem') or hasattr(widget,'ci')):
                c=colors(self.theme)
                widget.setBackground(c['bg'])
                plots=[]
                if hasattr(widget,'getPlotItem'):plots.append(widget.getPlotItem())
                if hasattr(widget,'ci'):plots.extend(item for item in widget.ci.items if hasattr(item,'axes'))
                for plot in plots:
                    if hasattr(plot,'_terminal_title'):plot.setTitle(plot._terminal_title,color=c['secondary'],size='10pt')
                    for axis in plot.axes.values():
                        axis['item'].setPen(c['line']);axis['item'].setTextPen(c['secondary'])
            QtWidgets.QWidget.update(widget)
        except RuntimeError:
            pass  # A closing auxiliary page may already have released its C++ widget.
        finally:self._restyling.discard(identity)

    def apply(self, theme, *, persist=True):
        if theme not in PALETTES:
            raise ValueError("请选择浅色或深色")
        if persist and self.store:
            self.store.write(theme)
        self.theme = theme
        self.app.setProperty("terminalTheme", theme)
        c = colors(theme)
        roles = QtGui.QPalette.ColorRole
        palette = QtGui.QPalette()
        for role, value in {
            roles.Window:c["bg"], roles.WindowText:c["ink"], roles.Base:c["bg"],
            roles.AlternateBase:c["soft"], roles.Text:c["ink"], roles.Button:c["surface"],
            roles.ButtonText:c["ink"], roles.Highlight:c["selection"], roles.HighlightedText:c["ink"],
            roles.ToolTipBase:c["surface"], roles.ToolTipText:c["ink"],
            roles.PlaceholderText:c["muted"], roles.Light:c["line"], roles.Mid:c["line"], roles.Dark:c["bg"],
        }.items():
            palette.setColor(role, QtGui.QColor(value))
        for role in (roles.Text, roles.ButtonText):
            palette.setColor(QtGui.QPalette.ColorGroup.Disabled, role, QtGui.QColor(c["muted"]))
        self._applying = True
        try:
            self.app.setPalette(palette)
            self.app.setStyleSheet(translate_style(self.template, theme))
            import pyqtgraph as pg
            pg.setConfigOptions(background=c["bg"], foreground=c["muted"], antialias=True)
            for widget in self.app.allWidgets():
                self.restyle(widget)
        finally:
            self._applying = False
        self.changed.emit(theme)

    def toggle(self):
        self.apply("dark" if self.theme == "light" else "light")

    def eventFilter(self, watched, event):
        etype = event.type()
        if etype == QtCore.QEvent.Type.Paint:
            if not self._cloaked_windows:
                return False
            if isinstance(watched, QtWidgets.QWidget):
                win = watched.window()
                if (win is not None
                        and getattr(win, "_dwm_cloaked", False)
                        and getattr(win, "_dwm_waiting_paint", False)):
                    arm = getattr(win, "_dwm_arm_timer", None)
                    # Only count Paints that occur AFTER show() has returned to the event loop.
                    if arm is None or not arm.isActive():
                        win._dwm_waiting_paint = False
                        timer = getattr(win, "_dwm_uncloak_timer", None)
                        if timer is not None:
                            timer.start(getattr(win, "_dwm_settle_ms", 50))
            return False
        if etype == QtCore.QEvent.Type.WinIdChange:
            if (isinstance(watched, QtWidgets.QWidget) and watched.isWindow()
                    and watched.testAttribute(QtCore.Qt.WidgetAttribute.WA_WState_Created)):
                apply_windows_dark_frame(watched, self.theme)
                # Qt6 destroys & recreates the HWND when QWebEngineView initializes ANGLE;
                # cloak the brand-new HWND immediately until its first painted frame commits.
                if getattr(watched, "_dwm_cloaked", False) or not watched.isHidden():
                    _begin_window_reveal(watched, self.theme, self._cloaked_windows)
            return False
        if etype == QtCore.QEvent.Type.Close or (
            etype == QtCore.QEvent.Type.Hide
            and isinstance(watched, QtWidgets.QWidget)
            and watched.isHidden()
        ):
            _uncloak_now(watched, self._cloaked_windows)
            return False
        if not self._applying and etype in {
            QtCore.QEvent.Type.Show,
            QtCore.QEvent.Type.StyleChange,
        }:
            if etype == QtCore.QEvent.Type.Show and isinstance(watched, QtWidgets.QWidget) and watched.isWindow():
                _begin_window_reveal(watched, self.theme, self._cloaked_windows)
            self.restyle(watched)
        return False


_THEME_ICONS = {
    "light": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
        'stroke="{stroke}" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M13.1 9.7A5.3 5.3 0 0 1 6.3 2.9a5.3 5.3 0 1 0 6.8 6.8Z"/>'
        "</svg>"
    ),
    "dark": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
        'stroke="{stroke}" stroke-width="1.35" stroke-linecap="round">'
        '<circle cx="8" cy="8" r="2.7"/>'
        '<path d="M8 1.9v1.4M8 12.7v1.4M1.9 8h1.4M12.7 8h1.4'
        'M3.7 3.7l1 1M11.3 11.3l1 1M12.3 3.7l-1 1M4.7 11.3l-1 1"/>'
        "</svg>"
    ),
}


def _theme_icon(theme, stroke, ratio):
    svg = _THEME_ICONS["dark" if theme == "dark" else "light"].format(stroke=stroke).encode("utf-8")
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg))
    px = max(16, round(16 * ratio))
    pixmap = QtGui.QPixmap(px, px)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    renderer.render(painter, QtCore.QRectF(0, 0, 16, 16))
    painter.end()
    return QtGui.QIcon(pixmap)


class ThemeButton(QtWidgets.QToolButton):
    def __init__(self, parent=None, *, icon_only=False):
        super().__init__(parent)
        self.icon_only = icon_only
        self.setObjectName("themeToggle")
        if icon_only:
            self.setIconSize(QtCore.QSize(16, 16))
        self.controller = QtWidgets.QApplication.instance().terminal_theme
        self.controller.changed.connect(self.refresh)
        self.destroyed.connect(self._disconnect_theme)
        self.clicked.connect(self.toggle)
        self.refresh(self.controller.theme)

    def _disconnect_theme(self, *_):
        try:
            self.controller.changed.disconnect(self.refresh)
        except (RuntimeError, TypeError):
            pass

    def refresh(self, theme):
        name = "深色" if theme == "light" else "浅色"
        if self.icon_only:
            self.setText("")
            ratio = self.devicePixelRatioF() or 1.0
            self.setIcon(_theme_icon(theme, colors(theme)["secondary"], ratio))
        else:
            self.setText(name)
        self.setToolTip("切换到" + name + "主题")
        self.setAccessibleName("切换到" + name + "主题")

    def toggle(self):
        try:
            self.controller.toggle()
        except OSError as exc:
            self.setToolTip("主题保存失败：" + str(exc))
