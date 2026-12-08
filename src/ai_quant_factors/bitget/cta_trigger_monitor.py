"""CTA trigger history chart reusing the shared performance chart component."""
import json
import logging
import math
import time
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

from httpx import HTTPError
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from vnpy.trader.ui import QtCore, QtGui, QtWidgets

from .appearance import colors
from .cta_components import format_price
from .appearance import NUMERIC_FONT
from .cta_presentation import cta_icon, cta_tokens
from .strategy_catalog import normalized_strategy_symbol
from .trigger_presentation import cooldown_duration

DAY = 86_400
STEP = 900
BEIJING = timezone(timedelta(hours=8))
V13 = "BtcUsdtV13StrictStrategy"
V14 = "BtcUsdtV14DualCoreStrategy"
logger = logging.getLogger(__name__)


def local_time(stamp, fmt="%m-%d %H:%M"):
    return datetime.fromtimestamp(stamp, BEIJING).strftime(fmt)


def percent(score):
    return "100%" if score == 100 else f"{min(99.9, score):.1f}%"


class _DecisionAxisModel:
    def tickValues(self, minVal, maxVal, size):
        target_ticks = max(2, int(size / 115))
        minimum = (maxVal - minVal) / target_ticks
        spacings = (900, 1800, 3600, 7200, 10_800, 14_400, 21_600, 28_800, DAY)
        spacing = next((value for value in spacings if value >= minimum), DAY)
        first = math.ceil((minVal + 28_800) / spacing) * spacing - 28_800
        return [(spacing, list(range(first, int(maxVal) + 1, spacing)))]


class _CrosshairState:
    def __init__(self):
        self._visible = False
        self._value = 0.0

    def isVisible(self):
        return self._visible

    def value(self):
        return self._value

    def set(self, stamp):
        self._value = float(stamp)
        self._visible = True

    def hide(self):
        self._visible = False


class _TriggerViewState:
    """Synchronous x-range model mirrored with the embedded SVG chart."""

    def __init__(self, owner):
        self._owner = owner
        self._left = 0.0
        self._right = float(DAY)
        self._min = 0.0
        self._max = float(DAY)

    def set_limits(self, x_min, x_max):
        self._min = float(x_min)
        self._max = float(x_max)

    def set_range(self, left, right):
        span = max(float(STEP * 4), min(float(DAY), float(right) - float(left)))
        l = float(left)
        r = l + span
        if r > self._max:
            r = self._max
            l = r - span
        if l < self._min:
            l = self._min
            r = min(self._max, l + span)
        self._left, self._right = l, r

    def viewRange(self):
        return [[self._left, self._right], [0.0, 108.0]]

    def translateBy(self, x=0.0, y=0.0):
        self.set_range(self._left + float(x), self._right + float(x))
        self._owner._push_range()
        self._owner._check_older()

    def mapViewToScene(self, point):
        return QtCore.QPointF(point.x(), point.y())

    def mapSceneToView(self, point):
        return QtCore.QPointF(point.x(), point.y())


class _TriggerBridge(QtCore.QObject):
    def __init__(self, plot):
        super().__init__(plot)
        self._plot = plot

    @QtCore.Slot(float, float)
    def onRangeChanged(self, left, right):
        self._plot.view.set_range(left, right)

    @QtCore.Slot()
    def requestOlder(self):
        self._plot._check_older()


class TriggerPlot(QWebEngineView):
    """WebEngine SVG trigger chart sharing performance_chart.css & tooltip styling."""

    older = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(240)
        self.setAccessibleName("CTA 交易触发进度曲线")
        self.points = []
        self.times = []
        self.annotations = []
        self.latest = None
        self.can_load = False
        self._loaded = False
        self._theme = None
        self.view = _TriggerViewState(self)
        self.crosshair = _CrosshairState()
        self._bottom_axis = _DecisionAxisModel()
        self.plot_item = SimpleNamespace(getAxis=lambda name: self._bottom_axis)
        self._bridge = _TriggerBridge(self)
        self._channel = QWebChannel(self.page())
        self._channel.registerObject("triggerBridge", self._bridge)
        self.page().setWebChannel(self._channel)
        self.loadStarted.connect(self._start_load)
        self.loadFinished.connect(self._finish_load)
        self.restyle()
        path = Path(__file__).with_name("web_terminal") / "trigger_progress_chart.html"
        url = QtCore.QUrl.fromLocalFile(str(path.resolve()))
        url.setQuery(f"theme={self._theme or 'light'}")
        self.load(url)

    def _start_load(self):
        self._loaded = False

    def _finish_load(self, ok):
        self._loaded = ok
        self._render()

    def restyle(self):
        t = cta_tokens()
        theme = "light" if t["light"] == "1" else "dark"
        self._theme = theme
        self.page().setBackgroundColor(QtGui.QColor(t["panel"]))
        if self._loaded:
            self.page().runJavaScript(f"document.documentElement.dataset.theme = {json.dumps(theme)}")

    def show_latest(self):
        if self.latest is None:
            return
        right = float(self.latest) + STEP / 2
        span = min(DAY, max(4 * STEP, float(self.latest) - self.times[0] + STEP)) if self.times else DAY
        self.view.set_range(right - span, right)
        self._push_range()

    def set_points(self, points, latest, *, reset=False, more=False):
        old_right = self.view.viewRange()[0][1]
        follow_latest = self.latest is None or (latest != self.latest and old_right >= self.latest - STEP)
        self.points = list(points)
        self.times = [row["time"] for row in self.points]
        self.latest = latest
        self.can_load = bool(more)
        self.annotations = [
            SimpleNamespace(textItem=SimpleNamespace(toPlainText=lambda text=row["trade"].split(" · ", 1)[0]: text))
            for row in self.points if row.get("score") == 100
        ]
        self.crosshair.hide()
        if latest is not None:
            right = float(latest) + STEP / 2
            x_min = min(right - DAY, self.times[0] if self.times else right) - STEP
            self.view.set_limits(x_min, right)
            real = bool(self.points and self.points[-1].get("source") == "real")
            if reset or follow_latest:
                span = min(DAY, max(4 * STEP, float(latest) - self.times[0] + STEP)) if (real and self.times) else DAY
                self.view.set_range(right - span, right)
        self._render()

    def wheelEvent(self, event):
        horizontal = event.pixelDelta().x() or event.angleDelta().x()
        if not horizontal:
            return super().wheelEvent(event)
        left, right = self.view.viewRange()[0]
        self.view.translateBy(x=horizontal * (right - left) / max(1, self.width()))
        event.accept()

    def _hover(self, event):
        if not self.times:
            self.crosshair.hide()
            return
        stamp = self.view.mapSceneToView(event[0]).x()
        next_index = min(bisect_left(self.times, stamp), len(self.times) - 1)
        prev_index = max(0, next_index - 1)
        index = min((prev_index, next_index), key=lambda i: abs(self.times[i] - stamp))
        if abs(stamp - self.times[index]) > STEP:
            self.crosshair.hide()
            return
        self.crosshair.set(self.points[index]["time"])

    def _check_older(self):
        if self.can_load and self.times and self.view.viewRange()[0][0] <= self.times[0] + STEP:
            self.older.emit()

    def _push_range(self):
        if self._loaded:
            left, right = self.view.viewRange()[0]
            self.page().runJavaScript(f"window.setTriggerRange && window.setTriggerRange({left!r}, {right!r})")

    def _render(self):
        if not self._loaded:
            return
        left, right = self.view.viewRange()[0]
        payload = {
            "points": self.points,
            "left": left,
            "right": right,
            "minLimit": self.view._min,
            "maxLimit": self.view._max,
            "more": self.can_load,
        }
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        self.page().runJavaScript(
            f"window.renderTriggerProgress && window.renderTriggerProgress({encoded}, {json.dumps(self._theme)})"
        )


class CtaTriggerMonitor(QtWidgets.QWidget):
    loaded = QtCore.Signal(object)
    summary_changed = QtCore.Signal(str)

    def __init__(self, cta):
        super().__init__()
        self.cta = cta
        self.strategy = ""
        self.symbol = ""
        self.supported = False
        self.active = False
        self.revision = 0
        self.busy = False
        self.has_loaded = False
        self._manual_load = False
        self.requested_at = 0
        self.latest = None
        self.requested_through = None
        self.hint = None
        self.before = None
        self.instance = None
        self.rows = {}
        self.retry = True
        self.scope = None
        self.setObjectName("ctaTriggerMonitor")

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        # Top Summary + Decision Pill + Controls
        top_row = QtWidgets.QHBoxLayout()
        top_row.setSpacing(14)

        left_col = QtWidgets.QVBoxLayout()
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(6)

        score_row = QtWidgets.QHBoxLayout()
        score_row.setContentsMargins(0, 0, 0, 0)
        score_row.setSpacing(14)
        self.summary = QtWidgets.QLabel("触发进度 —")
        self.summary.setObjectName("triggerSummary")
        score_row.addWidget(self.summary)
        self.symbol_badge = QtWidgets.QLabel()
        self.symbol_badge.setProperty("ctaCountBadge", True)
        self.symbol_badge.hide()
        score_row.addWidget(self.symbol_badge)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setObjectName("triggerGauge")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedWidth(160)
        self.progress_bar.hide()
        score_row.addWidget(self.progress_bar, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        score_row.addStretch(1)
        left_col.addLayout(score_row)

        self.updated = QtWidgets.QLabel("每 15 分钟决策 · 北京时间")
        self.updated.setObjectName("triggerUpdated")
        self.updated.setWordWrap(True)
        left_col.addWidget(self.updated)
        top_row.addLayout(left_col, 1)

        right_col = QtWidgets.QHBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(8)
        self.decision = QtWidgets.QLabel()
        self.decision.setObjectName("triggerDecision")
        self.decision.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.decision.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.decision.hide()
        right_col.addWidget(self.decision)

        self.latest_button = QtWidgets.QPushButton("回到最新")
        self.latest_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.latest_button.setEnabled(False)
        right_col.addWidget(self.latest_button)

        self.refresh_button = QtWidgets.QPushButton("刷新")
        self.refresh_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.refresh_button.clicked.connect(lambda _checked=False: self.load(force=True, manual=True))
        right_col.addWidget(self.refresh_button)
        top_row.addLayout(right_col, 0)
        layout.addLayout(top_row)

        # Chart vs Empty Stack
        self.chart_stack = QtWidgets.QStackedWidget()
        self.chart_stack.setMinimumHeight(260)
        self.plot = TriggerPlot()
        self.latest_button.clicked.connect(self.plot.show_latest)
        self.chart_stack.addWidget(self.plot)

        self.empty_page = QtWidgets.QWidget()
        empty = QtWidgets.QVBoxLayout(self.empty_page)
        empty.setContentsMargins(32, 32, 32, 32)
        empty.setSpacing(10)
        empty.addStretch(1)

        icon_frame = QtWidgets.QFrame()
        icon_frame.setObjectName("triggerEmptyIconBox")
        icon_frame.setFixedSize(44, 44)
        ic_lay = QtWidgets.QHBoxLayout(icon_frame)
        ic_lay.setContentsMargins(0, 0, 0, 0)
        self._empty_icon = QtWidgets.QLabel()
        self._empty_icon.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        ic_lay.addWidget(self._empty_icon)
        empty.addWidget(icon_frame, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)

        self.empty_title = QtWidgets.QLabel("暂无触发记录")
        self.empty_title.setObjectName("triggerEmptyTitle")
        self.empty_title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(self.empty_title)

        self.empty_description = QtWidgets.QLabel()
        self.empty_description.setObjectName("triggerEmptyDescription")
        self.empty_description.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.empty_description.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.empty_description.setWordWrap(True)
        self.empty_description.setMinimumSize(360, 40)
        self.empty_description.setMaximumWidth(560)
        self.empty_description.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(self.empty_description, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)

        self.retry_button = QtWidgets.QPushButton("重新读取")
        self.retry_button.setAccessibleName("重新读取触发进度")
        self.retry_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.retry_button.clicked.connect(lambda: self.load(force=True))
        empty.addWidget(self.retry_button, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch(1)
        self.chart_stack.addWidget(self.empty_page)
        layout.addWidget(self.chart_stack, 1)

        from .loading_skeleton import LoadingSkeleton

        self.loading_cover = LoadingSkeleton("chart", self.chart_stack)
        self.status = QtWidgets.QLabel()
        self.status.setObjectName("triggerStatus")
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.plot.older.connect(self._load_older)
        self.loaded.connect(self._accept)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(15_000)
        self.timer.timeout.connect(self.load)
        theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
        if theme:
            theme.changed.connect(self.apply_chart_theme)
        self.apply_chart_theme()
        self._show_empty("暂无触发记录", "选择支持触发进度的策略", retry=False)

    def apply_chart_theme(self, *_):
        if not hasattr(self, "status"):
            return
        t = cta_tokens()
        c = {k: "rgb(%d,%d,%d)" % QtGui.QColor(v).getRgb()[:3] for k, v in t.items() if k != "light"}
        self.setStyleSheet(f"""
            QWidget#ctaTriggerMonitor {{ background:{c['panel']}; }}
            QLabel#triggerSummary {{
                color:{c['text']};
                font-size:22px;
                font-weight:600;
                font-family:'{NUMERIC_FONT}', Consolas, monospace;
            }}
            QLabel#triggerDecision {{
                color:{c['text2']};
                font-size:12px;
                font-weight:500;
                font-family:'{NUMERIC_FONT}', Consolas, monospace;
                background:transparent;
                border:0;
                padding:0 8px;
            }}
            QLabel#triggerUpdated, QLabel#triggerStatus {{
                color:{c['muted']};
                font-size:12px;
            }}
            QLabel#triggerStatus[failed="true"] {{ color:{c['warning']}; }}
            QFrame#triggerEmptyIconBox {{
                background:{c['surface_soft']};
                border:1px solid {c['stroke']};
                border-radius:10px;
            }}
            QLabel#triggerEmptyTitle {{
                color:{c['text']};
                font-size:15px;
                font-weight:600;
            }}
            QLabel#triggerEmptyDescription {{
                color:{c['muted']};
                font-size:12px;
            }}
            QWidget#ctaTriggerMonitor QPushButton {{
                min-height:30px;
                padding:0 12px;
                border-radius:7px;
                font-size:12px;
                font-weight:600;
                background:{c['surface']};
                border:1px solid {c['stroke']};
                color:{c['text2']};
            }}
            QWidget#ctaTriggerMonitor QPushButton:hover {{
                background:{c['surface_hover']};
                border-color:{c['stroke_strong']};
                color:{c['text']};
            }}
            QWidget#ctaTriggerMonitor QPushButton:disabled {{
                color:{c['subtle']};
                background:{c['surface_soft']};
                border-color:{c['stroke_soft']};
            }}
        """)
        self.refresh_button.setIcon(cta_icon("refresh", t["text2"], 13))
        self._empty_icon.setPixmap(cta_icon("activity", t["muted"], 20).pixmap(20, 20))
        self.plot.restyle()

    def _show_empty(self, title, description, *, retry):
        self.empty_title.setText(title)
        self.empty_description.setText(description)
        self.retry_button.setVisible(retry)
        self.retry_button.setEnabled(not self.busy)
        self.chart_stack.setCurrentWidget(self.empty_page)

    def set_strategy(self, name, class_name, runtime_state, symbol=None):
        symbol = normalized_strategy_symbol(symbol)
        self.symbol_badge.setText(symbol)
        self.symbol_badge.setVisible(bool(symbol))
        supported = class_name in {V13, V14} and hasattr(self.cta, "load_trigger_progress")
        try:
            self.hint = datetime.fromisoformat(json.loads(runtime_state)["last_when"]).timestamp() if runtime_state else None
        except (ValueError, TypeError, KeyError):
            self.hint = None
        session = getattr(self.cta, "session", None)
        snapshot = session.snapshot if session is not None else {}
        account = snapshot.get("real_account", {}).get("account_id") if getattr(self.cta, "builtin_only", False) else snapshot.get('account_id','SIM')
        scope = (snapshot.get("server_id"), snapshot.get("engine_epoch"), account,
                 None if getattr(self.cta,'builtin_only',False) else snapshot.get('paper_epoch'))
        if (self.strategy, self.symbol, self.supported, self.scope) == (name, symbol, supported, scope):
            return
        self.strategy, self.symbol, self.supported, self.scope = name, symbol, supported, scope
        self.revision += 1
        self.has_loaded = False
        self.rows.clear()
        self.instance = self.latest = self.before = self.requested_through = None
        self.requested_at = 0
        self.plot.set_points([], None)
        self.latest_button.setEnabled(False)
        self.decision.clear()
        self.decision.hide()
        self.progress_bar.setValue(0)
        self.progress_bar.hide()
        self.updated.setText("每 15 分钟决策 · 北京时间")
        self._summary("")
        self.status.clear()
        self._show_empty("暂无触发记录" if supported else "此策略未提供触发进度",
                         "等待首个已完成决策" if supported else "可在运行概览中查看策略状态", retry=False)
        self.refresh_button.setEnabled(supported and not self.busy)
        self.load(force=True)

    def set_active(self, active):
        self.active = active
        if active:
            self.timer.start()
            self.load(force=True)
            if not self.supported and not getattr(self.cta, "builtin_only", False) and hasattr(self.cta, "load_trigger_progress"):
                session = getattr(self.cta, "session", None)
                candidates = session.snapshot.get("strategies", ()) if session is not None else ()
                names = [row["name"] for row in candidates if row.get("className") in {V13, V14}
                         and row.get("variables", {}).get("runtime_state")]
                if names:
                    Thread(target=self._warm_history, args=(names,), daemon=True,
                           name="cta-trigger-workbench-warmup").start()
        else:
            self.timer.stop()

    def _warm_history(self, names):
        for name in names:
            try:
                self.cta.load_trigger_progress(name)
            except (HTTPError, OSError, RuntimeError, ValueError):
                logger.debug("CTA signal history warm-up failed", exc_info=True)

    def _summary(self, label):
        self.summary.setText(f"触发进度 {label or '—'}")
        self.summary_changed.emit(label)

    def _load_older(self):
        if self.before is not None:
            self.load(before=self.before)

    def load(self, *, force=False, before=None, manual=False):
        if self.busy or not self.active or not self.supported:
            return
        if before is None and not force:
            if not self.retry and self.hint == self.requested_through:
                return
            if time.monotonic() - self.requested_at < 10:
                return
        initial = not self.has_loaded and not self.rows
        interactive = bool(manual or before is not None or initial)
        self.busy = True
        self._manual_load = interactive
        if interactive:
            self.refresh_button.setEnabled(False)
            self.retry_button.setEnabled(False)
            message = "正在读取更早记录…" if before is not None else "正在补算至最新决策点…"
            self.status.setText(message if not initial else "")
        self.loading_cover.set_loading(initial)
        revision, name, hint = self.revision, self.strategy, self.hint

        def work():
            try:
                result = self.cta.load_trigger_progress(name, before)
                response = (revision, before, hint, result, "")
            except (HTTPError, OSError, RuntimeError, ValueError) as exc:
                response = (revision, before, hint, None, str(exc))
            try:
                self.loaded.emit(response)
            except RuntimeError:
                pass

        if before is None:
            self.requested_at = time.monotonic()
        Thread(target=work, daemon=True, name="cta-trigger-progress").start()

    def _accept(self, payload):
        revision, before, hint, result, error = payload
        self.busy = False
        self._manual_load = False
        self.loading_cover.set_loading(False)
        self.refresh_button.setEnabled(self.supported)
        self.retry_button.setEnabled(self.supported)
        if revision != self.revision:
            self.load(force=True)
            return
        if result is None:
            self.retry = True
            if self.rows:
                self.status.setProperty("failed", True)
                self.status.setText(f"更新失败，已保留上次记录 · {error}")
            else:
                self._show_empty("触发进度暂不可用", error or "连接暂不可用，请稍后重试", retry=True)
                self.status.clear()
            self.apply_chart_theme()
            return
        self.has_loaded = True
        scope = result.get("instance")
        reset = scope != self.instance
        if reset:
            self.instance = scope
            self.rows.clear()
        self.rows.update((point["time"], point) for point in result["points"])
        if before is not None or reset or len(self.rows) == len(result["points"]):
            self.before = result.get("before")
        self.latest = result.get("latest_decision")
        rows = [self.rows[stamp] for stamp in sorted(self.rows)]
        self.plot.set_points(rows, self.latest, reset=reset, more=self.before is not None)
        self.latest_button.setEnabled(bool(rows))
        self.status.setProperty("failed", False)
        if rows:
            self.chart_stack.setCurrentWidget(self.plot)
            point = rows[-1]
            score = max(0.0, min(100.0, float(point["score"])))
            cooldown = point.get("cooldown")
            self._summary("冷却中" if cooldown else percent(score))
            self.progress_bar.setValue(int(round(score * 10)))
            self.progress_bar.setProperty("triggerHot", score >= 80)
            self.progress_bar.style().unpolish(self.progress_bar)
            self.progress_bar.style().polish(self.progress_bar)
            self.progress_bar.setVisible(not cooldown)
            if not self.symbol and (symbol := normalized_strategy_symbol(point.get("symbol"))):
                self.symbol_badge.setText(symbol)
                self.symbol_badge.show()
            self.updated.setText(f"最近决策 {local_time(point['time'])} · 每 15 分钟 · 北京时间")
            self.decision.setText(f"{point['trade'] or point['action']}  ·  {format_price(point['price'])} USDT")
            if cooldown:
                self.updated.setText(
                    f"预计剩余 {cooldown_duration(cooldown)} · "
                    f"预计可评估开仓 {local_time(cooldown['eligible_at'])}（北京时间）\n"
                    f"按最近决策 {local_time(point['time'])} 估算 · 每 15 分钟更新")
                self.decision.setText(f"主仓冷却  ·  {format_price(point['price'])} USDT")
            self.decision.show()
        else:
            self._summary("")
            self.decision.clear()
            self.decision.hide()
            self.progress_bar.setValue(0)
            self.progress_bar.hide()
            self.updated.setText("每 15 分钟决策 · 北京时间")
            self._show_empty("等待首个已完成决策", result["message"] or "暂无可读取的触发记录", retry=False)
        if before is None:
            self.requested_through = hint
            self.retry = result["status"] == "waiting"
        status = result["message"]
        if rows:
            suffix = " · 向较早时间拖动可加载更多" if self.before is not None else ""
            source = "每 15 分钟实盘决策" if result.get("source") == "real" else "每 15 分钟归档复算"
            details = f"末点 {local_time(rows[-1]['time'])} · 北京时间 · {source}{suffix}"
            status = f"{details} · {status}" if status else details
        self.status.setText(status if rows else "")
