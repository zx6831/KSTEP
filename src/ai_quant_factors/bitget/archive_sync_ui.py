"""Application-owned archive recovery and a small native status indicator."""
import os
import sys
from datetime import datetime, timedelta, timezone

from PySide6 import QtCore, QtWidgets

from .cache_sync import ArchiveSyncService, SyncStatus
from .database_sync import sync_archive_and_database


class ArchiveSyncController(QtCore.QObject):
    updated = QtCore.Signal(object)

    def __init__(self, main_engine, app, status_bar, *, sync=None):
        super().__init__(app)
        self.main_engine = main_engine
        self.last_status = SyncStatus("idle", "K 线自动补齐未启动")
        self.label = QtWidgets.QLabel(self.last_status.message)
        self.label.setObjectName("archiveSyncStatus")
        status_bar.addPermanentWidget(self.label)
        self.updated.connect(self._apply_status)
        self.service = None
        try:
            interval = int(os.getenv("BITGET_CANDLE_SYNC_INTERVAL", "60"))
            self.service = ArchiveSyncService(
                sync=sync or sync_archive_and_database, interval=interval, notify=self.updated.emit)
        except ValueError as exc:
            self._apply_status(SyncStatus("error", f"K 线自动补齐配置错误：{exc}"))
        app.aboutToQuit.connect(self.stop)

    def start(self):
        if self.service is not None:
            self.service.start()

    def request_sync(self):
        if self.service is not None:
            self.service.request_sync()
        else:
            self.updated.emit(self.last_status)

    def stop(self):
        if self.service is not None:
            self.service.stop()

    @QtCore.Slot(object)
    def _apply_status(self, status):
        self.last_status = status
        if status.state == "error":
            text = "K 线：配置错误" if self.service is None else "K 线：更新失败 · 等待重试"
            color = "#EB8794"
        elif status.state == "syncing":
            text = "K 线：检查 / 补齐中…"
            color = "#E5BB76"
        elif status.state == "success":
            symbols = list(status.report.by_symbol) or [status.report.symbol]
            summary = '、'.join(symbols) if len(symbols) <= 2 else f'{symbols[0]} 等 {len(symbols)} 个合约'
            failed = sum(item.get('status') == 'error' for item in status.report.by_symbol.values())
            text = f"{summary} K 线：补齐 {status.report.inserted} 根"
            if failed:
                text += f" · {failed} 个失败"
            color = "#62C4AD"
        else:
            text, color = status.message, "#A7B2C0"
        self.label.setText(text)
        self.label.setStyleSheet(f"color: {color}; padding: 0 8px;")
        tooltip = status.message
        if status.report is not None:
            tooltip = f'{status.report.symbol} · {tooltip}' if not status.report.by_symbol else tooltip
            tooltip += f'\n回测数据库本次写入：{status.report.database_bars} 根'
            zone = timezone(timedelta(hours=8))
            left = datetime.fromtimestamp(status.report.checked_start_ms / 1000, zone)
            right = datetime.fromtimestamp(status.report.end_ms / 1000, zone)
            tooltip += f"\n检查区间（UTC+8，右端不含）：{left:%Y-%m-%d %H:%M} 至 {right:%Y-%m-%d %H:%M}"
            for symbol, item in status.report.by_symbol.items():
                if item.get('status') == 'error':
                    tooltip += f"\n{symbol}：{item.get('error') or '同步失败'}"
                else:
                    tooltip += f"\n{symbol}：补齐 {item['inserted']} 根 · 回测写入 {item['database_bars']} 根"
        self.label.setToolTip(tooltip)
        if status.state in {"error", "success"}:
            backtesting=sys.modules.get('vnpy_ctastrategy.backtesting')
            clear=getattr(getattr(backtesting,'load_bar_data',None),'cache_clear',None)
            if clear:clear()
            self.main_engine.write_log(tooltip, "KLINE")


def install_archive_sync(main_engine, app, status_bar, *, sync=None):
    """Always bind before any chart, even when automatic chart opening is off."""
    existing = getattr(main_engine, "bitget_archive_sync", None)
    if existing is not None:
        return existing
    controller = ArchiveSyncController(main_engine, app, status_bar, sync=sync)
    main_engine.bitget_archive_sync = controller
    if os.getenv("BITGET_AUTO_SYNC_CANDLES", "1").strip().lower() in {"1", "true", "yes", "on"}:
        controller.start()
    return controller
