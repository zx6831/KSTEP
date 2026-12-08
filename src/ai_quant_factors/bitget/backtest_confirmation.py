"""Confirm the exact backtest inputs before starting the local replay."""

import json
from decimal import Decimal
from math import isfinite

from PySide6 import QtCore, QtWidgets

from . import strategy_catalog
from .backtest_archive import normalized_symbol
from .secondary_theme import apply_secondary_style
from .strategy_catalog import PARAMETER_HELP, parameter_help

REPLAY_HELP = {
    "order_slippage_bps": ("策略委托价格偏移（基点）", "用于策略委托定价，10 基点等于 0.1%。"),
    "strategy_leverage": ("策略杠杆（倍）", "策略声明的杠杆设置。本机 CTA 回测不模拟保证金或强平。"),
    "margin_mode": ("策略保证金模式", "策略声明的全仓或逐仓设置。本机 CTA 回测不模拟保证金或强平。"),
}
BTC_TUNED_STRATEGIES = {
    "BtcUsdtV13StrictStrategy", "BtcUsdtV14DualCoreStrategy", "BtcUsdtV8CalmarStrategy",
    "TianGongWord1BtcStrategy", "BtcMtfNoEma60mReplayStrategy",
}


class BacktestConfirmation(QtWidgets.QDialog):
    def __init__(self, parent, inputs, dataset, parameters):
        super().__init__(parent)
        self.setWindowTitle("回测参数确认")
        self.resize(690, 610)
        self.setMinimumSize(500, 390)
        self.edits = {}
        self.setting = {}
        self.summary = {}
        self.contract = normalized_symbol(inputs.get("contract"), default="BTCUSDT")
        self.has_strategy_cost = "one_side_cost" in parameters
        self.combined_cost = Decimal(str(float(inputs["fee"]))) + Decimal(str(float(inputs["slip"])))
        root = QtWidgets.QVBoxLayout(self)
        content = QtWidgets.QWidget()
        fields = QtWidgets.QVBoxLayout(content)
        fields.addWidget(self._summary_box(inputs, dataset))
        is_btc_tuned = getattr(strategy_catalog, "is_btc_tuned_strategy", None)
        if not callable(is_btc_tuned):
            is_btc_tuned = BTC_TUNED_STRATEGIES.__contains__
        if self.contract != "BTCUSDT" and is_btc_tuned(inputs["strategy"]):
            notice = QtWidgets.QLabel(
                f"提示：该策略参数原面向 BTCUSDT 调优，当前已自动适配 {self.contract} 合约步长，"
                "请先充分回测验证参数稳定性。"
            )
            notice.setObjectName("confirm_contract_notice")
            notice.setProperty("secondaryMuted", True)
            notice.setWordWrap(True)
            fields.addWidget(notice)
        fields.addWidget(self._strategy_box(parameters))
        fields.addStretch()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        self.error.hide()
        root.addWidget(self.error)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        confirm = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        confirm.setText("确认并运行")
        confirm.setProperty("secondaryRole", "primary")
        confirm.setDefault(True)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        apply_secondary_style(self)

    def _summary_box(self, inputs, dataset):
        box = QtWidgets.QGroupBox("回测设置")
        grid = QtWidgets.QGridLayout(box)
        interval = {"1m": "1 分钟", "1h": "1 小时"}[inputs["symbol"]]
        entries = (
            ("strategy", "策略", inputs["strategy"]),
            ("dataset", "行情来源", dataset),
            ("contract", "合约", f"{self.contract} · 永续"),
            ("interval", "周期", interval),
            ("startDate", "开始日期（含，北京时间）", inputs["startDate"]),
            ("endDate", "结束日期（不含，北京时间）", inputs["endDate"]),
            ("capital", "初始资金", f"{inputs['capital']} USDT"),
            ("fee", "实际单边手续费", f"{inputs['fee']}%"),
            ("slip", "预计单边滑点成本", f"{inputs['slip']}%"),
            ("combined", "预计综合单边成本", self._cost_text()),
            ("multiplier", "合约乘数", f"{inputs['multiplier']} 倍"),
            ("tick", "最小价格变动", f"{inputs['tick']} USDT"),
        )
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        for index, (key, name, value) in enumerate(entries):
            row, pair = divmod(index, 2)
            label = QtWidgets.QLabel(name)
            label.setWordWrap(True)
            display = QtWidgets.QLabel(str(value))
            display.setObjectName(f"confirm_{key}")
            display.setWordWrap(True)
            display.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            display.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            if key == "combined":
                display.setToolTip("自动合计手续费率与预计滑点率，供使用该成本参数的策略计算仓位。")
            self.summary[key] = display
            grid.addWidget(label, row, pair * 2)
            grid.addWidget(display, row, pair * 2 + 1)
        return box

    def _strategy_box(self, parameters):
        box = QtWidgets.QGroupBox("策略参数")
        form = QtWidgets.QFormLayout(box)
        editable = {name: value for name, value in parameters.items() if name != "one_side_cost"}
        if not editable:
            form.addRow(QtWidgets.QLabel("此策略没有额外参数"))
        for name, value in editable.items():
            title, description = REPLAY_HELP.get(name) or parameter_help(name, value)
            if name not in PARAMETER_HELP:
                title = f"自定义参数 · {name}"
            labels = QtWidgets.QWidget()
            stack = QtWidgets.QVBoxLayout(labels)
            stack.setContentsMargins(0, 1, 0, 4)
            stack.setSpacing(3)
            label = QtWidgets.QLabel(title)
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            tip = QtWidgets.QLabel(description)
            tip.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            tip.setWordWrap(True)
            tip.setProperty("secondaryMuted", True)
            stack.addWidget(label)
            stack.addWidget(tip)
            if type(value) is bool or (name == "margin_mode" and value in ("crossed", "isolated")):
                edit = QtWidgets.QComboBox()
                options = (("是", True), ("否", False)) if type(value) is bool else (("全仓", "crossed"), ("逐仓", "isolated"))
                for caption, option in options:
                    edit.addItem(caption, option)
                edit.setCurrentIndex(edit.findData(value))
            else:
                text = str(value) if type(value) in {str, int, float} else json.dumps(value, ensure_ascii=False)
                edit = QtWidgets.QLineEdit(text)
            edit.setObjectName(f"strategy_{name}")
            edit.setAccessibleName(title)
            edit.setToolTip(description)
            label.setBuddy(edit)
            edit.setMinimumWidth(125)
            edit.setMaximumWidth(175)
            form.addRow(labels, edit)
            self.edits[name] = (edit, type(value))
        return box

    def accept(self):
        setting = {"one_side_cost": float(self.combined_cost / 100)} if self.has_strategy_cost else {}
        for name, (edit, expected) in self.edits.items():
            try:
                if isinstance(edit, QtWidgets.QComboBox):
                    value = edit.currentData()
                elif expected in {str, int, float}:
                    value = expected(edit.text())
                else:
                    value = json.loads(edit.text())
                if type(value) is not expected or (expected is float and not isfinite(value)):
                    raise ValueError
            except (TypeError, ValueError):
                self.error.setText(f"请检查「{edit.accessibleName()}」的输入格式。")
                self.error.show()
                edit.setFocus()
                return
            setting[name] = value
        self.setting = setting
        super().accept()

    def _cost_text(self):
        return f"{self.combined_cost.normalize():f}%"
