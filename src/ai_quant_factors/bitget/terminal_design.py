"""Project-owned presentation layer; native trading widgets keep their handlers."""
from PySide6 import QtCore, QtGui, QtWidgets

# Graphite desk: six core colors specified in docs/frontend-design-proposal.md.
STYLE = """
QMainWindow, QWidget#terminal { background:#20252B; }
QWidget#orderPanel { background:#2A313A; }
QMainWindow, QDialog, QFrame, QLabel, QGroupBox, QSplitter, QStackedWidget, QTabWidget, QAbstractItemView, QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPushButton, QToolButton, QCheckBox, QRadioButton, QPlainTextEdit, QTextEdit { color:#EDF1F5; font-family:'Microsoft YaHei UI'; font-size:12px; }
QMenuBar { background:#2A313A; padding:6px 10px; border-bottom:1px solid #424D5A; }
QMenuBar::item { padding:6px 10px; background:transparent; }
QMenuBar::item:selected, QMenu::item:selected { background:#39465F; }
QMenu { background:#343D48; border:1px solid #566273; padding:5px; }
QMenu::item { padding:7px 24px; }
QToolBar { background:#20252B; border:0; border-bottom:1px solid #424D5A; spacing:6px; padding:6px 12px; }
QToolBar QToolButton { background:transparent; border:0; border-radius:0; padding:8px 16px; color:#A7B2C0; }
QToolBar QToolButton:hover { color:#EDF1F5; background:#343D48; }
QToolButton#accountMenu { background:transparent; border-color:transparent; }
QLabel#orderRoute { color:#CCD5FF; background:#323D55; border-radius:4px; padding:7px 8px; font-weight:600; }
QLabel#orderRoute[live='true'] { color:#E5BB76; background:#453C2F; }
QPushButton[live='true'][primary='true'] { color:#20252B; background:#E5BB76; border-color:#E5BB76; }
QPushButton[live='true'][primary='true']:hover { background:#F0CD96; }
QLabel#monitorEmpty { background:transparent; color:#A7B2C0; font-size:13px; }
QLabel#depthHeading { color:#A7B2C0; font-size:12px; padding-top:8px; }
QLabel#orderNotional { color:#A7B2C0; font-family:'JetBrains Mono'; font-size:12px; padding:4px 0; }
QToolButton, QPushButton { background:#343D48; border:1px solid #566273; border-radius:6px; min-height:28px; padding:2px 12px; }
QToolButton:hover, QPushButton:hover { background:#3D4856; border-color:#93A5F3; }
QToolButton:focus, QPushButton:focus { border-color:#93A5F3; }
QToolButton:pressed, QPushButton:pressed { background:#39465F; }
QLineEdit:focus, QComboBox:focus { border:1px solid #93A5F3; }
QPushButton[primary='true'] { background:#93A5F3; border-color:#93A5F3; color:#20252B; font-weight:600; }
QPushButton[primary='true']:hover { background:#A8B7FA; color:#131820; }
QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit { background:#20252B; border:1px solid #566273; border-radius:6px; padding:4px 8px; min-height:22px; selection-background-color:#39465F; }
QComboBox::drop-down { border:0; width:20px; }
QComboBox::down-arrow { image:url(CHEVRON_PATH); width:10px; height:6px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { width:18px; border-left:1px solid #566273; background:#343D48; }
QSpinBox::down-button, QDoubleSpinBox::down-button { width:18px; border-left:1px solid #566273; background:#343D48; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image:url(CHEVRON_UP_PATH); width:8px; height:5px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image:url(CHEVRON_PATH); width:8px; height:5px; }
QDateEdit::drop-down { border:0; width:20px; }
QDateEdit::down-arrow { image:url(CHEVRON_PATH); width:10px; height:6px; }
QCheckBox::indicator { width:12px; height:12px; background:#20252B; border:1px solid #566273; border-radius:3px; }
QCheckBox::indicator:checked { background:#93A5F3; border-color:#CCD5FF; }
QComboBox QAbstractItemView { background:#343D48; selection-background-color:#39465F; }
QLabel { background:transparent; }
QGroupBox { border:1px solid #424D5A; border-radius:8px; margin-top:12px; padding:16px 12px 12px; }
QGroupBox::title { subcontrol-origin:margin; left:12px; padding:0 4px; color:#A7B2C0; }
QListWidget, QTreeWidget { background:#2A313A; color:#EDF1F5; border:1px solid #424D5A; selection-background-color:#39465F; }
QPushButton:disabled, QToolButton:disabled { color:#8995A5; background:#272D35; border-color:#424D5A; }
QPushButton:checked, QToolButton:checked { background:#39465F; color:#CCD5FF; border-color:#507ab4; }
QWidget#chartWindow { background:#20252B; }
QLabel#chartPair { font-size:21px; font-weight:600; }
QLabel#chartPrice { font-family:'JetBrains Mono'; font-size:30px; font-weight:600; }
QLabel[role='muted'] { color:#A7B2C0; }
QLabel#chartOhlc { font-family:'JetBrains Mono'; font-size:12px; padding:5px 0; }
QWidget#chartToolbar { border-top:1px solid #424D5A; border-bottom:1px solid #424D5A; }
QWidget#chartToolbar QToolButton { background:transparent; border:0; border-radius:4px; padding:6px 10px; }
QWidget#chartToolbar QToolButton:checked { background:#39465F; color:#CCD5FF; }
QWidget#chartToolbar QToolButton:hover { background:#343D48; }
QLabel[section='true'] { color:#EDF1F5; font-size:14px; font-weight:600; padding:8px 0; }
QTabWidget::pane { border:0; background:#20252B; top:0; }
QTabWidget { border:0; }
QTabBar::base { border:0; }
QTabBar { background:#2A313A; }
QTabBar::tab { background:#2A313A; color:#A7B2C0; padding:9px 18px; border-bottom:2px solid transparent; }
QTabBar::tab:selected { color:#EDF1F5; border-bottom:2px solid #93A5F3; }
QTabBar::tab:hover { color:#EDF1F5; background:#343D48; }
QTableWidget, QTableView { background:#20252B; alternate-background-color:#2D353F; border:0; gridline-color:#39424D; selection-background-color:#39465F; selection-color:#ffffff; font-family:'Microsoft YaHei UI'; font-size:12px; }
QTableView::item { padding:6px 10px; border-bottom:1px solid #39424D; }
QHeaderView::section { background:#20252B; color:#A7B2C0; border:0; border-bottom:1px solid #424D5A; padding:8px 10px; font-family:'Microsoft YaHei UI'; font-size:12px; }
QTableCornerButton::section { background:#343D48; border:0; }
QScrollArea { background:#2A313A; border:0; }
QSlider::groove:horizontal {height:3px;background:#424D5A;border:0;}
QSlider::handle:horizontal {width:9px;height:9px;margin:-3px 0;background:#A7B2C0;border-radius:4px;}
QSplitter::handle { background:#20252B; width:8px; height:8px; }
QToolTip { background:#343D48; color:#EDF1F5; border:1px solid #566273; padding:5px; }
QDialog { background:#20252B; }
QDialogButtonBox QPushButton { min-width:80px; min-height:30px; padding:0 16px; }
QPlainTextEdit, QTextEdit { font-family:Consolas,'Microsoft YaHei UI'; padding:9px; }
QTreeView::item { min-height:26px; padding:3px 6px; }
QTreeView::item:hover, QTableView::item:hover { background:#2D353F; }
QHeaderView::section { font-weight:600; }
QGroupBox::title { font-weight:600; }
QProgressBar { border:1px solid #424D5A; border-radius:4px; background:#2D353F; min-height:18px; text-align:center; }
QProgressBar::chunk { background:#93A5F3; border-radius:3px; }
QCalendarWidget QToolButton { background:transparent; padding:6px 10px; }
QCalendarWidget QMenu { background:#343D48; }
"""


class OverlayScrollStyle(QtWidgets.QProxyStyle):
    """Zero-layout-width transient overlay scrollbars matching Chromium OverlayScrollbar."""

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QtWidgets.QStyle.StyleHint.SH_ScrollBar_Transient:
            return 1
        return super().styleHint(hint, option, widget, returnData)

    def pixelMetric(self, metric, option=None, widget=None):
        if metric == QtWidgets.QStyle.PixelMetric.PM_ScrollBarExtent:
            return 10
        if metric == QtWidgets.QStyle.PixelMetric.PM_ScrollBarSliderMin:
            return 28
        return super().pixelMetric(metric, option, widget)

    def subControlRect(self, cc, opt, sc, widget=None):
        if cc == QtWidgets.QStyle.ComplexControl.CC_ScrollBar:
            if sc in (
                QtWidgets.QStyle.SubControl.SC_ScrollBarAddLine,
                QtWidgets.QStyle.SubControl.SC_ScrollBarSubLine,
            ):
                return QtCore.QRect()
            if sc == QtWidgets.QStyle.SubControl.SC_ScrollBarGroove:
                return opt.rect
        return super().subControlRect(cc, opt, sc, widget)

    def drawComplexControl(self, cc, opt, painter, widget=None):
        if cc != QtWidgets.QStyle.ComplexControl.CC_ScrollBar:
            return super().drawComplexControl(cc, opt, painter, widget)
        if widget is None or opt.maximum <= opt.minimum:
            return
        opacity = float(widget.property("_overlayScrollOpacity") or 0.0)
        hovered = bool(widget.property("_overlayScrollHover")) or bool(
            opt.state & QtWidgets.QStyle.StateFlag.State_MouseOver
        )
        pressed = bool(opt.activeSubControls & QtWidgets.QStyle.SubControl.SC_ScrollBarSlider) and bool(
            opt.state & QtWidgets.QStyle.StateFlag.State_Sunken
        )
        if hovered or pressed:
            opacity = 1.0
        if opacity <= 0.01:
            return
        slider = self.subControlRect(
            cc, opt, QtWidgets.QStyle.SubControl.SC_ScrollBarSlider, widget
        )
        if not slider.isValid() or slider.isEmpty():
            return
        from .appearance import colors
        color = QtGui.QColor(colors()["muted"])
        # Dim when near/scrolling (~30%), gently brighter on direct hover/drag (~62%); fixed 5px width.
        color.setAlpha(round(opacity * (158 if (hovered or pressed) else 76)))
        vertical = bool(opt.state & QtWidgets.QStyle.StateFlag.State_Horizontal) is False
        rect = QtCore.QRectF(slider)
        thickness = 5.0
        if vertical:
            rect = QtCore.QRectF(rect.right() - thickness - 2.0, rect.top() + 2.0, thickness, max(16.0, rect.height() - 4.0))
        else:
            rect = QtCore.QRectF(rect.left() + 2.0, rect.bottom() - thickness - 2.0, max(16.0, rect.width() - 4.0), thickness)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(color)
        radius = thickness / 2.0
        painter.drawRoundedRect(rect, radius, radius)
        painter.restore()


class OverlayScrollTracker(QtCore.QObject):
    """Auto-fades native QScrollBars: dim when pointer is near/scrolling, brighter on hover, fixed width."""

    PROXIMITY = 48

    def _bind(self, sb: QtWidgets.QScrollBar):
        if sb.property("_overlayScrollBound"):
            return
        sb.setProperty("_overlayScrollBound", True)
        sb.setProperty("_overlayScrollOpacity", 0.0)
        sb.setProperty("_overlayScrollHover", False)
        sb.setProperty("_overlayScrollNear", False)
        sb.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover, True)
        timer = QtCore.QTimer(sb)
        timer.setSingleShot(True)
        timer.setInterval(800)
        anim = QtCore.QVariantAnimation(sb)
        anim.setDuration(180)
        anim.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)

        def on_step(value):
            try:
                sb.setProperty("_overlayScrollOpacity", float(value))
                sb.update()
            except RuntimeError:
                pass

        anim.valueChanged.connect(on_step)

        def should_hold():
            return bool(sb.property("_overlayScrollHover")) or bool(sb.property("_overlayScrollNear")) or sb.isSliderDown()

        def start_fade():
            try:
                if should_hold():
                    return
                anim.stop()
                anim.setStartValue(float(sb.property("_overlayScrollOpacity") or 1.0))
                anim.setEndValue(0.0)
                anim.start()
            except RuntimeError:
                pass

        timer.timeout.connect(start_fade)

        def reveal(*_):
            try:
                anim.stop()
                sb.setProperty("_overlayScrollOpacity", 1.0)
                sb.update()
                if should_hold():
                    timer.stop()
                else:
                    timer.start()
            except RuntimeError:
                pass

        def release_hold():
            try:
                if not should_hold():
                    timer.start()
                sb.update()
            except RuntimeError:
                pass

        sb._overlay_reveal = reveal
        sb._overlay_release = release_hold
        sb._overlay_timer = timer
        sb.valueChanged.connect(reveal)

    def _bind_area(self, area: QtWidgets.QAbstractScrollArea):
        if area.property("_overlayAreaBound"):
            return
        area.setProperty("_overlayAreaBound", True)
        area.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover, True)

    def _update_proximity(self, area: QtWidgets.QAbstractScrollArea, pos: QtCore.QPointF):
        for sb, dist in (
            (area.verticalScrollBar(), area.width() - pos.x()),
            (area.horizontalScrollBar(), area.height() - pos.y()),
        ):
            if sb is None or sb.maximum() <= sb.minimum():
                continue
            self._bind(sb)
            near = -6 <= dist <= self.PROXIMITY
            if near != bool(sb.property("_overlayScrollNear")):
                sb.setProperty("_overlayScrollNear", near)
                if near:
                    sb._overlay_reveal()
                else:
                    sb._overlay_release()

    def _clear_proximity(self, area: QtWidgets.QAbstractScrollArea):
        for sb in (area.verticalScrollBar(), area.horizontalScrollBar()):
            if sb is None or not sb.property("_overlayScrollBound"):
                continue
            if sb.property("_overlayScrollNear"):
                sb.setProperty("_overlayScrollNear", False)
                sb._overlay_release()

    def eventFilter(self, watched, event):
        etype = event.type()
        if isinstance(watched, QtWidgets.QAbstractScrollArea):
            if etype in (QtCore.QEvent.Type.Show, QtCore.QEvent.Type.Polish):
                self._bind_area(watched)
            elif etype == QtCore.QEvent.Type.HoverMove:
                self._bind_area(watched)
                self._update_proximity(watched, event.position())
            elif etype in (QtCore.QEvent.Type.HoverLeave, QtCore.QEvent.Type.Leave):
                self._clear_proximity(watched)
        elif isinstance(watched, QtWidgets.QScrollBar):
            self._bind(watched)
            if etype in (
                QtCore.QEvent.Type.Enter,
                QtCore.QEvent.Type.HoverEnter,
                QtCore.QEvent.Type.MouseButtonPress,
            ):
                watched.setProperty("_overlayScrollHover", True)
                watched._overlay_reveal()
            elif etype in (
                QtCore.QEvent.Type.Leave,
                QtCore.QEvent.Type.HoverLeave,
                QtCore.QEvent.Type.MouseButtonRelease,
            ):
                if etype in (QtCore.QEvent.Type.Leave, QtCore.QEvent.Type.HoverLeave):
                    watched.setProperty("_overlayScrollHover", False)
                watched._overlay_release()
        return False


def apply_terminal_theme(app, theme="light"):
    from pathlib import Path
    from .appearance import ThemeController
    from .terminal_motion import install_terminal_motion
    for name in ("msyh.ttc", "msyhbd.ttc", "consola.ttf", "seguisb.ttf"):
        path = Path("C:/Windows/Fonts") / name
        if path.exists():
            QtGui.QFontDatabase.addApplicationFont(str(path))
    app.setStyle(OverlayScrollStyle("Fusion"))
    app.setFont(QtGui.QFont("Microsoft YaHei UI", 9))
    if not getattr(app, "_overlay_scroll_tracker", None):
        tracker = OverlayScrollTracker(app)
        app.installEventFilter(tracker)
        app._overlay_scroll_tracker = tracker
    assets = Path(__file__).parent / "assets"
    template = STYLE.replace("CHEVRON_UP_PATH", (assets/"chevron_up.svg").as_posix()).replace("CHEVRON_PATH", (assets/"chevron.svg").as_posix())
    controller = getattr(app, "terminal_theme", None)
    if controller is None:
        numeric_font = assets.parent / "web_terminal" / "JetBrainsMono.ttf"
        QtGui.QFontDatabase.addApplicationFont(str(numeric_font))
        controller = app.terminal_theme = ThemeController(app, template)
    else:
        controller.template = template
    controller.apply(theme, persist=False)
    install_terminal_motion(app)
    return controller


class MonitorPage(QtWidgets.QWidget):
    """Empty guidance follows visible, route-filtered rows; native tables stay alive."""
    def __init__(self, table, message):
        super().__init__()
        self.table = table
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(table)
        table.show()
        self.empty = QtWidgets.QLabel(message, table.viewport())
        self.empty.setObjectName("monitorEmpty")
        self.empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        table.viewport().installEventFilter(self)
        table._presentation_refresh = self.refresh
        for signal in (table.model().rowsInserted, table.model().rowsRemoved,
                       table.model().dataChanged, table.model().modelReset):
            signal.connect(self.schedule_refresh)
        table.signal.connect(self.schedule_refresh)
        self.refresh()

    def schedule_refresh(self, *unused):
        QtCore.QTimer.singleShot(0, self.refresh)

    def refresh(self):
        self.empty.setGeometry(self.table.viewport().rect().adjusted(24, 12, -24, -12))
        count = sum(not self.table.isRowHidden(row) for row in range(self.table.rowCount()))
        self.empty.setVisible(count == 0)
        callback = getattr(self, "visible_count_changed", None)
        if callback:
            callback(count)
        self.empty.raise_()

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show):
            self.refresh()
        return super().eventFilter(watched, event)


def _tabs(items):
    tabs = QtWidgets.QTabWidget()
    tabs.setDocumentMode(True)
    tabs.tabBar().setDrawBase(False)
    guidance = {
        "当前委托": "暂无当前委托\n已结束委托可在委托历史查看",
        "成交记录": "暂无成交记录\n成交后自动显示价格、数量和时间",
        "委托历史": "暂无委托历史",
        "持仓": "暂无持仓",
        "日志": "暂无运行日志",
    }
    for title, widget in items:
        page = MonitorPage(widget, guidance[title]) if isinstance(widget, QtWidgets.QTableWidget) else widget
        index = tabs.addTab(page, title)
        if title == "当前委托":
            page.visible_count_changed = lambda count, index=index: tabs.setTabText(index, f"当前委托 ({count})")
            page.refresh()
    return tabs


class ContractAlias(QtCore.QObject):
    """Show the readable contract while unfocused; editing keeps the native ID."""
    def __init__(self, field):
        super().__init__(field)
        self.field = field
        self.label = QtWidgets.QLabel(field)
        self.label.setStyleSheet("background:#20252B; color:#EDF1F5; font-family:'JetBrains Mono'; padding:0;")
        self.label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        field.installEventFilter(self)
        field.textChanged.connect(self.refresh)
        self.refresh()

    def refresh(self, *unused):
        raw = self.field.text()
        self.label.setText(raw.removeprefix("BITGET_USDT-FUTURES_"))
        self.field.setToolTip(raw + "\n点击编辑完整合约代码，按 Enter 确认")
        self.label.setGeometry(self.field.rect().adjusted(9, 3, -9, -3))
        self.label.setVisible(bool(raw) and not self.field.hasFocus())
        self.label.raise_()

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Type.FocusIn, QtCore.QEvent.Type.FocusOut,
                            QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show):
            QtCore.QTimer.singleShot(0, self.refresh)
        return super().eventFilter(watched, event)


class ManualOrderPresentation(QtCore.QObject):
    """Read form values without changing native submission or route handlers."""
    def __init__(self, trading, route, submit, notional, health, warning):
        super().__init__(trading)
        self.trading, self.route = trading, route
        self.submit, self.notional = submit, notional
        self.health, self.warning = health, warning
        health.mode_changed.connect(self.refresh)
        trading.gateway_combo.currentTextChanged.connect(self.refresh)
        trading.price_line.textChanged.connect(self.refresh)
        trading.volume_line.textChanged.connect(self.refresh)
        self.refresh()

    def refresh(self, *unused):
        trading = self.trading
        gateway = trading.gateway_combo.currentText()
        live = gateway == "BITGET"
        self.warning.setVisible(bool(gateway) and gateway != self.health.mode)
        known = gateway in {"PAPER", "BITGET"}
        self.route.setText({"PAPER": "PAPER · 模拟", "BITGET": "BITGET · 实盘"}.get(gateway, gateway or "等待账户"))
        self.submit.setText({"PAPER": "提交模拟委托", "BITGET": "提交实盘委托"}.get(gateway, "提交委托"))
        for widget in (self.route, self.submit):
            widget.setProperty("live", live)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.route.setToolTip("委托使用当前已选择的账户；通过右上角账户按钮切换" if known else "请核对交易接口")
        try:
            price = float(trading.price_line.text())
            volume = float(trading.volume_line.text())
            from math import isfinite
            valid = isfinite(price) and isfinite(volume) and isfinite(price * volume) and price > 0 and volume > 0
            value = f"{price * volume:,.2f} USDT" if valid else "—"
        except ValueError:
            value = "—"
        self.notional.setText(f"限价名义金额  {value}")
        self.notional.setVisible(trading.order_type_combo.currentText() in {"限价", "Limit"})


def build_account_tools(account_switch, open_analysis, open_settings):
    tools = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(tools)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    account = QtWidgets.QToolButton()
    account.setObjectName("accountMenu")
    account.setText("账户")
    account.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QtWidgets.QMenu(account)
    menu.addAction("模拟账户盈亏", open_analysis)
    menu.addAction("模拟账户设置", open_settings)
    account.setMenu(menu)
    layout.addWidget(account)
    layout.addWidget(account_switch)
    return tools


def build_terminal_layout(window, overview, health):
    from .exchange_workspace import build_workspace
    return build_workspace(window, overview, health)


class TerminalValueDelegate(QtWidgets.QStyledItemDelegate):
    """Readable presentation while keeping native cell data and event identity."""
    def __init__(self, key, parent):
        super().__init__(parent)
        self.key = key

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if self.key in {"price", "volume", "pnl", "balance", "available", "frozen", "symbol", "datetime", "orderid", "tradeid"}:
            option.font = QtGui.QFont("JetBrains Mono", 9)
        if self.key in {"price", "volume", "pnl", "balance", "available", "frozen"}:
            option.displayAlignment = QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        if self.key == "pnl":
            try:
                value = float(option.text.replace(",", ""))
                from .appearance import colors
                c = colors()
                color = c["up"] if value > 0 else c["down"] if value < 0 else c["muted"]
                option.palette.setColor(QtGui.QPalette.ColorRole.Text, QtGui.QColor(color))
            except ValueError:
                pass
        if self.key == "direction":
            from .appearance import colors
            c = colors()
            color = {"多":c["up"], "空":c["down"], "净":c["muted"]}.get(option.text)
            if color:
                option.palette.setColor(QtGui.QPalette.ColorRole.Text, QtGui.QColor(color))

    def displayText(self, value, locale):
        text = str(value)
        if self.key in {"datetime", "orderid", "tradeid", "direction"}:
            return text
        if self.key == "symbol":
            return text.removeprefix("BITGET_USDT-FUTURES_")
        try:
            return f"{float(text):,.8f}".rstrip("0").rstrip(".")
        except (TypeError, ValueError):
            return text


def install_secondary_page_styles():
    """Remove native doubled button heights that overflow shorter desktops."""
    from vnpy_ctabacktester.ui.widget import BacktesterManager
    if getattr(BacktesterManager, "_terminal_presentation", False):
        return
    original = BacktesterManager.init_ui

    def init_ui(widget):
        original(widget)
        for button in widget.findChildren(QtWidgets.QPushButton):
            button.setFixedHeight(32)
        widget.layout().setContentsMargins(16, 14, 16, 14)
        widget.statistics_monitor.setMinimumWidth(245)
        from .secondary_presentation import polish_backtester
        polish_backtester(widget)

    BacktesterManager.init_ui = init_ui
    BacktesterManager._terminal_presentation = True


def connect_chart_actions(window, callback):
    """Both menu and toolbar must open the project-owned chart workspace."""
    for action in window.findChildren(QtGui.QAction):
        if "K线" in action.text().replace(" ", "") or action.text() == "Chart Wizard":
            action.triggered.disconnect()
            action.triggered.connect(callback)
