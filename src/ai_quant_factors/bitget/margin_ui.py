"""Read-only exchange risk workspace and explicit manual order margin scope."""
from copy import copy
from datetime import datetime, timezone, timedelta
import time
from PySide6 import QtCore, QtGui, QtWidgets
from vnpy.trader.constant import Direction, Offset, OrderType
from .margin import EVENT_MARGIN_SNAPSHOT, optional_number
from .margin_management import EVENT_MARGIN_OPERATION
from .position_data import local_positions_known, native_position_view

MODE_NAMES = {"crossed": "全仓", "isolated": "逐仓", "unknown": "未返回"}
SIDE_NAMES = {Direction.LONG: "多", Direction.SHORT: "空", Direction.NET: "净"}
HOLD_NAMES = {"hedge_mode": "双向持仓", "one_way_mode": "单向持仓"}


def amount(value, suffix="", decimals=2):
    value = optional_number(value)
    return "—" if value is None else f"{value:,.{decimals}f}" + suffix


def rate(value):
    value = optional_number(value)
    return "—" if value is None else f"{value * 100:.2f}%"


def age_text(received_at, limit=10):
    if not received_at:
        return "尚未同步"
    age = max(0, time.monotonic() - received_at)
    return f"已陈旧 {age:.0f}s" if age > limit else f"{age:.0f}s前同步"


def position_cells(p, facts=None):
    row = native_position_view(p) if facts is None else facts
    liquidation = ("不适用" if row["liquidation"] is not None and row["liquidation"] <= 0
                   else amount(row["liquidation"], decimals=1))
    coin = " " + row["margin_coin"] if row["margin_coin"] else ""
    return [row["symbol"], "多" if row["side"] == "long" else "空",
            MODE_NAMES.get(row["mode"], "未返回"), amount(row["leverage"], "x", 1),
            amount(row["qty"], decimals=4), amount(row["margin"], coin),
            amount(row["pnl"]), rate(row["mmr"]), liquidation,
            *(amount(row[key], coin, 6) for key in ("realized_gross", "funding_fee", "open_fee", "close_fee"))]


class MarginPositionsWidget(QtWidgets.QWidget):
    snapshot_signal = QtCore.Signal(object)

    def shutdown(self):
        self.timer.stop()
        self.event_engine.unregister(EVENT_MARGIN_SNAPSHOT, self._handler)

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def __init__(self, main_engine, event_engine, native_page):
        super().__init__()
        self.main_engine, self.event_engine = main_engine, event_engine
        self.mode, self.snapshot = "PAPER", None
        self.dialog = None
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.stack = QtWidgets.QStackedWidget()
        paper = QtWidgets.QWidget()
        paper_layout = QtWidgets.QVBoxLayout(paper)
        paper_layout.setContentsMargins(0, 0, 0, 0)
        notice = QtWidgets.QLabel("PAPER · 本地模拟未模拟保证金、杠杆与强平")
        notice.setProperty("role", "muted")
        notice.setContentsMargins(12, 5, 12, 5)
        paper_layout.addWidget(notice)
        paper_layout.addWidget(native_page, 1)
        native_page.show()
        self.stack.addWidget(paper)
        live = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(live)
        layout.setContentsMargins(12, 5, 12, 5)
        layout.setSpacing(5)
        header = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel("BITGET · 尚未同步")
        self.status.setProperty("role", "muted")
        header.addWidget(self.status, 1)
        details = QtWidgets.QPushButton("仓位与保证金 ↗")
        details.clicked.connect(self.open_details)
        header.addWidget(details)
        self.adjust_button = QtWidgets.QPushButton("调整杠杆 / 保证金")
        self.adjust_button.clicked.connect(self.open_adjustment)
        header.addWidget(self.adjust_button)
        layout.addLayout(header)
        self.table = QtWidgets.QTableWidget(0, 13)
        self.table.setHorizontalHeaderLabels(["合约", "方向", "保证金模式", "杠杆", "数量", "仓位保证金", "浮动盈亏", "维持保证金率", "预估强平价", "已实现盈亏", "累计资金费", "开仓手续费", "平仓手续费"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setMinimumSectionSize(45)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellDoubleClicked.connect(lambda *_: self.open_details())
        layout.addWidget(self.table, 1)
        self.empty = QtWidgets.QLabel("尚未同步交易所仓位")
        self.empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.empty.setProperty("role", "muted")
        layout.addWidget(self.empty)
        self.stack.addWidget(live)
        root.addWidget(self.stack)
        self.snapshot_signal.connect(self.process_snapshot)
        self._handler = self.snapshot_signal.emit
        event_engine.register(EVENT_MARGIN_SNAPSHOT, self._handler)
        gateway = main_engine.get_gateway("BITGET")
        if getattr(gateway, "margin_management", None):
            gateway.margin_management.bind(main_engine)
        if callable(getattr(gateway, "margin_snapshot", None)):
            self.process_snapshot(type("SnapshotEvent", (), {"data": gateway.margin_snapshot()})())
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh_freshness)
        self.timer.start(1000)

    def open_adjustment(self, *_):
        from .margin_management import ManagementScope
        from .margin_management_ui import open_management_dialog
        scope = None
        if local_positions_known(self.snapshot) and 0 <= self.table.currentRow() < len(self.snapshot.positions):
            row = native_position_view(self.snapshot.positions[self.table.currentRow()])
            if row["mode"] in {"crossed", "isolated"}:
                side = "both" if row["mode"] == "crossed" else row["side"]
                scope = ManagementScope(row["symbol"], row["mode"], side, row["category"])
        elif not local_positions_known(self.snapshot):
            manager = getattr(self.main_engine.get_gateway("BITGET"), "margin_management", None)
            if not (manager and manager.blocking):
                return None
        return open_management_dialog(self.main_engine, self.window(), scope)

    def set_mode(self, mode):
        self.mode = mode
        self.stack.setCurrentIndex(1 if mode == "BITGET" else 0)
        if self.dialog is not None and mode != "BITGET":
            self.dialog.hide()

    def process_snapshot(self, event):
        snapshot = event.data
        if snapshot.gateway_name != "BITGET":
            return
        self.snapshot = snapshot
        selected = self.table.currentRow()
        self.table.setRowCount(len(snapshot.positions))
        for row, position in enumerate(snapshot.positions):
            facts = native_position_view(position)
            values = position_cells(position, facts)
            for column, text in enumerate(values):
                cell = QtWidgets.QTableWidgetItem(text)
                cell.setToolTip(f"{text}\n{position.vt_positionid}")
                if column not in {0, 1, 2}:
                    cell.setFont(QtGui.QFont("Consolas", 9))
                    cell.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                if column == 2:
                    cell.setForeground(QtGui.QColor("#CCD5FF" if position.margin_mode == "crossed" else "#E5BB76"))
                if column == 6:
                    pnl = facts["pnl"] or 0
                    cell.setForeground(QtGui.QColor("#62C4AD" if pnl > 0 else "#EB8794" if pnl < 0 else "#A7B2C0"))
                self.table.setItem(row, column, cell)
        if snapshot.positions:
            self.table.selectRow(min(max(selected, 0), len(snapshot.positions)-1))
        self.empty.setVisible(not snapshot.positions)
        self.refresh_freshness()
        if self.dialog is not None:
            self.render_details()

    def refresh_freshness(self):
        s = self.snapshot
        if not s:
            return
        hold = HOLD_NAMES.get(s.settings.get("holdMode"), "持仓模式未返回")
        error = " · 同步失败，保留上次数据" if s.errors else ""
        manager = getattr(self.main_engine.get_gateway("BITGET"), "margin_management", None)
        pending = bool(manager and manager.blocking)
        operation = " · 配置变更待核对" if pending else ""
        self.adjust_button.setText("配置待核对" if pending else "调整杠杆 / 保证金")
        self.status.setText(f"{s.environment} · {hold} · {len(s.positions)} 个独立仓位 · {age_text(s.positions_at)}{error}{operation}")
        stale = not local_positions_known(s)
        self.adjust_button.setEnabled(not stale or pending)
        self.empty.setText("尚未同步交易所仓位" if stale else "暂无交易所持仓")
        self.status.setStyleSheet("color:#E5BB76;" if stale else "color:#A7B2C0;")
        if self.dialog is not None and self.dialog.isVisible():
            self.detail_source.setText(f"BITGET / {s.environment} · 账户：{age_text(s.account_at)}    仓位：{age_text(s.positions_at)}    杠杆配置：{age_text(s.settings_at, 60)}")
            self.detail_error.setText("；".join(f"{key}: {value}" for key, value in s.errors.items()))
            self.detail_error.setVisible(bool(s.errors))

    def open_details(self):
        if self.dialog is None:
            self.dialog = QtWidgets.QDialog(self)
            self.dialog.setWindowTitle("Bitget · 仓位与保证金")
            self.dialog.resize(1040, 720)
            root = QtWidgets.QVBoxLayout(self.dialog)
            root.setContentsMargins(20, 16, 20, 16)
            root.setSpacing(12)
            title = QtWidgets.QLabel("账户风险 / 独立仓位")
            title.setStyleSheet("font-size:22px; font-weight:600;")
            root.addWidget(title)
            self.detail_source = QtWidgets.QLabel()
            self.detail_source.setProperty("role", "muted")
            root.addWidget(self.detail_source)
            self.detail_error = QtWidgets.QLabel()
            self.detail_error.setWordWrap(True)
            self.detail_error.setStyleSheet("color:#E5BB76;")
            root.addWidget(self.detail_error)
            grid = QtWidgets.QGridLayout()
            self.risk_values = {}
            for i, (key, label) in enumerate([
                ("equity", "账户权益 · USD"), ("effective_equity", "有效保证金 · USD"),
                ("initial_margin", "初始保证金 · USD"), ("maintenance_margin", "维持保证金 · USD"),
                ("account_leverage", "账户整体杠杆"), ("margin_ratio", "保证金比率"),
                ("position_margin_ratio", "账户仓位 MMR"), ("position_value", "仓位名义价值 · USD")]):
                frame = QtWidgets.QFrame()
                frame.setObjectName("riskMetric")
                frame.setStyleSheet("QFrame#riskMetric {background:#2A313A;border-radius:8px;}")
                box = QtWidgets.QVBoxLayout(frame)
                caption = QtWidgets.QLabel(label)
                caption.setProperty("role", "muted")
                box.addWidget(caption)
                value = QtWidgets.QLabel("—")
                value.setStyleSheet("font-family:Bahnschrift,Consolas;font-size:24px;font-weight:600;")
                value.setToolTip("账户口径，来自 /api/v3/account/assets；不等同于任一仓位的设定杠杆或维持保证金率")
                box.addWidget(value)
                self.risk_values[key] = value
                grid.addWidget(frame, i//4, i%4)
            root.addLayout(grid)
            self.position_selector = QtWidgets.QComboBox()
            self.position_selector.currentIndexChanged.connect(self.render_position_detail)
            root.addWidget(self.position_selector)
            self.position_details = QtWidgets.QTableWidget(0, 2)
            self.position_details.setHorizontalHeaderLabels(["单仓指标", "交易所返回值"])
            self.position_details.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
            self.position_details.verticalHeader().hide()
            self.position_details.setShowGrid(False)
            self.position_details.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            root.addWidget(self.position_details, 1)
            note = QtWidgets.QLabel("全仓仓位共享账户风险；仓位保证金不代表独立风险资金。此页只展示交易所数据。")
            note.setWordWrap(True)
            note.setProperty("role", "muted")
            root.addWidget(note)
        self.render_details()
        if self.snapshot and 0 <= self.table.currentRow() < len(self.snapshot.positions):
            key = self.snapshot.positions[self.table.currentRow()].vt_positionid
            self.position_selector.setCurrentIndex(self.position_selector.findData(key))
        self.dialog.show()
        self.dialog.raise_()
        self.refresh_freshness()

    def render_details(self):
        s = self.snapshot
        if not s:
            return
        for key, label in self.risk_values.items():
            value = getattr(s.account, key, None)
            label.setText(rate(value) if key.endswith("ratio") else amount(value, "x" if key == "account_leverage" else ""))
        selected = self.position_selector.currentData()
        self.position_selector.blockSignals(True)
        self.position_selector.clear()
        for p in s.positions:
            row = native_position_view(p)
            side = "多" if row["side"] == "long" else "空"
            identity = f"{row['symbol']} / {side} / {MODE_NAMES.get(row['mode'], '未返回')} / {amount(row['leverage'], 'x', 1)} / {row['margin_coin'] or '—'}"
            self.position_selector.addItem(identity, p.vt_positionid)
        target = self.position_selector.findData(selected)
        if target < 0:
            target = min(max(self.table.currentRow(), 0), len(s.positions)-1)
        self.position_selector.setCurrentIndex(target)
        self.position_selector.blockSignals(False)
        self.render_position_detail()

    def render_position_detail(self, *_):
        if not self.snapshot:
            return
        key = self.position_selector.currentData()
        p = next((p for p in self.snapshot.positions if p.vt_positionid == key), None)
        values = []
        if p:
            stamp = datetime.fromtimestamp(p.updated_ms/1000, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S UTC+8") if p.updated_ms else "—"
            row = native_position_view(p)
            cells = position_cells(p, row)
            funding_cells = cells[9:]
            values = [("保证金模式", MODE_NAMES.get(p.margin_mode, "未返回")),
                      ("持仓模式", HOLD_NAMES.get(p.hold_mode, "未返回")),
                      ("该仓杠杆", amount(p.leverage, "x")),
                      ("仓位保证金", amount(p.margin_balance, f" {p.margin_coin}")),
                      ("维持保证金率", rate(p.maintenance_margin_rate)),
                      ("预估强平价", cells[8]),
                      ("开仓均价 / 标记价格", amount(row["entry"]) + " / " + amount(row["mark_price"])),
                      ("可平数量 / 冻结数量", amount(p.available_volume, decimals=4) + " / " + amount(p.frozen, decimals=4)),
                      ("浮动盈亏 / 收益率", amount(row["pnl"], f" {p.margin_coin}") + " / " +
                       amount(row["profit_rate_percent"], "%")),
                      *zip(("已实现盈亏", "累计资金费", "开仓手续费", "平仓手续费"), funding_cells),
                      ("交易所更新时间", stamp)]
        self.position_details.setRowCount(len(values))
        for i, pair in enumerate(values):
            for j, text in enumerate(pair):
                self.position_details.setItem(i, j, QtWidgets.QTableWidgetItem(text))


class ManualMarginContext(QtCore.QObject):
    snapshot_signal = QtCore.Signal(object)
    operation_signal = QtCore.Signal(object)

    def __init__(self, trading, main_engine, event_engine):
        super().__init__(trading)
        self.event_engine = event_engine
        self.trading, self.main_engine = trading, main_engine
        self.snapshot = None
        self.panel = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.panel)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(4)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("全仓", "crossed")
        self.mode.addItem("逐仓", "isolated")
        self.mode.setToolTip("选择本次实盘委托的保证金范围，不会更改交易所杠杆")
        self.leverage = QtWidgets.QLabel("本地模拟不模拟杠杆")
        self.leverage.setWordWrap(True)
        self.leverage.setProperty("role", "muted")
        self.scope_label = QtWidgets.QLabel()
        self.scope_label.setWordWrap(False)
        self.scope_label.setStyleSheet("font-size:11px;")
        self.estimate = QtWidgets.QLabel("—")
        self.estimate.setWordWrap(True)
        self.estimate.setToolTip("仅估算开仓名义金额 ÷ 配置杠杆；不含手续费、阶梯和交易所风险调整，不是可用保证金。")
        self.sync_status = QtWidgets.QLabel()
        self.sync_status.setWordWrap(True)
        self.sync_status.setProperty("role", "muted")
        self.details_toggle = QtWidgets.QToolButton()
        self.details_toggle.setText("单仓风险指标")
        self.details_toggle.setArrowType(QtCore.Qt.ArrowType.RightArrow)
        self.details_toggle.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_toggle.setCheckable(True)
        self.risk_panel = QtWidgets.QWidget()
        risk_form = QtWidgets.QFormLayout(self.risk_panel)
        risk_form.setContentsMargins(0, 0, 0, 0)
        risk_form.setSpacing(4)
        self.risk_values = {}
        for key, caption in (("position_leverage", "该仓杠杆"), ("margin", "仓位保证金"),
                             ("mmr", "维持保证金率"), ("liquidation", "预估强平价")):
            label = QtWidgets.QLabel("—")
            label.setWordWrap(True)
            risk_form.addRow(caption, label)
            self.risk_values[key] = label
        self.risk_panel.hide()
        self.details_toggle.toggled.connect(self.risk_panel.setVisible)
        self.details_toggle.toggled.connect(lambda value: self.details_toggle.setArrowType(QtCore.Qt.ArrowType.DownArrow if value else QtCore.Qt.ArrowType.RightArrow))
        form.addRow("保证金", self.mode)
        form.addRow("作用范围", self.scope_label)
        leverage_row = QtWidgets.QWidget()
        leverage_layout = QtWidgets.QHBoxLayout(leverage_row)
        leverage_layout.setContentsMargins(0, 0, 0, 0)
        leverage_layout.addWidget(self.leverage, 1)
        self.adjust = QtWidgets.QPushButton("调整")
        self.adjust.setToolTip("调整当前范围的杠杆 / 逐仓保证金；提交后回读确认")
        self.adjust.setMaximumWidth(60)
        self.adjust.clicked.connect(self.open_adjustment)
        leverage_layout.addWidget(self.adjust)
        form.addRow("配置杠杆", leverage_row)
        form.addRow("预估初始保证金", self.estimate)
        self.position_summary = QtWidgets.QLabel("该仓 — · 维持率 —")
        self.position_summary.setStyleSheet("font-size:11px;")
        self.position_summary.setToolTip("当前选择的单仓保证金 / 维持保证金率；全仓多空共享账户风险。")
        form.addRow(self.position_summary)
        form.addRow(self.details_toggle)
        form.addRow(self.risk_panel)
        form.addRow(self.sync_status)
        self.mode.currentIndexChanged.connect(self.refresh)
        trading.gateway_combo.currentTextChanged.connect(self.refresh)
        trading.direction_combo.currentTextChanged.connect(self.refresh)
        trading.offset_combo.currentTextChanged.connect(self.refresh)
        trading.symbol_line.textChanged.connect(self.refresh)
        trading.price_line.textChanged.connect(self.refresh)
        trading.volume_line.textChanged.connect(self.refresh)
        trading.order_type_combo.currentTextChanged.connect(self.refresh)
        self.operation_signal.connect(lambda _: self.refresh())
        event_engine.register(EVENT_MARGIN_OPERATION, self.operation_signal.emit)
        self.snapshot_signal.connect(self.process_snapshot)
        event_engine.register(EVENT_MARGIN_SNAPSHOT, self.snapshot_signal.emit)
        gateway = main_engine.get_gateway("BITGET")
        if callable(getattr(gateway, "margin_snapshot", None)):
            self.snapshot = gateway.margin_snapshot()
        # Capture context on the GUI thread, before the existing routing wrapper.
        if callable(getattr(main_engine, "send_order", None)):
            if not hasattr(main_engine, "_manual_margin_original"):
                main_engine._manual_margin_original = main_engine.send_order
                def send_order(req, route):
                    if (route == 'BITGET' or route=='PAPER' and hasattr(main_engine,'paper_margin_service')) and req.reference == "ManualTrading":
                        req = copy(req)
                        req.margin_mode = main_engine._manual_margin_context.mode.currentData()
                    return main_engine._manual_margin_original(req, route)
                main_engine.send_order = send_order
            main_engine._manual_margin_context = self
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    def shutdown(self):
        self.timer.stop()
        self.event_engine.unregister(EVENT_MARGIN_OPERATION, self.operation_signal.emit)
        self.event_engine.unregister(EVENT_MARGIN_SNAPSHOT, self.snapshot_signal.emit)

    def selected_direction(self):
        direction = Direction(self.trading.direction_combo.currentText())
        closing = self.trading.offset_combo.currentText() in {
            Offset.CLOSE.value, Offset.CLOSETODAY.value, Offset.CLOSEYESTERDAY.value}
        side = (Direction.SHORT if direction == Direction.LONG else Direction.LONG) if closing else direction
        return side, closing

    def selected_scope(self):
        from .margin_management import ManagementScope
        direction, _ = self.selected_direction()
        side = "both" if self.mode.currentData() == "crossed" else "long" if direction == Direction.LONG else "short"
        return ManagementScope(self.trading.symbol_line.text(), self.mode.currentData(), side)

    def open_adjustment(self):
        from .margin_management_ui import open_management_dialog
        try:
            scope = self.selected_scope()
        except ValueError:
            self.sync_status.setText("请先选择有效合约")
            return None
        return open_management_dialog(self.main_engine, self.trading.window(), scope,route=self.trading.gateway_combo.currentText())

    def process_snapshot(self, event):
        if event.data.gateway_name != "BITGET":
            return
        self.snapshot = event.data
        self.refresh()

    def refresh(self, *_):
        live = self.trading.gateway_combo.currentText() == "BITGET"
        self.panel.setVisible(True)
        local=getattr(self.main_engine,'paper_margin_service',None) if not live else None
        self.mode.setEnabled(live or bool(local))
        self.details_toggle.setEnabled(live)
        self.adjust.setEnabled(live or bool(local))
        side, closing = self.selected_direction()
        symbol = self.trading.symbol_line.text().removeprefix("BITGET_USDT-FUTURES_")
        mode = self.mode.currentData()
        side_name = SIDE_NAMES[side] + "仓"
        self.scope_label.setText(f"{symbol or '未选合约'} · {MODE_NAMES[mode]} · " + ("多空共享" if mode == "crossed" else side_name))
        self.scope_label.setToolTip("平多对应卖出平仓，平空对应买入平仓；逐仓按被操作的持仓方向读取。全仓杠杆按合约多空共享。")
        self.estimate.setText("—")
        self.position_summary.setText("该仓 — · 维持率 —")
        for label in self.risk_values.values():
            label.setText("—")
        if not live:
            self._estimate_display = None
            if local:
                native=self.trading.symbol_line.text()
                self.leverage.setText(amount(local.book.leverage(native,mode,'long' if side==Direction.LONG else 'short'),'×',1))
                self.sync_status.setText('PAPER · 本地账本')
                return
            self.leverage.setText("不适用 · PAPER")
            self.sync_status.setText("本地 PAPER 未模拟杠杆与强平")
            return
        s = self.snapshot
        if not s:
            self.leverage.setText("— · 等待同步")
            self.sync_status.setText("尚未同步账户配置")
            return
        matches = [p for p in s.positions if p.symbol.removeprefix("BITGET_USDT-FUTURES_") == symbol
                   and p.margin_mode == mode and p.direction == side]
        # A generic isolated leverage must never be attributed to both hedge sides.
        values = set()
        for row in s.settings.get("symbolConfigList", []):
            if row.get("symbol") != symbol or row.get("category") != "USDT-FUTURES" or row.get("marginMode") != mode:
                continue
            if mode == "isolated" and s.settings.get("holdMode") == "hedge_mode":
                key = "longLeverage" if side == Direction.LONG else "shortLeverage"
                raw = row.get(key)
                if raw is None and row.get("posSide") == ("long" if side == Direction.LONG else "short"):
                    raw = row.get("leverage")
            else:
                raw = row.get("leverage")
            value = optional_number(raw)
            if value is not None and value > 0:
                values.add(value)
        position_values = {p.leverage for p in matches if p.leverage is not None and p.leverage > 0}
        configured = next(iter(values)) if len(values) == 1 else None
        source = "配置"
        if not values and len(position_values) == 1:
            configured = next(iter(position_values))
            source = "仓位"
        conflict = len(values) > 1 or len(position_values) > 1 or bool(values and position_values and values != position_values)
        self.leverage.setText("读数不一致 · 请核对" if conflict else f"{source} {amount(configured, 'x', 1)}")
        self.leverage.setToolTip("当前合约及保证金范围的回读值。调整会打开预览与确认窗口，确认回读前不会显示为已生效。")
        self.risk_values["position_leverage"].setText(" / ".join(amount(value, "x", 1) for value in sorted(position_values)) or "— · 无该侧仓位")
        if len(matches) == 1:
            p = matches[0]
            self.risk_values["margin"].setText(amount(p.margin_balance, f" {p.margin_coin}"))
            self.risk_values["mmr"].setText(rate(p.maintenance_margin_rate))
            self.risk_values["liquidation"].setText(position_cells(p)[8])
            self.position_summary.setText(f"该仓 {amount(p.margin_balance, f' {p.margin_coin}')} · 维持率 {rate(p.maintenance_margin_rate)}")
        elif len(matches) > 1:
            for key in ("margin", "mmr", "liquidation"):
                self.risk_values[key].setText("多个仓位 · 查看仓位明细")
        gateway = self.main_engine.get_gateway("BITGET")
        manager = getattr(gateway, "margin_management", None)
        state = getattr(manager, "state", {}) or {}
        pending = bool(getattr(manager, "blocking", False))
        settings_stale = not s.settings_at or time.monotonic() - s.settings_at > 60 or "settings" in s.errors
        positions_stale = bool(matches) and (not s.positions_at or time.monotonic() - s.positions_at > 10 or "positions" in s.errors)
        stale = settings_stale if source == "配置" else (not s.positions_at or time.monotonic()-s.positions_at > 10 or "positions" in s.errors)
        stale = stale or positions_stale
        ticket = (getattr(gateway, "server", None), getattr(gateway, "live_generation", None),
                  symbol, mode, side, closing, self.trading.order_type_combo.currentText(),
                  self.trading.price_line.text(), self.trading.volume_line.text())
        previous = getattr(self, "_estimate_display", None)
        if previous and previous[0] == ticket and not conflict:
            self.estimate.setText(previous[1])
        if closing:
            self.estimate.setText("平仓 · 不新增初始保证金")
        elif configured and not conflict and not stale and not pending:
            try:
                if self.trading.order_type_combo.currentText() == OrderType.MARKET.value:
                    native = self.trading.symbol_line.text()
                    tick = getattr(gateway, "ticks", {}).get(native)
                    received = getattr(gateway, "tick_received_at", {}).get(native, 0)
                    if not tick or not received or time.monotonic()-received > 10:
                        raise ValueError("缺少有效盘口")
                    price = tick.ask_price_1 if side == Direction.LONG else tick.bid_price_1
                else:
                    price = float(self.trading.price_line.text())
                volume = float(self.trading.volume_line.text())
                if price > 0 and volume > 0 and optional_number(price * volume) is not None:
                    estimate = amount(price * volume / configured, " USDT") + " ≈"
                    self._estimate_display = (ticket, estimate)
                    self.estimate.setText(estimate)
            except (ValueError, OverflowError):
                pass
        simulated = s.environment == "SIMULATED"
        prefix = "离线模拟 · " if simulated else f"{s.environment} · "
        if pending:
            status = "配置结果待核对 · 禁止新增风险"
        elif conflict:
            status = "配置与仓位读数冲突"
        elif stale:
            status = "数据待同步 · " + (age_text(s.positions_at) if positions_stale or source == "仓位" else age_text(s.settings_at, 60))
        elif state.get("status") == "confirmed" and state.get("scope") == dict(symbol=symbol, margin_mode=mode,
                pos_side="both" if mode == "crossed" else "long" if side == Direction.LONG else "short", category="USDT-FUTURES"):
            status = "修改已回读确认"
        else:
            status = age_text(s.settings_at if source == "配置" else s.positions_at, 60 if source == "配置" else 10)
        self.sync_status.setText(prefix + status)
        self.adjust.setText("核对" if pending else "调整")
        self.sync_status.setToolTip("未决操作范围：" + str(state.get("scope", "—")) if pending else self.sync_status.text())
