"""Modular, theme-reactive Qt components for the CTA strategy workbench."""
from __future__ import annotations

import json
import math
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from .cta_presentation import cta_icon, cta_numeric_font, cta_tokens
from .secondary_theme import identify
from .strategy_catalog import parameter_help


def repolish(widget: QtWidgets.QWidget) -> None:
    """Re-evaluate dynamic property QSS rules on a single widget."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def format_price(value) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    decimals = max(4, 3 - math.floor(math.log10(abs(value)))) if value else 4
    return f"{value:,.{decimals}f}".rstrip("0").rstrip(".")


def _format_bool(value: bool) -> str:
    return "是" if value else "否"


def _format_value(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return _format_bool(value)
    if isinstance(value, float):
        if value == 0:
            return "0"
        if abs(value) >= 1000:
            return f"{value:,.4f}".rstrip("0").rstrip(".")
        return f"{value:g}"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    text = str(value).strip()
    return text if text else "—"


# Friendly Chinese titles for common vn.py & Bitget CTA runtime variables
VARIABLE_LABELS: dict[str, str] = {
    'core1_qty': '第一主仓',
    'core2_qty': '第二主仓',
    'second_used': '本周期第二主仓已使用',
    'rejected_core2': '第二主仓未达下单门槛次数',
    "inited": "已初始化",
    "trading": "托管运行中",
    "pos": "策略净持仓",
    "target_pos": "目标持仓",
    "health_status": "策略健康度",
    "adapter_status": "适配器诊断",
    "management_status": "托管状态",
    "service_status": "托管服务状态",
    "last_reason": "最近决策原因",
    "last_action": "最近执行动作",
    "historical_bar_count": "历史 K 线数量",
    "history_ready": "历史预热就绪",
    "heartbeat_count": "实时 Tick 计数",
    "live_bar_count": "完整实时 K 线",
    "last_bar_time": "最后收盘 K 线",
    "last_bar_close": "最后收盘价",
    "reference_sma": "参考均值价",
    "deviation_bps": "收盘偏离 (bp)",
    "signal_evaluations": "信号评估次数",
    "entry_signal_count": "入场信号次数",
    "exit_signal_count": "退出信号次数",
    "order_count": "累计委托数量",
    "trade_count": "累计成交数量",
    "round_trips": "完整开平轮次",
    "data_gap_count": "行情断档次数",
    "last_tick_time": "最后行情时间",
    "last_trade_time": "最后成交时间",
    "capital_source": "资金来源",
    "bound_gateway_name": "绑定交易路由",
    "restart_blocked": "重启恢复闭锁",
    "execution_blocked": "委托执行闭锁",
    "opening_paused": "暂停开仓",
    "has_active_order": "存在活动委托",
    "recovery_required": "等待仓位核对",
    "runtime_state": "运行时内部状态",
    "test_run_count": "测试运行次数",
}


class EmptyStateWidget(QtWidgets.QWidget):
    """Centered icon + title + subtitle + optional CTA button."""

    def __init__(
        self,
        icon_name: str,
        title: str,
        subtitle: str = "",
        *,
        action_text: str | None = None,
        on_action: Callable[[], None] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(32, 36, 32, 36)
        layout.setSpacing(10)
        layout.addStretch(1)

        icon_box = QtWidgets.QFrame()
        icon_box.setProperty("ctaEmptyIcon", True)
        icon_box.setFixedSize(44, 44)
        icon_layout = QtWidgets.QHBoxLayout(icon_box)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        self._icon_label = QtWidgets.QLabel()
        self._icon_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        icon_layout.addWidget(self._icon_label)
        layout.addWidget(icon_box, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)

        self.title_label = QtWidgets.QLabel(title)
        self.title_label.setProperty("ctaEmptyTitle", True)
        self.title_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)

        self.subtitle_label = QtWidgets.QLabel(subtitle, self)
        self.subtitle_label.setProperty("ctaEmptySub", True)
        self.subtitle_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        layout.addWidget(self.subtitle_label)
        self.subtitle_label.setVisible(bool(subtitle))

        self.action_button: QtWidgets.QPushButton | None = None
        if action_text:
            btn = QtWidgets.QPushButton(action_text)
            btn.setProperty("ctaBtnVariant", "primary")
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            if on_action:
                btn.clicked.connect(on_action)
            layout.addSpacing(4)
            layout.addWidget(btn, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
            self.action_button = btn

        layout.addStretch(1)
        self.refresh_theme()

    def set_text(self, title: str, subtitle: str = "") -> None:
        self.title_label.setText(title)
        self.subtitle_label.setText(subtitle)
        self.subtitle_label.setVisible(bool(subtitle))

    def refresh_theme(self) -> None:
        t = cta_tokens()
        self._icon_label.setPixmap(cta_icon(self._icon_name, t["muted"], 20).pixmap(20, 20))


class MetricCard(QtWidgets.QFrame):
    """Structured KPI card focused on pure numbers, label, and contextual delta."""

    def __init__(
        self,
        title: str,
        value_label: QtWidgets.QLabel,
        icon_name: str,
        subtitle: str = "",
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self.value_label = value_label
        self.setProperty("ctaMetricCard", True)
        self.setMinimumHeight(96)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(4)

        self.title_label = QtWidgets.QLabel(title)
        self.title_label.setProperty("secondaryMuted", True)
        layout.addWidget(self.title_label)

        self.value_label.setProperty("secondaryValue", True)
        self.value_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.value_label)

        self.sub_label = QtWidgets.QLabel(subtitle or " ", self)
        self.sub_label.setProperty("ctaMetricSub", True)
        layout.addWidget(self.sub_label)
        self.sub_label.setVisible(bool(subtitle))

    def set_subtitle(self, text: str) -> None:
        self.sub_label.setText(text)
        self.sub_label.setVisible(bool(text))

    def set_tone(self, tone: str) -> None:
        if self.value_label.property("ctaTone") != tone:
            self.value_label.setProperty("ctaTone", tone)
            repolish(self.value_label)

    def set_highlight(self, highlighted: bool) -> None:
        if bool(self.property("ctaCardHighlight")) != highlighted:
            self.setProperty("ctaCardHighlight", highlighted)
            repolish(self)

    def refresh_theme(self) -> None:
        pass


class AlertBanner(QtWidgets.QFrame):
    """Contextual diagnostic banner — hidden when healthy, prominent on block/warning."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ctaAlertBanner")
        self._tone = "info"

        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(10)

        self._icon_label = QtWidgets.QLabel()
        self._icon_label.setFixedSize(16, 16)
        row.addWidget(self._icon_label, 0, QtCore.Qt.AlignmentFlag.AlignTop)

        text_col = QtWidgets.QHBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(8)
        self.title_label = identify(QtWidgets.QLabel(), "ctaAlertTitle")
        self.detail_label = identify(QtWidgets.QLabel(), "ctaAlertDetail")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        text_col.addWidget(self.title_label, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        text_col.addWidget(self.detail_label, 1)
        row.addLayout(text_col, 1)
        self.hide()

    def set_alert(self, tone: str | None, title: str = "", detail: str = "") -> None:
        if not tone:
            self.hide()
            return
        self._tone = tone
        self.setProperty("ctaAlertTone", tone)
        repolish(self)
        self.title_label.setText(title)
        self.detail_label.setText(detail)
        self.refresh_theme()
        self.show()

    def refresh_theme(self) -> None:
        t = cta_tokens()
        if self._tone == "blocked":
            icon, color = "alert", t["down"]
        elif self._tone == "warning":
            icon, color = "alert", t["warning"]
        else:
            icon, color = "info", t["info"]
        self._icon_label.setPixmap(cta_icon(icon, color, 16).pixmap(16, 16))


class StrategyParamView(QtWidgets.QWidget):
    """Structured Chinese-labeled parameter inspector replacing 1-row DataMonitor."""

    def __init__(
        self,
        data: dict,
        *,
        on_edit: Callable[[], None] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._data: dict = {}
        self._editable = False

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QtWidgets.QFrame()
        bar.setProperty("ctaSubToolbar", True)
        bar_row = QtWidgets.QHBoxLayout(bar)
        bar_row.setContentsMargins(16, 8, 16, 8)
        bar_row.setSpacing(8)

        self.search = QtWidgets.QLineEdit()
        self.search.setProperty("ctaInlineSearch", True)
        self.search.setPlaceholderText("筛选参数")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(220)
        self._search_action = self.search.addAction(
            cta_icon("search", cta_tokens()["muted"], 14),
            QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search.textChanged.connect(self._apply_filter)
        bar_row.addWidget(self.search)

        self.count_badge = QtWidgets.QLabel("共 0 项")
        self.count_badge.setProperty("ctaCountBadge", True)
        bar_row.addWidget(self.count_badge)
        bar_row.addStretch(1)

        self.edit_button = QtWidgets.QPushButton("编辑参数")
        self.edit_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        if on_edit:
            self.edit_button.clicked.connect(on_edit)
        else:
            self.edit_button.hide()
        bar_row.addWidget(self.edit_button)
        layout.addWidget(bar)

        self.stack = QtWidgets.QStackedWidget()
        self.table = identify(QtWidgets.QTableWidget(0, 4), "ctaParamTable", "策略参数")
        self.table.setHorizontalHeaderLabels(["参数名称", "内部字段", "当前值", "用途说明"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)

        self.empty = EmptyStateWidget("sliders", "暂无策略参数", "该策略实例未声明可配置参数。")
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        layout.addWidget(self.stack, 1)

        self.update_data(data)
        self.refresh_theme()

    def set_editable(self, editable: bool, tooltip: str = "") -> None:
        self._editable = editable
        self.edit_button.setEnabled(editable)
        self.edit_button.setToolTip(tooltip or ("修改该策略实例参数" if editable else "停止托管后才可编辑参数"))

    def update_data(self, data: dict) -> None:
        self._data = dict(data or {})
        t = cta_tokens()
        items = list(self._data.items())
        self.count_badge.setText(f"共 {len(items)} 项")
        self.stack.setCurrentWidget(self.table if items else self.empty)
        self.table.setRowCount(len(items))

        mono = cta_numeric_font(10)
        num_font = cta_numeric_font(11)
        num_font.setWeight(QtGui.QFont.Weight.DemiBold)
        bold = QtGui.QFont("Microsoft YaHei UI", 9)
        bold.setWeight(QtGui.QFont.Weight.DemiBold)

        for row, (key, value) in enumerate(items):
            title, description = parameter_help(key, value)
            title_item = QtWidgets.QTableWidgetItem(title)
            title_item.setFont(bold)
            title_item.setForeground(QtGui.QColor(t["text"]))

            key_item = QtWidgets.QTableWidgetItem(key)
            key_item.setFont(mono)
            key_item.setForeground(QtGui.QColor(t["muted"]))

            val_text = _format_value(value)
            val_item = QtWidgets.QTableWidgetItem(val_text)
            val_item.setFont(num_font)
            val_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            if isinstance(value, bool):
                val_item.setForeground(QtGui.QColor(t["up"] if value else t["muted"]))
            else:
                val_item.setForeground(QtGui.QColor(t["text"]))

            desc_item = QtWidgets.QTableWidgetItem(description)
            desc_item.setForeground(QtGui.QColor(t["muted"]))
            desc_item.setToolTip(f"{title} ({key})\n{description}")

            for col, cell in enumerate((title_item, key_item, val_item, desc_item)):
                cell.setData(QtCore.Qt.ItemDataRole.UserRole, f"{title} {key} {val_text} {description}".casefold())
                self.table.setItem(row, col, cell)

        self._apply_filter(self.search.text())

    def _apply_filter(self, text: str) -> None:
        query = text.strip().casefold()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            haystack = item.data(QtCore.Qt.ItemDataRole.UserRole) if item else ""
            self.table.setRowHidden(row, bool(query and query not in haystack))

    def refresh_theme(self) -> None:
        t = cta_tokens()
        self._search_action.setIcon(cta_icon("search", t["muted"], 14))
        self.edit_button.setIcon(cta_icon("edit", t["text2"], 13))
        self.empty.refresh_theme()
        if self._data:
            self.update_data(self._data)


class StrategyVariableView(QtWidgets.QWidget):
    """Structured runtime variable inspector replacing 1-row horizontal DataMonitor."""

    def __init__(self, data: dict, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._data: dict = {}

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QtWidgets.QFrame()
        bar.setProperty("ctaSubToolbar", True)
        bar_row = QtWidgets.QHBoxLayout(bar)
        bar_row.setContentsMargins(16, 8, 16, 8)
        bar_row.setSpacing(8)

        self.search = QtWidgets.QLineEdit()
        self.search.setProperty("ctaInlineSearch", True)
        self.search.setPlaceholderText("筛选变量")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(220)
        self._search_action = self.search.addAction(
            cta_icon("search", cta_tokens()["muted"], 14),
            QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search.textChanged.connect(self._apply_filter)
        bar_row.addWidget(self.search)

        self.count_badge = QtWidgets.QLabel("共 0 项")
        self.count_badge.setProperty("ctaCountBadge", True)
        bar_row.addWidget(self.count_badge)
        bar_row.addStretch(1)
        layout.addWidget(bar)

        self.stack = QtWidgets.QStackedWidget()
        self.table = identify(QtWidgets.QTableWidget(0, 3), "ctaVarTable", "运行变量")
        self.table.setHorizontalHeaderLabels(["变量说明", "变量键", "当前实时值"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)

        self.empty = EmptyStateWidget("activity", "暂无运行变量", "策略初始化并运行后将在此实时显示内部状态变量。")
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        layout.addWidget(self.stack, 1)

        self.update_data(data)
        self.refresh_theme()

    @staticmethod
    def _pretty_value(key: str, value) -> tuple[str, str]:
        """Return (short_display, full_tooltip)."""
        if key == "runtime_state" and isinstance(value, str) and value.strip().startswith("{"):
            try:
                parsed = json.loads(value)
                pretty = json.dumps(parsed, ensure_ascii=False, indent=2)
                summary = " · ".join(f"{k}={v}" for k, v in list(parsed.items())[:4])
                return summary or "{}", pretty
            except ValueError:
                pass
        formatted = _format_value(value)
        return formatted, formatted

    def update_data(self, data: dict) -> None:
        self._data = dict(data or {})
        t = cta_tokens()
        items = list(self._data.items())
        self.count_badge.setText(f"共 {len(items)} 项")
        self.stack.setCurrentWidget(self.table if items else self.empty)
        self.table.setRowCount(len(items))

        mono = cta_numeric_font(10)
        val_font = cta_numeric_font(10)
        val_font.setWeight(QtGui.QFont.Weight.DemiBold)
        bold = QtGui.QFont("Microsoft YaHei UI", 9)
        bold.setWeight(QtGui.QFont.Weight.DemiBold)

        for row, (key, value) in enumerate(items):
            label = VARIABLE_LABELS.get(key, key.replace("_", " "))
            short_val, full_val = self._pretty_value(key, value)

            label_item = QtWidgets.QTableWidgetItem(label)
            label_item.setFont(bold)
            label_item.setForeground(QtGui.QColor(t["text"]))

            key_item = QtWidgets.QTableWidgetItem(key)
            key_item.setFont(mono)
            key_item.setForeground(QtGui.QColor(t["muted"]))

            val_item = QtWidgets.QTableWidgetItem(short_val)
            val_item.setFont(val_font)
            val_item.setToolTip(full_val)
            if isinstance(value, bool):
                if key in {"restart_blocked", "execution_blocked", "recovery_required"}:
                    val_item.setForeground(QtGui.QColor(t["down"] if value else t["muted"]))
                elif key in {"trading", "inited", "history_ready"}:
                    val_item.setForeground(QtGui.QColor(t["up"] if value else t["muted"]))
                else:
                    val_item.setForeground(QtGui.QColor(t["warning"] if value else t["muted"]))
            else:
                val_item.setForeground(QtGui.QColor(t["text"]))

            haystack = f"{label} {key} {short_val}".casefold()
            for col, cell in enumerate((label_item, key_item, val_item)):
                cell.setData(QtCore.Qt.ItemDataRole.UserRole, haystack)
                self.table.setItem(row, col, cell)

        self._apply_filter(self.search.text())

    def _apply_filter(self, text: str) -> None:
        query = text.strip().casefold()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            haystack = item.data(QtCore.Qt.ItemDataRole.UserRole) if item else ""
            self.table.setRowHidden(row, bool(query and query not in haystack))

    def refresh_theme(self) -> None:
        t = cta_tokens()
        self._search_action.setIcon(cta_icon("search", t["muted"], 14))
        self.empty.refresh_theme()
        if self._data:
            self.update_data(self._data)


# Categorization rules for the 2x2 diagnostic overview dashboard
_OVERVIEW_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "托管与执行权限",
        "shield",
        ("托管状态", "下单权限", "下单账户", "当前持仓", "目标持仓", "资金来源", "绑定路由"),
    ),
    (
        "信号与成交统计",
        "activity",
        ("最近决策", "最近动作", "信号评估次数", "入场信号次数", "退出信号次数",
         "委托数量", "成交数量", "完整开平轮次", "最后成交"),
    ),
    (
        "行情与 K 线同步",
        "clock",
        ("历史K线数量", "历史预热就绪", "实时Tick数量", "完整实时K线",
         "最后收盘K线", "最后收盘价", "此前K线均价", "收盘偏离（bp）", "行情断档次数", "最后行情"),
    ),
    (
        "安全与风控诊断",
        "alert",
        ("运行健康", "适配器诊断", "策略诊断", "交易闭锁", "委托阻止", "状态说明"),
    ),
)


class OverviewDashboardWidget(QtWidgets.QWidget):
    """Categorized 2x2 operational diagnostic cards with collapsible raw audit table."""

    def __init__(self, overview_table: QtWidgets.QTableWidget, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.overview_table = overview_table
        self._last_rows: list[tuple[str, str]] = []

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.scroll = identify(QtWidgets.QScrollArea(), "ctaOverviewScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)

        self.content = identify(QtWidgets.QWidget(), "ctaOverviewContent")
        self._content_layout = QtWidgets.QVBoxLayout(self.content)
        self._content_layout.setContentsMargins(16, 12, 16, 12)
        self._content_layout.setSpacing(12)

        self._grid = QtWidgets.QGridLayout()
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(12)
        self._content_layout.addLayout(self._grid)

        # Collapsible raw table footer so users & auditors can inspect every raw row too
        toggle_row = QtWidgets.QHBoxLayout()
        toggle_row.setContentsMargins(0, 4, 0, 0)
        self.raw_toggle = QtWidgets.QPushButton("展开原始检查明细")
        self.raw_toggle.setCheckable(True)
        self.raw_toggle.setProperty("ctaBtnVariant", "ghost")
        self.raw_toggle.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.raw_toggle.toggled.connect(self._toggle_raw)
        toggle_row.addWidget(self.raw_toggle)
        toggle_row.addStretch(1)
        self._content_layout.addLayout(toggle_row)

        self.overview_table.setMinimumHeight(240)
        self.overview_table.hide()
        self._content_layout.addWidget(self.overview_table)
        self._content_layout.addStretch(1)

        self.scroll.setWidget(self.content)
        root.addWidget(self.scroll, 1)
        self._toggle_raw(False)

    def _toggle_raw(self, expanded: bool) -> None:
        t = cta_tokens()
        self.overview_table.setVisible(expanded)
        self.raw_toggle.setText("收起原始检查明细" if expanded else "展开原始检查明细")
        self.raw_toggle.setIcon(cta_icon("chevron_down" if expanded else "chevron_right", t["muted"], 13))

    @staticmethod
    def _semantic_tone(key: str, raw_value: str) -> tuple[str, str]:
        """Translate raw overview text into formatted display text and semantic tone."""
        text = raw_value.strip()
        if text == "True":
            text = "是"
        elif text == "False":
            text = "否"

        if key == "下单权限":
            if text == "允许下单":
                return text, "up"
            if text == "闭锁":
                return text, "down"
            if text in {"暂停开仓", "启动核对中"}:
                return text, "warning"
            return text, "muted"
        if key == "托管状态":
            if "闭锁" in text:
                return text, "down"
            if "运行" in text:
                return text, "up"
            if any(w in text for w in ("启动", "停止", "暂停", "就绪", "确认")):
                return text, "warning"
            return text, "muted"
        if key in {"交易闭锁", "委托阻止"}:
            return text, ("down" if text == "是" else "muted")
        if key == "历史预热就绪":
            return text, ("up" if text == "是" else "warning")
        if key == "行情断档次数":
            return text, ("warning" if text not in {"0", "—"} else "muted")
        if key in {"策略诊断", "运行健康", "适配器诊断"} and "闭锁" in text:
            return text, "down"
        return text, "neutral"

    def set_rows(self, rows: list[tuple[str, str]]) -> None:
        if rows == self._last_rows and self._grid.count() > 0:
            return
        self._last_rows = list(rows)
        self._rebuild_cards()

    def refresh_theme(self) -> None:
        self._toggle_raw(self.raw_toggle.isChecked())
        self._rebuild_cards()

    def _rebuild_cards(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        t = cta_tokens()
        used: set[int] = set()
        cards: list[tuple[str, str, list[tuple[str, str]]]] = []

        for title, icon_name, keys in _OVERVIEW_GROUPS:
            key_set = set(keys)
            matched = []
            for idx, (k, v) in enumerate(self._last_rows):
                if k in key_set and idx not in used:
                    matched.append((k, v))
                    used.add(idx)
            if matched:
                cards.append((title, icon_name, matched))

        leftover = [(k, v) for idx, (k, v) in enumerate(self._last_rows) if idx not in used]
        if leftover:
            cards.append(("其他信息", "info", leftover))

        for pos, (title, icon_name, entries) in enumerate(cards):
            card = QtWidgets.QFrame()
            card.setProperty("ctaDiagCard", True)
            card_layout = QtWidgets.QVBoxLayout(card)
            card_layout.setContentsMargins(16, 12, 16, 12)
            card_layout.setSpacing(4)

            head = QtWidgets.QHBoxLayout()
            head.setContentsMargins(0, 0, 0, 4)
            head.setSpacing(8)
            ic = QtWidgets.QLabel()
            ic.setPixmap(cta_icon(icon_name, t["accent"], 15).pixmap(15, 15))
            head.addWidget(ic)
            heading = QtWidgets.QLabel(title)
            heading.setProperty("ctaDiagCardTitle", True)
            head.addWidget(heading)
            head.addStretch(1)
            card_layout.addLayout(head)

            for key, raw_val in entries:
                display, tone = self._semantic_tone(key, raw_val)
                row_layout = QtWidgets.QHBoxLayout()
                row_layout.setContentsMargins(0, 0, 0, 0)
                row_layout.setSpacing(12)
                k_label = QtWidgets.QLabel(key)
                k_label.setProperty("ctaDiagKey", True)
                v_label = QtWidgets.QLabel(display)
                v_label.setProperty("ctaDiagVal", True)
                v_label.setProperty("ctaTone", tone)
                v_label.setWordWrap(True)
                v_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                v_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
                row_layout.addWidget(k_label, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                row_layout.addWidget(v_label, 1)
                card_layout.addLayout(row_layout)

            card_layout.addStretch(1)
            self._grid.addWidget(card, pos // 2, pos % 2)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
