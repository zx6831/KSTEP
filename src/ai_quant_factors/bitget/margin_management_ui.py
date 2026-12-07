"""Native scoped management dialog. All network work runs off the Qt thread."""
import threading
from PySide6 import QtCore, QtWidgets
from .margin_management import ManagementScope, PENDING
from .margin_ui import MODE_NAMES, amount

ACTION_NAMES = {"leverage":"修改杠杆", "add":"增加逐仓保证金", "remove":"减少逐仓保证金"}
SIDE_NAMES = {"both":"多空共享", "long":"多仓", "short":"空仓"}


from .secondary_theme import AccountPill, account_pill_label, apply_secondary_style, identify
from .leverage_presentation import leverage_form


class ManagementNumberBox(QtWidgets.QDoubleSpinBox):
    def textFromValue(self,value):
        return f"{value:.8f}".rstrip("0").rstrip(".")


def scope_text(scope):
    return f"{scope['symbol']} / {MODE_NAMES[scope['margin_mode']]} / {SIDE_NAMES[scope['pos_side']]}"


def open_management_dialog(main_engine, parent=None, scope=None, route='BITGET'):
    local=getattr(main_engine,'paper_margin_service',None)
    gateway = local.gateway if route=='PAPER' and local else main_engine.get_gateway("BITGET") if route=='BITGET' else None
    if gateway is None:
        return None
    manager = gateway.margin_management
    manager.bind(main_engine)
    cache='_paper_margin_management_dialog' if route=='PAPER' else '_margin_management_dialog'
    dialog = getattr(main_engine, cache, None)
    if dialog is None:
        dialog = MarginManagementDialog(manager, parent)
        setattr(main_engine,cache,dialog)
    if scope and not manager.blocking and not dialog.worker_active:
        dialog.set_scope(scope)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


class MarginManagementDialog(QtWidgets.QDialog):
    finished_work = QtCore.Signal(str, object, str)

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.worker_active = False
        self._updating = True
        self.quote_token = None
        self.preview_result = None
        self.setWindowTitle("Bitget · 杠杆与逐仓保证金设置")
        self.resize(584, 400)
        apply_secondary_style(self)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(10)
        title = QtWidgets.QLabel("杠杆与逐仓保证金")
        title.setProperty("secondaryHeading", True)
        head.addWidget(title)
        self.environment_pill = AccountPill(main_engine=getattr(manager, "main_engine", None))
        self.environment = self.environment_pill.label
        head.addWidget(self.environment_pill)
        head.addStretch()
        root.addLayout(head)
        scope_box = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(scope_box)
        grid.setContentsMargins(0, 0, 0, 0)
        self.symbol = QtWidgets.QComboBox()
        self.symbol.setEditable(True)
        symbols = set(manager.gateway.instrument_specs)
        symbols.update(p.symbol.removeprefix("BITGET_USDT-FUTURES_") for p in manager.gateway.live_positions.values())
        symbols.update(row.get("symbol") for row in manager.gateway.account_settings.get("symbolConfigList", []) if row.get("category")=="USDT-FUTURES")
        self.symbol.addItems(sorted(item for item in symbols if item))
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("全仓", "crossed")
        self.mode.addItem("逐仓", "isolated")
        self.side = QtWidgets.QComboBox()
        for column,(caption,field) in enumerate((("合约",self.symbol),("保证金模式",self.mode),("方向",self.side))):
            grid.addWidget(QtWidgets.QLabel(caption),0,column)
            grid.addWidget(field,1,column)
        root.addWidget(scope_box)
        form = QtWidgets.QFormLayout()
        self.action = QtWidgets.QComboBox(self)
        for key,caption in ACTION_NAMES.items():
            self.action.addItem(caption,key)
        self.action.hide()
        picker = QtWidgets.QHBoxLayout()
        picker.setSpacing(8)
        self.action_buttons = {}
        group = QtWidgets.QButtonGroup(self)
        for key, label in (("leverage", "杠杆"), ("add", "增加保证金"), ("remove", "减少保证金")):
            button = identify(QtWidgets.QPushButton(label), "marginAction_" + key, label)
            button.setCheckable(True)
            group.addButton(button)
            button.clicked.connect(lambda checked=False, key=key: self.action.setCurrentIndex(self.action.findData(key)))
            picker.addWidget(button, 1)
            self.action_buttons[key] = button
        root.addLayout(picker)
        self.value = ManagementNumberBox()
        self.value.setDecimals(8)
        self.value.setRange(1,1000000)
        self.value.setValue(10)
        self.value_caption=QtWidgets.QLabel("目标杠杆")
        form.addRow(self.value_caption,self.value)
        root.addLayout(form)
        self.scope_label = QtWidgets.QLabel()
        self.scope_label.setProperty("secondaryMuted", True)
        self.scope_label.setWordWrap(True)
        self.scope_label.setParent(self)
        self.scope_label.hide()
        self.current = QtWidgets.QLabel()
        self.current.setProperty("role","muted")
        self.current.setWordWrap(True)
        root.addWidget(self.current)
        self.transition = identify(QtWidgets.QLabel(), "marginTransition", "当前值与目标值")
        self.transition.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.transition.setProperty("secondaryValue", True)
        self.transition.hide()
        root.addWidget(self.transition)
        self.review = identify(QtWidgets.QTableWidget(0,2), "marginReview", "预览与回读结果")
        self.review.setHorizontalHeaderLabels(["核对项","预览 / 回读结果"])
        self.review.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.review.verticalHeader().hide()
        self.review.setShowGrid(False)
        self.review.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.review.setMinimumHeight(100)
        self.review.hide()
        root.addWidget(self.review,1)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        row=QtWidgets.QHBoxLayout()
        self.preview_button=identify(QtWidgets.QPushButton("预览变更"), "marginPreview")
        self.preview_button.setProperty("secondaryRole", "primary")
        self.preview_button.clicked.connect(self.preview)
        self.confirm_button=identify(QtWidgets.QPushButton("确认修改"), "marginConfirm")
        self.confirm_button.setProperty("secondaryRole", "primary")
        self.confirm_button.clicked.connect(self.confirm)
        self.reconcile_button=QtWidgets.QPushButton("重新核对（只读）")
        self.reconcile_button.clicked.connect(self.reconcile)
        row.addWidget(self.reconcile_button)
        row.addStretch()
        cancel = QtWidgets.QPushButton("关闭")
        cancel.clicked.connect(self.close)
        row.addWidget(cancel)
        row.addWidget(self.preview_button)
        row.addWidget(self.confirm_button)
        root.addLayout(row)
        for field in (self.symbol,self.mode,self.side,self.action):
            field.currentIndexChanged.connect(self._changed)
        self.symbol.editTextChanged.connect(self._changed)
        self.value.valueChanged.connect(self._changed)
        self.finished_work.connect(self._on_finished)
        self._updating=False
        state=manager.state
        if state.get("status") in PENDING and "scope" in state:
            self.set_scope(ManagementScope(**state["scope"]), invalidate=False)
            self._updating=True
            self.action.setCurrentIndex(self.action.findData(state["action"]))
            self._sync_fields()
            self.value.setValue(float(state["value"]))
            self._updating=False
            self.render_result(state)
        else:
            self._changed()
        self.timer=QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.refresh()

    def selected_scope(self):
        return ManagementScope(self.symbol.currentText().strip(),self.mode.currentData(),self.side.currentData())

    def set_scope(self,scope,*,invalidate=True):
        self._updating=True
        self.symbol.setCurrentText(scope.symbol)
        self.mode.setCurrentIndex(self.mode.findData(scope.margin_mode))
        self._sync_fields()
        self.side.setCurrentIndex(self.side.findData(scope.pos_side))
        self._updating=False
        if invalidate:
            self._changed()

    def _sync_fields(self):
        current=self.side.currentData()
        self.side.clear()
        crossed=self.mode.currentData()=="crossed"
        for key in (["both"] if crossed else ["long","short"]):
            self.side.addItem(SIDE_NAMES[key],key)
        index=self.side.findData(current)
        self.side.setCurrentIndex(max(0,index))
        for index in (1,2):
            self.action.model().item(index).setEnabled(not crossed)
        if crossed and self.action.currentData()!="leverage":
            self.action.setCurrentIndex(0)
        leverage=self.action.currentData()=="leverage"
        self.value.setRange(1 if leverage else .00000001,1000000 if leverage else 1000000000)
        self.value.setSuffix(" x" if leverage else " USDT")
        self.value_caption.setText("目标杠杆" if leverage else "调整金额")

    def _changed(self,*_):
        if self._updating or self.worker_active or self.manager.state.get("status") in PENDING:
            return
        self._updating=True
        self._sync_fields()
        self._updating=False
        self.manager.invalidate_preview()
        self.quote_token=None
        self.preview_result=None
        self.review.setRowCount(0)
        self.review.hide()
        self.transition.hide()
        self.status.clear()
        self.status.setStyleSheet("color:#A7B2C0;")
        self.refresh()

    def refresh(self):
        g=self.manager.gateway
        simulated=bool(getattr(g.private_client,"simulated",False))
        session=getattr(self.manager,"session",None)
        paper_name=str((getattr(session,"snapshot",None) or {}).get("account_name") or "").strip() if session is not None else ""
        self.environment.setText(
            (paper_name or account_pill_label(getattr(self.manager, "main_engine", None), real=False))
            if g.server == "PAPER"
            else ("模拟数据" if simulated else "实盘账户")
        )
        pending=self.manager.state.get("status") in PENDING
        busy=self.worker_active or self.manager.running
        for field in (self.symbol,self.mode,self.side,self.action,self.value):
            field.setEnabled(not busy and not pending)
        self.side.setEnabled(not busy and not pending and self.mode.currentData()!="crossed")
        crossed = self.mode.currentData() == "crossed"
        for key, button in self.action_buttons.items():
            button.setEnabled(not busy and not pending and (key == "leverage" or not crossed))
            button.setChecked(self.action.currentData() == key)
        available=bool(g.live_trading_enabled and g.private_state_ready and g.private_client)
        self.preview_button.setEnabled(not busy and not pending and available)
        ready=bool(self.quote_token and self.manager.quote and self.manager.quote["token"]==self.quote_token)
        if ready and (not available or g.live_generation!=self.preview_result["generation"] or g.server!=self.preview_result["environment"]):
            self.quote_token=None
            self.manager.invalidate_preview()
            self.status.setText("账户路由已变化，请重新连接并预览")
            ready=False
        self.confirm_button.setEnabled(ready and not busy and not pending and available)
        self.reconcile_button.setEnabled(pending and not busy and available)
        self.preview_button.setVisible(not pending and not ready)
        self.confirm_button.setVisible(not pending and ready)
        self.reconcile_button.setVisible(pending)
        try:
            scope=self.selected_scope()
            self.scope_label.setText("影响范围："+scope_text(scope.to_dict()))
            if self.action.currentData()=="remove":
                self.current.setText("减少保证金可能提高强平风险；预计余额只用于核对，可减额度由交易所校验。")
            elif self.action.currentData()=="leverage":
                values = leverage_form(g.account_settings, scope.symbol, scope.margin_mode)
                value = values.get("leverageShort" if scope.pos_side == "short" else "leverageLong")
                self.current.setText(f"当前杠杆  {value}×" if value is not None else "当前杠杆  待同步")
            else:
                self.current.setText("")
        except ValueError as exc:
            self.scope_label.setText(str(exc))
        self.current.setVisible(bool(self.current.text()))
        if ready and self.manager.clock()-self.preview_result["created_at"]>30:
            self.quote_token=None
            self.confirm_button.setEnabled(False)
            self.confirm_button.hide()
            self.preview_button.show()
            self.status.setText("预览已超过30秒，请重新预览")

    def _start(self,kind,function):
        if self.worker_active:
            return
        self.worker_active=True
        self.status.setText({"preview":"正在读取最新权限、配置、仓位并生成预览…",
                             "commit":"正在提交并回读确认，请勿重复提交…",
                             "reconcile":"正在只读核对上次操作，不会再次提交…"}[kind])
        self.refresh()
        def work():
            try:
                result=function()
                error=""
            except Exception as exc:
                result=None
                error=str(exc)
            self.finished_work.emit(kind,result,error)
        threading.Thread(target=work,name="bitget-margin-"+kind,daemon=True).start()

    def preview(self):
        try:
            scope=self.selected_scope()
            action=self.action.currentData()
            value=self.value.cleanText()
            # Decimal string comes from Qt's numeric value; locale separators are not sent.
            value=format(self.value.value(),".8f")
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self._start("preview",lambda:self.manager.prepare(scope,action,value))

    def confirm(self):
        result=self.preview_result
        if not result or not self.quote_token:
            return
        description=(f"{scope_text(result['scope'])}\\n{ACTION_NAMES[result['action']]}\\n"
                     f"{result['before']} → {result['expected']} {result['currency']}\\n"
                     + ("本次修改本地模拟账本。" if result.get('environment')=='PAPER' else "本次只修改内存模拟数据。" if result.get("simulated") else f"将修改 BITGET / {result['environment']} 账户配置。"))
        answer=QtWidgets.QMessageBox.warning(self,"确认配置变更",description.replace("\\n","\n"),
                                            QtWidgets.QMessageBox.StandardButton.Yes|QtWidgets.QMessageBox.StandardButton.No,
                                            QtWidgets.QMessageBox.StandardButton.No)
        if answer!=QtWidgets.QMessageBox.StandardButton.Yes:
            return
        token=self.quote_token
        self.quote_token=None
        self._start("commit",lambda:self.manager.commit(token,confirmed=True))

    def reconcile(self):
        self._start("reconcile",self.manager.reconcile)

    def _on_finished(self,kind,result,error):
        self.worker_active=False
        if error:
            self.quote_token=None
            self.status.setText(error)
            self.status.setStyleSheet("color:#EB8794;")
        else:
            if kind=="preview":
                self.quote_token=result["token"]
                self.preview_result=result
            self.render_result(result)
        self.refresh()

    def render_result(self,result):
        self.status.setText(result.get("message",""))
        state=result.get("status")
        color="#62C4AD" if state=="confirmed" else "#E5BB76" if state in PENDING else "#EB8794" if state=="failed" else "#CCD5FF"
        self.status.setStyleSheet(f"color:{color};")
        if "scope" not in result:
            return
        preview=result.get("preview",{})
        before = result["before"]
        unit = result["currency"]
        shown_before = before if before in {"未返回", "待同步"} else f"{before} {unit}"
        label = "回读" if state == "confirmed" else "目标"
        self.transition.setText(f"当前 {shown_before}   →   {label} {result['expected']} {unit}")
        self.transition.show()
        values=[("影响范围",scope_text(result["scope"])),("操作",ACTION_NAMES[result["action"]])]
        if preview.get("localEstimate"):
            if result['action']!='leverage':values.append(("预计保证金",result["expected"]+" USDT（实际以回读为准）"))
        else:
            values.extend([("预估所需保证金",amount(preview.get("requiredMargin")," USD")),
                           ("预估保证金变化",amount(preview.get("marginChange")," USD")),
                           ("预估最大可开",str(preview.get("estMaxOpen","—")))])
        self.review.setRowCount(len(values))
        self.review.setVisible(bool(values))
        for row,pair in enumerate(values):
            for column,text in enumerate(pair):
                self.review.setItem(row,column,QtWidgets.QTableWidgetItem(text))

    def closeEvent(self,event):
        if self.worker_active:
            self.status.setText("操作仍在处理，请等待预览或核对完成")
            event.ignore()
            return
        super().closeEvent(event)
