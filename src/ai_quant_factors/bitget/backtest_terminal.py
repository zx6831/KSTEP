"""Host the supplied CTA backtest design and bind it to the local research engine."""

import csv
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from math import isfinite
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from vnpy.trader.utility import load_json, save_json

from .backtest_archive import instrument_spec, normalized_symbol, saved_pricetick
from .backtest_confirmation import BacktestConfirmation
from .backtest_replay import PERIODS, ReplayHistory
from .backtest_terminal_report import build_report, trade_page
from .loading_skeleton import WebPageLoadingOverlay
from .secondary_theme import SecondaryHeader, apply_secondary_style
from .branding import window_title
from .gateway import native_symbol
from .market_storage import data_root, discover_all_symbols, file_version, list_datasets, local_sync_archive, resolve_archive_path

PAGE = Path(__file__).with_name("web_terminal") / "backtest_terminal.html"
BJ = timezone(timedelta(hours=8))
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

    @QtCore.Slot()
    def refreshConfig(self):
        self.parent()._send_config()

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
        self._favorite_symbols = ()
        self._pending_contract = ""
        self._data_source = "local"
        self._archive_overviews = {}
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
        if self._connected:
            self._send_config()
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
        self.timer.stop()
        self._reveal_timer.stop()
        self._fallback_timer.stop()
        if self._theme is not None:
            try:
                self._theme.changed.disconnect(self._apply_theme)
            except (RuntimeError, TypeError):
                pass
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

    def _snapshot(self):
        main = getattr(self.native, "main_engine", None)
        for owner in (self, self.native, main, self.engine):
            snapshot = getattr(getattr(owner, "session", None), "snapshot", None)
            if snapshot is not None:
                return snapshot
        return {}

    def _available_symbols(self, snapshot=None):
        snapshot = self._snapshot() if snapshot is None else snapshot
        main = getattr(self.native, "main_engine", None)
        local_data = getattr(main, "data", None)
        local_symbols = getattr(local_data, "all_local_symbols", lambda: ())()
        extras = [*self._favorite_symbols, *local_symbols, *(snapshot.get("symbols") or ()),
                  self.native.symbol_line.text(), self._pending_contract]
        return discover_all_symbols(research_root=getattr(self.engine, "root", None), extra_symbols=extras) or ["BTCUSDT"]

    def set_favorite_symbols(self, favorites):
        self._favorite_symbols = tuple(filter(None, map(normalized_symbol, favorites)))
        if self._connected and self.isVisible():
            self._send_config()

    def set_initial_symbol(self, symbol):
        self.sync_homepage_symbol(symbol)

    def sync_homepage_symbol(self, symbol):
        contract = normalized_symbol(symbol)
        if not contract:
            return
        if contract != normalized_symbol(self.native.symbol_line.text()):
            self._data_source = "local"
            self.native.symbol_line.setText(f"{native_symbol(contract)}.GLOBAL")
        self._pending_contract = contract
        if self._connected and self.isVisible():
            self._send_config()

    def _contract_spec(self, snapshot, symbol, market=None, *, fallback_tick=0.1):
        spec = instrument_spec(snapshot, symbol, market)
        spec.setdefault("price_step", fallback_tick)
        spec.setdefault("quantity_step", spec.get("min_qty", 0.0001))
        spec.setdefault("min_qty", spec["quantity_step"])
        spec.setdefault("min_notional", 5.0)
        return spec

    def _cache_coverage(self, symbol, *, personal, dataset=None):
        from .local_research import LocalBacktester

        get_cache = getattr(self.engine, "get_cache", None)
        if isinstance(self.engine, LocalBacktester):
            # Opening a missing research cache creates a SQLite database.
            directory = self.engine.root if symbol == "BTCUSDT" else self.engine.root / "symbols" / symbol
            name = "manual-history.sqlite" if personal else "history.sqlite"
            if not (directory / name).is_file():
                get_cache = None
        empty = (None, None, 0)
        if callable(get_cache):
            try:
                cache = get_cache(symbol, personal=personal)
                coverage = cache.overview()
                suppressed = getattr(cache, "seed_suppressed", lambda: False)
                if personal or coverage[2] or suppressed():
                    return coverage
            except (OSError, sqlite3.Error, ValueError):
                return empty
        if personal:
            return empty

        # A public archive can be available to seed a new or empty research cache.
        primary = resolve_archive_path(symbol).resolve()
        if dataset and dataset["status"] != "stale" and dataset["row_count"] and (
            (data_root() / dataset["path"]).resolve() == primary
        ):
            return dataset["first_ms"], dataset["last_ms"], dataset["row_count"]
        for path in (primary, local_sync_archive(symbol).resolve()):
            version = file_version(path)
            if version[0] is None:
                continue
            saved = self._archive_overviews.get(path)
            if saved and saved[0] == version:
                if saved[1][2]:
                    return saved[1]
                continue
            try:
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
                    owner = dict(db.execute("SELECT key, value FROM metadata WHERE key IN ('symbol', 'category')"))
                    if owner != {"symbol": symbol, "category": "USDT-FUTURES"}:
                        continue
                    coverage = db.execute("SELECT (SELECT min(timestamp_ms) FROM candles), "
                                          "(SELECT max(timestamp_ms) FROM candles), "
                                          "(SELECT count(*) FROM candles)").fetchone()
            except (OSError, sqlite3.Error):
                continue
            self._archive_overviews[path] = (version, coverage)
            if coverage[2]:
                return coverage
        return empty

    def _config(self):
        snapshot = self._snapshot()
        symbols = self._available_symbols(snapshot)
        current = normalized_symbol(self.native.symbol_line.text())
        contract = current if current in symbols else symbols[0]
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
        markets = {normalized_symbol(row.get("symbol")): row for row in snapshot.get("symbols") or ()
                   if isinstance(row, dict)}
        datasets = {row["symbol"]: row for row in list_datasets()}
        symbol_meta = {}
        for symbol in symbols:
            fallback_tick = (saved_pricetick({"pricetick": values["tick"]}) or 0.1) if symbol == current else 0.1
            spec = self._contract_spec(snapshot, symbol, markets.get(symbol, {}), fallback_tick=fallback_tick)
            first, last, count = self._cache_coverage(symbol, personal=False, dataset=datasets.get(symbol))
            symbol_meta[symbol] = {
                **spec, "coverage": {
                    "first_ms": first, "last_ms": last, "count": count,
                    "has_local": bool(count),
                },
            }
        return {"strategies": self.engine.get_strategy_class_names(), "symbols": symbols, "values": values,
                "symbolMeta": symbol_meta, "selectContract": self._pending_contract}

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
        self._pending_contract = ""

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
        contract = normalized_symbol(raw_contract)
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

    def _validate_local_coverage(self, contract, first, last):
        datasets = {row["symbol"]: row for row in list_datasets()}
        first_ms, last_ms, count = self._cache_coverage(contract, personal=False, dataset=datasets.get(contract))
        if not count or first_ms is None or last_ms is None:
            raise ValueError(f"{contract} 暂无本地行情数据，请先在数据管理中同步该币种")
        req_start_ms = int(datetime.combine(first, time.min, tzinfo=BJ).timestamp() * 1000)
        req_end_ms = int(datetime.combine(last, time.min, tzinfo=BJ).timestamp() * 1000)
        if req_start_ms < first_ms or req_end_ms > last_ms + 60_000:
            avail_start = datetime.fromtimestamp(first_ms / 1000, BJ).strftime("%Y-%m-%d")
            avail_end = datetime.fromtimestamp((last_ms + 60_000) / 1000, BJ).strftime("%Y-%m-%d")
            raise ValueError(
                f"{contract} 所选日期超出本地可用行情区间（可用：{avail_start} ~ {avail_end}），"
                "请调整日期或先在数据管理同步"
            )

    def run(self, values):
        if self._starting or self.busy:
            return
        try:
            inputs = self._validate_inputs(values)
            _, _, contract, first, last, _ = inputs
            self._validate_local_coverage(contract, first, last)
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
            source = "local"
            dataset = "本地行情"
            confirm_values = dict(values)
            confirm_values["contract"] = contract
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
                setting, slippage_rate=amounts["slip"], data_source=source,
                contract_spec=self._contract_spec(self._snapshot(), contract, fallback_tick=amounts["tick"]),
            )
            if started:
                self._data_source = source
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
        symbol = normalized_symbol(self._report.get("symbol"), rows[0].get("symbol"), default="BTCUSDT")
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出回测成交", f"cta-backtest-{symbol.lower()}-trades.csv", "CSV (*.csv)"
        )
        if not filename:
            return
        columns = ("symbol",) + (
            ("id", "orderid", "order_time", "time", "direction", "offset", "price", "volume") if raw else
            ("id", "entry_order_time", "entry", "exit", "direction", "entry_price", "exit_price", "duration", "quantity", "pnl")
        )
        try:
            with open(filename, "w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(columns)
                writer.writerows([row.get("symbol") or symbol, *(row.get(key) for key in columns[1:])] for row in rows)
        except OSError as error:
            self.bridge.message.emit(f"导出失败：{error}")
            return
        self.bridge.message.emit(f"已导出 {len(rows)} 笔{'成交' if raw else '平仓配对'}")
