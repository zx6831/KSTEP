"""Client-only, read-only CTA execution history and live P&L display."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import threading
import time

from vnpy.trader.ui import QtCore, QtGui, QtWidgets

from .cta_components import EmptyStateWidget, format_price
from .cta_presentation import cta_icon, cta_numeric_font, cta_tokens
from .cta_trade_history import TradeRow, finite, real_strategy_history, strategy_history, symbol_name
from .position_data import real_position_rows
from .secondary_theme import identify, numeric_item
from .strategy_catalog import normalized_strategy_symbol


def money(value):
    if value is None:
        return '待核对'
    rounded = round(float(value), 4)
    if rounded == 0:
        return '0'
    text = f'{abs(rounded):,.4f}'.rstrip('0').rstrip('.')
    return ('+' if rounded > 0 else '-') + text


class FillDetailCard(QtWidgets.QFrame):
    """Structured key-value detail drawer shown under an expanded execution row."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ctaFillDetailsCard")
        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(16, 10, 16, 10)
        outer.setSpacing(24)
        self._grid = outer
        self._fields: list[tuple[QtWidgets.QLabel, QtWidgets.QLabel]] = []
        self._plain = ""

    def set_fields(self, pairs: list[tuple[str, str]], plain_summary: str) -> None:
        self._plain = plain_summary
        while self._grid.count():
            item = self._grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())
        self._fields.clear()

        for title, value in pairs:
            col = QtWidgets.QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(3)
            k = QtWidgets.QLabel(title)
            k.setProperty("ctaDetailKey", True)
            v = QtWidgets.QLabel(value or "—")
            v.setProperty("ctaDetailVal", True)
            v.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            v.setTextInteractionFlags(
                QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
                | QtCore.Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            col.addWidget(k)
            col.addWidget(v)
            self._grid.addLayout(col)
            self._fields.append((k, v))
        self._grid.addStretch(1)

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            child = layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
            elif child.layout():
                FillDetailCard._clear_layout(child.layout())

    def text(self) -> str:
        return self._plain


class CtaTradeHistoryWidget(QtWidgets.QWidget):
    loaded = QtCore.Signal(object)
    pnl_changed = QtCore.Signal(object, object)
    summary_stats_changed = QtCore.Signal(int, int)  # (total_fills, open_lots)

    def __init__(self, main_engine, cta_engine, *, show_summary=True):
        super().__init__()
        self.main = main_engine
        self.cta = cta_engine
        self.strategy = ''
        self.ledger = None
        self.context = None
        self.busy = False
        self._manual_load = False
        self.loaded_at = 0
        self.error = ''
        self.closed = False
        self.expanded_row = -1
        self.fill_order = []
        self.last_values = {}
        self.last_history_scope = None
        self._filter_mode = 'all'
        self._rows_by_id: dict[str, TradeRow] = {}
        self.real = bool(getattr(cta_engine, 'builtin_only', False))

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Integrated Sub-Toolbar
        toolbar = QtWidgets.QFrame()
        toolbar.setProperty("ctaSubToolbar", True)
        actions = QtWidgets.QHBoxLayout(toolbar)
        actions.setContentsMargins(16, 10, 16, 10)
        actions.setSpacing(8)

        self.summary = identify(QtWidgets.QLabel('请选择策略', toolbar), 'ctaPnlSummary', '策略盈亏汇总')
        if show_summary:
            actions.addWidget(self.summary)
        self.summary.setVisible(show_summary)

        self._filter_group = QtWidgets.QButtonGroup(self)
        self._filter_group.setExclusive(True)
        self._filter_buttons: dict[str, QtWidgets.QPushButton] = {}
        for key, label in (('all', '全部'), ('open', '开仓'), ('close', '平仓'), ('active', '未平仓')):
            btn = QtWidgets.QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("ctaPillBtn", True)
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            if key == 'all':
                btn.setChecked(True)
            btn.clicked.connect(lambda checked=False, mode=key: self._set_filter(mode))
            self._filter_group.addButton(btn)
            self._filter_buttons[key] = btn
            actions.addWidget(btn)

        self.count_badge = QtWidgets.QLabel('0 笔')
        self.count_badge.setProperty("ctaCountBadge", True)
        actions.addWidget(self.count_badge)

        actions.addStretch(1)

        self.status = QtWidgets.QLabel('')
        self.status.setProperty("secondaryMuted", True)
        self.status.setWordWrap(False)
        self.status.setMaximumWidth(420)
        actions.addWidget(self.status)

        self.refresh_button = QtWidgets.QPushButton('刷新成交历史')
        self.refresh_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.refresh_button.clicked.connect(lambda _checked=False: self.load(manual=True))
        actions.addWidget(self.refresh_button)
        layout.addWidget(toolbar)

        # Table vs Empty State Stack
        self.content_stack = QtWidgets.QStackedWidget()
        self.table = identify(QtWidgets.QTableWidget(0, 13), 'ctaFills', '开平仓成交')
        self.table.setHorizontalHeaderLabels([
            '成交时间（北京时间）', '开平', '方向', '成交价', '成交量',
            '已平', '未平', '已实现净盈亏', '浮动盈亏',
            '本笔手续费 (USDT)', '状态', '成交编号', '合约',
        ])
        if self.real:
            self.table.horizontalHeaderItem(0).setText('确认时间（北京时间）')
            self.table.horizontalHeaderItem(7).setText('已实现盈亏 (估)')
            self.table.horizontalHeaderItem(11).setText('委托编号')
        for col in range(self.table.columnCount()):
            hdr = self.table.horizontalHeaderItem(col)
            if hdr is not None:
                align = (QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
                         if 3 <= col <= 9
                         else QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
                hdr.setTextAlignment(align)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().moveSection(12, 1)
        for column in (0, 1, 2, 12):
            self.table.horizontalHeader().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column in (9, 11):
            self.table.hideColumn(column)

        self.empty_state = EmptyStateWidget(
            "empty_fills",
            "暂无可归属此策略的成交记录",
            "策略初始化并启动运行后，开平仓成交、剩余未平量与净盈亏核算将自动显示在此处。",
        )
        self.content_stack.addWidget(self.table)
        self.content_stack.addWidget(self.empty_state)
        self.content_stack.setCurrentWidget(self.empty_state)
        layout.addWidget(self.content_stack, 1)

        from .loading_skeleton import LoadingSkeleton

        self.loading_cover = LoadingSkeleton("fills", self.content_stack)
        self.table.currentItemChanged.connect(self._show_details)
        self.summary.setToolTip('净盈亏汇总只计平仓成交；浮动盈亏来自未平数量，未扣未来平仓费')
        self.loaded.connect(self.accept)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

        theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
        if theme:
            theme.changed.connect(self.refresh_theme)
        self.refresh_theme()

    def refresh_theme(self, *_):
        t = cta_tokens()
        self.refresh_button.setIcon(cta_icon("refresh", t["text2"], 13))
        self.empty_state.refresh_theme()
        # Recolor semantic table items on theme toggle
        if self.table.rowCount() > 0:
            self._recolor_table_rows()

    def _recolor_table_rows(self) -> None:
        t = cta_tokens()
        for r in range(self.table.rowCount()):
            if r == self.expanded_row:
                continue
            item_id = self.table.item(r, 0)
            if item_id is None:
                continue
            row = self._rows_by_id.get(item_id.data(QtCore.Qt.ItemDataRole.UserRole))
            if row is None:
                continue
            buy = (row.side == 'long') != row.close
            dir_item = self.table.item(r, 2)
            if dir_item is not None:
                dir_item.setForeground(QtGui.QColor(t['up' if buy else 'down']))
            for col, amount in ((7, row.realized), (8, row.floating)):
                cell = self.table.item(r, col)
                if cell is None:
                    continue
                if amount is not None and cell.text() not in {'—', '待核对'}:
                    cell.setForeground(QtGui.QColor(t['up' if amount >= 0 else 'down']))
                else:
                    cell.setForeground(QtGui.QColor(t['muted']))

    def _set_filter(self, mode: str) -> None:
        self._filter_mode = mode
        self._apply_row_filter()

    def _apply_row_filter(self) -> None:
        mode = self._filter_mode
        if self.expanded_row >= 0:
            with QtCore.QSignalBlocker(self.table):
                self._collapse_details()
        visible = 0
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            row = self._rows_by_id.get(item.data(QtCore.Qt.ItemDataRole.UserRole)) if item else None
            if row is None:
                continue
            show = True
            if mode == 'open':
                show = not row.close
            elif mode == 'close':
                show = row.close
            elif mode == 'active':
                show = (not row.close) and row.remaining > 1e-12
            self.table.setRowHidden(r, not show)
            if show:
                visible += 1
        total = len(self.fill_order)
        if total == 0:
            self.count_badge.setText('0 笔')
        elif mode == 'all':
            self.count_badge.setText(f'共 {total} 笔')
        else:
            self.count_badge.setText(f'{visible} / {total} 笔')

    def set_strategy(self, name):
        if name == self.strategy:
            return
        self.strategy = name or ''
        if self.real:
            self.ledger = None
            self.loaded_at = 0
        self._reset_rows()
        self.pnl_changed.emit(None, None)
        self.summary_stats_changed.emit(0, 0)
        self.summary.setText(self.strategy)
        self.refresh()

    def identity(self):
        session = getattr(self.cta, 'session', None)
        snapshot = getattr(session, 'snapshot', {})
        account = snapshot.get('real_account', {}).get('account_id') if self.real else snapshot.get('account_id')
        scope = (account, self.strategy) if self.real else account
        return snapshot.get('server_id'), snapshot.get('engine_epoch'), scope

    def real_supported(self):
        return getattr(self.cta, 'supports_trade_history', lambda name: False)(self.strategy)

    def refresh(self):
        if self.closed or not self.window().isVisible() or not self.strategy:
            return
        if self.real and not self.real_supported():
            self.loading_cover.set_loading(False)
            self._reset_rows()
            self.summary.setText('实盘策略历史')
            msg = '此策略暂无可核对的实盘成交来源。'
            self.status.setText(msg)
            self.status.show()
            self.empty_state.set_text('暂无可核对的实盘成交来源', msg)
            self.refresh_button.setEnabled(False)
            return
        self.refresh_button.setEnabled(not (self.busy and (self._manual_load or self.ledger is None)))
        if self.context is not None and self.context != self.identity():
            self.ledger = None
            self._reset_rows()
            self.pnl_changed.emit(None, None)
            self.summary.setText('后台代次已变化')
            self.loaded_at = 0
        if self.ledger is not None:
            self.render(self.ledger, self.marks())
        if time.monotonic() - self.loaded_at >= 5:
            self.load()

    def marks(self):
        session = getattr(self.cta, 'session', None)
        if session is not None:
            snapshot = getattr(session, 'snapshot', None) or {}
            if self.real:
                marks = {}
                for pos in real_position_rows(snapshot) or []:
                    if pos.get('category', 'USDT-FUTURES') != 'USDT-FUTURES':
                        continue
                    sym = symbol_name(pos.get('symbol', ''))
                    mp = finite(pos.get('mark_price') or pos.get('markPrice'))
                    if sym and mp and mp > 0:
                        marks[sym] = mp
                if snapshot.get('market_fresh') and time.time() - snapshot.get('generated_at', 0) <= 15:
                    last = finite((snapshot.get('ticker') or {}).get('last'))
                    sym = symbol_name(snapshot.get('symbol', 'BTCUSDT'))
                    if sym and last and last > 0:
                        marks.setdefault(sym, last)
                return marks
            if time.time() - snapshot.get('generated_at', 0) > 10:
                return {}
            marks = {
                symbol: last for raw, ticker in (snapshot.get('tickers') or {}).items()
                if (symbol := normalized_strategy_symbol(raw)) and ticker.get('fresh', True)
                and (last := finite(ticker.get('last'))) is not None and last > 0
            }
            symbol = normalized_strategy_symbol(snapshot.get('symbol'))
            last = finite((snapshot.get('ticker') or {}).get('last'))
            if snapshot.get('market_fresh') and symbol and last is not None and last > 0:
                marks.setdefault(symbol, last)
            return marks
        if self.real:
            return {}
        getter = getattr(self.main, 'get_tick', None)
        if not getter:
            return {}
        marks = {}
        for fill in (self.ledger or {}).get('fills', []):
            tick = getter(fill['symbol'])
            if tick and tick.datetime:
                age = datetime.now().astimezone().timestamp() - tick.datetime.timestamp()
                if -5 <= age < 10:
                    marks[symbol_name(fill['symbol'])] = tick.last_price
        return marks

    def load(self, *, manual=False):
        if self.busy or self.closed or not self.strategy or (self.real and not self.real_supported()):
            return
        initial = self.ledger is None
        self.busy = True
        self._manual_load = bool(manual)
        if manual or initial:
            self.refresh_button.setEnabled(False)
            if not initial:
                self.status.setText('正在读取完整成交账本…')
                self.status.show()
            else:
                self.status.setText('')
                self.status.hide()
        self.loading_cover.set_loading(initial)
        context = self.identity()
        strategy = self.strategy
        session = getattr(self.cta, 'session', None)
        service = getattr(self.main, 'paper_account_service', None)

        def work():
            try:
                if self.real:
                    result = self.cta.load_trade_history(strategy)
                    response = result['context']
                    if (response.get('environment'), response.get('account_id')) != ('REAL', context[2][0]):
                        raise ValueError('实盘账户视图不匹配')
                    ledger = result
                elif session is not None:
                    result = session.query('account.analysis')
                    if result.get('environment') != 'PAPER' or result.get('account_id') != self.cta.session.snapshot.get('account_id','SIM'):
                        raise ValueError('账户视图不匹配')
                    ledger = result['ledger']
                elif service is not None:
                    ledger = service.ledger.snapshot()
                else:
                    raise ValueError('当前客户端未提供成交账本')
                payload = dict(context=context, ledger=deepcopy(ledger), error='')
            except Exception:
                payload = dict(context=context, ledger=None, error='成交历史读取失败，请检查连接后重试；此前记录尚未更新。')
            try:
                self.loaded.emit(payload)
            except RuntimeError:
                pass  # The parent window may have been destroyed during I/O.

        threading.Thread(target=work, name='cta-readonly-history', daemon=True).start()

    def accept(self, payload):
        self.busy = False
        self._manual_load = False
        self.loading_cover.set_loading(False)
        self.refresh_button.setEnabled(True)
        if self.closed:
            return
        if payload['context'] != self.identity():
            self.ledger = None
            self._reset_rows()
            self.pnl_changed.emit(None, None)
            self.status.setText('后台代次已变化，正在重新读取历史…')
            self.status.show()
            self.loaded_at = 0
            return
        self.context = payload['context']
        self.loaded_at = time.monotonic()
        self.error = payload['error']
        if payload['ledger'] is not None:
            self.ledger = payload['ledger']
        if self.ledger is not None:
            self.render(self.ledger, self.marks())
        else:
            self.summary.setText(f'{self.strategy} · 历史尚未读取')
            self.status.setText(self.error)
            self.status.show()
            self.empty_state.set_text('成交历史暂不可用', self.error)
            self.content_stack.setCurrentWidget(self.empty_state)

    def render(self, ledger, marks):
        t = cta_tokens()
        if self.real:
            result = real_strategy_history(ledger.get('fills', []), self.strategy, marks)
        else:
            state = ledger.get('margin_state')
            positions = list(state.get('positions', {}).values()) if state is not None else None
            result = strategy_history(ledger, self.strategy, marks, positions=positions)
            self._retain_paper_values(result, ledger)

        scrollbar = self.table.verticalScrollBar()
        previous_scroll = scrollbar.value()
        current = self.table.currentItem()
        selected_id = current.data(QtCore.Qt.ItemDataRole.UserRole) if current else None
        selected_row = -1
        blocker = QtCore.QSignalBlocker(self.table)
        self.table.setUpdatesEnabled(False)
        fills = list(reversed(result.rows))
        self._rows_by_id = {row.identity: row for row in fills}
        fill_order = [row.identity for row in fills]
        rebuild = fill_order != self.fill_order
        if rebuild:
            self._collapse_details()
            self.table.setRowCount(len(fills))
            self.fill_order = fill_order

        mono = cta_numeric_font(10)
        bold = QtGui.QFont("Microsoft YaHei UI", 9)
        bold.setWeight(QtGui.QFont.Weight.DemiBold)

        for index, row in enumerate(fills):
            if self.expanded_row >= 0 and index >= self.expanded_row:
                index += 1
            try:
                stamp = datetime.fromisoformat(row.time).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
            except ValueError:
                stamp = row.time
            closed_qty = max(0.0, row.quantity - row.remaining)
            if self.real:
                realized = '—' if row.realized is None or (not row.close and closed_qty <= 1e-10) else money(row.realized)
                floating = '—' if row.close or row.floating is None else money(row.floating)
            else:
                realized = money(row.realized) if row.close or closed_qty > 1e-10 else '—'
                floating = '—' if row.close else money(row.floating)
            buy = (row.side == 'long') != row.close
            arrow = '▾' if self.expanded_row == index + 1 else '▸'
            values = [
                f'{arrow}  {stamp}',
                '平仓' if row.close else '开仓',
                '买入' if buy else '卖出',
                format_price(row.price),
                f'{row.quantity:g}',
                '—' if row.close else f'{closed_qty:g}',
                '—' if row.close else f'{row.remaining:g}',
                realized,
                floating,
                '—' if row.fee is None else f'{row.fee:.6f}',
                row.status,
                row.identity,
                symbol_name(row.symbol),
            ]
            for column, value in enumerate(values):
                item = self.table.item(index, column)
                if item is None:
                    item = numeric_item(value) if 3 <= column <= 9 else QtWidgets.QTableWidgetItem(value)
                    self.table.setItem(index, column, item)
                else:
                    item.setText(value)
                item.setData(QtCore.Qt.ItemDataRole.UserRole, row.identity)
                if column == 0:
                    item.setFont(mono)
                if column == 2:
                    item.setFont(bold)
                    item.setForeground(QtGui.QColor(t['up' if buy else 'down']))
                    item.setToolTip(
                        f"{row.symbol} · {'多仓' if row.side == 'long' else '空仓'} · "
                        f"{'全仓' if row.mode == 'crossed' else '逐仓'}"
                    )
                if column in {4, 5, 6}:
                    item.setToolTip(symbol_name(row.symbol).removesuffix('USDT'))
                if column in {7, 8}:
                    item.setToolTip(f'{self.table.horizontalHeaderItem(column).text()}（USDT）')
                    amount = row.realized if column == 7 else row.floating
                    if amount is not None and value not in {'—', '待核对'}:
                        item.setForeground(QtGui.QColor(t['up' if amount >= 0 else 'down']))
                    else:
                        item.setForeground(QtGui.QColor(t['muted']))
                if column == 7 and not self.real:
                    item.setToolTip(
                        f'已实现价差盈亏：{money(row.gross)} USDT\n'
                        f'已分摊开平手续费：{row.allocated_fees:.6f} USDT\n'
                        f'关联成交：' + (', '.join(row.matched) or '—')
                    )
            if row.identity == selected_id:
                selected_row = index

        if rebuild:
            if selected_row >= 0:
                self.table.setCurrentCell(selected_row, 0)
            else:
                self.table.setCurrentItem(None)
        del blocker

        if rebuild:
            self._show_details(self.table.currentItem())
        elif self.expanded_row >= 0:
            self._update_detail_widget(self.expanded_row - 1)

        if self._filter_mode != 'all':
            self._apply_row_filter()
        else:
            self.count_badge.setText(f'共 {len(fills)} 笔' if fills else '0 笔')

        scrollbar.setValue(previous_scroll)
        self.table.setUpdatesEnabled(True)

        open_lots = sum(1 for r in result.rows if not r.close and r.remaining > 1e-12)
        self.summary.setText(f'已实现净盈亏  {money(result.realized)} USDT     │     浮动盈亏  {money(result.floating)} USDT')
        self.pnl_changed.emit(result.realized, result.floating)
        self.summary_stats_changed.emit(len(result.rows), open_lots)

        status_text = '；'.join(filter(None, [self.error, *result.warnings]))
        if not result.rows:
            self.empty_state.set_text(
                '暂无可归属此策略的成交记录',
                status_text or '策略初始化并启动运行后，开平仓成交、剩余未平量与净盈亏核算将自动显示在此处。',
            )
            self.content_stack.setCurrentWidget(self.empty_state)
            self.status.setText(status_text)
        else:
            self.content_stack.setCurrentWidget(self.table)
            self.status.setText(status_text)
        self.status.setToolTip(self.status.text())
        self.status.setVisible(bool(status_text))

    def _retain_paper_values(self, result, ledger):
        scope = self.identity(), self.strategy, ledger.get('history_started_at')
        if scope != self.last_history_scope:
            self.last_values.clear()
            self.last_history_scope = scope
        values = {}
        for row in result.rows:
            key = row.identity, row.remaining, tuple(row.matched)
            old = self.last_values.get(key, (None, None))
            row.realized = row.realized if row.realized is not None else old[0]
            row.floating = row.floating if row.floating is not None else old[1]
            values[key] = (row.realized, row.floating)
        summary_key = tuple(values)
        old = self.last_values.get(summary_key, (None, None))
        result.realized = result.realized if result.realized is not None else old[0]
        result.floating = result.floating if result.floating is not None else old[1]
        values[summary_key] = (result.realized, result.floating)
        self.last_values = values

    def _reset_rows(self):
        with QtCore.QSignalBlocker(self.table):
            self._collapse_details()
            self.table.setRowCount(0)
            self.fill_order = []
            self._rows_by_id.clear()
        self.count_badge.setText('0 笔')
        self.empty_state.set_text(
            '暂无可归属此策略的成交记录',
            '策略初始化并启动运行后，开平仓成交、剩余未平量与净盈亏核算将自动显示在此处。',
        )
        self.content_stack.setCurrentWidget(self.empty_state)

    def _collapse_details(self):
        if self.expanded_row >= 0:
            time_item = self.table.item(self.expanded_row - 1, 0)
            if time_item is not None and time_item.text():
                time_item.setText('▸' + time_item.text()[1:])
            self.table.clearSpans()
            self.table.removeRow(self.expanded_row)
            self.expanded_row = -1

    def _detail_pairs(self, index: int) -> tuple[list[tuple[str, str]], str]:
        scope, fee, identifier, pnl = (self.table.item(index, col) for col in (2, 9, 11, 7))
        row_obj = self._rows_by_id.get(identifier.text()) if identifier else None
        if self.real:
            matched = ", ".join(row_obj.matched) if row_obj and row_obj.matched else "暂无关联平仓"
            gross_str = "—" if not row_obj or row_obj.gross is None else f"{money(row_obj.gross)} USDT"
            pairs = [
                ("合约与模式", scope.toolTip() if scope else "—"),
                ("委托编号", identifier.text() if identifier else "—"),
                ("配对价差盈亏", gross_str),
                ("关联委托", matched),
                ("口径说明", "按成交价差配对计算，不含交易所手续费与资金费"),
            ]
            plain = f'{scope.toolTip()}    │    委托编号 {identifier.text()}    │    配对价差盈亏 {gross_str}'
            return pairs, plain
        matched = ", ".join(row_obj.matched) if row_obj and row_obj.matched else "暂无关联平仓"
        gross_str = f"{money(row_obj.gross)} USDT" if row_obj else "—"
        alloc_fee = f"{row_obj.allocated_fees:.6f} USDT" if row_obj else "—"
        pairs = [
            ("合约与保证金范围", scope.toolTip() if scope else "—"),
            ("本笔手续费", f"{fee.text()} USDT" if fee else "—"),
            ("已实现价差盈亏", gross_str),
            ("已分摊开平费", alloc_fee),
            ("成交编号", identifier.text() if identifier else "—"),
            ("关联成交", matched),
        ]
        plain = (
            f'{scope.toolTip()}    │    手续费 {fee.text()} USDT    │    成交编号 {identifier.text()}\n'
            f'{pnl.toolTip()}'
        )
        return pairs, plain

    def _update_detail_widget(self, data_row_index: int) -> None:
        if self.expanded_row < 0:
            return
        wrapper = self.table.cellWidget(self.expanded_row, 0)
        if wrapper is None:
            return
        card = wrapper.findChild(FillDetailCard)
        if card is not None:
            pairs, plain = self._detail_pairs(data_row_index)
            card.set_fields(pairs, plain)

    def _show_details(self, current, *_):
        with QtCore.QSignalBlocker(self.table):
            self._collapse_details()
            if current is not None:
                index = current.row()
                if self.table.isRowHidden(index):
                    return
                time_item = self.table.item(index, 0)
                if time_item is None:
                    return
                time_item.setText('▾' + time_item.text()[1:])
                self.expanded_row = index + 1
                self.table.insertRow(self.expanded_row)
                self.table.setSpan(self.expanded_row, 0, 1, self.table.columnCount())

                wrapper = QtWidgets.QWidget()
                wrapper_layout = QtWidgets.QVBoxLayout(wrapper)
                wrapper_layout.setContentsMargins(14, 6, 14, 8)
                wrapper_layout.setSpacing(0)
                card = identify(FillDetailCard(wrapper), 'ctaFillDetailsCard', '成交明细')
                pairs, plain = self._detail_pairs(index)
                card.set_fields(pairs, plain)
                wrapper_layout.addWidget(card)
                self.table.setCellWidget(self.expanded_row, 0, wrapper)
                self.table.setRowHeight(self.expanded_row, max(86, wrapper.sizeHint().height() + 14))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def closeEvent(self, event):
        self.closed = True
        self.timer.stop()
        super().closeEvent(event)
