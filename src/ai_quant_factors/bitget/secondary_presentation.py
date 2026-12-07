"""Presentation-only adjustments around the original native research widgets."""
from PySide6 import QtCore, QtWidgets
from .secondary_theme import SecondaryHeader, accent, apply_secondary_style, identify
from .secondary_visuals import CurveLabels, style_plot
from .appearance import colors
from .branding import window_title

STAT_LABELS=dict(start_date='开始日期',end_date='结束日期',total_days='交易日数',profit_days='盈利日数',loss_days='亏损日数',
    capital='初始资金',end_balance='期末权益',total_return='总收益率',annual_return='年化收益率',
    max_drawdown='最大回撤',max_ddpercent='最大回撤比例',max_drawdown_duration='最长回撤天数',
    total_net_pnl='累计净盈亏',total_commission='累计手续费',total_slippage='累计滑点',total_turnover='累计成交额',
    total_trade_count='累计成交笔数',daily_net_pnl='日均净盈亏',daily_commission='日均手续费',daily_slippage='日均滑点',
    daily_turnover='日均成交额',daily_trade_count='日均成交笔数',daily_return='日均收益率',return_std='收益波动率',
    sharpe_ratio='夏普比率',ewm_sharpe='加权夏普比率',return_drawdown_ratio='收益回撤比')


def polish_backtester(widget):
    if hasattr(widget, '_terminal_settings_layout'):
        return
    widget.setWindowTitle(window_title("CTA 回测"))
    root = widget.layout()
    old_left = root.takeAt(0).widget()
    old_right = root.takeAt(0).widget()
    original = old_left.layout().itemAt(0).layout()
    form = original.itemAt(0).layout()
    form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)

    captions = {
        'class_combo': '策略', 'symbol_line': '合约', 'interval_combo': '周期',
        'start_date_edit': '开始日期（含）', 'end_date_edit': '结束日期（不含）',
        'rate_line': '手续费率（小数）', 'slippage_line': '滑点（USDT/BTC）',
        'size_line': '合约乘数', 'pricetick_line': '最小变动价位',
        'capital_line': '初始资金（USDT）',
    }
    for key, caption in captions.items():
        field = identify(getattr(widget, key), 'backtest_' + key, caption)
        form.labelForField(field).setText(caption)
        if isinstance(field, QtWidgets.QLineEdit):
            field.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        if isinstance(field, QtWidgets.QComboBox):
            field.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            field.setMinimumContentsLength(10)
    for date in (widget.start_date_edit, widget.end_date_edit):
        date.setDisplayFormat('yyyy-MM-dd')
        date.setCalendarPopup(True)
        date.calendarWidget().setFirstDayOfWeek(QtCore.Qt.DayOfWeek.Monday)
        date.calendarWidget().setVerticalHeaderFormat(QtWidgets.QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)

    def pair(row, fields):
        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        for column, field in enumerate(fields):
            items = form.takeRow(field)
            label = items.labelItem.widget()
            label.setProperty('secondaryMuted', True)
            grid.addWidget(label, 0, column)
            grid.addWidget(field, 1, column)
            grid.setColumnStretch(column, 1)
        form.insertRow(row, grid)

    pair(1, (widget.symbol_line, widget.interval_combo))
    pair(2, (widget.start_date_edit, widget.end_date_edit))

    cost = QtWidgets.QFormLayout()
    cost.setContentsMargins(0, 0, 0, 0)
    cost.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    cost.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
    for key in ('size_line', 'pricetick_line', 'rate_line', 'slippage_line'):
        field = getattr(widget, key)
        row = form.takeRow(field)
        cost.addRow(row.labelItem.widget(), row.fieldItem.widget())
    cost_panel = QtWidgets.QWidget()
    cost_panel.setLayout(cost)
    toggle = QtWidgets.QToolButton()
    toggle.setText('交易成本')
    toggle.setCheckable(True)
    toggle.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    toggle.setArrowType(QtCore.Qt.ArrowType.RightArrow)
    def show_cost(visible):
        toggle.setArrowType(QtCore.Qt.ArrowType.DownArrow if visible else QtCore.Qt.ArrowType.RightArrow)
        cost_panel.setVisible(visible)
    toggle.toggled.connect(show_cost)
    cost_panel.hide()

    # Reuse each original Qt button with its connected slot and enabled state.
    primary = original.itemAt(1).widget()
    download = original.itemAt(2).widget()
    optimize = original.itemAt(6).widget()
    edit = original.itemAt(9).widget()
    reload = original.itemAt(10).widget()
    buttons = [
        (primary, '开始回测'), (optimize, '参数优化'), (download, '同步历史数据'),
        (widget.trade_button, '成交'), (widget.order_button, '委托'),
        (widget.daily_button, '每日盈亏'), (widget.candle_button, 'K线'),
        (widget.result_button, '优化结果'), (edit, '编辑策略源码'), (reload, '重载策略'),
    ]
    for button, title in buttons:
        button.setText(title)
        button.setFixedHeight(32)
    primary.setProperty('secondaryRole', 'primary')
    primary.setObjectName('backtestStart')

    shell = QtWidgets.QVBoxLayout()
    root.setContentsMargins(0, 0, 0, 0)
    shell.setContentsMargins(0, 0, 0, 0)
    shell.setSpacing(0)
    root.addLayout(shell)
    shell.addWidget(SecondaryHeader(widget.main_engine, 'backtest'))
    split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
    split.setChildrenCollapsible(False)
    shell.addWidget(split, 1)

    left = QtWidgets.QFrame()
    left.setProperty('secondarySidebar', True)
    left.setMinimumWidth(288)
    left.setMaximumWidth(390)
    layout = QtWidgets.QVBoxLayout(left)
    layout.setContentsMargins(16, 12, 12, 12)
    title = QtWidgets.QLabel('回测配置')
    title.setProperty('secondaryHeading', True)
    layout.addWidget(title)
    scroll = QtWidgets.QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    content = identify(QtWidgets.QWidget(), 'backtestControls', '回测配置')
    box = QtWidgets.QVBoxLayout(content)
    box.setContentsMargins(0, 0, 4, 0)
    box.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
    original.takeAt(0)
    form.setParent(None)
    box.addLayout(form)
    box.addWidget(toggle)
    box.addWidget(cost_panel)
    for button in (download, edit, reload):
        box.addWidget(button)
    scroll.setWidget(content)
    layout.addWidget(scroll, 1)
    footer = QtWidgets.QHBoxLayout()
    footer.addWidget(primary, 1)
    footer.addWidget(optimize)
    layout.addLayout(footer)
    split.addWidget(left)

    right = QtWidgets.QWidget()
    results = QtWidgets.QVBoxLayout(right)
    results.setContentsMargins(16, 12, 16, 12)
    heading = QtWidgets.QHBoxLayout()
    widget._research_result_context = QtWidgets.QLabel('暂无回测结果')
    widget._research_result_context.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    heading.addWidget(widget._research_result_context, 1)
    widget._research_result_actions = heading
    results.addLayout(heading)
    stats = QtWidgets.QHBoxLayout()
    widget._research_summary = {}
    for index, (key, label) in enumerate((
        ('total_return', '总收益率'), ('max_ddpercent', '最大回撤'),
        ('sharpe_ratio', '夏普比率'), ('total_trade_count', '成交笔数'),
    )):
        if index:
            divider = QtWidgets.QFrame()
            divider.setProperty('secondaryMetricDivider', True)
            divider.setFixedWidth(1)
            stats.addWidget(divider)
            stats.addSpacing(14)
        column = QtWidgets.QVBoxLayout()
        caption = QtWidgets.QLabel(label)
        caption.setProperty('secondaryMuted', True)
        column.addWidget(caption)
        value = identify(QtWidgets.QLabel('—'), 'backtestResult_' + key, label)
        value.setProperty('secondaryValue', True)
        column.addWidget(value)
        stats.addLayout(column, 1)
        widget._research_summary[key] = value
    results.addLayout(stats)
    results.addWidget(widget.chart, 3)
    for attr, label in (('balance_plot', '资金曲线（USDT）'), ('drawdown_plot', '回撤（%）'),
                        ('pnl_plot', '每日净盈亏'), ('distribution_plot', '盈亏分布')):
        plot = getattr(widget.chart, attr)
        plot._terminal_title = label
        plot.setTitle(label, color=colors()['secondary'], size='10pt')
        plot.titleLabel.setText(label, color=colors()['secondary'], size='10pt', justify='left')
        style_plot(plot)
    for index, weight in enumerate((7, 2, 1, 1)):
        widget.chart.ci.layout.setRowStretchFactor(index, weight)
    chart = widget.chart
    drawdown_percent = False

    def format_date(index):
        day = chart.dates.get(round(index))
        return str(day) if day is not None else ''

    curves = (
        CurveLabels(chart, chart.balance_plot, chart.balance_curve, format_date,
                    lambda value: f'{value:,.2f} USDT', accent),
        CurveLabels(chart, chart.drawdown_plot, chart.drawdown_curve, format_date,
                    lambda value: f'{value:.2f}%' if drawdown_percent else f'{value:,.2f} USDT',
                    lambda: colors()['down'], baseline=0),
    )
    chart.drawdown_plot.setXLink(chart.balance_plot)
    for plot in (chart.balance_plot, chart.drawdown_plot):
        plot.getAxis('left').enableAutoSIPrefix(False)
        plot.getViewBox().setDefaultPadding(.085)

    def chart_theme():
        chart.setBackground(colors()['bg'])
        for curve in curves:
            curve.restyle()

    def update_drawdown(*_):
        nonlocal drawdown_percent
        result = widget.backtester_engine.get_result_df()
        drawdown_percent = result is not None and 'ddpercent' in result
        plot = chart.drawdown_plot
        plot._terminal_title = '回撤（%）' if drawdown_percent or result is None else '回撤（USDT）'
        plot.setTitle(plot._terminal_title, color=colors()['secondary'], size='10pt')
        if drawdown_percent:
            chart.drawdown_curve.setData(result['ddpercent'].to_numpy())

    chart.apply_chart_theme = chart_theme
    widget._update_research_drawdown = update_drawdown
    widget.signal_backtesting_finished.connect(update_drawdown)
    chart_theme()
    widget.chart.profit_pnl_bar.setOpts(brush='#009B80', pen='#009B80')
    widget.chart.loss_pnl_bar.setOpts(brush='#D24756', pen='#D24756')

    tools = QtWidgets.QHBoxLayout()
    for button in (widget.trade_button, widget.order_button, widget.daily_button,
                   widget.candle_button, widget.result_button):
        tools.addWidget(button)
    tools.addStretch()
    charts = QtWidgets.QToolButton()
    charts.setText('分布图')
    charts.setCheckable(True)
    def show_distributions(show):
        for plot in (widget.chart.pnl_plot, widget.chart.distribution_plot):
            plot.setVisible(show)
            plot.setMaximumHeight(16777215 if show else 0)
    charts.toggled.connect(show_distributions)
    show_distributions(False)
    tools.addWidget(charts)
    results.addLayout(tools)
    tabs = QtWidgets.QTabWidget()
    widget._research_result_tabs = tabs
    monitor = widget.statistics_monitor
    monitor.setVerticalHeaderLabels([STAT_LABELS.get(key, title) for key, title in monitor.KEY_NAME_MAP.items()])
    monitor.verticalHeader().setDefaultSectionSize(30)
    monitor.setAlternatingRowColors(True)
    if getattr(widget.backtester_engine, 'local_research', False):
        trades = identify(QtWidgets.QTableWidget(0, 5), 'backtestTrades', '最近回测成交')
        trades.setHorizontalHeaderLabels(('成交时间（北京时间）', '方向', '开平', '成交价', '数量'))
        trades.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        trades.setAlternatingRowColors(True)
        trades.setShowGrid(False)
        trades.verticalHeader().hide()
        trades.verticalHeader().setDefaultSectionSize(32)
        trades.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        trades.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        widget._research_trade_preview = trades
        tabs.addTab(trades, '最近成交')
    tabs.addTab(monitor, '全部指标')
    tabs.addTab(widget.log_monitor, '日志')
    results.addWidget(tabs, 2)
    split.addWidget(right)
    split.setStretchFactor(0, 0)
    split.setStretchFactor(1, 1)
    split.setSizes([320, 1000])

    old_left.hide()
    old_right.hide()
    old_left.deleteLater()
    old_right.deleteLater()
    widget._terminal_settings_layout = box
    widget._terminal_settings_scroll = scroll
    widget.resize(1360, 820)
    widget.setMinimumSize(960, 620)
    apply_secondary_style(widget)
