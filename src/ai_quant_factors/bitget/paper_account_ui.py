"""Account selection changes the view; execution stays in each account core."""
from PySide6 import QtCore, QtWidgets


def show_paper_accounts(session, parent=None):
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle('模拟账户管理')
    dialog.resize(720, 410)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(QtWidgets.QLabel('每个账户独立保存余额、收益、仓位和策略；切换显示不会停止策略。'))
    table = QtWidgets.QTableWidget(0, 4)
    table.setHorizontalHeaderLabels(['账户', '权益 USDT', '运行中的策略', '状态'])
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
    layout.addWidget(table)
    row = QtWidgets.QHBoxLayout()
    name = QtWidgets.QLineEdit()
    name.setPlaceholderText('新账户名称')
    balance = QtWidgets.QDoubleSpinBox()
    balance.setRange(.01, 1e9)
    balance.setDecimals(2)
    balance.setValue(100.)
    balance.setSuffix(' USDT')
    create = QtWidgets.QPushButton('创建独立账户')
    row.addWidget(name)
    row.addWidget(balance)
    row.addWidget(create)
    layout.addLayout(row)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
    choose = buttons.addButton('切换到所选账户', QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def refresh():
        rows = session.snapshot.get('paper_accounts', [])
        current = table.currentRow()
        table.setRowCount(len(rows))
        for index, item in enumerate(rows):
            running = '、'.join(s['name'] for s in item.get('strategies', []) if s['trading']) or '—'
            equity = '—' if item.get('equity') is None else f"{item['equity']:.4f}"
            values = (item['name'], equity, running, '在线' if item['status'] == 'ready' else '启动中 / 暂不可达')
            for column, value in enumerate(values):
                cell = QtWidgets.QTableWidgetItem(value)
                cell.setData(QtCore.Qt.ItemDataRole.UserRole, item['id'])
                table.setItem(index, column, cell)
        if rows:
            table.selectRow(min(max(current, 0), len(rows) - 1))

    def select():
        item = table.item(table.currentRow(), 0)
        if item:
            try:
                session.select_paper_account(item.data(QtCore.Qt.ItemDataRole.UserRole))
                dialog.accept()
            except (RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(dialog, '账户切换', str(exc))

    def add():
        try:
            label = name.text().strip() or f"模拟账户{len(session.snapshot.get('paper_accounts', [])) + 1}"
            session.create_paper_account(label, balance.value())
            name.clear()
            refresh()
        except (RuntimeError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(dialog, '创建账户', str(exc))

    choose.clicked.connect(select)
    create.clicked.connect(add)
    timer = QtCore.QTimer(dialog)
    timer.setInterval(1000)
    timer.timeout.connect(refresh)
    timer.start()
    refresh()
    dialog.exec()
