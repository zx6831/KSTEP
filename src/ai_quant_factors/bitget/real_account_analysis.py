"""Desktop analysis of observed Bitget UTA USDT equity and available fills."""

import sqlite3
import threading
import time
from datetime import datetime
from math import isfinite

from vnpy.trader.utility import get_file_path

from .account_ui import AccountAnalysisWidget, update_metrics
from .margin import optional_number
from .paper_ledger import account_time
from .real_equity_history import RealEquityHistory, unrealized_in_usdt

from .account_analysis_data import (
    INITIAL_REAL_CAPITAL,
    INITIAL_REAL_DATE,
    position_totals,
    real_snapshot_performance,
    recorded_performance as recorded_performance,
    remote_real_snapshot as remote_real_snapshot,
)


class CashFlowPoller:
    """Read UTA financial records on a worker thread; this worker only calls GET APIs."""

    def __init__(self, client):
        self.client = client
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.rows = []
        self.status = "PENDING"
        self.received_at = 0
        self.coverage_start_ms = None
        self.closed_positions = []
        self.position_history_status = "PENDING"
        self.position_history_coverage_start_ms = None
        self.thread = threading.Thread(target=self._run, name="real-account-cash-flows", daemon=True)
        self.thread.start()

    def _run(self):
        from .server.real_account import financial_record_rows, position_history_rows
        while not self.stop_event.is_set():
            now_ms = int(time.time() * 1000)
            with self.lock:
                coverage = self.coverage_start_ms
                existing = list(self.rows)
            lower = max(coverage or 0, now_ms - 30 * 24 * 60 * 60 * 1000) if coverage else now_ms - 90 * 24 * 60 * 60 * 1000
            try:
                updates = financial_record_rows(self.client, lower, now_ms)
                merged = {(row["category"], row["id"]): row for row in existing}
                merged.update({(row["category"], row["id"]): row for row in updates})
                with self.lock:
                    self.rows = sorted(merged.values(), key=lambda row: (int(row["ts"]), row["category"], row["id"]))
                    self.coverage_start_ms = coverage or now_ms - 90 * 24 * 60 * 60 * 1000
                    self.received_at = time.time()
                    self.status = "READY"
            except Exception:
                with self.lock:
                    self.status = "ERROR"
            try:
                closed = position_history_rows(self.client, now_ms - 90 * 24 * 60 * 60 * 1000, now_ms)
                with self.lock:
                    self.closed_positions = closed
                    self.position_history_status = "READY"
                    self.position_history_coverage_start_ms = now_ms - 90 * 24 * 60 * 60 * 1000
            except Exception:
                with self.lock:
                    self.position_history_status = "ERROR"
            if self.stop_event.wait(60):
                return

    def snapshot(self):
        with self.lock:
            return dict(cash_flows=list(self.rows), cash_flow_status=self.status,
                        cash_flow_received_at=self.received_at,
                        cash_flow_coverage_start_ms=self.coverage_start_ms,
                        closed_positions=list(self.closed_positions),
                        position_history_status=self.position_history_status,
                        position_history_coverage_start_ms=self.position_history_coverage_start_ms)

    def close(self):
        self.stop_event.set()


def show_real_analysis(windows, main, source, parent=None):
    identity = source().get("identity")
    if not identity:
        raise RuntimeError("正在等待实盘账户身份同步，请稍后重试")
    key = "real_account_analysis"
    widget = windows.get(key)
    if widget is None or widget.history.identity != identity:
        if widget is not None:
            widget.close()
            widget.deleteLater()
        widget = windows[key] = RealAccountAnalysisWidget(main, source, identity, parent)
        from PySide6 import QtCore
        widget.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True)
        widget.destroyed.connect(lambda *_, k=key, w=widget: windows.pop(k, None) if windows.get(k) is w else None)
    widget.show()
    widget.raise_()
    widget.activateWindow()


class RealAccountAnalysisWidget(AccountAnalysisWidget):
    environment = "REAL"

    def __init__(self, main, source, identity, parent=None):
        self.history = RealEquityHistory(identity, get_file_path("real-account-equity.sqlite"))
        self.source = source
        self._flow_poller = None
        self._real_summary = {}
        self._real_data = {"daily": {}, "fills": [], "initial_balance": INITIAL_REAL_CAPITAL,
                           "curve_baseline": {"date": INITIAL_REAL_DATE, "equity": INITIAL_REAL_CAPITAL}}
        self._baseline_detail = ""
        self._reconciling_notice = ""
        super().__init__(main, None, parent)
        self.period.setCurrentIndex(3)

    def read_account(self, *, poll=True):
        snapshot = self.source()
        if snapshot.get("identity") != self.history.identity:
            if self._flow_poller:
                self._flow_poller.close()
                self._flow_poller = None
            self._real_summary.clear()
            self._real_data = {"daily": {}, "fills": [], "initial_balance": INITIAL_REAL_CAPITAL}
            self._baseline_detail = ""
            self._reconciling_notice = ""
            notice = "原实盘账户不可用或账户已切换。请从当前实盘首页重新打开。"
            return self._real_data, self._real_summary, notice, notice

        local_financial_client = snapshot.pop("financial_client", None)
        if snapshot.get("fresh") and local_financial_client is not None and (
                self._flow_poller is None or self._flow_poller.client is not local_financial_client):
            if self._flow_poller:
                self._flow_poller.close()
            self._flow_poller = CashFlowPoller(local_financial_client)
        if self._flow_poller:
            snapshot.update(self._flow_poller.snapshot())

        if poll:
            fresh = snapshot.get("fresh")
            raw_fills = snapshot.get("fills")
            has_fills = fresh and isinstance(raw_fills, list)
            if fresh:
                update_metrics(self._real_summary, {
                    "equity": snapshot.get("equity"), "cash_balance": snapshot.get("cash_balance"),
                    "unrealized": unrealized_in_usdt(snapshot), **position_totals(snapshot.get("positions")),
                })
            if has_fills:
                fills = []
                for fill in raw_fills:
                    try:
                        stamp = account_time(datetime.fromisoformat(fill.get("time") or ""))
                    except (AttributeError, TypeError, ValueError):
                        continue
                    details = fill.get("fee_details")
                    fees = []
                    for fee in details if isinstance(details, list) else ():
                        if not isinstance(fee, dict):
                            continue
                        coin, cost = fee.get("coin"), fee.get("amount")
                        if isinstance(coin, str) and isinstance(cost, (int, float)) and isfinite(cost):
                            fees.append(f"{cost:.10g} {coin}")
                    fills.append(dict(time=stamp.isoformat(), symbol=fill.get("symbol"),
                                      direction="买" if fill.get("buy") else "卖",
                                      price=fill.get("price"), volume=fill.get("qty"),
                                      realized="开仓" if fill.get("opening") else fill.get("realized"),
                                      fee=" / ".join(fees) or None))
                self._real_data["fills"] = sorted(fills, key=lambda row: row["time"])
            try:
                daily = self.history.read(snapshot, record=self.isVisible())
            except sqlite3.Error:
                daily = dict(self._real_data["daily"])
            server_history = snapshot.get("server_equity_history")
            if isinstance(server_history, dict):
                for day, row in server_history.items():
                    if (isinstance(row, dict) and optional_number(row.get("equity")) is not None
                            and isinstance(row.get("sample_time"), str)
                            and row["sample_time"] > daily.get(day, {}).get("sample_time", "")):
                        daily[day] = row
            rows, summary, self._baseline_detail, effective_flow_status = real_snapshot_performance(daily, snapshot)
            reconciling = effective_flow_status == "RECONCILING"
            if (effective_flow_status != "READY"
                    or snapshot.get("trade_history_status") != "READY"):
                previous = self._real_data["daily"]
                for day, row in rows.items():
                    saved = previous.get(day, {})
                    if snapshot.get("trade_history_status") != "READY":
                        update_metrics(row, {key: saved.get(key) for key in (
                            "realized", "fees", "trades", "turnover", "funding_fee", "daily_settled_change",
                        ) if row.get(key) is None})
                    if effective_flow_status != "READY":
                        update_metrics(row, {key: saved.get(key) for key in (
                            "profit", "drawdown_equity", "nav", "cumulative_return_percent",
                            "external_cash_flow", "daily_account_pnl", "unrealized_change",
                        ) if row.get(key) is None})
            self._real_data["daily"] = rows
            self._real_data["initial_balance"] = INITIAL_REAL_CAPITAL
            self._reconciling_notice = "检测到现金变动，正在核对资金流水；暂沿用上次已核对的盈亏与收益率。" if reconciling else ""
            if not reconciling:
                update_metrics(self._real_summary, summary)
                if summary.get("pnl") is not None and summary.get("return_percent") is None:
                    self._real_summary["return_percent"] = None

        return self._real_data, self._real_summary, self._reconciling_notice, self._baseline_detail

    def closeEvent(self, event):
        if self._flow_poller:
            self._flow_poller.close()
            self._flow_poller = None
        super().closeEvent(event)
