"""Host the supplied CTA backtest design and bind it to the local research engine."""

import csv
import json
import sqlite3
from datetime import date, datetime, time
from decimal import Decimal
from math import isfinite
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from vnpy.trader.utility import load_json, save_json

from .backtest_confirmation import BacktestConfirmation
from .backtest_replay import PERIODS, ReplayHistory
from .backtest_terminal_report import build_report, trade_page
from .loading_skeleton import WebPageLoadingOverlay
from .secondary_theme import SecondaryHeader, apply_secondary_style
from .branding import window_title
from .gateway import api_symbol, native_symbol
from .market_storage import available_symbols

PAGE = Path(__file__).with_name("web_terminal") / "backtest_terminal.html"
FIELDS = {"capital": "capital_line", "fee": "rate_line",
          "multiplier": "size_line", "tick": "pricetick_line"}


class BacktestPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        return super().acceptNavigationRequest(url, navigation_type, is_main_frame) and (
            not is_main_frame
            or (url.isLocalFile() and Path(url.toLocalFile()).resolve() == PAGE.resolve())
        )


class ResearchChannel(QtCore.QObject):
    configuration = QtCore.Signal(str)
    report = QtCore.Signal(str)
    task = QtCore.Signal(bool, str)
    message = QtCore.Signal(str)
    theme = QtCore.Signal(str)
    history = QtCore.Signal(str)
    replayPageReady = QtCore.Signal(int, str)

    @QtCore.Slot()
    def ready(self):
        self.parent().ready()

    @QtCore.Slot("QVariantMap")
    def run(self, values):
        self.parent().run(values)

    @QtCore.Slot()
    def cancel(self):
        self.parent().cancel()

    @QtCore.Slot(str)
    def exportCsv(self, mode):
        self.parent().export_csv(mode)

    @QtCore.Slot(str, str, int, result=str)
    def tradePage(self, job, mode, page):
        terminal = self.parent()
        if job != terminal._reported_job or mode not in terminal._trade_rows:
            return ""
        return json.dumps(trade_page(terminal._trade_rows[mode], page), ensure_ascii=False, allow_nan=False)

    @QtCore.Slot(str, str, result=str)
    def replayInfo(self, job, trade_id):
        terminal = self.parent()
        if job != terminal._reported_job or terminal._replay_history is None:
            return ""
        trade = terminal._report["replays"].get(trade_id)
        if trade is None:
            return ""
        return json.dumps(terminal._replay_history.details(trade), ensure_ascii=False, allow_nan=False)

    @QtCore.Slot(int, str, str, str, int)
    def replayPage(self, request, job, trade_id, period, index):
        terminal = self.parent()
        history = terminal._replay_history
        trade = terminal._report.get("replays", {}).get(trade_id)
        if job != terminal._reported_job or history is None or trade is None or period not in PERIODS:
            self.replayPageReady.emit(request, json.dumps({"error": "该交易或周期已不可用"}, ensure_ascii=False))
            return

        def read():
            try:
                payload = history.page(trade, period, index)
                encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
                encoded = json.dumps({"error": f"无法读取历史 K 线 · {error}"}, ensure_ascii=False)
            try:
                self.replayPageReady.emit(request, encoded)
            except RuntimeError:
                pass  # The window was destroyed while SQLite was reading.

        QtCore.QThreadPool.globalInstance().start(read)

    @QtCore.Slot()
    def restoreLatest(self):
        self.parent().restore_latest()

    @QtCore.Slot(str)
    def restoreHistory(self, job):
        self.parent().restore_history(job)


class BacktestTerminal(QtWidgets.QWidget):
    ERROR_PHASES = frozenset({"failed", "cancelled"})

    def __init__(self, native, engine):
        super().__init__()
        self.native = native
        self.engine = engine
        self._connected = False
        self._starting = False
        self._report = {}
        self._trade_rows = {}
        self._replay_history = None
        self._payload = "{}"
        try:
            self._slippage_rate = float(load_json(native.setting_filename).get("slippage_rate", 0.0002))
            if not isfinite(self._slippage_rate) or self._slippage_rate < 0:
                self._slippage_rate = 0.0002
        except (OSError, TypeError, ValueError):
            self._slippage_rate = 0.0002
        self._reported_job = None
        self._last_task = None
        self._completed_job = None if self.busy else engine.job_id
        self._theme = getattr(QtWidgets.QApplication.instance(), "terminal_theme", None)
        native.setParent(self, QtCore.Qt.WindowType.Window)
        self.setWindowTitle(window_title("CTA 回测"))
        self.setMinimumSize(960, 620)
        self.resize(1360, 820)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(SecondaryHeader(native.main_engine, "backtest"))
        apply_secondary_style(self)

        self.view = QWebEngineView(self)
        self.page = BacktestPage(self.view)
        self.view.setPage(self.page)
        self.channel = QWebChannel(self.page)
        self.bridge = ResearchChannel(self)
        self.channel.registerObject("research", self.bridge)
        self.page.setWebChannel(self.channel)
        if self._theme is not None:
            self._theme.changed.connect(self._apply_theme)
        init_theme = (
            self._theme.theme if self._theme is not None
            else (QtWidgets.QApplication.instance().property("terminalTheme") or "dark")
        )
        self._apply_theme(init_theme)
        native.signal_backtesting_finished.connect(self._backtest_finished)
        root.addWidget(self.view, 1)
        self._page_ready = False
        self._load_finished = False
        self._reveal_timer = QtCore.QTimer(self)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.timeout.connect(self._finish_loading)
        self._fallback_timer = QtCore.QTimer(self)
        self._fallback_timer.setSingleShot(True)
        self._fallback_timer.timeout.connect(self._finish_loading)
        self.loading_overlay = WebPageLoadingOverlay(self.view, mode="backtest")
        self.view.loadFinished.connect(self._on_load_finished)
        url = QtCore.QUrl.fromLocalFile(str(PAGE))
        url.setQuery(f"theme={init_theme}")
        self.view.load(url)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(180)
        self.timer.timeout.connect(self._poll)

    @property
    def busy(self):
        return self.engine.thread is not None and self.engine.thread.is_alive()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._page_ready:
            self.loading_overlay._sync_geometry()
            self.loading_overlay.show()
            self.loading_overlay.raise_()
            if not self._fallback_timer.isActive():
                self._fallback_timer.start(1600)
        self.timer.start()
        self._poll()

    def _on_load_finished(self, ok):
        self._load_finished = True
        self._maybe_reveal()

    def _maybe_reveal(self):
        if self._page_ready or not (self._connected and self._load_finished):
            return
        if not self._reveal_timer.isActive():
            self._reveal_timer.start(120)

    def _finish_loading(self):
        if self._page_ready:
            return
        self._page_ready = True
        self._reveal_timer.stop()
        self._fallback_timer.stop()
        self.loading_overlay.finish()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._reveal_timer.stop()
        self._fallback_timer.stop()
        self.loading_overlay.finish()
        self.native.close()
        if not self.busy:
            self._completed_job = self.engine.job_id
            self._reported_job = None
            self._report = {}
            self._trade_rows = {}
            self._replay_history = None
            self._payload = "{}"
            if self._connected:
                self.bridge.report.emit(self._payload)
        super().closeEvent(event)

    @staticmethod
    def _safe_api_symbol(value):
        text = str(value or "").strip()
        if not text:
            return ""
        if "." in text and not text.endswith(".GLOBAL"):
            return ""
        try:
            return api_symbol(text.removesuffix(".GLOBAL"))
        except ValueError:
            return ""

    def _available_symbols(self):
        source = getattr(self.engine, "source", None)
        try:
            symbols = available_symbols(root=source, allow_fallback_scan=False)
        except TypeError:
            symbols = available_symbols(allow_fallback_scan=False)
        current = self._safe_api_symbol(self.native.symbol_line.text())
        ordered = []
        for sym in list(symbols or []) + ([current] if current else []):
            clean = self._safe_api_symbol(sym)
            if clean and clean not in ordered:
                ordered.append(clean)
        return ordered or ["BTCUSDT"]

    def _config(self):
        symbols = self._available_symbols()
        contract = self._safe_api_symbol(self.native.symbol_line.text()) or symbols[0]
        values = {
            "strategy": self.native.class_combo.currentText(),
            "contract": contract,
            "symbol": self.native.interval_combo.currentText(),
            "startDate": self.native.start_date_edit.date().toString(QtCore.Qt.DateFormat.ISODate),
            "endDate": self.native.end_date_edit.date().toString(QtCore.Qt.DateFormat.ISODate),
        }
        values.update({key: getattr(self.native, name).text() for key, name in FIELDS.items()})
        values["slip"] = format(self._slippage_rate * 100, ".12g")
        try:
            values["fee"] = format(float(values["fee"]) * 100, ".12g")
        except ValueError:
            values["fee"] = ""
        return {"strategies": self.engine.get_strategy_class_names(), "symbols": symbols, "values": values}

    def ready(self):
        self._connected = True
        self._last_task = None
        self._send_config()
        self.bridge.theme.emit(self._theme.theme if self._theme is not None else "dark")
        self.bridge.report.emit(self._payload)
        self._send_history()
        self._poll()
        self._maybe_reveal()

    def _apply_theme(self, theme):
        self.page.setBackgroundColor(QtGui.QColor("#f7f9fa" if theme == "light" else "#131820"))
        scripts = self.page.scripts()
        for old in scripts.find("backtest-theme"):
            scripts.remove(old)
        script = QWebEngineScript()
        script.setName("backtest-theme")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setSourceCode(f"window.ctaTheme = {json.dumps(theme)};")
        scripts.insert(script)
        if self._connected:
            self.bridge.theme.emit(theme)

    def _send_config(self):
        self.bridge.configuration.emit(json.dumps(self._config(), ensure_ascii=False, allow_nan=False))

    def _send_history(self):
        if not hasattr(self,'_history_loader'):
            from .backtest_history_loader import BacktestHistoryLoader
            self._history_loader=BacktestHistoryLoader(self)
            self._history_loader.loaded.connect(self.bridge.history.emit)
            self._history_loader.failed.connect(self.bridge.message.emit)
        self._history_loader.load(self.engine.root)

    def _publish_result(self, expected_job=None):
        result = self.engine.result
        manifest = result.get("research_manifest") or {}
        if (manifest.get("parameters") or {}).get("kind") != "backtest":
            return False
        job = manifest.get("job_id") or self.engine.job_id
        if expected_job is not None and job != expected_job:
            return False
        if self._reported_job != job or not self._report:
            report = build_report(result, include_replay=True)
            closed = report["closed"]
            rows = {"closed": closed, "losses": [row for row in closed if row["pnl"] < 0], "fills": report["fills"]}
            preview = {key: value for key, value in report.items() if key not in {"closed", "fills", "replays"}}
            preview.update(job=job, trade_pages={mode: trade_page(items, 1) for mode, items in rows.items()})
            history = ReplayHistory(self.engine, job, result) if isinstance(job, str) else None
            self._payload = json.dumps(preview, ensure_ascii=False, allow_nan=False)
            self._report = report
            self._trade_rows = rows
            self._replay_history = history
            self._reported_job = job
            self.bridge.report.emit(self._payload)
        return True

    def _backtest_finished(self, event):
        self._accept_completion((event.data or {}).get("job_id"))

    def _accept_completion(self, job):
        if job is None or job == self._completed_job or job != self.engine.job_id or self.engine.state != "succeeded":
            return
        try:
            self._publish_result(job)
        except (TypeError, ValueError, ArithmeticError) as error:
            self.bridge.message.emit(f"回测已结束，但报告无法显示：{error}")
        self._completed_job = job
        self._send_history()

    def _poll(self):
        if not self._connected:
            return
        active = self.busy
        progress = self.engine.latest_progress
        relevant = progress.get("job_id") == self.engine.job_id
        message = progress.get("message", "") if relevant else ""
        percent = progress.get("progress")
        if active:
            message = message or "正在准备本机研究任务"
            if percent is not None and relevant and "%" not in message:
                message = f"{message} · {percent}%"
        else:
            self._accept_completion(self.engine.job_id)
            if not relevant or progress.get("phase") not in self.ERROR_PHASES:
                message = ""
        state = (active, message)
        if state != self._last_task:
            self._last_task = state
            self.bridge.task.emit(*state)

    def restore_latest(self):
        self.restore_history(None)

    def restore_history(self, job):
        if self.busy or self._starting:
            self.bridge.message.emit("等待当前任务结束后再恢复结果")
            return
        try:
            self.engine.restore(job)
            already_reported = self._reported_job == self.engine.job_id and bool(self._report)
            if self._publish_result():
                self._completed_job = self.engine.job_id
                if already_reported:
                    self.bridge.report.emit(self._payload)
            else:
                self.bridge.message.emit("存档中没有可显示的回测报告")
        except FileNotFoundError:
            self.bridge.message.emit("暂无可恢复的本地回测结果")
        except (OSError, ValueError, RuntimeError) as error:
            self.bridge.message.emit(f"无法加载历史结果：{error}")

    def _validate_inputs(self, values):
        strategy = values.get("strategy")
        interval = values.get("symbol")
        if strategy not in self.engine.get_strategy_class_names() or interval not in {"1m", "1h"}:
            raise ValueError("请选择有效的策略和周期")
        allowed = set(self._available_symbols())
        raw_contract = values.get("contract") or self.native.symbol_line.text()
        contract = self._safe_api_symbol(raw_contract)
        if not contract or contract not in allowed:
            raise ValueError("请选择有效的交易对")
        try:
            first, last = (date.fromisoformat(values.get(key, "")) for key in ("startDate", "endDate"))
        except (ValueError, TypeError) as error:
            raise ValueError("请选择有效的开始和结束日期") from error
        if first >= last:
            raise ValueError("结束日期必须晚于开始日期")
        amounts = {}
        for field, label in (("capital", "初始资金"), ("fee", "手续费率"), ("slip", "预计单边滑点成本"),
                             ("multiplier", "合约乘数"), ("tick", "最小价格变动")):
            try:
                value = float(values.get(field, ""))
                if not isfinite(value) or value < 0 or (field not in {"fee", "slip"} and value == 0):
                    raise ValueError
            except (TypeError, ValueError) as error:
                raise ValueError(f"请输入有效的{label}") from error
            amounts[field] = float(Decimal(str(value)) / 100) if field in {"fee", "slip"} else value
        return strategy, interval, contract, first, last, amounts

    def run(self, values):
        if self._starting or self.busy:
            return
        try:
            inputs = self._validate_inputs(values)
        except ValueError as error:
            self.bridge.message.emit(str(error))
            return
        self._starting = True
        QtCore.QTimer.singleShot(0, lambda: self._confirm_and_run(values, inputs))

    def _confirm_and_run(self, values, inputs):
        try:
            strategy, interval, contract, first, last, amounts = inputs
            parameters = self.native.settings.get(strategy)
            if parameters is None:
                parameters = self.engine.get_default_setting(strategy)
            dataset = "导入的 CSV 数据" if self.engine.cache is self.engine.personal_cache else "本地行情"
            confirm_values = dict(values)
            confirm_values.setdefault("contract", contract)
            dialog = BacktestConfirmation(self, confirm_values, dataset, parameters)
            try:
                if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                    return
                setting = dialog.setting
            finally:
                dialog.deleteLater()
            symbol = f"{native_symbol(contract)}.GLOBAL"
            self.native.symbol_line.setText(symbol)
            self.native.interval_combo.setCurrentText(interval)
            save_json(self.native.setting_filename, {
                "class_name": strategy, "vt_symbol": symbol, "interval": interval, "start": first.isoformat(),
                "rate": amounts["fee"], "slippage": 0, "slippage_rate": amounts["slip"], "size": amounts["multiplier"],
                "pricetick": amounts["tick"], "capital": amounts["capital"],
            })
            started = self.engine.start_backtesting(
                strategy, symbol, interval, datetime.combine(first, time.min), datetime.combine(last, time.min),
                amounts["fee"], 0, amounts["multiplier"], amounts["tick"], amounts["capital"],
                setting, slippage_rate=amounts["slip"],
            )
            if started:
                self.native.settings[strategy] = setting
                self.native.class_combo.setCurrentText(strategy)
                self.native.interval_combo.setCurrentText(interval)
                self.native.start_date_edit.setDate(QtCore.QDate(first.year, first.month, first.day))
                self.native.end_date_edit.setDate(QtCore.QDate(last.year, last.month, last.day))
                self._slippage_rate = amounts["slip"]
                self.native.slippage_line.setText("0")
                for key, name in FIELDS.items():
                    getattr(self.native, name).setText(str(amounts[key]))
        except (OSError, ValueError, RuntimeError) as error:
            self.bridge.message.emit(f"无法运行回测：{error}")
        finally:
            self._starting = False
            self._poll()

    def cancel(self):
        if self.busy:
            self.engine.cancel()
            self.bridge.message.emit("已请求取消本机研究")

    def export_csv(self, mode="closed"):
        raw = mode == "fills"
        rows = self._trade_rows.get("fills" if raw else "closed", [])
        if not rows:
            return
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出回测成交", "cta-backtest-trades.csv", "CSV (*.csv)"
        )
        if not filename:
            return
        columns = (
            ("id", "orderid", "order_time", "time", "direction", "offset", "price", "volume") if raw else
            ("id", "entry_order_time", "entry", "exit", "direction", "entry_price", "exit_price", "duration", "quantity", "pnl")
        )
        try:
            with open(filename, "w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(columns)
                writer.writerows([row.get(key) for key in columns] for row in rows)
        except OSError as error:
            self.bridge.message.emit(f"导出失败：{error}")
            return
        self.bridge.message.emit(f"已导出 {len(rows)} 笔{'成交' if raw else '平仓配对'}")
