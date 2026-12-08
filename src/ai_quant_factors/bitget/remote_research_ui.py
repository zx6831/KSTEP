"""Small remote conveniences around the original vn.py backtest widget."""
from datetime import datetime, timedelta

from PySide6 import QtCore, QtWidgets

from .backtest_archive import instrument_spec, normalized_symbol
from .gateway import native_symbol
from .paper_accounts import selected_account


class SnapshotBridge(QtCore.QObject):
    updated = QtCore.Signal(dict)


def configure_backtester(widget, session, *, configured):
    snapshot = getattr(session, 'snapshot', None) or {}
    allowed_symbols = []
    db_rows = []
    widget.symbol_line.setReadOnly(True)
    interval = widget.interval_combo.currentText()
    widget.interval_combo.clear(); widget.interval_combo.addItems(['1m', '1h'])
    widget.interval_combo.setCurrentText(interval if interval in {'1m', '1h'} else '1m')
    box = getattr(widget,'_terminal_settings_layout',None) or widget.layout().itemAt(0).widget().layout().itemAt(0).layout()
    description = QtWidgets.QLabel()
    description.setWordWrap(True)
    box.insertWidget(0, description)
    note = QtWidgets.QLabel('后台计算 · 日期按北京时间，结束日期不包含当天。结果可重新加载；原生回测不含保证金/强平模型。')
    note.setWordWrap(True);box.insertWidget(1, note)

    def current_rows():
        active = normalized_symbol(widget.symbol_line.text())
        return [r for r in db_rows if r.get('exchange') == 'GLOBAL'
                and normalized_symbol(r.get('symbol')) == active]

    def update_description():
        rows = current_rows()
        description.setText('服务器历史数据：' + ('；'.join(
            f"{r['interval']} {r['start']} ～ {r['end']}（{r['count']:,}根）" for r in rows) or '暂无总览，请先在数据管理下载/同步'))

    contract_combo = QtWidgets.QComboBox()
    widget._remote_contract_combo = contract_combo
    box.insertWidget(1, contract_combo)
    active_tick = None

    def on_contract_changed():
        nonlocal active_tick
        sym = contract_combo.currentData()
        if not sym:
            return
        widget.symbol_line.setText(f'{native_symbol(sym)}.GLOBAL')
        active_tick = instrument_spec(snapshot, sym).get('price_step', 0.1)
        widget.pricetick_line.setText(str(active_tick))
        update_description()

    def refresh_contracts(latest):
        nonlocal snapshot, db_rows, allowed_symbols
        snapshot = latest
        db_rows = (snapshot.get('data_overview') or {}).get('database', [])
        listed = [row.get('symbol') if isinstance(row, dict) else row for row in snapshot.get('symbols') or ()]
        listed += [row['symbol'] for row in db_rows if row.get('exchange') == 'GLOBAL' and row.get('symbol')]
        symbols = list(dict.fromkeys(filter(None, map(normalized_symbol, listed)))) or ['BTCUSDT']
        active = normalized_symbol(widget.symbol_line.text())
        if symbols != allowed_symbols:
            allowed_symbols = symbols
            with QtCore.QSignalBlocker(contract_combo):
                contract_combo.clear()
                for sym in allowed_symbols:
                    contract_combo.addItem(f'{sym} · 永续', sym)
                contract_combo.setCurrentIndex(max(0, contract_combo.findData(active)))
            contract_combo.setHidden(len(allowed_symbols) < 2)
        if active not in allowed_symbols:
            if active_tick is None:
                for name, value in (('size_line', '1'), ('rate_line', '.0006'), ('slippage_line', '0')):
                    getattr(widget, name).setText(value)
                widget.write_log(f'已将旧本地合约偏好切换为服务器{allowed_symbols[0]}永续合约规格')
            on_contract_changed()
        else:
            tick = instrument_spec(snapshot, active).get('price_step', 0.1)
            if tick != active_tick:
                on_contract_changed()
            else:
                update_description()

    contract_combo.currentIndexChanged.connect(on_contract_changed)
    refresh_contracts(snapshot)
    if hasattr(session, 'on_update'):
        bridge = SnapshotBridge(widget)
        bridge.updated.connect(refresh_contracts, QtCore.Qt.ConnectionType.QueuedConnection)
        callback = bridge.updated.emit
        session.on_update.append(callback)
        widget.destroyed.connect(lambda: session.on_update.remove(callback) if callback in session.on_update else None)

    def recent(days):
        refresh_contracts(session.snapshot)
        interval = widget.interval_combo.currentText()
        row = next((r for r in current_rows() if r['interval'] == interval), None)
        if not row:
            widget.write_log('所选周期没有服务器历史数据，请先下载或同步');return
        first = datetime.fromisoformat(row['start'])
        last = datetime.fromisoformat(row['end'])
        end = last.date()
        start = max(end-timedelta(days=days), first.date()+timedelta(days=first.time()!=datetime.min.time()))
        if start >= end:
            widget.write_log('尚无覆盖完整交易日的数据，请下载更多历史');return
        widget.start_date_edit.setDate(QtCore.QDate(start.year,start.month,start.day))
        widget.end_date_edit.setDate(QtCore.QDate(end.year,end.month,end.day))

    if not configured:
        widget.class_combo.setCurrentText('DoubleMaStrategy')
        recent(7)
    for days, title in ((1,'最近完整交易日'),(7,'最近7个完整交易日')):
        button = QtWidgets.QPushButton(title)
        button.clicked.connect(lambda checked=False, days=days: recent(days))
        box.insertWidget(2,button)
    restore = QtWidgets.QPushButton('加载服务器最近回测结果')
    box.insertWidget(4,restore)
    def load():
        engine = widget.backtester_engine
        if engine.thread and engine.thread.is_alive():
            widget.write_log('当前回测仍在运行，请等待完成后加载历史结果');return
        try:
            snapshot = session.refresh()
            refresh_contracts(snapshot)
            context = (selected_account(snapshot), snapshot.get('paper_epoch'))
            job = next((j for j in snapshot.get('jobs', [])
                        if j['kind']=='backtest' and j['state']=='succeeded' and j.get('has_result')), None)
            if not job:
                widget.write_log('服务器尚无已完成的回测，请选择日期与策略后点击开始回测');return
            suffix = '?paper_account=' + context[0] if context[0] != 'SIM' else ''
            record = session.request('GET','/v1/jobs/'+job['id']+suffix)
            if context != (selected_account(session.snapshot), session.snapshot.get('paper_epoch')):
                raise RuntimeError('模拟账户已切换，请重新加载当前账户的回测结果')
            engine.result = record['result'];engine.job_id = job['id'];engine.job_context = context
            for name in ('statistics_monitor','chart','trade_dialog','order_dialog','daily_dialog','candle_dialog'):
                target=getattr(widget,name,None)
                if target is not None:target.clear_data()
            widget.process_backtesting_finished_event(None)
            symbol = normalized_symbol(job.get('symbol'), engine.result.get('symbol'), default='BTCUSDT')
            note.setText(f"历史回测结果：{job['id']} · {symbol} · {engine.result.get('history_count',0):,}根K线；参数区保留当前输入，未重新计算。")
            widget.write_log('已加载服务器回测 '+job['id']+'；以下为历史结果，参数区保留当前输入')
        except Exception as exc:
            widget.write_log('加载回测结果失败：'+str(exc))
    restore.clicked.connect(load)
    widget.write_log('已连接 '+session.url+'；请设置策略/日期后开始回测，或加载服务器最近结果。')
