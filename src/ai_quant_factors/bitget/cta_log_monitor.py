"""Original CTA monitor with durable replay, date display, quiet pagination, and view filtering."""
from datetime import datetime, timezone, timedelta
import threading

from vnpy.trader.object import LogData
from vnpy.trader.ui import QtCore, QtGui, QtWidgets
from vnpy_ctastrategy.ui.widget import LogMonitor

from .cta_log_history import EVENT_CTA_LOG_HISTORY, log_identity
from .cta_presentation import cta_numeric_font, cta_tokens
from .strategy_catalog import normalized_strategy_symbol


class CtaHistoryLogMonitor(LogMonitor):
    signal_history = QtCore.Signal(object)
    signal_page = QtCore.Signal(object)
    rows_changed = QtCore.Signal(int, int)  # (visible_rows, total_rows)

    def __init__(self, main_engine, event_engine, cta_engine):
        self.cta = cta_engine
        self.rows = {}
        self.seen = set()
        self.loading = False
        self.has_loaded = False
        self.context = 0
        self.local_sequence = 0
        self.before = None
        self._snapshot_cursor = None
        self._filter_query = ""
        self._filter_strategy = ""
        self._filter_symbol = ""
        self._visible_count = 0
        self._newest_time = None
        super().__init__(main_engine, event_engine)
        from .loading_skeleton import LoadingSkeleton

        self.loading_cover = LoadingSkeleton("logs", self.viewport())
        self.setHorizontalHeaderLabels(['时间（北京时间）', '信息'])
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(34)
        self.setShowGrid(False)
        self.setAlternatingRowColors(False)
        self.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.signal_history.connect(self.apply_history)
        self.signal_page.connect(self._page_received)
        self._events = event_engine
        history_handler = self.signal_history.emit
        live_handler = self.signal.emit
        live_event = self.event_type
        self._events.register(EVENT_CTA_LOG_HISTORY, history_handler)
        self.destroyed.connect(lambda: event_engine.unregister(EVENT_CTA_LOG_HISTORY, history_handler))
        self.destroyed.connect(lambda: event_engine.unregister(live_event, live_handler))
        if hasattr(cta_engine, 'get_log_history'):
            self.apply_history(dict(logs=cta_engine.get_log_history()))

        theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
        if theme:
            theme.changed.connect(self._recolor_rows)

    def set_view_filter(self, query: str = "", strategy: str = "", symbol: str = "") -> None:
        text = query.strip().casefold()
        scope = strategy.strip(), normalized_strategy_symbol(symbol)
        previous_scope = self._filter_strategy, self._filter_symbol
        if text == self._filter_query and scope == previous_scope:
            return
        self._filter_query = text
        if scope != previous_scope:
            self._filter_strategy, self._filter_symbol = scope
            self.context += 1
            self.before = None
            self.has_loaded = False
            if hasattr(self, 'history_status'):
                self.history_status.clear()
        self._apply_view_filter()

    def _apply_view_filter(self, inserted=None) -> None:
        q = self._filter_query
        strat = self._filter_strategy
        prefix = f"[{strat}]" if strat else ""
        total = self.rowCount()
        visible = 0 if inserted is None else self._visible_count
        for row in range(total if inserted is None else inserted):
            time_item = self.item(row, 0)
            msg_item = self.item(row, 1)
            msg = msg_item.text() if msg_item else ""
            stamp = time_item.text() if time_item else ""
            hidden = False
            symbol = msg_item.data(QtCore.Qt.ItemDataRole.UserRole) if msg_item else None
            if (prefix and not msg.startswith(prefix)) or (self._filter_symbol and symbol != self._filter_symbol):
                hidden = True
            if not hidden and q and q not in f"{stamp} {msg}".casefold():
                hidden = True
            self.setRowHidden(row, hidden)
            if not hidden:
                visible += 1
        self._visible_count = visible
        self.rows_changed.emit(visible, total)

    def _recolor_rows(self, *_, inserted=None):
        t = cta_tokens()
        mono = cta_numeric_font(10)
        for row in range(self.rowCount() if inserted is None else inserted):
            t_item = self.item(row, 0)
            m_item = self.item(row, 1)
            if t_item is not None:
                t_item.setFont(mono)
                t_item.setForeground(QtGui.QColor(t["muted"]))
            if m_item is not None:
                msg = m_item.text()
                if any(word in msg for word in ("闭锁", "失败", "错误", "拦截", "异常", "拒绝")):
                    m_item.setForeground(QtGui.QColor(t["down"]))
                elif any(word in msg for word in ("警告", "超时", "陈旧", "暂停")):
                    m_item.setForeground(QtGui.QColor(t["warning"]))
                else:
                    m_item.setForeground(QtGui.QColor(t["text"]))

    def apply_history(self, packet, *, paged=False):
        if hasattr(packet, 'data'):
            packet = packet.data
        if packet.get('error') and hasattr(self, 'history_status'):
            self.history_status.setText(packet['error'])
        reset = packet.get('reset')
        if reset:
            self.context += 1
            self.has_loaded = False
            self.seen.clear()
            self.before = None
            self._snapshot_cursor = None
            self.clear_visible()
        incoming = packet.get('logs', [])
        if not paged:
            cursors = [row['cursor'] for row in incoming if row.get('cursor')]
            if cursors:
                self._snapshot_cursor = min(cursors, key=lambda cursor: (cursor['time'], cursor['sequence']))
        rebuild = reset or self.rowCount() == 0
        changed = {}
        for row in incoming:
            identity = log_identity(row)
            if identity not in self.seen or identity in self.rows and self.rows[identity] != row:
                if not rebuild:
                    rebuild = identity in self.rows or self._time(row['time']) <= self._newest_time
                self.rows[identity] = row
                self.seen.add(identity)
                changed[identity] = row
        if not changed:
            return
        if rebuild:
            self._render()
        else:
            self._insert_rows(changed, inserted=len(changed))

    @staticmethod
    def _time(value):
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, timezone(timedelta(hours=8)))
        value = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return value.astimezone(timezone(timedelta(hours=8)))

    def _render(self):
        scroll = self.verticalScrollBar().value()
        self.setRowCount(0)
        self._newest_time = None
        self._insert_rows(self.rows, scroll=scroll)

    def _insert_rows(self, rows, *, inserted=None, scroll=None):
        if scroll is None:
            scroll = self.verticalScrollBar().value()
        chronological = sorted(rows, key=lambda identity: (self._time(rows[identity]['time']), identity))
        for identity in chronological:
            row = rows[identity]
            message = row.get('message', '')
            strategy = row.get('strategy')
            prefix = f'[{strategy}]' if strategy else ''
            symbol = normalized_strategy_symbol(row.get('symbol'))
            if prefix:
                message = message.removeprefix(prefix).lstrip()
            tags = ' '.join(filter(None, (prefix, f'[{symbol}]' if symbol else '')))
            if tags:
                message = f'{tags} {message}'
            log = LogData(msg=message, gateway_name=row.get('source', ''))
            log.time = self._time(row['time'])
            super().insert_new_row(log)
            self.item(0, 0).setText(log.time.strftime('%Y-%m-%d %H:%M:%S'))
            self.item(0, 1).setData(QtCore.Qt.ItemDataRole.UserRole, symbol)
            self.item(0, 1).setToolTip(row.get('source', '') + '\n' + message)
            self._newest_time = log.time
        self._recolor_rows(inserted=inserted)
        self._apply_view_filter(inserted=inserted)
        self.verticalScrollBar().setValue(scroll)
        self.resizeColumnToContents(0)

    def process_event(self, event):
        self.local_sequence += 1
        self.apply_history(dict(logs=[dict(id='local:' + str(self.local_sequence),
            time=event.data.time.isoformat(), message=event.data.msg, source=event.data.gateway_name)]))

    def clear_visible(self):
        # Retain seen identities so the next push does not resurrect cleared rows.
        self.rows.clear()
        self.setRowCount(0)
        self._newest_time = None
        self._visible_count = 0
        self.rows_changed.emit(0, 0)

    def load_older(self):
        if self.loading or not hasattr(self.cta, 'load_log_history'):
            return
        scope = {key: value for key, value in (
            ('strategy', self._filter_strategy), ('symbol', self._filter_symbol)) if value}
        before = self.before or self._snapshot_cursor
        self.loading = True
        context = self.context
        self.history_button.setEnabled(False)
        initial = not self.has_loaded and not self.rowCount()
        self.history_status.setText('正在读取历史日志…' if not initial else '')
        self.loading_cover.set_loading(initial)

        def work():
            try:
                packet = self.cta.load_log_history(before, **scope)
            except Exception as exc:
                packet = dict(error=str(exc))
            self.signal_page.emit((context, packet))

        threading.Thread(target=work, name='cta-log-history', daemon=True).start()

    def _page_received(self, result):
        context, packet = result
        self.loading = False
        self.loading_cover.set_loading(False)
        self.history_button.setEnabled(True)
        if context != self.context:
            return
        if packet.get('error'):
            self.history_status.setText('历史日志读取失败：' + packet['error'])
            return
        self.has_loaded = True
        self.before = packet.get('next_cursor') or self.before
        self.apply_history(packet, paged=True)
        self.history_status.setText('可继续读取更早记录' if packet.get('has_more') else '已加载现有历史日志')
