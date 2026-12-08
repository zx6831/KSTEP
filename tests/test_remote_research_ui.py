"""Research controls use server coverage and restore results without resubmitting."""
from copy import deepcopy
from types import SimpleNamespace

from PySide6 import QtCore, QtWidgets
import pytest

from ai_quant_factors.bitget.remote_research_ui import configure_backtester


@pytest.fixture
def page():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = QtWidgets.QWidget()
    widget.setLayout(QtWidgets.QHBoxLayout())
    left=QtWidgets.QWidget();left.setLayout(QtWidgets.QVBoxLayout())
    left.layout().addLayout(QtWidgets.QVBoxLayout());widget.layout().addWidget(left)
    widget.interval_combo=QtWidgets.QComboBox();widget.interval_combo.addItems(['1m','1h'])
    widget.class_combo=QtWidgets.QComboBox();widget.class_combo.addItems(['AtrRsiStrategy','DoubleMaStrategy'])
    for name,value in (('symbol_line','IF88.CFFEX'),('size_line','300'),('rate_line','.001'),('slippage_line','1'),('pricetick_line','.2')):
        setattr(widget,name,QtWidgets.QLineEdit(value))
    widget.start_date_edit=QtWidgets.QDateEdit();widget.end_date_edit=QtWidgets.QDateEdit()
    widget.logs=[];widget.write_log=widget.logs.append
    engine=SimpleNamespace(thread=None,result={},job_id=None)
    widget.backtester_engine=engine
    widget.rendered=[];widget.process_backtesting_finished_event=lambda e:widget.rendered.append(deepcopy(engine.result))
    rows=[dict(symbol='BITGET_USDT-FUTURES_BTCUSDT',exchange='GLOBAL',interval='1m',
               start='2026-11-01 10:00:00',end='2026-11-16 17:00:00',count=20000)]
    snapshot=dict(data_overview=dict(database=rows),jobs=[dict(id='new-failed',kind='backtest',state='failed'),
                  dict(id='good',kind='backtest',state='succeeded',has_result=True)])
    calls=[]
    def request(method,path):
        calls.append((method,path));return dict(result=dict(history_count=1440,statistics=dict(capital=100000)))
    session=SimpleNamespace(url='http://127.0.0.1:18765',snapshot=snapshot,refresh=lambda:snapshot,
                            request=request,on_update=[])
    configure_backtester(widget,session,configured=False)
    yield widget,session,calls
    widget.close();app.processEvents()


def test_defaults_use_complete_available_days_and_keep_parameter_choice(page):
    widget,_,_=page
    assert widget.class_combo.currentText()=='DoubleMaStrategy'
    assert widget.symbol_line.text()=='BITGET_USDT-FUTURES_BTCUSDT.GLOBAL'
    assert widget.symbol_line.isReadOnly() and widget.size_line.text()=='1'
    assert widget.start_date_edit.date()==QtCore.QDate(2026,11,9)
    assert widget.end_date_edit.date()==QtCore.QDate(2026,11,16)
    next(b for b in widget.findChildren(QtWidgets.QPushButton) if b.text()=='最近完整交易日').click()
    assert widget.start_date_edit.date()==QtCore.QDate(2026,11,15)
    widget.interval_combo.setCurrentText('1h')
    next(b for b in widget.findChildren(QtWidgets.QPushButton) if b.text()=='最近完整交易日').click()
    assert '没有服务器历史' in widget.logs[-1]


def test_restore_only_reads_latest_success_and_never_starts_job(page):
    widget,_,calls=page
    next(b for b in widget.findChildren(QtWidgets.QPushButton) if b.text()=='加载服务器最近回测结果').click()
    assert calls==[('GET','/v1/jobs/good')]
    assert widget.backtester_engine.job_id=='good'
    assert widget.rendered[0]['history_count']==1440
    assert '历史结果' in widget.logs[-1]


def test_restore_reads_selected_account_and_discards_result_after_switch(page):
    widget,session,calls=page
    session.snapshot.update(account_id='SIM_2',paper_epoch='second-epoch')
    restore=next(b for b in widget.findChildren(QtWidgets.QPushButton) if b.text()=='加载服务器最近回测结果')
    restore.click()
    assert calls==[('GET','/v1/jobs/good?paper_account=SIM_2')]
    widget.rendered.clear()
    request=session.request
    def switched(method,path):
        result=request(method,path)
        session.snapshot.update(account_id='SIM',paper_epoch='first-epoch')
        return result
    session.request=switched
    restore.click()
    assert not widget.rendered
    assert '已切换' in widget.logs[-1]


def test_new_snapshot_contracts_update_tick_and_restored_symbol(page):
    widget, session, _ = page
    session.snapshot['symbols'] = [{'symbol': 'ETHUSDT'}]
    session.snapshot['instrument_specs'] = {'ETHUSDT': {'priceMultiplier': '0.01'}}
    session.snapshot['jobs'][1]['symbol'] = 'ETHUSDT'
    for callback in session.on_update:
        callback(session.snapshot)
    QtWidgets.QApplication.processEvents()
    combo = widget._remote_contract_combo
    assert combo.findData('ETHUSDT') >= 0
    combo.setCurrentIndex(combo.findData('ETHUSDT'))
    assert widget.symbol_line.text() == 'BITGET_USDT-FUTURES_ETHUSDT.GLOBAL'
    assert float(widget.pricetick_line.text()) == 0.01
    next(b for b in widget.findChildren(QtWidgets.QPushButton) if b.text()=='加载服务器最近回测结果').click()
    assert any('good · ETHUSDT · 1,440' in label.text() for label in widget.findChildren(QtWidgets.QLabel))


def test_local_recent_dates_and_tick_follow_the_native_contract(page, monkeypatch):
    from ai_quant_factors.bitget import local_research_ui

    widget, session, _ = page
    session.snapshot["instrument_specs"] = {"ETHUSDT": {"priceMultiplier": "0.01"}}
    eth_row = dict(symbol="BITGET_USDT-FUTURES_ETHUSDT", exchange="GLOBAL", interval="1m",
                   start="2026-10-01 00:00:00", end="2026-10-20 00:00:00", count=20_000)
    session.snapshot["data_overview"]["database"].append(eth_row)
    widget.symbol_line.setReadOnly(False)
    widget.log_monitor = QtWidgets.QPlainTextEdit(widget)
    widget._terminal_settings_layout = widget.layout().itemAt(0).widget().layout().itemAt(0).layout()
    widget._research_result_actions = QtWidgets.QHBoxLayout()
    widget.signal_backtesting_finished = SimpleNamespace(connect=lambda _: None)
    monkeypatch.setattr(local_research_ui, "polish_backtester", lambda _: None)
    monkeypatch.setattr("ai_quant_factors.bitget.market_storage.available_symbols", lambda **_: ["BTCUSDT", "ETHUSDT"])
    engine = SimpleNamespace(progress_callbacks=[], thread=None,
                             personal_cache=SimpleNamespace(overview=lambda: (None, None, 0)))

    def select_symbol(symbol):
        engine.cache = SimpleNamespace(symbol=symbol, overview=lambda: (None, None, 0))

    engine.select_symbol = select_symbol
    select_symbol("BTCUSDT")
    local_research_ui.configure_local_backtester(widget, engine, session, configured=True)
    widget.symbol_line.setText("ethusdt")
    assert engine.cache.symbol == "ETHUSDT"
    assert widget.symbol_line.text() == "BITGET_USDT-FUTURES_ETHUSDT.GLOBAL"
    assert float(widget.pricetick_line.text()) == 0.01
    next(b for b in widget.findChildren(QtWidgets.QPushButton) if b.text() == "最近完整 1 日").click()
    assert widget.start_date_edit.date() == QtCore.QDate(2026, 10, 19)
    assert widget.end_date_edit.date() == QtCore.QDate(2026, 10, 20)


@pytest.mark.parametrize("contract,strategy,expected", [
    ("ETHUSDT", "BtcUsdtV13StrictStrategy", True),
    ("BTCUSDT", "BtcUsdtV13StrictStrategy", False),
    ("ETHUSDT", "DoubleMaStrategy", False),
])
def test_backtest_confirmation_notice_is_specific_and_non_blocking(contract, strategy, expected):
    from ai_quant_factors.bitget.backtest_confirmation import BacktestConfirmation

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    inputs = dict(contract=contract, strategy=strategy, symbol="1m", startDate="2025-01-01",
                  endDate="2025-02-01", fee="0.06", slip="0.02", capital="1000", multiplier="1", tick="0.01")
    dialog = BacktestConfirmation(None, inputs, "导入的 CSV 数据", {})
    notice = dialog.findChild(QtWidgets.QLabel, "confirm_contract_notice")
    assert bool(notice) == expected
    if notice:
        assert f"当前已自动适配 {contract} 合约步长" in notice.text()
    assert dialog.summary["contract"].text() == f"{contract} · 永续"
    assert dialog.summary["tick"].text() == "0.01 USDT"
    assert dialog.summary["dataset"].text() == "导入的 CSV 数据"
    dialog.accept()
    assert dialog.result() == QtWidgets.QDialog.DialogCode.Accepted
    dialog.close()
    app.processEvents()
