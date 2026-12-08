"""Shared presentation for native secondary windows."""
from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

from .appearance import NUMERIC_FONT, colors
from .branding import BrandLockup


PAGES = (
    ("trade", "首页"),
    ("cta", "CTA 策略"),
    ("backtest", "回测"),
    ("data", "数据管理"),
)

# Exact 16x16 stroke icons matching web_terminal/index.html .topnav .navlink svgs.
NAV_ICONS = {
    "trade": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
        'stroke="{stroke}" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M2.5 7.4 8 2.8l5.5 4.6V13a1 1 0 0 1-1 1h-3v-3.5h-3V14h-3a1 1 0 0 1-1-1V7.4Z"/>'
        "</svg>"
    ),
    "cta": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
        'stroke="{stroke}" stroke-width="1.35" stroke-linecap="round">'
        '<path d="M5 2.5v11M11 2.5v11"/>'
        '<circle cx="5" cy="6" r="1.4" fill="{bg}"/>'
        '<circle cx="11" cy="10" r="1.4" fill="{bg}"/>'
        "</svg>"
    ),
    "backtest": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
        'stroke="{stroke}" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M6 2.5h4M7 2.5v3.3l-3.2 5.9a1.1 1.1 0 0 0 .96 1.6h6.48a1.1 1.1 0 0 0 .96-1.6L9 5.8V2.5"/>'
        "</svg>"
    ),
    "data": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
        'stroke="{stroke}" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">'
        '<ellipse cx="8" cy="4.2" rx="4.5" ry="1.7"/>'
        '<path d="M3.5 4.2v7.6c0 .94 2.01 1.7 4.5 1.7s4.5-.76 4.5-1.7V4.2M3.5 8c0 .94 2.01 1.7 4.5 1.7s4.5-.76 4.5-1.7"/>'
        "</svg>"
    ),
    "settings": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="{stroke}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>'
        "</svg>"
    ),
}


def _render_nav_pixmap(page, stroke, bg, ratio, size=15):
    template = NAV_ICONS.get(page)
    if not template:
        return QtGui.QPixmap()
    svg = template.format(stroke=stroke, bg=bg).encode("utf-8")
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg))
    px = max(size, round(size * ratio))
    pixmap = QtGui.QPixmap(px, px)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    renderer.render(painter, QtCore.QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def _nav_icon(page, stroke, bg, ratio, size=15):
    return QtGui.QIcon(_render_nav_pixmap(page, stroke, bg, ratio, size=size))


def accent():
    return colors()["accent"]


def identify(widget, name, label=None):
    widget.setObjectName(name)
    if label:
        widget.setAccessibleName(label)
    return widget


def button_role(button, role):
    button.setProperty("secondaryRole", role)
    button.style().unpolish(button)
    button.style().polish(button)


def apply_secondary_style(widget, *, extra=None):
    """Scope the theme to the window, including after a global theme change."""
    if getattr(widget, "_secondary_theme_applied", False):
        return
    widget._secondary_theme_applied = True
    widget.setProperty("secondarySurface", True)

    def restyle(*_):
        palette = colors()
        bg_color = QtGui.QColor(palette["bg"])
        qpal = widget.palette()
        qpal.setColor(QtGui.QPalette.ColorRole.Window, bg_color)
        qpal.setColor(QtGui.QPalette.ColorRole.Base, bg_color)
        widget.setPalette(qpal)
        widget.setAutoFillBackground(True)
        c = {role: "rgb(%d,%d,%d)" % QtGui.QColor(value).getRgb()[:3] for role, value in palette.items()}
        selected = c["selection"]
        a = c["accent"]
        ink = c["ink"]
        stylesheet = f"""
            QWidget[secondarySurface="true"] {{ background:{c['bg']}; }}
            QFrame[secondaryBoard="true"] {{ border:1px solid {c['line']}; border-radius:8px; }}
            QFrame[secondarySidebar="true"] {{ border-right:1px solid {c['line']}; }}
            QFrame[secondaryCalendar="true"] {{ border-left:1px solid {c['line']}; }}
            QLabel[secondaryBadge="true"] {{
                color:{c['selection_ink']}; background:{selected}; border-radius:6px; padding:4px 10px; font-size:12px;
            }}
            QLabel[secondaryDetail="true"] {{
                background:{c['surface']}; border:1px solid {c['line']}; border-radius:6px; padding:10px 12px;
            }}
            QFrame[secondaryMetricDivider="true"] {{ background:{c['line']}; }}
            QLabel[secondaryMuted="true"] {{ color:{c['muted']}; font-size:12px; }}
            QLabel[secondaryHeading="true"] {{ font-size:22px; font-weight:600; }}
            QLabel[secondaryValue="true"] {{ font-family:'{NUMERIC_FONT}'; font-size:24px; font-weight:600; }}
            QPushButton, QToolButton {{ min-height:30px; padding:0 12px; border-radius:6px; font-size:12px; }}
            QPushButton[secondaryRole="primary"]:enabled, QToolButton[secondaryRole="primary"]:enabled {{
                background:{a}; border:1px solid {a}; color:{c['accent_ink']};
            }}
            QPushButton[secondaryRole="primary"]:hover:enabled, QToolButton[secondaryRole="primary"]:hover:enabled {{
                background:{c['accent_hover']}; border-color:{c['accent_hover']}; color:#131820;
            }}
            QPushButton[secondaryRole="danger"]:enabled {{
                background:{c['ask']}; border-color:{c['risk']}; color:{c['down']};
            }}
            QPushButton:checked {{ background:{selected}; color:{c['selection_ink']}; border:1px solid {a}; }}
            QPushButton:focus, QToolButton:focus {{ border-color:{a}; }}
            QPushButton:pressed, QToolButton:pressed {{ background:{selected}; }}
            QLineEdit:focus, QComboBox:focus,
            QAbstractSpinBox:focus {{ border:1px solid {a}; }}
            QTableView, QTreeView, QListView {{ border:0; gridline-color:{c['line']}; }}
            QTableView::item:selected, QTreeView::item:selected, QListView::item:selected {{
                background:{selected}; color:{ink};
            }}
            QListWidget#dataPeriods::item, QListView#dataSources::item {{ min-height:32px; padding-left:8px; }}
            QSplitter::handle:horizontal {{ background:{c['line']}; }}
            QHeaderView::section {{ background:{c['surface']}; color:{c['secondary']};
                border:0; border-bottom:1px solid {c['line']}; padding:6px 8px; }}
            QTabBar {{ background:{c['bg']}; qproperty-expanding:false; }}
            QTabWidget::pane {{ background:{c['bg']}; border:0; border-top:1px solid {c['line']}; }}
            QTabBar::tab {{ background:transparent; color:{c['secondary']}; border:0; padding:9px 14px; }}
            QTabBar::tab:selected {{ border-bottom:2px solid {c['selection_ink']}; color:{ink}; font-weight:600; }}
            QProgressBar::chunk {{ background:{a}; }}
        """
        if extra:
            stylesheet += extra(palette)
        widget.setStyleSheet(stylesheet)

    app = QtWidgets.QApplication.instance()
    theme = getattr(app, "terminal_theme", None)
    if theme:
        theme.changed.connect(restyle)
        widget.destroyed.connect(lambda: theme.changed.disconnect(restyle))
    restyle()


def _resolve_session(main_engine):
    if main_engine is None:
        return None
    session = getattr(main_engine, "session", None)
    if session is not None:
        return session
    get_engine = getattr(main_engine, "get_engine", None)
    if callable(get_engine):
        cta = get_engine("CtaStrategy")
        session = getattr(cta, "session", None)
        if session is not None:
            return session
    paper_svc = getattr(main_engine, "paper_account_service", None)
    return getattr(paper_svc, "session", None)


def account_pill_label(main_engine=None, *, real=False) -> str:
    if real:
        return "实盘账户"
    if main_engine is not None:
        get_engine = getattr(main_engine, "get_engine", None)
        if callable(get_engine) and getattr(get_engine("CtaStrategy"), "builtin_only", False):
            return "实盘账户"
        session = _resolve_session(main_engine)
        if session is not None:
            name = str((getattr(session, "snapshot", None) or {}).get("account_name") or "").strip()
            if name:
                return name
        get_gateway = getattr(main_engine, "get_gateway", None)
        if callable(get_gateway):
            gw = get_gateway("BITGET")
            if gw is not None and getattr(gw, "live_trading_enabled", False):
                return "实盘账户"
    return "模拟账户1"


class AccountPill(QtWidgets.QFrame):
    """Unified rounded account capsule matching index.html #accountRoute."""

    _label_updated = QtCore.Signal(str)

    def __init__(self, text="", parent=None, *, main_engine=None, real=False):
        super().__init__(parent)
        self._real = real
        self._session = None
        self._session_callback = None
        identify(self, "workbenchContext")
        self.setFixedHeight(32)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Fixed)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(13, 0, 13, 0)
        row.setSpacing(7)
        dot = identify(QtWidgets.QFrame(), "workbenchContextDot")
        dot.setFixedSize(6, 6)
        initial = text or account_pill_label(main_engine, real=real)
        self.label = identify(QtWidgets.QLabel(initial), "workbenchContextLabel")
        row.addWidget(dot)
        row.addWidget(self.label)
        self._label_updated.connect(self.label.setText)

        session = None if real else _resolve_session(main_engine)
        if session is not None and isinstance(getattr(session, "on_update", None), list):
            self._session = session

            def _on_snapshot(snapshot):
                name = str((snapshot or {}).get("account_name") or "").strip()
                if name:
                    self._label_updated.emit(name)

            self._session_callback = _on_snapshot
            session.on_update.append(_on_snapshot)

        theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
        if theme is not None:
            theme.changed.connect(self._restyle)
            self.destroyed.connect(lambda *_: self._cleanup(theme))
        else:
            self.destroyed.connect(lambda *_: self._cleanup(None))
        self._restyle()

    def _cleanup(self, theme):
        if theme is not None:
            try:
                theme.changed.disconnect(self._restyle)
            except (RuntimeError, TypeError):
                pass
        if self._session is not None and self._session_callback is not None:
            try:
                self._session.on_update.remove(self._session_callback)
            except ValueError:
                pass
            self._session_callback = None

    def setText(self, text):
        self.label.setText(text)

    def text(self):
        return self.label.text()

    def _restyle(self, *_):
        palette = colors()
        c = {
            role: "rgb(%d,%d,%d)" % QtGui.QColor(value).getRgb()[:3]
            for role, value in palette.items()
        }
        self.setStyleSheet(f"""
            QFrame#workbenchContext {{
                background:{c['bg']}; border:1px solid {c['line']}; border-radius:16px;
            }}
            QFrame#workbenchContextDot {{ background:{c['up']}; border:0; border-radius:3px; }}
            QLabel#workbenchContextLabel {{ color:{c['ink']}; background:transparent; font-size:12px; font-weight:500; }}
        """)


class SecondaryHeader(QtWidgets.QFrame):
    """The native counterpart to the workbench navigation in index.html."""

    def __init__(self, main_engine, current, parent=None, *, real=False):
        super().__init__(parent)
        self._current = current
        self._nav_buttons = []
        self._nav_map = {}
        self._indicator_anim = None
        self._indicator_callback = None
        identify(self, "secondaryNavigation", "工作台导航")
        self.setFixedHeight(54)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(24, 0, 24, 0)
        row.setSpacing(12)
        row.addWidget(BrandLockup())
        row.addSpacing(16)

        links = QtWidgets.QHBoxLayout()
        links.setContentsMargins(0, 0, 0, 0)
        links.setSpacing(22)
        row.addLayout(links)
        navigate = getattr(main_engine, "open_secondary_page", None)
        for page, title in PAGES:
            if page != current and not navigate:
                continue
            button = identify(QtWidgets.QPushButton(title), "secondaryNav_" + page, title)
            button.setAutoDefault(False)
            button.setDefault(False)
            button.setProperty("workbenchLink", True)
            button.setProperty("currentPage", page == current)
            button.setFixedHeight(53)
            button.setIconSize(QtCore.QSize(15, 15))
            if callable(navigate):
                button.clicked.connect(lambda checked=False, page=page: navigate(page))
            self._apply_nav_button_state(button, page == current)
            self._nav_buttons.append((page, button))
            self._nav_map[page] = button
            links.addWidget(button)
        row.addStretch()
        self.actions = QtWidgets.QHBoxLayout()
        self.actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setSpacing(8)
        row.addLayout(self.actions)

        self.settings_button = None
        open_settings = getattr(main_engine, "open_workbench_settings", None)
        if callable(open_settings):
            settings_button = identify(QtWidgets.QToolButton(), "workbenchSettings", "工作台设置")
            settings_button.setToolTip("工作台设置")
            settings_button.setFixedSize(36, 36)
            settings_button.setIconSize(QtCore.QSize(17, 17))
            settings_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            settings_button.clicked.connect(lambda _checked=False: open_settings())
            row.addWidget(settings_button)
            self.settings_button = settings_button

        theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
        if theme:
            from .appearance import ThemeButton
            theme_button = ThemeButton(icon_only=True)
            theme_button.setFixedSize(36, 36)
            theme_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            row.addWidget(theme_button)
            theme.changed.connect(self._restyle)
            self.destroyed.connect(lambda *_: self._disconnect_theme(theme))

        get_engine = getattr(main_engine, "get_engine", None)
        is_real = real or (callable(get_engine) and getattr(get_engine("CtaStrategy"), "builtin_only", False))
        self.context_pill = AccountPill(main_engine=main_engine, real=is_real)
        self.context_label = self.context_pill.label
        row.addWidget(self.context_pill)

        self._nav_indicator = identify(QtWidgets.QFrame(self), "secondaryNavIndicator")
        self._nav_indicator.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._nav_indicator.setFixedHeight(2)
        self._nav_indicator.raise_()
        self._restyle()
        QtCore.QTimer.singleShot(0, self._sync_indicator)

    def _apply_nav_button_state(self, button, is_current):
        button.setProperty("currentPage", bool(is_current))
        if is_current:
            button.setAccessibleDescription("当前页面")
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            button.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            button.unsetCursor()
        else:
            button.setAccessibleDescription("")
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            button.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.style().unpolish(button)
        button.style().polish(button)

    def _indicator_rect_for(self, page):
        button = self._nav_map.get(page)
        if button is None:
            return QtCore.QRect()
        geo = button.geometry()
        if geo.width() <= 0:
            return QtCore.QRect()
        return QtCore.QRect(geo.x(), max(0, self.height() - 2), geo.width(), 2)

    def _sync_indicator(self):
        if self._indicator_anim is not None and self._indicator_anim.state() == QtCore.QAbstractAnimation.State.Running:
            return
        rect = self._indicator_rect_for(self._current)
        if rect.width() > 0:
            self._nav_indicator.setGeometry(rect)
            self._nav_indicator.show()
            self._nav_indicator.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_indicator()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_indicator()

    def set_active_page(self, target, *, animate_from=None, duration_ms=190, on_finished=None):
        """Update active nav page with an optional smooth sliding bar animation."""
        if self._indicator_anim is not None:
            self._indicator_anim.stop()
            self._indicator_anim = None
        self._indicator_callback = None

        self._current = target
        palette = colors()
        ratio = self.devicePixelRatioF() or 1.0
        for page, button in self._nav_buttons:
            is_current = page == target
            self._apply_nav_button_state(button, is_current)
            stroke = palette["selection_ink"] if is_current else palette["secondary"]
            button.setIcon(_nav_icon(page, stroke, palette["bg"], ratio))

        if self.layout() is not None:
            self.layout().activate()
        app = QtWidgets.QApplication.instance()
        reduced = bool(app and app.property("terminalReducedMotion"))
        start_rect = self._indicator_rect_for(animate_from) if animate_from and animate_from != target else QtCore.QRect()
        end_rect = self._indicator_rect_for(target)

        if (
            not reduced
            and duration_ms > 0
            and start_rect.width() > 0
            and end_rect.width() > 0
            and start_rect != end_rect
        ):
            self._nav_indicator.setGeometry(start_rect)
            self._nav_indicator.show()
            self._nav_indicator.raise_()
            anim = QtCore.QPropertyAnimation(self._nav_indicator, b"geometry", self)
            anim.setDuration(int(duration_ms))
            anim.setStartValue(start_rect)
            anim.setEndValue(end_rect)
            anim.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
            self._indicator_anim = anim
            self._indicator_callback = on_finished

            def _done():
                cb = self._indicator_callback
                self._indicator_callback = None
                self._indicator_anim = None
                self._sync_indicator()
                if callable(cb):
                    cb()

            anim.finished.connect(_done)
            anim.start()
            return

        if end_rect.width() > 0:
            self._nav_indicator.setGeometry(end_rect)
            self._nav_indicator.show()
            self._nav_indicator.raise_()
        if callable(on_finished):
            on_finished()

    def _disconnect_theme(self, theme):
        try:
            theme.changed.disconnect(self._restyle)
        except (RuntimeError, TypeError):
            pass

    def _restyle(self, *_):
        palette = colors()
        c = {
            role: "rgb(%d,%d,%d)" % QtGui.QColor(value).getRgb()[:3]
            for role, value in palette.items()
        }
        a = c["selection_ink"]
        light = palette["bg"] == "#FFFFFF"
        nav_line = "#E9EBEF" if light else palette["line"]
        ratio = self.devicePixelRatioF() or 1.0
        for page, button in self._nav_buttons:
            is_current = page == self._current
            stroke = palette["selection_ink"] if is_current else palette["secondary"]
            button.setIcon(_nav_icon(page, stroke, palette["bg"], ratio))
        if self.settings_button is not None:
            self.settings_button.setIcon(_nav_icon("settings", palette["secondary"], palette["bg"], ratio, size=17))
        self.setStyleSheet(f"""
            QFrame#secondaryNavigation {{ background:{c['bg']}; border:0; border-bottom:1px solid {nav_line}; }}
            QPushButton[workbenchLink="true"] {{
                background:transparent; color:{c['secondary']}; font-size:13px; font-weight:500;
                border:0; border-radius:0; min-height:53px; max-height:53px; padding:0 4px;
            }}
            QPushButton[workbenchLink="true"][currentPage="false"]:hover {{
                color:{c['ink']}; background:{c['surface']};
            }}
            QPushButton[workbenchLink="true"][currentPage="true"] {{
                color:{a}; font-weight:600;
            }}
            QFrame#workbenchContext {{
                background:{c['bg']}; border:1px solid {c['line']}; border-radius:16px;
            }}
            QFrame#workbenchContextDot {{ background:{c['up']}; border:0; border-radius:3px; }}
            QLabel#workbenchContextLabel {{ color:{c['ink']}; background:transparent; font-size:12px; font-weight:500; }}
            QToolButton#themeToggle, QToolButton#workbenchSettings {{
                background:transparent; color:{c['secondary']}; font-size:18px;
                border:0; border-radius:18px; padding:0; min-width:36px; min-height:36px;
            }}
            QToolButton#themeToggle:hover, QToolButton#workbenchSettings:hover {{ background:{c['surface']}; color:{c['ink']}; }}
            QFrame#secondaryNavIndicator {{ background:{a}; border:0; border-radius:1px; }}
        """)
        self._sync_indicator()


def numeric_item(text):
    item = QtWidgets.QTableWidgetItem(text)
    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignRight)
    item.setFont(QtGui.QFont(NUMERIC_FONT, 10))
    return item
