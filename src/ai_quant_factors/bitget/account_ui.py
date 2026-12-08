from __future__ import annotations

import csv
import time
from datetime import timedelta
from math import isfinite

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

from .account_performance_chart import AccountPerformanceChart
from .account_analysis_data import daily_settled_pnl, equity_drawdowns as equity_drawdowns, project_daily
from .account_pnl_calendar import AccountPnlCalendar
from .appearance import NUMERIC_FONT, colors
from .branding import window_title
from .loading_skeleton import AccountAnalysisSkeleton
from .paper_account import RESULT_EVENT
from .paper_ledger import account_time
from .real_accounting import format_amount
from .secondary_theme import AccountPill, account_pill_label, apply_secondary_style, identify, numeric_item


def daily_rows(snapshot, start, end):
    return [(day, row) for day, row in sorted(snapshot["daily"].items())
            if start <= day <= end]


def update_metrics(target, values):
    if isinstance(values, dict):
        target.update((key, value) for key, value in values.items()
                      if isinstance(value, (int, float)) and isfinite(value))


def account_value(value, spec="", suffix=""):
    return "—" if value is None else format(value, spec) + suffix


def format_metric(value, *, max_places=4, signed=False):
    if value is None:
        return "—"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not isfinite(num):
        return "—"
    rounded = round(num, max_places)
    if rounded == 0:
        rounded = 0.0
    text = f"{abs(rounded):,.{max_places}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    sign = "+" if (signed and rounded > 0) else ("-" if rounded < 0 else "")
    return sign + text


def export_daily(path, rows, *, real=False):
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["日期 (UTC+8)", "已实现盈亏 USDT", "手续费 USDT",
                         ("已结算权益变动" if real else "净已实现盈亏") + " USDT",
                         "成交笔数", "成交额 USDT", "账户权益 USDT",
                         ("累计净盈亏" if real else "累计总盈亏") + " USDT", "记录时间", "资金费 USDT"])
        for day, row in rows:
            settled = daily_settled_pnl(row, real=real)
            writer.writerow([day, row.get("realized"), row.get("fees"), settled,
                             row.get("trades"), row.get("turnover"), row.get("equity"), row.get("profit"),
                             row.get("sample_time"), row.get("funding_fee", 0.)])


class PaperSettingsWidget(QtWidgets.QWidget):
    result_signal = QtCore.Signal(object)

    def __init__(self, main_engine, event_engine):
        super().__init__()
        self.service = main_engine.paper_account_service
        self.setWindowTitle("模拟账户设置")
        self.resize(520, 380)
        apply_secondary_style(self)
        layout = QtWidgets.QVBoxLayout(self)
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(10)
        title = QtWidgets.QLabel("模拟账户设置")
        title.setProperty("secondaryHeading", True)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        head.addWidget(title)
        head.addWidget(AccountPill(main_engine=main_engine))
        head.addStretch()
        layout.addLayout(head)
        form = QtWidgets.QFormLayout()
        self.balance = QtWidgets.QDoubleSpinBox()
        self.balance.setRange(0.01, 1e12)
        self.balance.setDecimals(2)
        self.balance.setSuffix(" USDT")
        self.fee = QtWidgets.QDoubleSpinBox()
        self.fee.setRange(0, 100)
        self.fee.setDecimals(4)
        self.fee.setSuffix(" %")
        self.slippage = QtWidgets.QSpinBox()
        self.slippage.setRange(0, 10000)
        self.slippage.setSuffix(" 跳")
        self.interval = QtWidgets.QSpinBox()
        self.interval.setRange(1, 60)
        self.interval.setSuffix(" 秒")
        funds = QtWidgets.QWidget()
        funds_form = QtWidgets.QFormLayout(funds)
        funds_form.setContentsMargins(0, 0, 0, 0)
        funds_form.addRow("目标余额", self.balance)
        layout.addWidget(funds)
        matching = QtWidgets.QWidget()
        matching.setLayout(form)
        form.setContentsMargins(0, 0, 0, 0)
        self.balance.setToolTip("调整记为入金或出金；重置时作为新账户的起始资金")
        form.addRow("手续费（单边）", self.fee)
        form.addRow("市价 / 条件单滑点", self.slippage)
        form.addRow("持仓盈亏刷新间隔", self.interval)
        layout.addWidget(matching)
        self.fee.setToolTip("仅对保存之后的新成交生效")
        self.slippage.setToolTip("单位为合约最小价格变动；限价单按盘口触价撮合")
        self.balance.setToolTip("余额调整记为入金或出金，不改变历史盈亏；重置时作为起始资金")
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QtWidgets.QHBoxLayout()
        self.save = identify(QtWidgets.QPushButton("保存变更"), "paperSettingsSave")
        self.save.setToolTip("修改前请先停止策略、平仓并撤销委托")
        self.save.setProperty("secondaryRole", "primary")
        self.reset = identify(QtWidgets.QPushButton("归档并重置账户…"), "paperSettingsReset")
        self.reset.setProperty("secondaryRole", "danger")
        self.save.clicked.connect(lambda: self.submit(False))
        self.reset.clicked.connect(lambda: self.submit(True))
        actions.addWidget(self.reset)
        actions.addStretch()
        cancel = QtWidgets.QPushButton("关闭")
        cancel.clicked.connect(self.close)
        actions.addWidget(cancel)
        actions.addWidget(self.save)
        layout.addLayout(actions)
        self.result_signal.connect(self.on_result)
        self._result_handler = lambda event: self.result_signal.emit(event.data)
        event_engine.register(RESULT_EVENT, self._result_handler)
        self.reload()

    def reload(self):
        scope=getattr(self.service.ledger,'analysis_scope',None)
        self._loaded_account_scope=scope() if scope else None
        self.balance.setValue(self.service.ledger.account(0).balance)
        self.fee.setValue(self.service.ledger.fee_rate*100)
        self.slippage.setValue(self.service.paper.trade_slippage)
        self.interval.setValue(self.service.paper.timer_interval)

    def showEvent(self, event):
        if not self.service.busy:
            self.reload()
        super().showEvent(event)

    def submit(self, reset):
        scope=getattr(self.service.ledger,'analysis_scope',None)
        if scope and scope()!=self._loaded_account_scope:
            self.reload()
            self.status.setText('模拟账户已切换，已载入新账户设置；请核对后再保存')
            return
        if reset:
            answer = QtWidgets.QMessageBox.warning(
                self, "归档并重置模拟账户",
                "将归档当前账户盈亏历史，并以输入的余额重新开始统计。\n"
                "原始委托和成交监控保留；不会操作 Bitget 账户。是否继续？",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No)
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        try:
            if scope and scope()!=self._loaded_account_scope:
                self.reload()
                self.status.setText('模拟账户已切换，请核对新账户设置后再保存')
                return
            self.service.request({"balance": self.balance.value(), "fee_rate": self.fee.value()/100,
                                  "slippage": self.slippage.value(), "interval": self.interval.value(),
                                  "reset": reset})
            self.save.setEnabled(False)
            self.reset.setEnabled(False)
            self.status.setText("正在检查账户并保存…")
        except Exception as exc:
            self.status.setText(str(exc))

    def on_result(self, result):
        self.save.setEnabled(True)
        self.reset.setEnabled(True)
        self.status.setText(result["message"])
        if result["ok"]:
            self.reload()


def _pencil_icon(stroke: str, size: int = 15) -> QtGui.QIcon:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{stroke}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="m15 5 4 4"/>'
        '<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/>'
        "</svg>"
    ).encode("utf-8")
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg))
    px = size * 2
    pixmap = QtGui.QPixmap(px, px)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    renderer.render(painter, QtCore.QRectF(0, 0, size, size))
    painter.end()
    return QtGui.QIcon(pixmap)


class AccountAnalysisWidget(QtWidgets.QWidget):
    environment = "PAPER"

    def __init__(self, main_engine, event_engine, parent=None):
        super().__init__(parent, QtCore.Qt.WindowType.Window)
        self.real = self.environment == "REAL"
        self._chart_theme_ready = False
        self.main_engine = main_engine
        if not self.real:
            self.ledger = main_engine.paper_account_service.ledger
        self.setWindowTitle(window_title(f"账户分析 · {account_pill_label(main_engine, real=self.real)}"))
        self.resize(1320, 820)
        apply_secondary_style(self)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        board = QtWidgets.QFrame()
        board.setProperty("secondaryBoard", True)
        frame = QtWidgets.QVBoxLayout()
        frame.setContentsMargins(12, 12, 12, 12)
        frame.addWidget(board)
        outer.addLayout(frame, 1)
        layout = QtWidgets.QVBoxLayout(board)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        heading = QtWidgets.QHBoxLayout()
        heading.setSpacing(10)
        title = QtWidgets.QLabel("账户分析")
        title.setProperty("secondaryHeading", True)
        heading.addWidget(title)
        self.route_pill = AccountPill(main_engine=main_engine, real=self.real)
        self.route = self.route_pill.label
        heading.addWidget(self.route_pill)
        heading.addStretch()
        self._edit_account_btn = None
        if not self.real:
            settings = identify(QtWidgets.QToolButton(), "accountOpenSettings", "编辑账户")
            settings.setToolTip("编辑账户")
            settings.setFixedSize(32, 32)
            settings.setIconSize(QtCore.QSize(15, 15))
            settings.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            settings.setIcon(_pencil_icon(colors()["secondary"]))
            settings.clicked.connect(self.open_settings)
            heading.addWidget(settings)
            self._edit_account_btn = settings
            theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
            if theme is not None:
                def _refresh_edit_icon(*_, btn=settings):
                    try:
                        btn.setIcon(_pencil_icon(colors()["secondary"]))
                    except RuntimeError:
                        pass
                theme.changed.connect(_refresh_edit_icon)
                self.destroyed.connect(lambda *_: self._disconnect_edit_icon(theme, _refresh_edit_icon))
        layout.addLayout(heading)
        self.notice = QtWidgets.QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)

        headline = QtWidgets.QHBoxLayout()
        headline.setSpacing(16)
        secondary = QtWidgets.QHBoxLayout()
        secondary.setSpacing(16)
        self.cards, self.card_fonts = {}, {}
        fields = (
            ("equity", "总权益 · USDT"), ("pnl", "累计净盈亏 · USDT"),
            ("return_percent", "累计收益率"),
            ("cash_balance", "现金余额 · USDT" if self.real else "现金余额"),
            ("realized", "持仓已实现净损益" if self.real else "已实现 · 未扣费"),
            ("unrealized", "浮动盈亏 · USDT" if self.real else "浮动盈亏"),
            ("fees", "持仓手续费" if self.real else "手续费"),
            ("funding_fee", "持仓累计资金费" if self.real else "累计资金费"),
        )
        if not self.real:
            fields += (("net_funding", "净资金调整"),)
        for index, (key, label) in enumerate(fields):
            main = index < 3
            column = QtWidgets.QVBoxLayout()
            column.setSpacing(3)
            caption = QtWidgets.QLabel(label)
            caption.setProperty("secondaryMuted", True)
            caption.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
            column.addWidget(caption)
            value = identify(QtWidgets.QLabel("—"), "accountMetric_" + key, label)
            value.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
            if self.real and key in ("realized", "fees", "funding_fee"):
                caption.setToolTip("与首页一致，汇总当前 USDT 永续持仓。")
                value.setToolTip(caption.toolTip())
            self.card_fonts[key] = f"font-family:'{NUMERIC_FONT}'; font-size:{24 if main else 14}px; font-weight:600;"
            value.setStyleSheet(self.card_fonts[key])
            self.cards[key] = value
            column.addWidget(value)
            target = headline if main else secondary
            if index in (1, 2):
                separator = QtWidgets.QFrame()
                separator.setProperty("secondaryMetricDivider", True)
                separator.setFixedWidth(1)
                target.addWidget(separator)
            target.addLayout(column, 1)
        self.period = identify(QtWidgets.QComboBox(), "accountRange", "账户统计日期范围")
        for label, days in (("近7天", 7), ("近30天", 30), ("近90天", 90), ("全部记录", 0)):
            self.period.addItem(label, days)
        self.period.setCurrentIndex(1)
        headline.addWidget(self.period)
        export = identify(QtWidgets.QPushButton("导出"), "accountExportDaily", "导出区间日报 CSV")
        export.clicked.connect(self.export)
        headline.addWidget(export)
        layout.addLayout(headline)
        layout.addLayout(secondary)

        tabs = self.tabs = QtWidgets.QTabBar()
        tabs.setExpanding(False)
        for label in ("盈亏曲线", "日历", "成交"):
            tabs.addTab(label)
        layout.addWidget(tabs)
        split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        overview = QtWidgets.QWidget()
        overview_layout = QtWidgets.QVBoxLayout(overview)
        overview_layout.setContentsMargins(0, 0, 8, 0)
        self.curve = AccountPerformanceChart()
        overview_layout.addWidget(self.curve, 3)
        self.table = QtWidgets.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["日期 UTC+8", "已结算权益变动" if self.real else "净已实现盈亏",
                                              "手续费", "成交笔数", "账户权益",
                                              "累计权益变动" if self.real else "累计总盈亏", "资金费"])
        self.fills = QtWidgets.QTableWidget(0, 7)
        self.fills.setHorizontalHeaderLabels(["成交时间 UTC+8", "合约", "买卖" if self.real else "方向",
                                              "价格", "数量", "平仓毛盈亏", "手续费"])
        tables = QtWidgets.QStackedWidget()
        tables.addWidget(self.fills)
        tables.addWidget(self.table)
        overview_layout.addWidget(tables, 2)
        split.addWidget(overview)

        self.calendar = identify(AccountPnlCalendar(), "pnlMonthGrid", "盈亏日历")
        split.addWidget(self.calendar)
        split.setStretchFactor(0, 7)
        split.setStretchFactor(1, 3)
        split.setSizes([910, 370])
        layout.addWidget(split, 1)

        def select_panel(index):
            self.curve.setVisible(index == 0)
            self.calendar.setVisible(index != 2)
            tables.setCurrentIndex(1 if index == 1 else 0)
        tabs.currentChanged.connect(select_panel)
        for table in (self.table, self.fills):
            table.setShowGrid(False)
            table.verticalHeader().hide()
            table.verticalHeader().setDefaultSectionSize(31)
            table.setAlternatingRowColors(True)
            table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
            table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.period.currentIndexChanged.connect(lambda _: self.refresh(poll=False))
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self._history_signature = None
        self._fills_signature = None
        self._paper_scope = None
        self._paper_epoch = None
        self._paper_poll_at = 0
        self._paper_snapshot = {"daily": {}, "fills": []}
        self._paper_summary = {}
        self._paper_pending = False
        self._chart_theme_ready = True
        self._curve_rendered = False
        self._calendar_rendered = False
        self._initial_ready = False
        self._reveal_timer = QtCore.QTimer(self)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.timeout.connect(self._finish_initial_loading)
        self._fallback_timer = QtCore.QTimer(self)
        self._fallback_timer.setSingleShot(True)
        self._fallback_timer.timeout.connect(self._finish_initial_loading)
        curve_sig = getattr(self.curve, "rendered", None)
        if curve_sig is not None:
            curve_sig.connect(self._on_curve_rendered)
        else:
            self._curve_rendered = True
        cal_sig = getattr(self.calendar, "rendered", None)
        if cal_sig is not None:
            cal_sig.connect(self._on_calendar_rendered)
        else:
            self._calendar_rendered = True
        self.loading_overlay = AccountAnalysisSkeleton(self, real=self.real)
        self.apply_chart_theme()
        self.refresh()

    def _on_curve_rendered(self):
        self._curve_rendered = True
        self._maybe_finish_initial_loading()

    def _on_calendar_rendered(self):
        self._calendar_rendered = True
        self._maybe_finish_initial_loading()

    def _maybe_finish_initial_loading(self):
        if self._initial_ready:
            return
        if self._curve_rendered and self._calendar_rendered and not self._reveal_timer.isActive():
            self._reveal_timer.start(130)

    def _finish_initial_loading(self):
        if self._initial_ready:
            return
        self._initial_ready = True
        self._reveal_timer.stop()
        self._fallback_timer.stop()
        self.loading_overlay.finish()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initial_ready:
            self.loading_overlay.setGeometry(self.rect())
            self.loading_overlay.show()
            self.loading_overlay.raise_()
            if not self._fallback_timer.isActive():
                self._fallback_timer.start(1800)
        self.refresh()
        self.timer.start(2000)

    def hideEvent(self, event):
        self.timer.stop()
        self._reveal_timer.stop()
        self._fallback_timer.stop()
        super().hideEvent(event)

    def apply_chart_theme(self):
        if not getattr(self, "_chart_theme_ready", False):
            return
        self.curve.apply_chart_theme()
        self.calendar.apply_chart_theme()

    def _disconnect_edit_icon(self, theme, slot):
        try:
            theme.changed.disconnect(slot)
        except (RuntimeError, TypeError):
            pass

    def open_settings(self):
        if not hasattr(self, "settings_window"):
            self.settings_window = PaperSettingsWidget(self.main_engine, self.main_engine.event_engine)
        self.settings_window.show()
        self.settings_window.raise_()

    def date_range(self, snapshot):
        today = account_time().date()
        days = self.period.currentData()
        end = today.isoformat()
        if days:
            return (today - timedelta(days=days - 1)).isoformat(), end
        dates = [*snapshot["daily"], *(fill["time"][:10] for fill in snapshot["fills"])]
        baseline = snapshot.get("curve_baseline")
        if self.real and baseline:
            dates.append(baseline["date"])
        return min(dates, default=end), end

    def _sync_paper_scope(self):
        scope = self.ledger.analysis_scope()
        session=getattr(self.ledger,'session',None)
        if session:
            self.setWindowTitle(window_title('账户分析 · '+session.snapshot.get('account_name','模拟账户')))
        if scope != self._paper_scope:
            self._paper_scope = scope
            self._paper_epoch = None
            self._paper_poll_at = 0
            self._paper_snapshot = {"daily": {}, "fills": []}
            self._paper_summary.clear()
            self._paper_pending = True

    def read_account(self, *, poll=True):
        remote_read = getattr(self.ledger, "read_analysis", None)
        if remote_read:
            self._sync_paper_scope()
        if poll and (not remote_read or time.monotonic() >= self._paper_poll_at):
            try:
                if remote_read:
                    snapshot, summary = remote_read()
                    self._paper_scope = self.ledger.analysis_scope()
                else:
                    with self.ledger.lock:
                        snapshot, summary = self.ledger.snapshot(), self.ledger.summary()
                self._accept_paper_snapshot(snapshot, summary)
            except (KeyError, OSError, RuntimeError, ValueError):
                if remote_read:
                    self._sync_paper_scope()
                self._paper_pending = True
            finally:
                self._paper_poll_at = time.monotonic() + 6

        snapshot = self._paper_snapshot
        self.route.setText(account_pill_label(self.main_engine, real=False))
        error = self.main_engine.paper_account_service.accounting_error
        notice = "账户入账异常，以下为最后成功记录，新模拟委托已闭锁：" + error if error else ""
        if self._paper_pending:
            notice = ("账户数据待更新。显示上次有效记录。" if self._paper_summary or snapshot["daily"]
                      or snapshot["fills"] else "等待账户数据同步。") + notice
        started = snapshot.get("history_started_at", "—")
        detail = ("统计起点：" + started[:19].replace("T", " ") +
                  "。旧版累计盈亏保留；升级前每日明细不可追溯。收益率 = 累计总盈亏 /（起始资金 + 累计入金）。")
        return snapshot, self._paper_summary, notice, detail

    def _accept_paper_snapshot(self, snapshot, summary):
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        epoch = snapshot.get("history_started_at")
        if epoch and epoch != self._paper_epoch:
            self._paper_epoch = epoch
            self._paper_snapshot = {"daily": {}, "fills": []}
            self._paper_summary.clear()
        sections = {"daily": dict, "fills": list}
        self._paper_pending = (
            any(not isinstance(snapshot.get(key), shape) for key, shape in sections.items())
            or not isinstance(summary, dict)
            or any(not isinstance(summary.get(key), (int, float)) or not isfinite(summary[key])
                   for key in self._paper_summary)
        )
        for key, shape in sections.items():
            if isinstance(snapshot.get(key), shape):
                self._paper_snapshot[key] = snapshot[key]
        for key in ("history_started_at", "initial_balance"):
            if snapshot.get(key) is not None:
                self._paper_snapshot[key] = snapshot[key]
        update_metrics(self._paper_summary, summary)

    def refresh(self, *unused, poll=True):
        snapshot, summary, notice, detail = self.read_account(poll=poll)
        for key, label in self.cards.items():
            value = summary.get(key)
            if value is None:
                label.setText('—')
                continue
            signed = key in ("pnl", "realized", "unrealized", "fees", "return_percent", "funding_fee")
            rendered = format_metric(value, max_places=4, signed=signed)
            label.setText(rendered + ("%" if key == "return_percent" else ""))
            if key in ("pnl", "realized", "unrealized", "return_percent"):
                label.setStyleSheet(self.card_fonts[key] + "color:" +
                                   colors()["up" if value >= 0 else "down"])
        self.notice.setText(notice)
        self.notice.setVisible(bool(notice))
        if not self.real:
            self.notice.setStyleSheet("color:#EB8794;")
        self.cards["return_percent"].setToolTip(detail)
        self.cards["pnl" if self.real else "equity"].setToolTip(detail)
        start, end = self.date_range(snapshot)
        fills = [fill for fill in snapshot["fills"] if start <= fill["time"][:10] <= end]
        signature = (snapshot["daily"], snapshot.get("initial_balance"), snapshot.get("curve_baseline"), start, end)
        if signature != self._history_signature:
            self._history_signature = signature
            projected, calendar = project_daily(
                snapshot["daily"], snapshot.get("initial_balance"), real=self.real,
            )
            rows = daily_rows({"daily": projected}, start, end)
            if self.real:
                points = [(day, row["equity"], row["drawdown_percent"], row["daily_account_pnl"],
                           row.get("cumulative_return_percent"), row.get("external_cash_flow"),
                           {**{key: row.get(key) for key in ("curve_return_percent", "curve_drawdown_percent",
                                                             "curve_status", "curve_source_date")},
                            "cumulative_pnl": row.get("profit")})
                          for day, row in rows
                          if row["equity"] is not None and isfinite(row["equity"])]
                baseline = snapshot.get("curve_baseline")
                if (baseline and start <= baseline["date"] <= end
                        and not any(point[0] == baseline["date"] for point in points)):
                    # User supplied capital anchor; no synthetic daily profit or intervening equity.
                    points.insert(0, (baseline["date"], baseline["equity"], 0., None, 0., 0.))
                self.curve.set_samples(points, options={"supportsReturnMode": True, "defaultMode": "return"})
            else:
                points = [(day, row["equity"], row["drawdown_percent"], row["daily_account_pnl"],
                           None, None, {"cumulative_pnl": row.get("profit"),
                                        "settled_pnl": row.get("daily_settled_change")})
                          for day, row in rows
                          if row["equity"] is not None and isfinite(row["equity"])]
                self.curve.set_samples(points)
            self.table.setRowCount(len(rows))
            for i, (day, row) in enumerate(reversed(rows)):
                settled = row["daily_settled_change"]
                values = [day, format_metric(settled, max_places=4, signed=True),
                          format_metric(row.get("fees"), max_places=4), account_value(row.get("trades")),
                          format_metric(row.get("equity"), max_places=4), format_metric(row.get("profit"), max_places=4, signed=True),
                          format_metric(row.get("funding_fee"), max_places=4, signed=True)]
                for j, value in enumerate(values):
                    self.table.setItem(i,j,numeric_item(value) if j else QtWidgets.QTableWidgetItem(value))
            self.calendar.set_records([record for record in calendar if start <= record["date"] <= end],
                                      today=end, start=start, end=end)
        if fills != self._fills_signature:
            self._fills_signature = fills
            self.fills.setRowCount(len(fills))
            for i, fill in enumerate(reversed(fills)):
                for j, key in enumerate(("time", "symbol", "direction", "price", "volume", "realized", "fee")):
                    raw_val = fill.get(key)
                    raw = account_value(raw_val)
                    value = raw
                    if key == "time":
                        value = raw[:19].replace("T", " ")
                    elif key == "symbol":
                        value = raw.removeprefix("BITGET_USDT-FUTURES_").removesuffix(".GLOBAL")
                    elif key in ("price", "volume", "realized", "fee") and raw_val is not None:
                        value = format_metric(raw_val, max_places=4, signed=(key == "realized"))
                    item = numeric_item(value) if j >= 3 else QtWidgets.QTableWidgetItem(value)
                    if value != raw:
                        item.setToolTip(raw)
                    self.fills.setItem(i,j,item)

    def export(self):
        snapshot, _, _, _ = self.read_account(poll=False)
        start, end = self.date_range(snapshot)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出账户日报", f"{self.environment.lower()}-pnl-{start}-{end}.csv", "CSV (*.csv)")
        if path:
            try:
                latest, _, _, _ = self.read_account(poll=False)
                export_daily(path, daily_rows(latest, start, end), real=self.real)
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self, "导出失败", str(exc))


def install_paper_settings():
    """Replace the unsafe native clear-position dialog with protected account settings."""
    import vnpy_paperaccount.ui
    vnpy_paperaccount.ui.PaperManager = PaperSettingsWidget
