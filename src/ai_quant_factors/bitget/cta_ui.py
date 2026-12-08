from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING

from vnpy.event import Event, EventEngine
from vnpy.trader.engine import MainEngine
from vnpy.trader.ui import QtCore, QtGui, QtWidgets
from vnpy_ctastrategy.base import APP_NAME, EVENT_CTA_STRATEGY
from vnpy_ctastrategy.engine import CtaEngine
from vnpy_ctastrategy.ui.rollover import RolloverTool
from vnpy_ctastrategy.ui.widget import StopOrderMonitor

from .appearance import colors
from .branding import window_title
from .gateway import native_symbol
from .market_storage import discover_all_symbols
from .cta_components import (
    AlertBanner,
    EmptyStateWidget,
    MetricCard,
    OverviewDashboardWidget,
    StrategyParamView,
    StrategyVariableView,
    repolish,
)
from .cta_log_monitor import CtaHistoryLogMonitor
from .cta_presentation import (
    ROLE_POS_TEXT,
    ROLE_POS_TONE,
    ROLE_STATE_ROLE,
    ROLE_SYMBOL,
    StrategyListDelegate,
    cta_dialog_stylesheet,
    cta_icon,
    cta_stylesheet,
    cta_tokens,
)
from .cta_trade_monitor import CtaTradeHistoryWidget, money
from .cta_trigger_monitor import CtaTriggerMonitor
from .secondary_theme import SecondaryHeader, apply_secondary_style, identify


@dataclass(frozen=True)
class StrategyState:
    text: str
    detail: str
    color: str


def strategy_state(variables: dict) -> StrategyState:
    """Translate vn.py's two booleans into an operational state users can act on."""
    if variables.get("service_status") == "unknown":
        return StrategyState("状态待确认", "暂时无法确认实盘托管服务状态", "#E5BB76")
    if variables.get("service_status") == "stopped":
        return StrategyState("托管已停止", "实盘托管服务当前未运行", "#A7B2C0")
    management = variables.get("management_status")
    if management == "starting":
        return StrategyState("正在启动托管", "正在核对实盘账户、仓位和委托", "#E5BB76")
    if management == "stopping":
        return StrategyState("正在停止托管", "暂停开仓，核对委托并管理已有持仓至空仓", "#E5BB76")
    if management == "stopped":
        return StrategyState("托管已停止", "可启动托管，下一次收盘起恢复执行", "#A7B2C0")
    if variables.get("trading"):
        diagnostics = " ".join(
            str(variables.get(key, ""))
            for key in ("health_status", "adapter_status")
        )
        if (
            variables.get("restart_blocked")
            or variables.get("execution_blocked")
            or "闭锁" in diagnostics
        ):
            return StrategyState(
                "托管中，下单闭锁", "策略仍在接收事件，但安全检查已禁止发出新委托", "#EB8794"
            )
        if variables.get("opening_paused"):
            return StrategyState("托管中，暂停开仓", "策略仍在运行，暂停新增仓位", "#E5BB76")
        return StrategyState("托管运行中", "策略正在接收行情并允许发出委托", "#62C4AD")
    if variables.get("inited"):
        return StrategyState("已就绪，未启动", "策略已初始化，但当前不会发出新委托", "#E5BB76")
    return StrategyState("未初始化", "需要先初始化，策略才会加载历史数据并进入待启动状态", "#A7B2C0")


def strategy_removal_block_reason(data: dict) -> str | None:
    """Prevent a stopped strategy from orphaning an existing position."""
    variables = data.get("variables", {})
    if variables.get("trading"):
        return "策略仍在托管运行，请先停止策略。"
    if variables.get('has_active_order') or variables.get('recovery_required'):
        return '策略仍有待核对的委托，请先停止并核对原记录。'
    try:
        position = float(variables.get("pos", 0) or 0)
    except (TypeError, ValueError):
        return "无法确认策略持仓，请先核对并归零后再移除。"
    if abs(position) > 1e-12:
        return f"策略仍有持仓 {position:g}，请先平仓并确认成交后再移除。"
    return None


def current_route_text(main_engine, vt_symbol: str | None = None) -> str:
    """Resolve the selected contract route, or the global live mode if none is selected."""
    if vt_symbol:
        contract = main_engine.get_contract(vt_symbol)
        gateway_name = getattr(contract, "gateway_name", "PAPER")
        return "BITGET 实盘" if gateway_name == "BITGET" else "PAPER 模拟盘"
    gateway = main_engine.get_gateway("BITGET")
    live = bool(gateway and getattr(gateway, "live_trading_enabled", False))
    return "BITGET 实盘" if live else "PAPER 模拟盘"


def _state_semantics(state: StrategyState) -> tuple[str, str]:
    """Return (sidebar_role, header_tone) for consistent status visuals."""
    if "闭锁" in state.text:
        return "down", "blocked"
    if state.text == "托管运行中":
        return "up", "running"
    if any(k in state.text for k in ("暂停", "正在启动", "正在停止", "待确认", "已就绪")):
        return "warning", "warning"
    return "secondary", "idle"


def _format_sidebar_position(pos) -> tuple[str, str]:
    """Return compact (label, tone) for the sidebar strategy card."""
    if not isinstance(pos, (int, float)):
        return "—", "muted"
    if abs(pos) <= 1e-12:
        return "空仓", "muted"
    if pos > 0:
        return f"多 +{pos:g}", "up"
    return f"空 {pos:g}", "down"


from .strategy_catalog import (  # noqa: E402
    PARAMETER_HELP as PARAMETER_HELP,
    STRATEGY_TEMPLATE_HELP as STRATEGY_TEMPLATE_HELP,
    normalized_strategy_symbol,
    parameter_help,
    strategy_template_help,
)


class DescriptiveSettingEditor(QtWidgets.QDialog):
    """Theme-aware parameter editor grouping instance identity and strategy settings."""

    def __init__(
        self, parameters: dict, strategy_name: str = "", class_name: str = "", *,
        main_engine=None, cta_engine=None, initial_symbol="", favorite_symbols=(),
    ) -> None:
        super().__init__()
        self.strategy_name = strategy_name
        session = getattr(cta_engine, "session", None) or getattr(main_engine, "session", None)
        self._snapshot = getattr(session, "snapshot", {}) or {}
        self._main_engine = main_engine
        self._initial_symbol = _safe_sym_label(initial_symbol or self._snapshot.get("symbol"))
        self._favorite_symbols = favorite_symbols
        self._edited_order_fields = set()
        self.class_name = class_name
        self.edits: dict[str, tuple[QtWidgets.QWidget, type]] = {}
        self._field_panels: list[tuple[QtWidgets.QFrame, str]] = []
        self._build_ui(parameters)
        if "vt_symbol" in self.edits:
            symbol_edit = self.edits["vt_symbol"][0]
            for name in ("fixed_size", "quantity_step"):
                if name in self.edits:
                    self.edits[name][0].textEdited.connect(
                        lambda _, field=name: self._edited_order_fields.add(field))
            symbol_edit.currentTextChanged.connect(self._suggest_order_fields)
            self._suggest_order_fields(symbol_edit.currentText())

    def _build_ui(self, parameters: dict) -> None:
        adding = bool(self.class_name)
        self.setWindowTitle(
            f"新建策略实例 · {self.class_name}"
            if adding else f"编辑策略参数 · {self.strategy_name}"
        )
        self.resize(780, 720)
        self.setStyleSheet(cta_dialog_stylesheet())

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)

        # Header
        head_row = QtWidgets.QHBoxLayout()
        head_row.setSpacing(10)
        title = QtWidgets.QLabel("配置策略实例与运行参数" if adding else f"编辑参数 · {self.strategy_name}")
        title.setProperty("role", "title")
        head_row.addWidget(title)
        if self.class_name:
            badge = QtWidgets.QLabel(self.class_name)
            badge.setProperty("role", "badge")
            head_row.addWidget(badge)
        head_row.addStretch(1)
        root.addLayout(head_row)

        subtitle = QtWidgets.QLabel(
            "所有参数均附中文用途说明与内部字段键名；留空或格式不符将在提交前校验。"
        )
        subtitle.setProperty("role", "help")
        root.addWidget(subtitle)

        # Quick filter when many parameters exist
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("筛选参数")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.addAction(
            cta_icon("search", cta_tokens()["muted"], 14),
            QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
        )
        self.filter_edit.textChanged.connect(self._filter_fields)
        root.addWidget(self.filter_edit)

        content = QtWidgets.QWidget()
        field_layout = QtWidgets.QVBoxLayout(content)
        field_layout.setContentsMargins(2, 4, 8, 4)
        field_layout.setSpacing(8)

        if adding:
            id_heading = QtWidgets.QLabel("实例基础信息")
            id_heading.setProperty("role", "section")
            field_layout.addWidget(id_heading)
            for name in ("strategy_name", "vt_symbol"):
                panel, haystack = self._make_field(name, "", identity=True)
                field_layout.addWidget(panel)
                self._field_panels.append((panel, haystack))
            field_layout.addSpacing(6)

        if parameters:
            param_heading = QtWidgets.QLabel(f"策略运行参数（{len(parameters)} 项）")
            param_heading.setProperty("role", "section")
            field_layout.addWidget(param_heading)
            for name, value in parameters.items():
                panel, haystack = self._make_field(name, value, identity=False)
                field_layout.addWidget(panel)
                self._field_panels.append((panel, haystack))

        field_layout.addStretch(1)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        # Footer action bar
        foot = QtWidgets.QHBoxLayout()
        foot.setContentsMargins(0, 6, 0, 0)
        foot.setSpacing(10)
        foot.addStretch(1)
        cancel_btn = QtWidgets.QPushButton("取消")
        cancel_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QtWidgets.QPushButton("创建实例" if adding else "保存参数")
        ok_btn.setProperty("dialogPrimary", True)
        ok_btn.setDefault(True)
        ok_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self._accept_validated)
        foot.addWidget(cancel_btn)
        foot.addWidget(ok_btn)
        root.addLayout(foot)

    def _make_field(self, name: str, value, *, identity: bool) -> tuple[QtWidgets.QFrame, str]:
        panel = QtWidgets.QFrame()
        panel.setProperty("role", "identityField" if identity else "field")
        row = QtWidgets.QHBoxLayout(panel)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(16)

        info = QtWidgets.QVBoxLayout()
        info.setSpacing(4)
        title, description = parameter_help(name, value)

        title_row = QtWidgets.QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        title_label = QtWidgets.QLabel(title)
        title_label.setStyleSheet("font-size:13px;font-weight:700;")
        code_label = QtWidgets.QLabel(name)
        code_label.setProperty("role", "code")
        title_row.addWidget(title_label)
        title_row.addWidget(code_label)
        title_row.addStretch(1)
        info.addLayout(title_row)

        help_label = QtWidgets.QLabel(description)
        help_label.setProperty("role", "help")
        help_label.setWordWrap(True)
        info.addWidget(help_label)
        row.addLayout(info, 1)

        value_type = type(value)
        if value_type is bool:
            edit = QtWidgets.QComboBox()
            edit.addItem("否", False)
            edit.addItem("是", True)
            edit.setCurrentIndex(1 if value else 0)
        elif name in {"vt_symbol", "symbol"}:
            edit = QtWidgets.QComboBox()
            edit.setEditable(True)
            current = _safe_sym_label(value)
            options = list(dict.fromkeys(filter(None, (current, *self._symbol_options()))))
            edit.addItems(options)
            edit.lineEdit().setPlaceholderText("例如 ETHUSDT")
        else:
            edit = QtWidgets.QLineEdit(str(value))
            if name == "strategy_name":
                edit.setPlaceholderText("例如：v13_paper_01")
            if value_type is int:
                edit.setValidator(QtGui.QIntValidator())
            elif value_type is float:
                edit.setValidator(QtGui.QDoubleValidator())
        edit.setMinimumWidth(200)
        edit.setMaximumWidth(250)
        row.addWidget(edit, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.edits[name] = (edit, value_type)
        haystack = f"{title} {name} {description}".casefold()
        return panel, haystack

    def _symbol_options(self):
        sources = self._snapshot.get("symbols") or []
        server_symbols = [row.get("symbol") if isinstance(row, dict) else row for row in sources]
        contracts = getattr(self._main_engine, "get_all_contracts", lambda: ())()
        contract_symbols = [getattr(contract, "vt_symbol", getattr(contract, "symbol", "")) for contract in contracts]
        available = [self._initial_symbol, *self._favorite_symbols, *server_symbols,
                     *contract_symbols, *discover_all_symbols()]
        return list(dict.fromkeys(filter(None, map(_safe_sym_label, available)))) or ["BTCUSDT"]

    def _suggest_order_fields(self, value):
        if all(name not in self.edits or name in self._edited_order_fields
               for name in ("fixed_size", "quantity_step")):
            return
        symbol = _safe_sym_label(value)
        if not symbol:
            return
        specs = self._snapshot.get("instrument_specs") or {}
        if symbol not in specs:
            gateway = getattr(self._main_engine, "get_gateway", lambda _: None)("BITGET")
            specs = getattr(gateway, "instrument_specs", {}) or {}
        spec = specs.get(symbol) or {}
        contract = getattr(self._main_engine, "get_contract", lambda _: None)(f"{native_symbol(symbol)}.GLOBAL")
        tick = (self._snapshot.get("tickers") or {}).get(symbol) or {}
        if not tick and _safe_sym_label(self._snapshot.get("symbol")) == symbol:
            tick = self._snapshot.get("ticker") or {}
        try:
            minimum = Decimal(str(spec.get("minOrderQty") or getattr(contract, "min_volume", 0)))
            step = Decimal(str(spec.get("quantityMultiplier") or minimum))
            notional = Decimal(str(spec.get("minOrderAmount") or 0))
            price = Decimal(str(tick.get("last") or 0))
            if step <= 0 or not all(v.is_finite() for v in (minimum, step, notional, price)):
                return
            minimum = max(minimum, notional / price if price > 0 else 0)
            quantity = max(1, (minimum / step).to_integral_value(rounding=ROUND_CEILING)) * step
        except (InvalidOperation, ValueError, TypeError):
            return
        for name, suggestion in (("fixed_size", quantity), ("quantity_step", step)):
            if name in self.edits and name not in self._edited_order_fields:
                self.edits[name][0].setText(format(suggestion.normalize(), "f"))

    def _filter_fields(self, text: str) -> None:
        query = text.strip().casefold()
        for panel, haystack in self._field_panels:
            panel.setVisible(not query or query in haystack)

    def _accept_validated(self) -> None:
        try:
            setting = self.get_setting()
        except (TypeError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, "参数格式错误", str(exc))
            return
        if self.class_name:
            if not str(setting["strategy_name"]).strip():
                QtWidgets.QMessageBox.warning(self, "缺少实例名称", "请输入唯一的策略实例名称。")
                return
            if not str(setting["vt_symbol"]).strip():
                QtWidgets.QMessageBox.warning(self, "缺少交易合约", "请输入 vn.py 交易合约代码。")
                return
        self.accept()

    def get_setting(self) -> dict:
        setting: dict = {}
        for name, (edit, value_type) in self.edits.items():
            if value_type is bool:
                value = bool(edit.currentData())
            elif isinstance(edit, QtWidgets.QComboBox):
                text = edit.currentText().strip()
                symbol = _safe_sym_label(text)
                if not symbol:
                    raise ValueError(f"交易合约无效：{text!r}")
                value = f"{native_symbol(symbol)}.GLOBAL" if name == "vt_symbol" else symbol
            else:
                text = edit.text().strip()
                try:
                    value = value_type(text)
                except (TypeError, ValueError) as exc:
                    title, _ = parameter_help(name, "")
                    raise ValueError(f"“{title}”的输入格式不正确：{text!r}") from exc
            setting[name] = value
        return setting


def _safe_sym_label(value: str) -> str:
    return normalized_strategy_symbol(value)


def _base_coin(vt_symbol: str) -> str:
    return _safe_sym_label(vt_symbol).removesuffix("USDT")


def _position_text(value, unit):
    return f"{value:g} {unit}".strip() if isinstance(value, (float, int)) else "—"


class ScopedStopOrderMonitor(StopOrderMonitor):
    def __init__(self, main_engine, event_engine):
        self.strategy = ""
        super().__init__(main_engine, event_engine)

    def set_strategy(self, strategy):
        self.strategy = strategy
        for row in range(self.rowCount()):
            self.setRowHidden(row, bool(strategy and self.item(row, 11).text() != strategy))

    def process_event(self, event):
        super().process_event(event)
        self.set_strategy(self.strategy)


class StrategyTemplateDialog(QtWidgets.QDialog):
    """Searchable visual template browser synced with class_combo for automation."""

    def __init__(self, class_names: list[str], parent=None, *, existing=None, symbols=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("新建策略实例")
        self.setModal(True)
        self.resize(660, 520)
        existing = existing or {}
        self.existing_symbols = symbols or {}
        entries = []
        for class_name in class_names:
            linked = existing.get(class_name)
            names = [linked] if isinstance(linked, str) else linked or [None]
            entries.extend((class_name, name) for name in names)
        self.existing = bool(existing)
        self._syncing = False
        self.setStyleSheet(cta_dialog_stylesheet())

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)

        title = QtWidgets.QLabel("选择策略模板")
        title.setProperty("role", "title")
        layout.addWidget(title)

        self.explanation = QtWidgets.QLabel(
            "模板定义交易规则。下一步填写实例名称、交易合约和该实例的参数。"
        )
        self.explanation.setProperty("role", "muted")
        self.explanation.setWordWrap(True)
        layout.addWidget(self.explanation)

        # Keep class_combo synchronized (used by tests & keyboard fallback)
        self.class_combo = QtWidgets.QComboBox()
        for class_name, linked in entries:
            tpl_title, _ = strategy_template_help(class_name)
            if linked:
                tpl_title = self._instance_title(class_name, linked)
            self.class_combo.addItem(f"{tpl_title}  ·  {class_name}", class_name)
            self.class_combo.setItemData(self.class_combo.count() - 1, linked, QtCore.Qt.ItemDataRole.UserRole + 1)
        self.class_combo.currentIndexChanged.connect(self._on_combo_changed)
        self.class_combo.hide()
        layout.addWidget(self.class_combo)

        # Search bar
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("搜索模板")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(
            cta_icon("search", cta_tokens()["muted"], 14),
            QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search.textChanged.connect(self._filter_templates)
        layout.addWidget(self.search)

        # Visual template list
        self.template_list = QtWidgets.QListWidget()
        self.template_list.setSpacing(2)
        for idx, (class_name, linked) in enumerate(entries):
            tpl_title, desc = strategy_template_help(class_name)
            display = self.class_combo.itemText(idx)
            item = QtWidgets.QListWidgetItem(display)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, idx)
            item.setData(QtCore.Qt.ItemDataRole.UserRole + 1, f"{display} {tpl_title} {desc}".casefold())
            item.setToolTip(desc)
            self.template_list.addItem(item)
        self.template_list.currentRowChanged.connect(self._on_list_changed)
        self.template_list.itemDoubleClicked.connect(lambda _: self.accept())
        layout.addWidget(self.template_list, 1)

        # Selected template description card
        detail_card = QtWidgets.QFrame()
        detail_card.setProperty("role", "card")
        detail_layout = QtWidgets.QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(14, 12, 14, 12)
        detail_layout.setSpacing(6)
        detail_head = QtWidgets.QHBoxLayout()
        self._selected_title = QtWidgets.QLabel()
        self._selected_title.setStyleSheet("font-size:13px;font-weight:700;")
        self._selected_code = QtWidgets.QLabel()
        self._selected_code.setProperty("role", "code")
        self._linked_badge = QtWidgets.QLabel("已绑定实盘实例")
        self._linked_badge.setProperty("role", "badge")
        self._linked_badge.hide()
        detail_head.addWidget(self._selected_title)
        detail_head.addWidget(self._selected_code)
        detail_head.addStretch(1)
        detail_head.addWidget(self._linked_badge)
        detail_layout.addLayout(detail_head)

        self.template_help = QtWidgets.QLabel()
        self.template_help.setProperty("role", "muted")
        self.template_help.setWordWrap(True)
        detail_layout.addWidget(self.template_help)
        layout.addWidget(detail_card)

        self.hint = QtWidgets.QLabel("创建完成后，新的可运行实例将出现在左侧策略列表中。")
        self.hint.setProperty("role", "muted")
        layout.addWidget(self.hint)

        # Action footer
        foot = QtWidgets.QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        foot.setSpacing(10)
        foot.addStretch(1)
        cancel_btn = QtWidgets.QPushButton("取消")
        cancel_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        self.next_button = QtWidgets.QPushButton("下一步")
        self.next_button.setProperty("dialogPrimary", True)
        self.next_button.setDefault(True)
        self.next_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self.accept)
        foot.addWidget(cancel_btn)
        foot.addWidget(self.next_button)
        layout.addLayout(foot)

        if class_names:
            self.template_list.setCurrentRow(0)
        self._update_template_help()

    def _on_combo_changed(self, index: int) -> None:
        if not self._syncing and 0 <= index < self.template_list.count():
            self._syncing = True
            self.template_list.setCurrentRow(index)
            self._syncing = False
        self._update_template_help(index)

    def _on_list_changed(self, row: int) -> None:
        if self._syncing or row < 0:
            return
        item = self.template_list.item(row)
        if item is None:
            return
        combo_idx = item.data(QtCore.Qt.ItemDataRole.UserRole)
        self._syncing = True
        self.class_combo.setCurrentIndex(combo_idx)
        self._syncing = False
        self._update_template_help(combo_idx)

    def _filter_templates(self, text: str) -> None:
        query = text.strip().casefold()
        for row in range(self.template_list.count()):
            item = self.template_list.item(row)
            haystack = item.data(QtCore.Qt.ItemDataRole.UserRole + 1) or ""
            item.setHidden(bool(query and query not in haystack))

    def _update_template_help(self, index: int | None = None) -> None:
        template = self.selected_class_name()
        linked = self.selected_instance_name()
        tpl_title, description = strategy_template_help(template)
        if linked:
            description = "该模板已绑定当前账户的实盘实例。打开实例后可启动、停止和查看触发进度。"
        self._selected_title.setText(self._instance_title(template, linked) if linked else tpl_title)
        self._selected_code.setText(template)
        self._linked_badge.setVisible(bool(linked))
        self.explanation.setText(
            "选择模板以打开或配置策略实例。"
            if self.existing
            else "模板定义交易规则。下一步填写实例名称、交易合约和该实例的参数。"
        )
        self.next_button.setText("打开实例" if linked else "下一步")
        self.hint.setVisible(not linked)
        self.template_help.setText(description)

    def _instance_title(self, class_name, name):
        symbol = _safe_sym_label(self.existing_symbols.get(name, self.existing_symbols.get(class_name)))
        return f"实盘 · {name} {symbol}".rstrip()

    def selected_instance_name(self):
        return self.class_combo.currentData(QtCore.Qt.ItemDataRole.UserRole + 1)

    def selected_class_name(self) -> str:
        return self.class_combo.currentData() or ""


class BitgetCtaManager(QtWidgets.QWidget):
    """Redesigned CTA operations workbench focused on clarity, status safety, and scannable data."""

    signal_strategy = QtCore.Signal(Event)

    def __init__(self, main_engine: MainEngine, event_engine: EventEngine) -> None:
        super().__init__()
        self.main_engine = main_engine
        self.event_engine = event_engine
        self.cta_engine: CtaEngine = main_engine.get_engine(APP_NAME)  # type: ignore[assignment]
        self.strategy_data: dict[str, dict] = {}
        self.strategy_class_names: list[str] = []
        self.parameter_monitors: dict[str, StrategyParamView] = {}
        self.variable_monitors: dict[str, StrategyVariableView] = {}
        self._sidebar_filter = "all"
        self._initial_symbol = ""
        self._favorite_symbols = []
        self._metric_cards: list[MetricCard] = []
        self._last_pnl_values: tuple = (None, None, None)
        self._build_ui()
        self.signal_strategy.connect(self.process_strategy_event)
        self.event_engine.register(EVENT_CTA_STRATEGY, self.signal_strategy.emit)
        self.cta_engine.init_engine()
        self._load_strategy_classes()
        self.route_timer = QtCore.QTimer(self)
        self.route_timer.setInterval(1000)
        self.route_timer.timeout.connect(self.refresh_route)
        self.route_timer.start()

        theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
        self._theme = theme
        if theme:
            theme.changed.connect(self._on_theme_changed)
            self.destroyed.connect(self._disconnect_theme)
        self._on_theme_changed()

    def _build_ui(self) -> None:
        self.setWindowTitle(window_title("CTA 策略工作台"))
        self.setObjectName("ctaWorkbench")
        self.resize(1380, 840)
        self.setMinimumSize(1020, 640)
        apply_secondary_style(self, extra=cta_stylesheet)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        navigation = SecondaryHeader(self.main_engine, "cta")
        root.addWidget(navigation)
        self.route_badge = navigation.context_label
        self.paper_account_combo = None

        canvas = identify(QtWidgets.QWidget(), "ctaCanvas")
        workspace = QtWidgets.QVBoxLayout(canvas)
        workspace.setContentsMargins(28, 24, 28, 24)
        workspace.setSpacing(0)
        root.addWidget(canvas, 1)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setHandleWidth(16)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_strategy_sidebar())
        splitter.addWidget(self._build_detail_panel())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([336, 972])
        workspace.addWidget(splitter)

    def _panel(self) -> QtWidgets.QFrame:
        panel = QtWidgets.QFrame()
        panel.setProperty("role", "panel")
        return panel

    def _build_strategy_sidebar(self) -> QtWidgets.QWidget:
        panel = self._panel()
        panel.setObjectName("ctaSidebar")
        panel.setProperty("secondarySidebar", True)
        panel.setMinimumWidth(248)
        panel.setMaximumWidth(350)

        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # Header row: Title + live count pill + Primary "+ 新建" CTA
        section_row = QtWidgets.QHBoxLayout()
        section_row.setContentsMargins(0, 0, 0, 0)
        section_row.setSpacing(8)
        section = identify(QtWidgets.QLabel("策略 · 0"), "ctaSectionTitle")
        self.strategy_count = section
        section.setProperty("role", "section")
        section_row.addWidget(section, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        self.running_badge = identify(QtWidgets.QLabel("0 运行"), "ctaRunningSummary")
        self.running_badge.setFixedHeight(22)
        self.running_badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        section_row.addWidget(self.running_badge, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        section_row.addStretch(1)

        self.new_button = identify(QtWidgets.QPushButton("新建"), "ctaCreateStrategy", "新建策略")
        self.new_button.setProperty("secondaryRole", "primary")
        self.new_button.setFixedHeight(32)
        self.new_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.new_button.setToolTip("从策略模板创建一个可初始化、可启动的实例")
        self.new_button.clicked.connect(self.add_strategy)
        section_row.addWidget(self.new_button, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(section_row)

        # Search input with leading icon + clear button
        self.search_edit = identify(QtWidgets.QLineEdit(), "ctaSearch", "搜索策略")
        self.search_edit.setPlaceholderText("搜索策略")
        self.search_edit.setClearButtonEnabled(True)
        self._sidebar_search_action = self.search_edit.addAction(
            cta_icon("search", cta_tokens()["muted"], 14),
            QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_edit.textChanged.connect(self._filter_strategies)
        layout.addWidget(self.search_edit)

        # Compact 3-way status filter strip
        filter_strip = identify(QtWidgets.QFrame(), "ctaFilterStrip")
        filter_row = QtWidgets.QHBoxLayout(filter_strip)
        filter_row.setContentsMargins(3, 3, 3, 3)
        filter_row.setSpacing(4)
        self._sidebar_filter_group = QtWidgets.QButtonGroup(self)
        self._sidebar_filter_group.setExclusive(True)
        for key, label in (("all", "全部"), ("running", "运行中"), ("idle", "未运行")):
            btn = QtWidgets.QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("ctaFilterBtn", True)
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            if key == "all":
                btn.setChecked(True)
            btn.clicked.connect(lambda checked=False, mode=key: self._set_sidebar_filter(mode))
            self._sidebar_filter_group.addButton(btn)
            filter_row.addWidget(btn, 1)
        layout.addWidget(filter_strip)
        self.symbol_filter = identify(QtWidgets.QComboBox(), "ctaSymbolFilter", "按合约筛选策略")
        self.symbol_filter.addItem("全部合约", "")
        self.symbol_filter.currentIndexChanged.connect(self._apply_symbol_filter)
        layout.addWidget(self.symbol_filter)

        # Strategy list with custom 2-row operational cards
        self.strategy_tree = identify(QtWidgets.QTreeWidget(), "ctaStrategies", "策略实例")
        self.strategy_tree.setHeaderLabels(["实例名称", "状态"])
        self.strategy_tree.setRootIsDecorated(False)
        self.strategy_tree.setHeaderHidden(True)
        self.strategy_tree.setItemDelegate(StrategyListDelegate(self.strategy_tree))
        self.strategy_tree.setColumnHidden(1, True)
        self.strategy_tree.setAlternatingRowColors(False)
        self.strategy_tree.setMouseTracking(True)
        self.strategy_tree.setIndentation(0)
        self.strategy_tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.strategy_tree.header().setStretchLastSection(False)
        self.strategy_tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.strategy_tree.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.strategy_tree.currentItemChanged.connect(self._select_strategy)
        layout.addWidget(self.strategy_tree, 1)

        # Anchored sidebar footer with global batch controls
        real = getattr(self.cta_engine, 'builtin_only', False)
        foot = identify(QtWidgets.QFrame(), "ctaSidebarFoot")
        foot_layout = QtWidgets.QHBoxLayout(foot)
        foot_layout.setContentsMargins(0, 12, 0, 0)
        foot_layout.setSpacing(8)

        all_actions = identify(QtWidgets.QPushButton("批量操作"), "ctaGlobalActions", "全部策略操作")
        all_actions.setFixedHeight(32)
        all_actions.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.global_actions = all_actions
        all_actions_menu = QtWidgets.QMenu(all_actions)
        all_actions_menu.addAction("初始化测试策略" if real else "初始化全部实例", self.cta_engine.init_all_strategies)
        all_actions_menu.addAction("启动测试策略" if real else "启动全部已就绪实例", self.cta_engine.start_all_strategies)
        all_actions_menu.addSeparator()
        if real:
            all_actions_menu.addAction('导出测试记录', self.cta_engine.export_records)
        else:
            all_actions_menu.addAction("打开移仓助手", self.roll)
        all_actions.setMenu(all_actions_menu)
        foot_layout.addWidget(all_actions, 1)

        self.stop_all_button = identify(
            QtWidgets.QPushButton("停止测试" if real else "全部停止"),
            "ctaStopAll",
            "停止测试策略" if real else "全部停止",
        )
        self.stop_all_button.setFixedHeight(32)
        self.stop_all_button.setProperty("secondaryRole", "danger")
        self.stop_all_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.stop_all_button.setToolTip("停止实盘分钟测试策略" if real else "停止所有正在运行的 CTA 策略；不会自动平仓")
        self.stop_all_button.clicked.connect(self.cta_engine.stop_all_strategies)
        foot_layout.addWidget(self.stop_all_button, 1)

        layout.addWidget(foot)
        return panel

    def _build_detail_panel(self) -> QtWidgets.QWidget:
        panel = self._panel()
        panel.setObjectName("ctaDetailPanel")
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)

        # Clean empty state when no strategy is selected
        self.empty_label = EmptyStateWidget(
            "layers",
            "选择一个策略实例",
            "从左侧列表选择任意 CTA 策略查看持仓盈亏、触发进度、参数变量与成交历史，或创建新实例。",
            action_text="新建策略实例",
            on_action=self.add_strategy,
        )
        layout.addWidget(self.empty_label, 1)

        self.detail_widget = QtWidgets.QWidget()
        detail = QtWidgets.QVBoxLayout(self.detail_widget)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.setSpacing(16)

        # 1. Command Header Bar (equal left/right edges with KPI strip & tabs)
        cmd_bar = identify(QtWidgets.QFrame(), "ctaCommandBar")
        cmd_layout = QtWidgets.QHBoxLayout(cmd_bar)
        cmd_layout.setContentsMargins(0, 0, 0, 0)
        cmd_layout.setSpacing(16)

        id_col = QtWidgets.QVBoxLayout()
        id_col.setContentsMargins(0, 0, 0, 0)
        id_col.setSpacing(6)
        id_top = QtWidgets.QHBoxLayout()
        id_top.setContentsMargins(0, 0, 0, 0)
        id_top.setSpacing(10)
        self.name_label = identify(QtWidgets.QLabel("—"), "ctaStrategyName")
        self.name_label.setProperty("secondaryHeading", True)
        self.meta_label = identify(QtWidgets.QLabel("—"), "ctaSymbol")
        self.meta_label.setFixedHeight(22)
        self.meta_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        id_top.addWidget(self.name_label, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        id_top.addWidget(self.meta_label, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        id_top.addStretch(1)
        id_col.addLayout(id_top)

        self.template_sub_label = identify(QtWidgets.QLabel("—"), "ctaTemplateSub")
        id_col.addWidget(self.template_sub_label)
        cmd_layout.addLayout(id_col, 1)

        # Lifecycle State Pill + Active Primary Button + More Menu (locked to 32px rail)
        actions_row = QtWidgets.QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(8)
        actions_row.setAlignment(QtCore.Qt.AlignmentFlag.AlignVCenter)

        self.state_label = identify(QtWidgets.QLabel(), "ctaState", "策略状态")
        self.state_label.setFixedHeight(32)
        self.state_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.state_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        actions_row.addWidget(self.state_label, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        self.init_button = identify(QtWidgets.QPushButton("初始化"), "ctaInitialize")
        self.start_button = identify(QtWidgets.QPushButton("启动托管"), "ctaStart")
        self.stop_button = identify(QtWidgets.QPushButton("停止托管"), "ctaStop")
        for button in (self.init_button, self.start_button, self.stop_button):
            button.setFixedHeight(32)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            actions_row.addWidget(button, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.init_button.setProperty("secondaryRole", "primary")
        self.start_button.setProperty("secondaryRole", "primary")
        self.stop_button.setProperty("secondaryRole", "danger")
        self.init_button.clicked.connect(self.init_selected)
        self.start_button.clicked.connect(self.start_selected)
        self.stop_button.clicked.connect(self.stop_selected)

        more = identify(QtWidgets.QPushButton(), "ctaInstanceActions", "策略操作")
        more.setFixedSize(32, 32)
        more.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        more.setToolTip("更多实例操作")
        self.instance_actions = more
        menu = QtWidgets.QMenu(more)
        self.edit_button = menu.addAction("编辑参数", self.edit_selected)
        self.remove_button = menu.addAction("移除策略", self.remove_selected)
        more.setMenu(menu)
        actions_row.addWidget(more, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        cmd_layout.addLayout(actions_row, 0)
        detail.addWidget(cmd_bar)

        # 2. Contextual Diagnostic / Block Alert Banner (quiet when healthy)
        self.alert_banner = AlertBanner()
        detail.addWidget(self.alert_banner)

        # 3. KPI Metric Card Strip
        self.position_label = identify(QtWidgets.QLabel("—"), "ctaPosition", "策略净持仓")
        self.realized_label = identify(QtWidgets.QLabel("—"), "ctaRealizedPnl", "已实现净盈亏")
        self.floating_label = identify(QtWidgets.QLabel("—"), "ctaFloatingPnl", "浮动盈亏")
        metric_band = identify(QtWidgets.QFrame(), "ctaMetrics")
        metrics = QtWidgets.QHBoxLayout(metric_band)
        metrics.setContentsMargins(0, 0, 0, 0)
        metrics.setSpacing(12)

        real_mode = getattr(self.cta_engine, 'builtin_only', False)
        self.total_label = None
        self.position_card = MetricCard("净持仓", self.position_label, "layers", "当前空仓")
        self.realized_card = MetricCard(
            "已实现净盈亏",
            self.realized_label,
            "wallet",
            "交易所当前仓位已实现净盈亏" if real_mode else "已扣分摊手续费 · 累计 0 笔",
        )
        self.floating_card = MetricCard(
            "浮动盈亏",
            self.floating_label,
            "activity",
            "交易所当前仓位实时浮盈" if real_mode else "未平仓按最新有效行情估算",
        )
        cards: list[MetricCard] = [self.position_card, self.realized_card, self.floating_card]

        self.total_card: MetricCard | None = None
        if real_mode:
            title = "当前仓位总盈亏"
            self.total_label = identify(QtWidgets.QLabel("—"), "ctaTotalPnl", title)
            self.total_label.setToolTip("当前仓位的已实现净盈亏与浮动盈亏之和")
            self.realized_label.setToolTip("交易所当前仓位的已实现净盈亏，含已计入的手续费和资金费")
            self.total_card = MetricCard(title, self.total_label, "scale", "已实现净盈亏 + 浮动盈亏")
            cards.insert(1, self.total_card)

        self._metric_cards = cards
        for card in cards:
            metrics.addWidget(card, 1)
        detail.addWidget(metric_band)

        # 4. Main Tabbed Card
        main_card = identify(QtWidgets.QFrame(), "ctaMainCard")
        main_card_layout = QtWidgets.QVBoxLayout(main_card)
        # Keep opaque tab viewports inside the card's rounded lower corners.
        main_card_layout.setContentsMargins(1, 1, 1, 10)
        main_card_layout.setSpacing(0)

        self.tabs = identify(QtWidgets.QTabWidget(), "ctaTabs")
        self.tabs.setUsesScrollButtons(True)

        # Synchronized raw overview table (hosted inside OverviewDashboardWidget)
        self.overview_table = QtWidgets.QTableWidget(0, 2)
        self.overview_table.setHorizontalHeaderLabels(["检查项", "当前值"])
        self.overview_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.overview_table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.overview_table.verticalHeader().hide()
        self.overview_table.verticalHeader().setDefaultSectionSize(34)
        self.overview_table.setShowGrid(False)
        self.overview_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.overview_dashboard = OverviewDashboardWidget(self.overview_table)

        self.parameter_host = QtWidgets.QStackedWidget()
        self.variable_host = QtWidgets.QStackedWidget()

        # Tab 1: Trade History
        self.trade_history = CtaTradeHistoryWidget(self.main_engine, self.cta_engine, show_summary=False)
        if self.total_label is None:
            self.trade_history.pnl_changed.connect(self._render_pnl)
            self.trade_history.summary_stats_changed.connect(self._update_trade_stats)
            self.floating_label.setToolTip("未平数量按最新有效行情计价，不含预估平仓手续费")
        else:
            self.floating_label.setToolTip("交易所返回的当前仓位浮动盈亏")
        self.tabs.addTab(self.trade_history, "开平仓历史")

        # Tab 2: Trigger Progress
        self.trigger_monitor = CtaTriggerMonitor(self.cta_engine)
        trigger_index = self.tabs.addTab(self.trigger_monitor, "触发进度")
        self.trigger_monitor.summary_changed.connect(
            lambda value: self.tabs.setTabText(trigger_index, f"触发进度 {value}".rstrip())
        )

        # Tab 3 & 4: Structured Parameters & Runtime Variables
        self.tabs.addTab(self.parameter_host, "参数")
        self.tabs.addTab(self.variable_host, "变量")

        # Tab 5: Visual Overview Dashboard
        self.tabs.addTab(self.overview_dashboard, "运行概览")

        # Tab 6: Stop Orders (with clean capability notice banner + empty overlay)
        stop_order_page = QtWidgets.QWidget()
        stop_layout = QtWidgets.QVBoxLayout(stop_order_page)
        stop_layout.setContentsMargins(16, 14, 16, 14)
        stop_layout.setSpacing(12)
        self._stop_info_icon: QtWidgets.QLabel | None = None
        if hasattr(self.cta_engine, 'session'):
            banner = identify(QtWidgets.QFrame(), "ctaCapabilityBanner")
            banner_row = QtWidgets.QHBoxLayout(banner)
            banner_row.setContentsMargins(12, 9, 12, 9)
            banner_row.setSpacing(8)
            self._stop_info_icon = QtWidgets.QLabel()
            self._stop_info_icon.setFixedSize(16, 16)
            banner_row.addWidget(self._stop_info_icon)
            self.stop_order_source = identify(
                QtWidgets.QLabel("当前连接不提供条件单记录；空表不代表后台没有条件单"),
                "ctaStopOrderNotice",
            )
            self.stop_order_source.setWordWrap(True)
            banner_row.addWidget(self.stop_order_source, 1)
            stop_layout.addWidget(banner)

        self._stop_scope = QtWidgets.QCheckBox("仅当前策略")
        self._stop_scope.setChecked(True)
        self._stop_scope.toggled.connect(self._apply_stop_scope)
        stop_layout.addWidget(self._stop_scope)
        self.stop_order_monitor = ScopedStopOrderMonitor(self.main_engine, self.event_engine)
        self.stop_order_monitor.setHorizontalHeaderLabels([
            "条件单编号", "触发后委托编号", "合约", "买卖方向", "开平", "触发价", "数量",
            "状态", "创建时间", "锁仓", "净仓", "策略名称",
        ])
        self.stop_order_monitor.verticalHeader().hide()
        self.stop_order_monitor.verticalHeader().setDefaultSectionSize(36)
        self.stop_order_monitor.setShowGrid(False)
        self.stop_order_monitor.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.stop_order_monitor.horizontalHeader().setStretchLastSection(True)
        from .terminal_design import MonitorPage

        stop_empty_msg = (
            "暂无条件单记录\n当前远程连接不推送条件单明细"
            if hasattr(self.cta_engine, 'session')
            else "暂无挂起中的条件单"
        )
        stop_layout.addWidget(MonitorPage(self.stop_order_monitor, stop_empty_msg), 1)
        self.tabs.addTab(stop_order_page, "条件单")

        # Tab 7: Execution Logs (with top filter toolbar + clean action controls)
        log_page = QtWidgets.QWidget()
        log_layout = QtWidgets.QVBoxLayout(log_page)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.setSpacing(0)

        log_bar = QtWidgets.QFrame()
        log_bar.setProperty("ctaSubToolbar", True)
        log_actions = QtWidgets.QHBoxLayout(log_bar)
        log_actions.setContentsMargins(16, 8, 16, 8)
        log_actions.setSpacing(8)

        self._log_scope_group = QtWidgets.QButtonGroup(self)
        self._log_scope_group.setExclusive(True)
        self._log_all_btn = QtWidgets.QPushButton("全部日志")
        self._log_cur_btn = QtWidgets.QPushButton("仅当前策略")
        for idx_btn, btn in enumerate((self._log_all_btn, self._log_cur_btn)):
            btn.setCheckable(True)
            btn.setProperty("ctaPillBtn", True)
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn.setChecked(idx_btn == 0)
            btn.clicked.connect(self._apply_log_filter)
            self._log_scope_group.addButton(btn)
            log_actions.addWidget(btn)

        self.log_search = QtWidgets.QLineEdit()
        self.log_search.setProperty("ctaInlineSearch", True)
        self.log_search.setPlaceholderText("筛选日志")
        self.log_search.setClearButtonEnabled(True)
        self.log_search.setMaximumWidth(200)
        self._log_search_action = self.log_search.addAction(
            cta_icon("search", cta_tokens()["muted"], 14),
            QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
        )
        self.log_search.textChanged.connect(self._apply_log_filter)
        log_actions.addWidget(self.log_search)

        self.log_count_badge = QtWidgets.QLabel("0 条")
        self.log_count_badge.setProperty("ctaCountBadge", True)
        log_actions.addWidget(self.log_count_badge)

        log_actions.addStretch(1)

        self.log_monitor = CtaHistoryLogMonitor(self.main_engine, self.event_engine, self.cta_engine)
        self.log_monitor.history_status = QtWidgets.QLabel('')
        self.log_monitor.history_status.setProperty("secondaryMuted", True)
        log_actions.addWidget(self.log_monitor.history_status)

        self.log_monitor.history_button = QtWidgets.QPushButton('加载更早日志', log_bar)
        self.log_monitor.history_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.log_monitor.history_button.clicked.connect(self.log_monitor.load_older)
        log_actions.addWidget(self.log_monitor.history_button)
        self.log_monitor.history_button.setVisible(hasattr(self.cta_engine, 'load_log_history'))

        self.clear_log_button = QtWidgets.QPushButton("清空界面日志")
        self.clear_log_button.setProperty("ctaBtnVariant", "ghost")
        self.clear_log_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.clear_log_button.setToolTip("仅清空当前界面日志视图，不影响后台历史记录")
        self.clear_log_button.clicked.connect(self.log_monitor.clear_visible)
        log_actions.addWidget(self.clear_log_button)
        log_layout.addWidget(log_bar)

        self.log_monitor.rows_changed.connect(self._update_log_count)
        log_layout.addWidget(self.log_monitor, 1)
        self.tabs.addTab(log_page, "运行日志")

        main_card_layout.addWidget(self.tabs, 1)
        detail.addWidget(main_card, 1)

        self.detail_widget.hide()
        layout.addWidget(self.detail_widget, 1)
        return panel

    def _on_theme_changed(self, *_):
        t = cta_tokens()
        self.new_button.setIcon(cta_icon("plus", t["accent_ink"], 13))
        self.init_button.setIcon(cta_icon("bolt", t["accent_ink"], 13))
        self.start_button.setIcon(cta_icon("play", t["accent_ink"], 13))
        self.stop_button.setIcon(cta_icon("stop", t["down"], 12))
        self.stop_all_button.setIcon(cta_icon("stop", t["down"], 11))
        self.instance_actions.setIcon(cta_icon("more", t["text2"], 16))
        self._sidebar_search_action.setIcon(cta_icon("search", t["muted"], 14))
        self._log_search_action.setIcon(cta_icon("search", t["muted"], 14))
        self.clear_log_button.setIcon(cta_icon("trash", t["muted"], 13))
        if self._stop_info_icon is not None:
            self._stop_info_icon.setPixmap(cta_icon("info", t["info"], 16).pixmap(16, 16))
        self.empty_label.refresh_theme()
        self.alert_banner.refresh_theme()
        for card in self._metric_cards:
            card.refresh_theme()
        self.overview_dashboard.refresh_theme()
        for view in self.parameter_monitors.values():
            view.refresh_theme()
        for view in self.variable_monitors.values():
            view.refresh_theme()
        self.strategy_tree.viewport().update()

    def _set_sidebar_filter(self, mode: str) -> None:
        self._sidebar_filter = mode
        self._filter_strategies(self.search_edit.text())

    def _apply_log_filter(self, *_):
        strategy = self.current_strategy_name() if self._log_cur_btn.isChecked() else ""
        self.log_monitor.set_view_filter(self.log_search.text(), strategy or "", self.symbol_filter.currentData() or "")

    def _apply_symbol_filter(self, *_):
        self._filter_strategies(self.search_edit.text())
        self._apply_log_filter()

    def _apply_stop_scope(self, *_):
        name = self.current_strategy_name() if self._stop_scope.isChecked() else ""
        self.stop_order_monitor.set_strategy(name or "")

    def _refresh_symbol_filter(self):
        selected = self.symbol_filter.currentData()
        symbols = sorted(set(filter(None, (_safe_sym_label(row.get("vt_symbol"))
                                            for row in self.strategy_data.values()))))
        if symbols != [self.symbol_filter.itemData(i) for i in range(1, self.symbol_filter.count())]:
            with QtCore.QSignalBlocker(self.symbol_filter):
                self.symbol_filter.clear()
                self.symbol_filter.addItem("全部合约", "")
                for symbol in symbols:
                    self.symbol_filter.addItem(symbol, symbol)
                self.symbol_filter.setCurrentIndex(max(0, self.symbol_filter.findData(selected)))

    def set_initial_symbol(self, symbol):
        self._initial_symbol = _safe_sym_label(symbol)

    def sync_homepage_symbol(self, symbol):
        self.set_initial_symbol(symbol)

    def set_favorite_symbols(self, symbols):
        self._favorite_symbols = list(dict.fromkeys(filter(None, map(_safe_sym_label, symbols or ()))))

    def _update_log_count(self, visible: int, total: int) -> None:
        if total == 0:
            self.log_count_badge.setText("0 条")
        elif visible == total:
            self.log_count_badge.setText(f"共 {total} 条")
        else:
            self.log_count_badge.setText(f"{visible} / {total} 条")

    def _update_trade_stats(self, total_fills: int, open_lots: int) -> None:
        if self.total_label is None:
            self.realized_card.set_subtitle(f"已扣分摊手续费 · 累计 {total_fills} 笔成交")
            if open_lots > 0:
                self.floating_card.set_subtitle(f"按最新行情估算 · {open_lots} 笔未平开仓")
            else:
                self.floating_card.set_subtitle("未平仓按最新有效行情估算")

    def _load_strategy_classes(self) -> None:
        self.strategy_class_names = sorted(
            self.cta_engine.get_all_strategy_class_names()
        )

    def process_strategy_event(self, event: Event) -> None:
        data = event.data
        name = data["strategy_name"]
        if data.get("removed"):
            self._remove_strategy_row(name)
            return
        self.strategy_data[name] = data
        self._refresh_symbol_filter()
        item = self._find_item(name)
        variables = data.get("variables", {})
        state = strategy_state(variables)
        contract = _safe_sym_label(data.get("vt_symbol"))
        pos = data.get("display_pos", variables.get("pos"))
        pos_text, pos_tone = _format_sidebar_position(pos)

        if item is None:
            item = QtWidgets.QTreeWidgetItem([name, state.text])
            item.setData(0, QtCore.Qt.ItemDataRole.UserRole, name)
            self.strategy_tree.addTopLevelItem(item)
        else:
            item.setText(1, state.text)

        item.setToolTip(0, f"{data.get('vt_symbol', '—')}\n{data.get('class_name', '—')}\n{state.text} · {state.detail}")
        role, _ = _state_semantics(state)
        item.setData(0, QtCore.Qt.ItemDataRole.AccessibleTextRole, f"{name} · {state.text}")
        item.setData(0, ROLE_SYMBOL, contract)
        item.setData(0, ROLE_POS_TEXT, pos_text)
        item.setData(0, ROLE_POS_TONE, pos_tone)
        palette = colors()
        item.setForeground(1, QtGui.QBrush(QtGui.QColor(palette.get(role, palette["secondary"]))))
        item.setData(1, ROLE_STATE_ROLE, role)

        if name not in self.parameter_monitors:
            parameter_monitor = StrategyParamView(data.get("parameters", {}), on_edit=self.edit_selected)
            variable_monitor = StrategyVariableView(self._display_variables(data))
            self.parameter_monitors[name] = parameter_monitor
            self.variable_monitors[name] = variable_monitor
            self.parameter_host.addWidget(parameter_monitor)
            self.variable_host.addWidget(variable_monitor)
        else:
            self.parameter_monitors[name].update_data(data.get("parameters", {}))
            self.variable_monitors[name].update_data(self._display_variables(data))

        current = self.current_strategy_name()
        if current == name:
            self._render_selected(data)
        self._update_summary()
        self._apply_symbol_filter()

    def _find_item(self, name: str):
        for index in range(self.strategy_tree.topLevelItemCount()):
            item = self.strategy_tree.topLevelItem(index)
            if item.data(0, QtCore.Qt.ItemDataRole.UserRole) == name:
                return item
        return None

    @staticmethod
    def _display_variables(data):
        variables = data.get("variables", {})
        return dict(variables, pos=data["display_pos"]) if "display_pos" in data else variables

    def current_strategy_name(self) -> str | None:
        item = self.strategy_tree.currentItem()
        return item.data(0, QtCore.Qt.ItemDataRole.UserRole) if item else None

    def _select_strategy(self, item, previous=None) -> None:
        if item is None:
            self.trigger_monitor.set_strategy("", "", None)
            self.trade_history.set_strategy('')
            self._apply_log_filter()
            self._apply_stop_scope()
            self.detail_widget.hide()
            self.empty_label.show()
            return
        name = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
        data = self.strategy_data.get(name)
        if data:
            self._render_selected(data)
        self._apply_log_filter()
        self._apply_stop_scope()

    def _render_selected(self, data: dict) -> None:
        self.empty_label.hide()
        self.detail_widget.show()
        name = data["strategy_name"]
        self.trade_history.set_strategy(name)
        if self.total_label is not None:
            pnl = data.get('position_pnl') or {}
            self._render_pnl(pnl.get('realized'), pnl.get('floating'), pnl.get('total'))
        variables = data.get("variables", {})
        vt_symbol = data.get("vt_symbol")
        self.trigger_monitor.set_strategy(name, data.get("class_name"), variables.get("runtime_state"), vt_symbol)
        state = strategy_state(variables)
        _, state_tone = _state_semantics(state)

        self.name_label.setText(name)
        self.meta_label.setText(_safe_sym_label(vt_symbol) or "—")
        self.meta_label.setToolTip(
            f"{data.get('vt_symbol', '—')}\n{data.get('class_name', '—')} · 作者 {data.get('author', '—')}"
        )

        class_name = data.get("class_name", "")
        tpl_title, _ = strategy_template_help(class_name) if class_name else ("—", "")
        sub_text = f"{tpl_title} · {class_name}" if class_name and tpl_title != class_name else (class_name or "—")
        self.template_sub_label.setText(sub_text)

        trading = bool(variables.get("trading"))
        inited = bool(variables.get("inited"))
        recovery = bool(variables.get("has_active_order") or variables.get("recovery_required"))
        read_only = data.get("read_only") is True
        control = data.get("control") or {}
        blocked = state.text == "托管中，下单闭锁"

        self.state_label.setText("运行中 · 下单闭锁" if blocked else state.text)
        self.state_label.setProperty("ctaStateRunning", state.text == "托管运行中")
        self.state_label.setProperty("ctaStateTone", state_tone)
        repolish(self.state_label)
        self.state_label.setToolTip(state.detail + ("。此处查看服务器托管状态。" if read_only and not control else ""))

        # Contextual diagnostic banner only when actionable (blocked / warning / recovery)
        if blocked:
            diag = " · ".join(
                str(variables[k]).strip()
                for k in ("adapter_status", "health_status")
                if variables.get(k) and str(variables.get(k)).strip() not in {"正常", "—"}
            )
            self.alert_banner.set_alert("blocked", "下单闭锁", diag or state.detail)
        elif recovery:
            self.alert_banner.set_alert("warning", "等待核对", "存在活动委托或待核对仓位，请核对后再操作启动或移除。")
        elif state_tone == "warning" and state.text != "已就绪，未启动":
            self.alert_banner.set_alert("warning", state.text, state.detail)
        else:
            self.alert_banner.set_alert(None)

        pos = data.get("display_pos", variables.get("pos"))
        unit = _base_coin(vt_symbol)
        self.position_label.setText(_position_text(pos, unit))
        target = variables.get("target_pos", variables.get("target_qty"))
        if not isinstance(pos, (float, int)):
            tone, subtitle = "muted", "持仓待同步"
        elif abs(pos) <= 1e-12:
            tone, subtitle = "neutral", "当前空仓"
        elif pos > 0:
            tone, subtitle = "up", "多头持仓"
        else:
            tone, subtitle = "down", "空头持仓"
        if isinstance(pos, (float, int)) and isinstance(target, (float, int)):
            subtitle += f" · 目标 {_position_text(target, unit)}"
        self.position_card.set_tone(tone)
        self.position_card.set_subtitle(subtitle)

        self.init_button.setEnabled(not inited)
        self.start_button.setEnabled(inited and not trading and not recovery)
        self.stop_button.setEnabled(trading or recovery)
        self.init_button.setVisible(not read_only and not inited and not trading and not recovery)
        self.start_button.setVisible(not read_only and inited and not trading and not recovery)
        self.stop_button.setVisible(not read_only and (trading or recovery))
        self.instance_actions.setVisible(not read_only)
        if control:
            self.start_button.setVisible(bool(control.get("start")))
            self.start_button.setEnabled(bool(control.get("start")))
            self.stop_button.setVisible(bool(control.get("stop")))
            self.stop_button.setEnabled(bool(control.get("stop")))
        self.edit_button.setEnabled(not trading and not read_only)
        self.remove_button.setEnabled(not trading and not getattr(self.cta_engine, 'builtin_only', False))

        param_view = self.parameter_monitors[name]
        param_view.set_editable(not trading and not read_only)
        self.parameter_host.setCurrentWidget(param_view)
        self.variable_host.setCurrentWidget(self.variable_monitors[name])
        self._render_overview(data, state)
        self.refresh_route()

    def _render_overview(self, data: dict, state: StrategyState) -> None:
        variables = data.get("variables", {})
        route = self._route_text(data.get("vt_symbol"))
        management = variables.get("management_status")
        permission = "未启动下单"
        if management in {"starting", "stopping"}:
            permission = "启动核对中" if management == "starting" else "暂停开仓"
        elif variables.get("trading"):
            if variables.get("execution_blocked"):
                permission = "闭锁"
            elif variables.get("opening_paused"):
                permission = "暂停开仓"
            else:
                permission = "允许下单"
        unit = _base_coin(data.get("vt_symbol"))
        target = variables.get("target_pos", variables.get("target_qty"))
        rows = [
            ("托管状态", state.text if management else
             "托管运行" if variables.get("trading") else state.text),
            ("下单权限", permission if state.text != "托管中，下单闭锁" else "闭锁"),
            ("下单账户", route),
            ("当前持仓", _position_text(data.get("display_pos", variables.get("pos")), unit)),
            ("目标持仓", _position_text(target, unit)),
            ("状态说明", state.detail),
        ]
        diagnostics = (
            ("运行健康", "health_status"),
            ("适配器诊断", "adapter_status"),
            ("最近决策", "last_reason"),
            ("最近动作", "last_action"),
            ("历史K线数量", "historical_bar_count"),
            ("历史预热就绪", "history_ready"),
            ("实时Tick数量", "heartbeat_count"),
            ("完整实时K线", "live_bar_count"),
            ("最后收盘K线", "last_bar_time"),
            ("最后收盘价", "last_bar_close"),
            ("此前K线均价", "reference_sma"),
            ("收盘偏离（bp）", "deviation_bps"),
            ("信号评估次数", "signal_evaluations"),
            ("入场信号次数", "entry_signal_count"),
            ("退出信号次数", "exit_signal_count"),
            ("委托数量", "order_count"),
            ("成交数量", "trade_count"),
            ("完整开平轮次", "round_trips"),
            ("行情断档次数", "data_gap_count"),
            ("最后行情", "last_tick_time"),
            ("最后成交", "last_trade_time"),
            ("资金来源", "capital_source"),
            ("绑定路由", "bound_gateway_name"),
            ("交易闭锁", "restart_blocked"),
            ("委托阻止", "execution_blocked"),
        )
        for label, key in diagnostics:
            if key in variables:
                rows.append((label, str(variables[key])))
        self.overview_table.setRowCount(len(rows))
        for row, (key, value) in enumerate(rows):
            self.overview_table.setItem(row, 0, QtWidgets.QTableWidgetItem(key))
            self.overview_table.setItem(row, 1, QtWidgets.QTableWidgetItem(value))
        self.overview_dashboard.set_rows(rows)

    def _route_text(self, vt_symbol: str | None = None) -> str:
        if getattr(self.cta_engine, "builtin_only", False):
            return "实盘账户"
        session = getattr(self.cta_engine, "session", None)
        if session is not None:
            name = str((getattr(session, "snapshot", None) or {}).get("account_name") or "").strip()
            if name:
                return name
        raw = current_route_text(self.main_engine, vt_symbol)
        return "实盘账户" if "实盘" in raw else "模拟账户1"

    def _select_paper_account(self, index):
        account = self.paper_account_combo.itemData(index)
        if not account:
            return
        try:
            self.cta_engine.session.select_paper_account(account)
        except (RuntimeError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, '模拟账户切换', str(exc))

    def _manage_paper_accounts(self):
        from .paper_account_ui import show_paper_accounts
        show_paper_accounts(self.cta_engine.session, self)

    def refresh_route(self) -> None:
        if self.paper_account_combo is not None:
            state = self.cta_engine.session.snapshot
            rows = state.get('paper_accounts', [])
            self.paper_account_combo.blockSignals(True)
            signature=tuple((row['id'],row['name']) for row in rows)
            if signature!=getattr(self,'_paper_account_options',None):
                self.paper_account_combo.clear()
                for row in rows:
                    self.paper_account_combo.addItem(row['name'], row['id'])
                self._paper_account_options=signature
            self.paper_account_combo.setCurrentIndex(self.paper_account_combo.findData(state.get('account_id','SIM')))
            self.paper_account_combo.blockSignals(False)
        data = self.strategy_data.get(self.current_strategy_name() or "", {})
        route = self._route_text(data.get("vt_symbol"))
        self.route_badge.setText(route)
        if data:
            self._render_overview(data, strategy_state(data.get("variables", {})))

    def _update_summary(self) -> None:
        variables = [data.get("variables", {}) for data in self.strategy_data.values()]
        running = sum(bool(item.get("trading")) for item in variables)
        ready = sum(bool(item.get("inited")) for item in variables)
        self.strategy_count.setText(f"策略 · {len(variables)}")
        self.running_badge.setText(f"{running} 运行")
        self.global_actions.setToolTip(f"策略 {len(variables)} · 运行 {running} · 已初始化 {ready}")

    def _render_pnl(self, realized, floating, total=None):
        self._last_pnl_values = (realized, floating, total)
        if self.realized_card is not None:
            self.realized_card.set_highlight(isinstance(realized, (int, float)) and realized > 0)
        if self.total_card is not None:
            self.total_card.set_highlight(isinstance(total, (int, float)) and total > 0)

        pairs = [
            (self.realized_card, self.realized_label, realized),
            (self.floating_card, self.floating_label, floating),
        ]
        if self.total_card is not None and self.total_label is not None:
            pairs.append((self.total_card, self.total_label, total))

        for card, label, amount in pairs:
            label.setText('—' if amount is None else f'{money(amount)} USDT')
            tone = 'muted' if amount is None or amount == 0 else ('up' if amount > 0 else 'down')
            card.set_tone(tone)

    def _filter_strategies(self, text: str) -> None:
        query = text.strip().casefold()
        mode = self._sidebar_filter
        symbol = self.symbol_filter.currentData()
        first_visible = None
        for index in range(self.strategy_tree.topLevelItemCount()):
            item = self.strategy_tree.topLevelItem(index)
            name = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
            data = self.strategy_data.get(name, {})
            variables = data.get("variables", {})
            trading = bool(variables.get("trading"))
            matches_mode = (
                mode == "all"
                or (mode == "running" and trading)
                or (mode == "idle" and not trading)
            )
            haystack = " ".join((name, str(data.get("vt_symbol", "")), str(data.get("class_name", "")))).casefold()
            matches_query = not query or query in haystack
            matches_symbol = not symbol or _safe_sym_label(data.get("vt_symbol")) == symbol
            item.setHidden(not (matches_mode and matches_query and matches_symbol))
            if first_visible is None and not item.isHidden():
                first_visible = item
        current = self.strategy_tree.currentItem()
        if current is None or current.isHidden():
            self.strategy_tree.setCurrentItem(first_visible)

    def add_strategy(self) -> None:
        if getattr(self.cta_engine, "builtin_only", False):
            self._load_strategy_classes()
        if not self.strategy_class_names:
            QtWidgets.QMessageBox.warning(
                self, "没有可用模板", "未发现策略模板，请先检查策略包是否已正确加载。"
            )
            return
        existing = {}
        if getattr(self.cta_engine, "builtin_only", False):
            for name, row in self.strategy_data.items():
                if row.get("read_only"):
                    existing.setdefault(row["class_name"], []).append(name)
        existing_symbols = {name: row.get("vt_symbol") for name, row in self.strategy_data.items()}
        template_dialog = StrategyTemplateDialog(
            self.strategy_class_names, self, existing=existing, symbols=existing_symbols
        )
        if template_dialog.exec_() != template_dialog.DialogCode.Accepted:
            return
        class_name = template_dialog.selected_class_name()
        if linked := template_dialog.selected_instance_name():
            if item := self._find_item(linked):
                if item.isHidden():
                    self.search_edit.clear()
                    self.symbol_filter.setCurrentIndex(0)
                    self._set_sidebar_filter("all")
                self.strategy_tree.setCurrentItem(item)
            return
        parameters = self.cta_engine.get_strategy_class_parameters(class_name)
        editor = DescriptiveSettingEditor(
            parameters, class_name=class_name, main_engine=self.main_engine, cta_engine=self.cta_engine,
            initial_symbol=self._initial_symbol, favorite_symbols=self._favorite_symbols,
        )
        if editor.exec_() == editor.DialogCode.Accepted:
            setting = editor.get_setting()
            self.cta_engine.add_strategy(
                class_name, setting.pop("strategy_name"), setting.pop("vt_symbol"), setting
            )

    def init_selected(self) -> None:
        if name := self.current_strategy_name():
            self.cta_engine.init_strategy(name)

    def start_selected(self) -> None:
        if name := self.current_strategy_name():
            self.cta_engine.start_strategy(name)

    def stop_selected(self) -> None:
        if name := self.current_strategy_name():
            self.cta_engine.stop_strategy(name)

    def edit_selected(self) -> None:
        if not (name := self.current_strategy_name()):
            return
        editor = DescriptiveSettingEditor(
            self.cta_engine.get_strategy_parameters(name), strategy_name=name,
            main_engine=self.main_engine, cta_engine=self.cta_engine,
            initial_symbol=self._initial_symbol, favorite_symbols=self._favorite_symbols,
        )
        if editor.exec_() == editor.DialogCode.Accepted:
            self.cta_engine.edit_strategy(name, editor.get_setting())

    def remove_selected(self) -> None:
        if not (name := self.current_strategy_name()):
            return
        reason = strategy_removal_block_reason(self.strategy_data.get(name, {}))
        if reason:
            QtWidgets.QMessageBox.warning(self, "不能移除策略", reason)
            return
        answer = QtWidgets.QMessageBox.question(
            self, "确认移除策略", f"确定移除策略“{name}”？\n该操作不会自动平仓。"
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        if self.cta_engine.remove_strategy(name):
            self._remove_strategy_row(name)

    def _remove_strategy_row(self, name: str) -> None:
        item = self._find_item(name)
        if item:
            self.strategy_tree.takeTopLevelItem(self.strategy_tree.indexOfTopLevelItem(item))
        self.strategy_data.pop(name, None)
        self._refresh_symbol_filter()
        self._apply_symbol_filter()
        parameter = self.parameter_monitors.pop(name, None)
        variable = self.variable_monitors.pop(name, None)
        if parameter:
            parameter.deleteLater()
        if variable:
            variable.deleteLater()
        self._update_summary()

    def roll(self) -> None:
        RolloverTool(self).exec_()

    def _disconnect_theme(self, *_args) -> None:
        theme = getattr(self, "_theme", None)
        if theme is None:
            return
        try:
            theme.changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass

    def closeEvent(self, event) -> None:
        self.route_timer.stop()
        self.trigger_monitor.set_active(False)
        self._disconnect_theme()
        try:
            self.event_engine.unregister(EVENT_CTA_STRATEGY, self.signal_strategy.emit)
        except (ValueError, KeyError, RuntimeError):
            pass
        super().closeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.trigger_monitor.set_active(True)
        # Keep initial focus off the top-bar nav link so it doesn't show an unintended blue box
        QtCore.QTimer.singleShot(0, lambda: self.strategy_tree.setFocus(QtCore.Qt.FocusReason.OtherFocusReason))

    def hideEvent(self, event):
        self.trigger_monitor.set_active(False)
        super().hideEvent(event)

    def show(self) -> None:
        self.showMaximized()


def install_cta_workbench() -> None:
    """Replace only the GUI entry class; keep vn.py's CTA engine unchanged."""
    import vnpy_ctastrategy.ui

    vnpy_ctastrategy.ui.CtaManager = BitgetCtaManager
