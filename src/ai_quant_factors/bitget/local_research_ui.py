"""Keep the mature native pages; add explicit local execution/progress context."""
from datetime import datetime,timedelta,timezone

from PySide6 import QtCore,QtWidgets

from .remote_client import date
from .secondary_presentation import polish_backtester
from .appearance import colors
from .secondary_theme import numeric_item


class ProgressBridge(QtCore.QObject):
    updated=QtCore.Signal(dict)


def configure_local_backtester(widget,engine,remote_session,configured):
    widget.setProperty('localResearch',True)
    widget.setWindowTitle('CTA 回测')
    widget.log_monitor.document().setMaximumBlockCount(5000)
    polish_backtester(widget)
    box = widget._terminal_settings_layout
    tz = timezone(timedelta(hours=8))
    actions = widget._research_result_actions
    progress = QtWidgets.QProgressBar()
    progress.setAccessibleName('本机研究进度')
    progress.setMaximumWidth(160)
    actions.addWidget(progress)
    progress.hide()
    cancel = QtWidgets.QPushButton('取消任务')
    cancel.clicked.connect(lambda: engine.cancel())
    actions.addWidget(cancel)
    cancel.hide()

    def result_context():
        result = engine.result
        stats = result.get('statistics') or {}
        manifest = result.get('research_manifest') or {}
        span = manifest.get('evaluation_range') or {}
        identity = manifest.get('parameters') or {}
        if not stats and not span:
            return
        if span and identity:
            start, end = (datetime.fromtimestamp(span[key] / 1000, tz).strftime('%Y-%m-%d') for key in ('start_ms', 'end_ms'))
            widget._research_result_context.setText(f"{identity.get('class_name', '回测结果')}  ·  {start} 至 {end}（不含）")
        else:
            widget._research_result_context.setText('回测结果' if stats else '暂无回测结果')
        for key, label in widget._research_summary.items():
            value = stats.get(key)
            if value is None:
                label.setText('—')
            elif key == 'total_trade_count':
                label.setText(f'{int(value):,}')
            elif key in ('total_return', 'max_ddpercent'):
                label.setText(f'{value:+,.2f}%')
            else:
                label.setText(f'{value:,.2f}')
            role = 'up' if value and value > 0 and key == 'total_return' else (
                'down' if value and value < 0 and key in ('total_return', 'max_ddpercent') else 'ink')
            label.setStyleSheet(f"color:{colors()[role]};")
        table = getattr(widget, '_research_trade_preview', None)
        if table is not None:
            trades = result.get('trades', [])[-100:]
            table.setRowCount(len(trades))
            directions = {'long': '买入', 'short': '卖出', '多': '买入', '空': '卖出'}
            offsets = {'open': '开仓', 'close': '平仓', '开': '开仓', '平': '平仓',
                       'closetoday': '平今', 'closeyesterday': '平昨'}
            for index, trade in enumerate(reversed(trades)):
                stamp = date(trade['time']).astimezone(tz).strftime('%Y-%m-%d %H:%M:%S') if trade.get('time') else '—'
                side = trade.get('direction', '')
                offset = trade.get('offset', '')
                price, quantity = trade.get('price'), trade.get('volume')
                values = (stamp, directions.get(side.lower(), side), offsets.get(offset.lower(), offset),
                          f'{price:,.10g}' if isinstance(price, (int, float)) else '—',
                          f'{quantity:.10g}' if isinstance(quantity, (int, float)) else '—')
                for col, value in enumerate(values):
                    table.setItem(index, col, numeric_item(value) if col >= 3 else QtWidgets.QTableWidgetItem(value))

    widget.signal_backtesting_finished.connect(lambda *_: result_context())

    dataset=QtWidgets.QComboBox();dataset.addItem('本地行情',False)
    if engine.personal_cache.overview()[2]:dataset.addItem('导入的 CSV 数据',True)
    def select(index):
        try:engine.select_dataset(bool(dataset.itemData(index)));refresh_coverage()
        except Exception as exc:
            widget.write_log(str(exc));dataset.blockSignals(True);dataset.setCurrentIndex(1 if engine.cache is engine.personal_cache else 0);dataset.blockSignals(False)
    dataset.currentIndexChanged.connect(select);box.insertWidget(0,dataset)
    dataset.setAccessibleName("行情来源")
    coverage=QtWidgets.QLabel();coverage.setWordWrap(True);box.insertWidget(1,coverage)
    coverage.setProperty("secondaryMuted", True)
    signals=ProgressBridge(widget);widget.research_signals=signals
    def update(item):
        phase=item['phase'];value=item.get('progress')
        active = phase not in {'completed', 'failed', 'cancelled'}
        preparing = phase in {'loading', 'initialization'} or value is None
        progress.setVisible(active)
        cancel.setVisible(active)
        retained = widget.chart.balance_curve.xData
        if active and (retained is None or not len(retained)):
            widget._research_result_context.setText('本机研究进行中')
            for label in widget._research_summary.values():
                label.setText('—')
            table = getattr(widget, '_research_trade_preview', None)
            if table is not None:
                table.setRowCount(0)
        if not active:
            result_context()
            if phase in {'failed', 'cancelled'}:
                progress.setRange(0, 1)
                progress.setValue(0)
                progress.setFormat('研究失败' if phase == 'failed' else '任务已取消')
                progress.setToolTip(item.get('message', ''))
                progress.show()
            return

        progress.setToolTip(item.get('message', ''))
        if preparing:
            progress.setRange(0, 0)
        else:
            progress.setRange(0, 100)
            progress.setValue(value)
        progress.setFormat({'sync':'同步历史','loading':'加载本地策略','initialization':'检查预热历史','replay':'本地回放',
            'optimization':'本地优化'}.get(phase,phase)+(' %p%' if value is not None else ''))
    signals.updated.connect(update);engine.progress_callbacks.append(signals.updated.emit)
    def refresh_coverage():
        if engine.personal_cache.overview()[2] and dataset.findData(True)<0:dataset.addItem('导入的 CSV 数据',True)
        dataset.blockSignals(True);dataset.setCurrentIndex(1 if engine.cache is engine.personal_cache else 0);dataset.blockSignals(False)
        first,last,count=engine.cache.overview()
        tz=timezone(timedelta(hours=8))
        if count:coverage.setText(f'本地缓存：{count:,}分钟线；'+datetime.fromtimestamp(first/1000,tz).strftime('%Y-%m-%d %H:%M')+' ～ '+datetime.fromtimestamp(last/1000,tz).strftime('%Y-%m-%d %H:%M')+'（北京时间）')
        else:coverage.setText('暂无本地行情')
    refresh_coverage();signals.updated.connect(lambda item:refresh_coverage() if item['phase']=='completed' else None)
    coverage_timer=QtCore.QTimer(widget);coverage_timer.setInterval(5000);coverage_timer.timeout.connect(lambda: refresh_coverage() if widget.isVisible() else None);coverage_timer.start()
    def recent(days):
        first,last,count=engine.cache.overview()
        if not count:
            rows=remote_session.snapshot.get('data_overview',{}).get('database',[])
            row=next((r for r in rows if r['interval']=='1m'),None)
            end=datetime.fromisoformat(row['end']).date() if row else datetime.now().date()-timedelta(days=1)
        else:end=datetime.fromtimestamp(last/1000,timezone(timedelta(hours=8))).date()
        start=end-timedelta(days=days)
        widget.start_date_edit.setDate(QtCore.QDate(start.year,start.month,start.day))
        widget.end_date_edit.setDate(QtCore.QDate(end.year,end.month,end.day))
    shortcuts = QtWidgets.QHBoxLayout()
    for days,title in ((1,'最近完整 1 日'),(7,'最近完整 7 日')):
        button=QtWidgets.QPushButton(title);button.clicked.connect(lambda checked=False,days=days:recent(days));shortcuts.addWidget(button)
    box.insertLayout(3, shortcuts)
    if not widget.symbol_line.text().strip():
        widget.symbol_line.setText('BITGET_USDT-FUTURES_BTCUSDT.GLOBAL')
    from .gateway import native_symbol
    from .market_storage import available_symbols
    from .terminal_design import ContractAlias
    symbols = available_symbols(allow_fallback_scan=False) or ['BTCUSDT']
    completer = QtWidgets.QCompleter([f'{native_symbol(sym)}.GLOBAL' for sym in symbols], widget)
    completer.setCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)
    widget.symbol_line.setCompleter(completer)
    widget.symbol_line.setReadOnly(False)
    widget._research_contract_alias = ContractAlias(widget.symbol_line)
    interval=widget.interval_combo.currentText();widget.interval_combo.clear();widget.interval_combo.addItems(['1m','1h'])
    widget.interval_combo.setCurrentText(interval if interval in {'1m','1h'} else '1m')
    if not configured:
        widget.class_combo.setCurrentText('DoubleMaStrategy');recent(7)
        for name,value in (('size_line','1'),('rate_line','.0006'),('slippage_line','0'),('pricetick_line','.1'),('capital_line','100000')):
            getattr(widget,name).setText(value)
    restore=QtWidgets.QPushButton('最近结果');actions.addWidget(restore)
    def load():
        try:
            engine.restore()
            for name in ('statistics_monitor','chart','trade_dialog','order_dialog','daily_dialog','candle_dialog'):
                getattr(widget,name).clear_data()
            widget.process_backtesting_finished_event(None)
            widget._update_research_drawdown()
            result_context()
            widget.write_log('已加载本地历史结果 '+engine.job_id+'；参数区保留当前输入，未重新计算')
        except Exception as exc:
            widget._research_result_context.setText(str(exc))
            widget.write_log(str(exc))
    restore.clicked.connect(load)


def configure_local_data(widget,session=None,main_engine=None):
    from .data_workspace import DataWorkspace
    widget.local_data_controller=DataWorkspace(widget,session,main_engine)
