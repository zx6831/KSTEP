"""A local-first layout around the original DataManager table/dialog methods."""
from contextlib import closing
from datetime import datetime,timezone,timedelta
from functools import partial
import json
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace

from PySide6 import QtCore,QtWidgets

from .bitget_local_sync import bootstrap_local,sync_latest
from .gateway import api_symbol
from .local_history import MINUTE, Cancelled, checked_stop
from . import market_storage

BJ=timezone(timedelta(hours=8))


def server_time(value):
    dt=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).astimezone(BJ)


from .cta_presentation import cta_tokens
from .secondary_theme import SecondaryHeader, accent, apply_secondary_style, identify, numeric_item
from .branding import window_title
from .secondary_visuals import CoverageRail


def _rgb(hex_color: str) -> str:
    from PySide6 import QtGui
    r, g, b = QtGui.QColor(hex_color).getRgb()[:3]
    return f"rgb({r},{g},{b})"


def data_workspace_stylesheet(palette: dict) -> str:
    """Align Data Management surfaces, typography, and controls with Home/CTA/Backtest."""
    t = cta_tokens(palette)
    c = {k: _rgb(v) for k, v in t.items() if k != "light"}
    a = _rgb(accent())
    return f"""
        QWidget#localDataWorkspace {{
            background:{c['canvas']};
            color:{c['text']};
        }}
        QWidget#localDataWorkspace QSplitter::handle:horizontal {{
            background:{c['stroke']};
            width:1px;
        }}
        QFrame#dataSidebar {{
            background:{c['panel']};
            border:0;
            border-right:1px solid {c['stroke']};
        }}
        QLabel[dataSidebarTitle="true"] {{
            font-size:13px;
            font-weight:600;
            color:{c['text']};
            background:transparent;
        }}
        QListView#dataSources, QListWidget#dataPeriods {{
            background:{c['panel']};
            border:0;
            outline:0;
            font-size:13px;
            color:{c['text2']};
        }}
        QListView#dataSources::item, QListWidget#dataPeriods::item {{
            min-height:36px;
            padding:0 12px;
            border-radius:6px;
            margin:2px 0;
        }}
        QListView#dataSources::item:hover, QListWidget#dataPeriods::item:hover {{
            background:{c['surface_hover']};
            color:{c['text']};
        }}
        QListView#dataSources::item:selected, QListWidget#dataPeriods::item:selected {{
            background:{c['card_hi']};
            color:{a};
            font-weight:600;
        }}
        QWidget#dataContent {{
            background:{c['canvas']};
        }}
        QLabel#dataStatus, QLabel[dataMuted="true"] {{
            color:{c['muted']};
            font-size:12px;
            background:transparent;
        }}
        QLabel#dataCoverageRange {{
            color:{c['text2']};
            font-size:12px;
            font-weight:600;
            background:transparent;
        }}
        QFrame#dataInventoryCard, QFrame#dataTabsCard {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:8px;
        }}
        QWidget#localDataWorkspace QPushButton {{
            min-height:30px;
            padding:0 14px;
            border-radius:6px;
            font-size:12px;
            font-weight:600;
            background:{c['panel']};
            border:1px solid {c['stroke']};
            color:{c['text2']};
        }}
        QWidget#localDataWorkspace QPushButton:hover {{
            background:{c['surface_hover']};
            border-color:{c['stroke_strong']};
            color:{c['text']};
        }}
        QWidget#localDataWorkspace QPushButton:disabled {{
            color:{c['subtle']};
            background:{c['surface_soft']};
            border-color:{c['stroke_soft']};
        }}
        QWidget#localDataWorkspace QPushButton[secondaryRole="primary"]:enabled {{
            background:{c['accent']};
            border:1px solid {c['accent']};
            color:{c['accent_ink']};
        }}
        QWidget#localDataWorkspace QPushButton[secondaryRole="primary"]:enabled:hover {{
            background:{c['accent_hover']};
            border-color:{c['accent_hover']};
            color:{c['accent_ink']};
        }}
        QWidget#localDataWorkspace QPushButton[dataRowBtn="true"] {{
            min-height:26px;
            max-height:26px;
            padding:0 10px;
            border-radius:6px;
            font-size:12px;
            font-weight:500;
        }}
        QWidget#localDataWorkspace QPushButton#dataInventoryActions {{
            min-width:28px;
            max-width:28px;
            min-height:26px;
            max-height:26px;
            padding:0;
        }}
        QWidget#localDataWorkspace QPushButton#dataInventoryActions::menu-indicator {{
            image:none;
            width:0;
        }}
        QTreeWidget#dataInventory {{
            background:{c['panel']};
            alternate-background-color:{c['surface_soft']};
            border:0;
            outline:0;
            color:{c['text']};
            font-size:12px;
        }}
        QTreeWidget#dataInventory::item {{
            min-height:40px;
            padding:0 8px;
            border-bottom:1px solid {c['stroke_soft']};
        }}
        QTreeWidget#dataInventory::item:hover {{
            background:{c['table_hover']};
        }}
        QTreeWidget#dataInventory::item:selected {{
            background:{c['selected_row']};
            color:{c['text']};
        }}
        QTableWidget#dataCandles {{
            background:{c['panel']};
            alternate-background-color:{c['surface_soft']};
            border:0;
            color:{c['text']};
            gridline-color:{c['stroke_soft']};
            selection-background-color:{c['selected_row']};
            selection-color:{c['text']};
            font-size:12px;
        }}
        QTableWidget#dataCandles::item {{
            padding:4px 12px;
            border-bottom:1px solid {c['stroke_soft']};
        }}
        QTableWidget#dataCandles::item:hover {{
            background:{c['table_hover']};
        }}
        QWidget#localDataWorkspace QHeaderView::section {{
            background:{c['table_head']};
            color:{c['muted']};
            font-size:12px;
            font-weight:600;
            border:0;
            border-bottom:1px solid {c['stroke_soft']};
            padding:8px 12px;
        }}
        QTabWidget#dataTabs::pane {{
            border:0;
            border-top:1px solid {c['stroke_soft']};
            background:{c['panel']};
            border-bottom-left-radius:8px;
            border-bottom-right-radius:8px;
        }}
        QTabWidget#dataTabs QTabBar {{
            background:transparent;
            qproperty-expanding:false;
        }}
        QTabWidget#dataTabs QTabBar::tab {{
            padding:12px 16px;
            font-size:13px;
            font-weight:500;
            color:{c['muted']};
            border:0;
            border-bottom:2px solid transparent;
            background:transparent;
        }}
        QTabWidget#dataTabs QTabBar::tab:hover {{
            color:{c['text']};
        }}
        QTabWidget#dataTabs QTabBar::tab:selected {{
            color:{c['text']};
            font-weight:600;
            border-bottom:2px solid {a};
        }}
        QPlainTextEdit#dataSyncLogs {{
            background:{c['panel']};
            color:{c['text2']};
            border:0;
            padding:12px 16px;
            font-family:Consolas,'Microsoft YaHei UI',monospace;
            font-size:12px;
        }}
        QProgressBar#dataSyncProgress {{
            background:{c['surface']};
            border:1px solid {c['stroke']};
            border-radius:6px;
            min-height:24px;
            color:{c['text']};
            font-size:12px;
            text-align:center;
        }}
        QProgressBar#dataSyncProgress::chunk {{
            background:{c['accent']};
            border-radius:5px;
        }}
        QWidget#localDataWorkspace QMenu {{
            background:{c['panel']};
            border:1px solid {c['stroke']};
            border-radius:8px;
            padding:4px;
            color:{c['text']};
        }}
        QWidget#localDataWorkspace QMenu::item {{
            padding:8px 16px;
            border-radius:4px;
            font-size:12px;
        }}
        QWidget#localDataWorkspace QMenu::item:selected {{
            background:{c['surface_hover']};
            color:{c['text']};
        }}
    """


class DataWorkspace(QtCore.QObject):
    finished=QtCore.Signal(int,object,object)
    message=QtCore.Signal(str)
    progressed=QtCore.Signal(dict)
    sync_finished=QtCore.Signal(object, object)
    catalog_updated=QtCore.Signal(object)
    inventory_updated=QtCore.Signal(object)
    context_changed=QtCore.Signal()

    def __init__(self,widget,session=None,main_engine=None):
        super().__init__(widget)
        self.w=widget;self.session=session;self.backend=widget.engine.backtester
        self.main_engine=main_engine
        self._symbol='BTCUSDT'
        self._favorites = []
        self._loading=False;self.syncing=False;self.generation=0;self.stop=threading.Event();self.rows=[];self.pending_refresh=False
        self._refresh_stop = threading.Event()
        self._source_cache={}
        self._request_view = None
        self._sync_symbols = []
        self.sync_progress = None
        self._sync_results = {}
        self._sync_summary = None
        self._inventory_at = float('-inf')
        self._inventory = {}
        self._inventory_loading = False
        self._inventory_needs_async = False
        self._file_summaries = {}
        self._catalog = {}
        self._symbol_catalog_key = None
        self._symbol_catalog = []
        self._server_rows = []
        self._exchange_symbols = []
        self._catalog_checked_at = float('-inf')
        self._catalog_loading = False
        queued = QtCore.Qt.ConnectionType.QueuedConnection
        self.finished.connect(self._finished, queued)
        self.message.connect(self._message, queued)
        self.progressed.connect(self._progress, queued)
        self.sync_finished.connect(self._finish_sync, queued)
        self.catalog_updated.connect(self._finish_catalog, queued)
        self.inventory_updated.connect(self._finish_inventory, queued)
        widget.setProperty('localResearch',True);widget.setObjectName('localDataWorkspace')
        widget.setWindowTitle(window_title('数据管理'));widget.resize(1400,900)
        widget.engine.view_cache=self.backend.server_cache
        for name in ('show_data','output_data','delete_data'):
            method=getattr(widget,name)
            def guarded(*args,method=method,**kwargs):
                if self.mode==2:self._message('服务器概况只读，不提供明细下载、导出或删除');return
                return method(*args,**kwargs)
            setattr(widget,name,guarded)
        self._layout()
        widget.refresh_tree=self.refresh
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.shutdown)
        QtCore.QTimer.singleShot(0, self._initial_refresh)

    def _initial_refresh(self):
        if self._request_view is None and not getattr(self, 'last_result', None):
            self.refresh()

    def shutdown(self):
        self.stop.set()
        self._refresh_stop.set()

    @property
    def busy(self):
        return self._loading or self.syncing

    @busy.setter
    def busy(self, value):
        flag = bool(value)
        self._loading = flag
        if not flag:
            self.syncing = False

    @property
    def mode(self):return self.source.currentData()

    @property
    def symbol(self):return self._symbol

    @staticmethod
    def _safe_api_symbol(value):
        text = str(value or '').strip().upper()
        if not text:
            return ''
        if '.' in text and not text.endswith('.GLOBAL'):
            return ''
        try:
            clean = api_symbol(text.removesuffix('.GLOBAL'))
            return clean if clean.isascii() else ''
        except ValueError:
            return ''

    def _symbols(self, items):
        values = (self._safe_api_symbol(item.get('symbol') if isinstance(item, dict) else item) for item in items)
        return list(dict.fromkeys(value for value in values if value))

    def _server_symbols(self):
        snapshot = getattr(self.session, 'snapshot', {}) or {}
        database = (snapshot.get('data_overview') or {}).get('database', [])
        return self._symbols([*(snapshot.get('symbols') or []), *(database or []), *self._server_rows])

    def catalog_symbols(self):
        return [{'symbol': symbol, 'favorite': symbol in self._favorites}
                for symbol in self._symbols([*self._favorites, *self._server_symbols(), *self._exchange_symbols,
                                             *self.available_symbols()])]

    def refresh_catalog(self):
        if self._catalog_loading or time.monotonic() - self._catalog_checked_at < 300:
            return
        self._catalog_loading = True

        def work():
            from .history import CATEGORY, PublicMarket

            try:
                market = PublicMarket()
                try:
                    rows = market.get('/api/v3/market/instruments', {'category': CATEGORY})
                finally:
                    market.close()
            except Exception as exc:
                rows = exc
            try:
                self.catalog_updated.emit(rows)
            except RuntimeError:
                pass

        threading.Thread(target=work, name='bitget-symbol-catalog', daemon=True).start()

    @QtCore.Slot(object)
    def _finish_catalog(self, rows):
        self._catalog_loading = False
        if isinstance(rows, Exception):
            self._message(f'无法读取 Bitget 合约目录：{rows}')
        else:
            self._exchange_symbols = self._symbols(
                row for row in rows if isinstance(row, dict) and row.get('status') != 'offline')
            self._catalog_checked_at = time.monotonic()
        self.context_changed.emit()

    def _local_symbols(self):
        get_symbols = getattr(self.w.engine, 'all_local_symbols', None)
        if get_symbols is None or getattr(self.backend, 'root', None) is None:
            return self._symbols((self.backend.server_cache.symbol,))
        return get_symbols()

    def available_symbols(self):
        self.datasets_overview()
        extra = self._symbols([*self._inventory, *self._favorites, self._symbol, *self._server_symbols()])
        key = (self._inventory_at, tuple(extra))
        if key != self._symbol_catalog_key:
            self._symbol_catalog = market_storage.discover_all_symbols(
                research_root=getattr(self.backend, 'root', None), extra_symbols=extra)
            self._symbol_catalog_key = key
        return list(self._symbol_catalog)

    def set_favorite_symbols(self, favs):
        self._favorites = self._symbols(favs or ())
        self.context_changed.emit()

    def set_initial_symbol(self, symbol):
        self.select_symbol(symbol)

    def sync_homepage_symbol(self, symbol):
        self.select_symbol(symbol)

    def _active_cache(self, *, symbol=None):
        symbol = symbol or self._symbol
        if hasattr(self.backend, 'get_cache'):
            return self.backend.get_cache(symbol, personal=False)
        return self.backend.server_cache

    def _dataset_file_overview(self, path, catalog=None, *, allow_slow_open=True, cache_store=None):
        path = Path(path).resolve()
        version = market_storage.file_version(path)
        if version[0] is None:
            return None
        store = self._file_summaries if cache_store is None else cache_store
        saved = store.get(path)
        if saved and saved[0] == version:
            return saved[1]
        size_bytes = sum(part[0] for part in version if part is not None)
        try:
            registered = bool(catalog and json.loads(catalog['revision']) == version)
            if registered:
                first, last, count = (catalog[key] for key in ('first_ms', 'last_ms', 'row_count'))
                gaps = max(0, (last - first) // MINUTE + 1 - count) if count else 0
                value = dict(first_ms=first, last_ms=last, count_1m=count, gap_count=gaps,
                             size_bytes=size_bytes, suppressed=False)
                store[path] = (version, value)
                return value
            if not allow_slow_open and size_bytes > 1024 * 1024:
                self._inventory_needs_async = True
                if saved:
                    return saved[1]
                if catalog and catalog.get('row_count'):
                    first, last, count = (catalog[key] for key in ('first_ms', 'last_ms', 'row_count'))
                    gaps = max(0, (last - first) // MINUTE + 1 - count) if count else 0
                    return dict(first_ms=first, last_ms=last, count_1m=count, gap_count=gaps,
                                size_bytes=size_bytes, suppressed=False)
                return None
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.1)) as db:
                first, last, count = db.execute(
                    'SELECT (SELECT min(timestamp_ms) FROM candles), (SELECT max(timestamp_ms) FROM candles),'
                    ' (SELECT count(*) FROM candles)').fetchone()
                gaps = max(0, (last - first) // MINUTE + 1 - count) if count else 0
                suppressed = not count and not catalog and db.execute(
                    "SELECT 1 FROM metadata WHERE key='skip_public_seed'").fetchone() is not None
        except (sqlite3.Error, OSError, ValueError):
            return saved[1] if saved else None
        value = dict(first_ms=first, last_ms=last, count_1m=count, gap_count=gaps,
                     size_bytes=size_bytes, suppressed=suppressed)
        store[path] = (version, value)
        return value

    def _dataset_summary(self, symbol, *, allow_slow_open=True, catalog_map=None, cache_store=None):
        root = getattr(self.backend, 'root', None)
        if root is None:
            public = self.backend.server_cache
            local_path = public.path if public.symbol == symbol else None
        else:
            folder = Path(root) if symbol == 'BTCUSDT' else Path(root) / 'symbols' / symbol
            local_path = folder / 'history.sqlite'
        local = self._dataset_file_overview(
            local_path, allow_slow_open=allow_slow_open, cache_store=cache_store) if local_path else None
        catalog = (self._catalog if catalog_map is None else catalog_map).get(symbol)
        if not local or not (local['count_1m'] or local['suppressed']):
            shared = market_storage.data_root()
            archive = (shared / catalog['path']).resolve() if catalog else market_storage.resolve_archive_path(symbol)
            if not catalog or archive.is_relative_to(shared.resolve()):
                local = self._dataset_file_overview(
                    archive, catalog, allow_slow_open=allow_slow_open, cache_store=cache_store) or local
            if not local or not local['count_1m']:
                local = self._dataset_file_overview(
                    market_storage.local_sync_archive(symbol),
                    allow_slow_open=allow_slow_open, cache_store=cache_store) or local
        has_local = bool(local and local['count_1m'])
        stats = local if has_local else None
        return dict(symbol=symbol, has_local=has_local,
                    **({key: value for key, value in stats.items() if key != 'suppressed'} if stats else
                       dict(first_ms=None, last_ms=None, count_1m=0, gap_count=0, size_bytes=0)))

    def _schedule_inventory_scan(self):
        if self._inventory_loading:
            return
        self._inventory_loading = True
        local_symbols = list(self._local_symbols())
        research_root = getattr(self.backend, 'root', None)
        cached_files = dict(self._file_summaries)

        def work():
            try:
                catalog_map = {row['symbol']: row for row in market_storage.list_datasets()}
                symbols = market_storage.discover_all_symbols(
                    research_root=research_root, extra_symbols=local_symbols)
                inventory = {}
                for symbol in symbols:
                    if self.stop.is_set():
                        return
                    row = self._dataset_summary(
                        symbol, allow_slow_open=True, catalog_map=catalog_map, cache_store=cached_files)
                    if row['has_local'] or row['symbol'] in catalog_map:
                        inventory[row['symbol']] = row
                payload = (catalog_map, cached_files, inventory)
            except Exception:
                payload = None
            try:
                self.inventory_updated.emit(payload)
            except RuntimeError:
                pass

        threading.Thread(target=work, name='local-data-inventory', daemon=True).start()

    @QtCore.Slot(object)
    def _finish_inventory(self, payload):
        self._inventory_loading = False
        if payload is None:
            return
        catalog_map, cached_files, inventory = payload
        self._catalog = catalog_map
        self._file_summaries.update(cached_files)
        self._inventory = inventory
        self._inventory_at = time.monotonic()
        self._inventory_needs_async = False
        self.context_changed.emit()

    def datasets_overview(self):
        now = time.monotonic()
        if now - self._inventory_at >= 5:
            self._inventory_needs_async = False
            self._catalog = {row['symbol']: row for row in market_storage.list_datasets()}
            symbols = market_storage.discover_all_symbols(
                research_root=getattr(self.backend, 'root', None), extra_symbols=self._local_symbols())
            inventory = (self._dataset_summary(symbol, allow_slow_open=False) for symbol in symbols)
            self._inventory = {row['symbol']: row for row in inventory
                               if row['has_local'] or row['symbol'] in self._catalog}
            self._inventory_at = now
            if self._inventory_needs_async:
                self._schedule_inventory_scan()
        symbols = self._symbols([*self._inventory, *self._favorites, self._symbol, *self._sync_symbols, *self._sync_results])
        rows = []
        for symbol in symbols:
            row = self._inventory.get(symbol) or self._dataset_summary(symbol, allow_slow_open=False)
            syncing = self.syncing and self.sync_progress['symbol'] == symbol
            result = self._sync_results.get(symbol, {})
            if syncing:
                status = 'syncing'
            elif self.syncing and symbol in self._sync_symbols and not result:
                status = 'queued'
            elif result.get('status') in ('error', 'cancelled'):
                status = result['status']
            elif row['has_local']:
                status = 'gaps' if row['gap_count'] else 'ready'
            else:
                status = 'empty'
            rows.append(dict(row, syncing=syncing, status=status, error=result.get('error')))
        if self._inventory_needs_async:
            self._schedule_inventory_scan()
        return rows

    def select_symbol(self, symbol):
        clean = self._safe_api_symbol(symbol)
        if not clean:
            return
        changed = clean != self._symbol
        if hasattr(self.backend, 'select_symbol') and (changed or getattr(self.backend, 'symbol', clean) != clean):
            try:
                self.backend.select_symbol(clean)
            except RuntimeError as exc:
                task = getattr(self.backend, 'thread', None)
                if not task or not task.is_alive():
                    self._message(str(exc))
                    return
                # A running backtest retains its frozen context. The Data view uses get_cache directly.
        if not changed:
            return
        self._symbol = clean
        self._select(self.source.currentIndex())
        self.context_changed.emit()

    def _layout(self):
        w=self.w;root=w.layout()
        def remove(layout):
            while layout.count():
                item=layout.takeAt(0)
                if item.layout():remove(item.layout())
                elif item.widget() and item.widget() not in (w.tree,w.table):item.widget().hide();item.widget().deleteLater()
        remove(root)
        root.setContentsMargins(0,0,0,0)
        root.setSpacing(0)
        apply_secondary_style(w, extra=data_workspace_stylesheet)
        root.addWidget(SecondaryHeader(self.main_engine, 'data'))
        body = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        root.addWidget(body, 1)
        sidebar = identify(QtWidgets.QFrame(), 'dataSidebar', '数据筛选侧栏')
        sidebar.setProperty('secondarySidebar', True)
        sidebar.setMinimumWidth(240)
        sidebar.setMaximumWidth(280)
        controls = QtWidgets.QVBoxLayout(sidebar)
        controls.setContentsMargins(16,20,16,16)
        controls.setSpacing(8)
        ds_title = QtWidgets.QLabel('数据集')
        ds_title.setProperty('dataSidebarTitle', True)
        controls.addWidget(ds_title)
        self.source = QtWidgets.QComboBox(sidebar)
        self.source.hide()
        self.source.addItem('本地公共行情',0)
        self.source.addItem('服务器概况（只读）',2)
        self.source.currentIndexChanged.connect(self._select)
        self.sources = identify(QtWidgets.QListView(), 'dataSources', '行情数据来源')
        self.sources.setModel(self.source.model())
        self.sources.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sources.setUniformItemSizes(True)
        self.sources.setFixedHeight(124)
        self.sources.selectionModel().currentChanged.connect(
            lambda index, _: self.source.setCurrentIndex(index.row()) if index.isValid() else None
        )
        self._show_source()
        controls.addWidget(self.sources)
        controls.addSpacing(16)
        period_title = QtWidgets.QLabel('可用周期')
        period_title.setProperty('dataSidebarTitle', True)
        controls.addWidget(period_title)
        self.periods = identify(QtWidgets.QListWidget(), 'dataPeriods', '可用周期')
        self.periods.currentRowChanged.connect(self._choose_period)
        controls.addWidget(self.periods,1)
        body.addWidget(sidebar)
        content = identify(QtWidgets.QWidget(), 'dataContent')
        main = QtWidgets.QVBoxLayout(content)
        main.setContentsMargins(24,20,24,20)
        main.setSpacing(12)
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(8)
        title = QtWidgets.QLabel('数据覆盖情况')
        title.setProperty('secondaryHeading', True)
        head.addWidget(title)
        head.addStretch()
        self.refresh_button = identify(QtWidgets.QPushButton('刷新本地'),'refreshLocal')
        self.refresh_button.clicked.connect(self.refresh)
        self.sync_button = identify(QtWidgets.QPushButton('同步最新'),'syncLatest','同步最新K线')
        self.sync_button.setProperty('secondaryRole','primary')
        self.sync_button.clicked.connect(self.sync)
        for button in (self.refresh_button,self.sync_button):
            head.addWidget(button)
        main.addLayout(head)
        self.status = identify(QtWidgets.QLabel('正在读取本地行情…'),'dataStatus','数据状态')
        self.status.setProperty('secondaryMuted', True)
        self.status.setWordWrap(True)
        main.addWidget(self.status)
        self.count = QtWidgets.QLabel('—',w)
        self.count.caption = QtWidgets.QLabel('',w)
        self.coverage = QtWidgets.QLabel('—',w)
        self.latest = QtWidgets.QLabel('—',w)
        for metric in (self.count,self.count.caption,self.coverage,self.latest):
            metric.hide()
        inventory_card = identify(QtWidgets.QFrame(), 'dataInventoryCard')
        inventory_box = QtWidgets.QVBoxLayout(inventory_card)
        inventory_box.setContentsMargins(0, 0, 0, 12)
        inventory_box.setSpacing(10)
        w.tree.setObjectName('dataInventory');w.tree.setColumnCount(6)
        w.tree.setHeaderLabels(['合约','周期','K线数量','起始时间（北京时间）','最新K线（北京时间）','操作'])
        w.tree.setRootIsDecorated(False);w.tree.setAlternatingRowColors(True);w.tree.setMinimumHeight(116);w.tree.setMaximumHeight(140)
        w.tree.header().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        w.tree.header().setStretchLastSection(False)
        for column in (3, 4):
            w.tree.header().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.Stretch)
        w.tree.header().setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Fixed)
        w.tree.header().resizeSection(5, 200)
        w.tree.currentItemChanged.connect(self._preview_period)
        inventory_box.addWidget(w.tree)
        coverage_wrap = QtWidgets.QVBoxLayout()
        coverage_wrap.setContentsMargins(16, 0, 16, 0)
        coverage_wrap.setSpacing(6)
        self.coverage_range = identify(QtWidgets.QLabel(), 'dataCoverageRange', '数据覆盖范围')
        self.coverage_range.setWordWrap(True)
        coverage_wrap.addWidget(self.coverage_range)
        self.coverage_bar = identify(CoverageRail(), 'dataCoverageTimeline', '分钟线覆盖时间轴')
        self.coverage_bar.hide()
        coverage_wrap.addWidget(self.coverage_bar)
        inventory_box.addLayout(coverage_wrap)
        main.addWidget(inventory_card)
        tabs_card = identify(QtWidgets.QFrame(), 'dataTabsCard')
        tabs_box = QtWidgets.QVBoxLayout(tabs_card)
        tabs_box.setContentsMargins(0, 0, 0, 0)
        tabs_box.setSpacing(0)
        self.tabs=identify(QtWidgets.QTabWidget(), 'dataTabs')
        self.tabs.setDocumentMode(True)
        preview=QtWidgets.QWidget();layout=QtWidgets.QVBoxLayout(preview);layout.setContentsMargins(0,12,0,0);layout.setSpacing(8)
        preview_head = QtWidgets.QHBoxLayout()
        preview_head.setContentsMargins(16, 0, 16, 0)
        self.preview_label=QtWidgets.QLabel('本地K线预览');self.preview_label.setProperty('dataMuted',True)
        preview_head.addWidget(self.preview_label)
        layout.addLayout(preview_head)
        w.table.setAlternatingRowColors(True);layout.addWidget(w.table)
        w.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        w.table.setShowGrid(False)
        w.table.hideColumn(7)  # This archive contains OHLCV and turnover, not open interest.
        from .loading_skeleton import LoadingSkeleton

        self.inventory_loading = LoadingSkeleton("table", w.tree.viewport())
        self.preview_loading = LoadingSkeleton("table", w.table.viewport())
        self.tabs.addTab(preview,'K线预览')
        self.logs=identify(QtWidgets.QPlainTextEdit(), 'dataSyncLogs');self.logs.setReadOnly(True);self.logs.document().setMaximumBlockCount(2000)
        self.tabs.addTab(self.logs,'同步记录')
        tabs_box.addWidget(self.tabs, 1)
        main.addWidget(tabs_card, 1)
        footer=QtWidgets.QHBoxLayout();footer.setSpacing(8)
        self.progress=identify(QtWidgets.QProgressBar(), 'dataSyncProgress');self.progress.setRange(0,100);self.progress.setValue(0);self.progress.setFormat('就绪')
        self.cancel_button=QtWidgets.QPushButton('取消同步');self.cancel_button.setEnabled(False);self.cancel_button.clicked.connect(self.cancel)
        footer.addWidget(self.progress,1)
        footer.addWidget(self.cancel_button);main.addLayout(footer)
        self.progress.hide()
        self.cancel_button.hide()
        body.addWidget(content)
        body.setStretchFactor(0,0)
        body.setStretchFactor(1,1)
        body.setSizes([248,1040])
        identify(w.table, 'dataCandles', 'K线明细')

    @QtCore.Slot(str)
    def _message(self,text):
        self.logs.appendPlainText(datetime.now().strftime('%H:%M:%S')+'  '+text);self.status.setText(text)

    @QtCore.Slot(dict)
    def _progress(self,item):
        if not self.syncing:
            return
        self.sync_progress = item
        self._sync_results.update(item['results'])
        self.progress.show()
        self.progress.setRange(0,100);self.progress.setValue(item['percent'])
        self.progress.setFormat(
            f"{item['index']}/{item['total']} · {item['symbol']} · {item['done']:,} / {item['total_bars']:,} 根 · %p%")

    def _show_source(self):
        with QtCore.QSignalBlocker(self.sources.selectionModel()):
            self.sources.setCurrentIndex(self.source.model().index(self.source.currentIndex(), 0))

    def _cache_key(self,mode, symbol):
        if mode==2:
            state=getattr(self.session,'snapshot',{}) or {}
            return (mode,symbol,state.get('server_id'),state.get('engine_epoch'),state.get('account_id'),state.get('paper_epoch'))
        cache=self._active_cache(symbol=symbol)
        return (mode,symbol,str(cache.path),cache.version())

    def _update_controls(self):
        self.source.setEnabled(not self._loading or self.syncing)
        self.sources.setEnabled(self.source.isEnabled())
        self.refresh_button.setEnabled(not self._loading)
        self.sync_button.setEnabled(self.mode == 0 and not self.syncing)

    def _select(self,index):
        self._show_source()
        index=self.source.itemData(index)
        if index is None:
            return
        self.w.table.setVisible(index!=2)
        self.tabs.setTabText(0,'概况说明' if index==2 else 'K线预览')
        self.preview_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter if index==2 else QtCore.Qt.AlignmentFlag.AlignLeft)
        self.refresh_button.setText('刷新服务器概况' if index==2 else '刷新本地')
        self._update_controls()
        if index<2:
            self.w.engine.view_cache=self._active_cache()
        view = (index, self._symbol)
        cached = self._source_cache.get(view)
        if cached and cached['key'] == self._cache_key(*view):
            self.pending_refresh = False
            self.last_result = cached['value']
            self._render(self.last_result)
            self._message(cached['status'] + ' · 已加载缓存，点击刷新可更新')
            return
        self.last_result={};self.rows=[]
        self.count.setText('—');self.coverage.setText('—');self.latest.setText('—')
        self.count.caption.setText('服务器分钟线' if index==2 else '本地分钟线')
        self.w.tree.clear();self.w.table.setRowCount(0)
        self.periods.clear()
        self.coverage_range.hide()
        self.coverage_bar.hide()
        self.preview_label.setText('服务器概况只显示统计，不下载K线明细。' if index==2 else '本地 K 线预览')
        self.refresh()

    def select_source(self, mode):
        if mode not in (0, 2):
            return
        index = self.source.findData(mode)
        if index >= 0:
            self.source.setCurrentIndex(index)

    def _run(self,work,view):
        self._loading=True;self._refresh_stop.clear();self.generation+=1;generation=self.generation
        self._request_view = view
        self._update_controls()
        visible = self.w.isVisible()
        loading_inventory = visible and not self.w.tree.topLevelItemCount()
        loading_preview = visible and not self.w.table.rowCount() and self.mode != 2
        self.inventory_loading.set_loading(loading_inventory)
        self.preview_loading.set_loading(loading_preview)
        self.status.setVisible(not (loading_inventory or loading_preview))
        def run():
            value=error=None
            try:value=work()
            except Exception as exc:error=exc
            try:self.finished.emit(generation,value,error)
            except RuntimeError:pass
        threading.Thread(target=run,name='local-data-workspace',daemon=True).start()

    def _local(self,cache):
        version=cache.version()
        overviews=self.w.engine.get_bar_overview(cache=cache)
        first,last,count=cache.overview()
        gaps=max(0,(last-first)//MINUTE+1-count) if count else 0
        gap_ranges=cache.missing(first,last+MINUTE) if gaps else []
        with cache.db() as db:
            preview=db.execute('SELECT * FROM candles ORDER BY timestamp_ms DESC LIMIT 240').fetchall()
            hourly = []
            hour = next((row for row in overviews if row.interval.value == '1h'), None)
            if hour is not None:
                start = int(hour.end.timestamp() * 1000) - 239 * 3600000
                rows = db.execute('SELECT * FROM candles WHERE timestamp_ms>=? ORDER BY timestamp_ms', (start,)).fetchall()
                for index in range(0, len(rows)):
                    seed = rows[index]
                    if seed[0] % 3600000 or index + 60 > len(rows):
                        continue
                    tail = rows[index + 59]
                    if tail[0] - seed[0] != 59 * MINUTE:
                        continue
                    group = rows[index:index + 60]
                    hourly.append((seed[0], seed[1], max(row[2] for row in group), min(row[3] for row in group),
                                   tail[4], sum(row[5] for row in group), sum(row[6] for row in group)))
        stable_version = version if version == cache.version() else None
        return dict(_version=stable_version,rows=overviews,first=first,last=last,count=count,gaps=gaps,gap_ranges=gap_ranges,preview=preview,
                    hourly=list(reversed(hourly)),server=False)

    def refresh(self):
        self._show_source()
        mode, sym = self.mode, self._symbol
        if self._loading:
            self.pending_refresh=True
            return
        self._message('正在读取服务器概况（仅统计，不下载历史K线）…' if mode==2 else '正在刷新本地数据…')
        if mode==2:
            key = self._cache_key(mode, sym)
            def work():
                if self.session is None:raise RuntimeError('服务器未连接；可切回本地数据继续使用')
                data=self.session.query('data.overview')
                database = data.get('database') or []
                rows=[SimpleNamespace(symbol=r['symbol'],interval=SimpleNamespace(value=r['interval']),count=r['count'],
                                      start=server_time(r['start']),end=server_time(r['end']))
                      for r in database if self._safe_api_symbol(r.get('symbol')) == sym]
                minute=next((r for r in rows if r.interval.value=='1m'),None)
                return dict(_cache_key=key,_server_rows=database,rows=rows,count=minute.count if minute else 0,first=int(minute.start.timestamp()*1000) if minute else None,
                            last=int(minute.end.timestamp()*1000) if minute else None,server=True,preview=[],gaps=None)
        else:
            cache=self._active_cache()
            self.w.engine.view_cache=cache
            seed = mode == 0 and sym not in self._sync_symbols
            def work():
                if seed:
                    bootstrap_local(cache,stop=self._refresh_stop,output=self.message.emit)
                value = self._local(cache)
                if value['_version'] is not None:
                    value['_cache_key'] = (mode, sym, str(cache.path), value['_version'])
                return value
        self._run(work, (mode, sym))

    def sync(self):
        if self.mode!=0:self._message('同步仅更新本地公共行情；服务器概况只读');return
        self.sync_batch([self._symbol])

    def add_symbol_sync(self, symbol, lookback_days=30):
        return self.sync_batch([symbol], lookback_days=lookback_days)

    def sync_batch(self, symbols, lookback_days=None):
        names = self._symbols(symbols)
        if not names or self.syncing or self._loading:
            return False
        if lookback_days is not None and (type(lookback_days) is not int or lookback_days <= 0):
            self._message('历史回补天数必须为正整数')
            return False
        self._sync_symbols = names
        for name in names:
            self._sync_results.pop(name, None)
        self.stop.clear()
        self.syncing = True
        self._update_controls()
        self.cancel_button.show()
        self.cancel_button.setEnabled(True)
        total = len(names)
        self._progress(dict(symbol=names[0], index=1, total=total, done=0, total_bars=0,
                            percent=0, symbol_percent=0, results={}))

        def work():
            results = {}
            cancelled = False
            for index, symbol in enumerate(names, 1):
                def progress(item):
                    percent = item['percent']
                    self.progressed.emit(dict(
                        symbol=symbol, index=index, total=total, done=item['done'], total_bars=item['total'],
                        percent=round(((index - 1) + percent / 100) / total * 100),
                        symbol_percent=percent, results=dict(results)))
                try:
                    checked_stop(self.stop)
                    progress(dict(done=0, total=0, percent=0))
                    cache = self._active_cache(symbol=symbol)
                    if cache.symbol != symbol:
                        raise ValueError('本地行情缓存与请求合约不匹配')
                    report = sync_latest(cache, stop=self.stop, lookback_days=lookback_days,
                                         output=lambda text: self.message.emit(f'{symbol} · {text}'), progress=progress)
                except Cancelled:
                    results[symbol] = dict(status='cancelled')
                    cancelled = True
                    break
                except Exception as exc:
                    results[symbol] = dict(status='error', error=str(exc))
                    self.message.emit(f'{symbol} 同步失败：{exc}')
                else:
                    results[symbol] = dict(report, status='ok')
            try:
                self.sync_finished.emit(results, cancelled)
            except RuntimeError:
                pass

        threading.Thread(target=work, name='local-data-sync', daemon=True).start()
        return True

    @QtCore.Slot(object, object)
    def _finish_sync(self, results, cancelled):
        names, self._sync_symbols = self._sync_symbols, []
        self.syncing = False
        self.sync_progress = None
        self._sync_results.update(results)
        self._inventory_at = float('-inf')
        for symbol in names:
            self._source_cache.pop((0, symbol), None)
        self.progress.hide()
        self.cancel_button.hide()
        self.cancel_button.setEnabled(False)
        self._update_controls()
        failures = [result for result in results.values() if result['status'] == 'error']
        if cancelled:
            summary = '同步已取消；已保存的批次保留。'
        elif len(names) == 1 and failures:
            summary = f"{names[0]} 同步失败：{failures[0]['error']}"
        else:
            added = sum(result.get('inserted', 0) for result in results.values())
            summary = f'同步完成：新增 {added:,} 根'
            if failures:
                summary += f' · {len(failures)} 个合约失败'
            else:
                summary += '，检查范围无缺口。数据来自Bitget公共行情。'
        self.progress.setValue(0 if cancelled else 100)
        self._message(summary)
        if self.mode == 0 and self._symbol in results:
            self._sync_summary = ((self.mode, self._symbol), summary)
            self.refresh()
        self.context_changed.emit()

    def cancel(self):
        self.stop.set();self.cancel_button.setEnabled(False);self._message('正在取消，已保存的K线会保留…')

    @QtCore.Slot(int, object, object)
    def _finished(self,generation,value,error):
        if generation!=self.generation:return
        self._loading=False
        self._update_controls()
        self.inventory_loading.set_loading(False)
        self.preview_loading.set_loading(False)
        self.status.show()
        view = self._request_view
        current = (self.mode, self._symbol)
        if value and value.get('server'):
            self._server_rows = value['_server_rows']
        if self.pending_refresh:
            self.pending_refresh=False;self.refresh();return
        if view != current:
            return
        sync_summary, self._sync_summary = self._sync_summary, None
        if error:
            self._message('操作失败：'+str(error))
            return
        self.last_result=value
        self._render(value)
        if sync_summary and sync_summary[0] == view:
            self.status.setText(sync_summary[1])
        elif value['server']:self._message('服务器概况已刷新 · '+datetime.now().strftime('%H:%M:%S')+'。时间已换算为北京时间；未下载任何历史K线。')
        elif value['count']:self._message('本地数据已刷新 · '+datetime.now().strftime('%H:%M:%S')+' · '+f"本地内部缺少 {value['gaps']:,} 根分钟线")
        else:self._message('本地暂无数据。点击“同步最新”获取最近行情。')
        key=value.get('_cache_key')
        if key is not None and key==self._cache_key(*view):
            self._source_cache[view]=dict(key=key,value=value,status=self.status.text())
        if not value['server']:
            existing = self._inventory.get(self._symbol) or {}
            cache = self._active_cache()
            version = market_storage.file_version(cache.path)
            size_bytes = sum(part[0] for part in version if part is not None)
            self._inventory[self._symbol] = dict(
                symbol=self._symbol,
                has_local=bool(value['count']),
                first_ms=value['first'],
                last_ms=value['last'],
                count_1m=int(value['count'] or 0),
                gap_count=int(value.get('gaps') or 0),
                size_bytes=size_bytes or int(existing.get('size_bytes') or 0),
            )


    def _render(self,value):
        self.rows=value['rows'];self.count.setText(f"{value['count']:,} 根")
        self.count.caption.setText('服务器分钟线' if value['server'] else '本地分钟线')
        fmt=lambda ms:datetime.fromtimestamp(ms/1000,BJ).strftime('%Y-%m-%d %H:%M') if ms is not None else '—'
        self.coverage.setText((fmt(value['first'])+' 起') if value['count'] else '等待本地数据')
        self.latest.setText(fmt(value['last']))
        previous = self.w.tree.currentItem()
        selected_period = previous.text(1) if previous else '1m'
        self.w.tree.clear()
        self.periods.clear()
        for index,row in enumerate(self.rows):
            sym_label = self._safe_api_symbol(row.symbol) or self._symbol
            item=QtWidgets.QTreeWidgetItem([sym_label,row.interval.value,f'{row.count:,}',row.start.strftime('%Y-%m-%d %H:%M'),row.end.strftime('%Y-%m-%d %H:%M'),''])
            item.setData(0,QtCore.Qt.ItemDataRole.UserRole,index)
            item.setTextAlignment(2,QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            self.w.tree.addTopLevelItem(item)
            self.periods.addItem(row.interval.value)
            if not value['server']:
                actions=QtWidgets.QWidget();line=QtWidgets.QHBoxLayout(actions);line.setContentsMargins(6,4,6,4);line.setSpacing(6)
                for title,method in [('查看',self.w.show_data),('导出',self.w.output_data)]:
                    button=QtWidgets.QPushButton(title)
                    button.setProperty('dataRowBtn', True)
                    button.setFixedWidth(56)
                    from vnpy.trader.constant import Exchange
                    button.clicked.connect(partial(method,row.symbol,Exchange.GLOBAL,row.interval,row.start,row.end))
                    line.addWidget(button)
                if row.interval.value == '1m':
                    more = identify(QtWidgets.QPushButton('⋯'), 'dataInventoryActions', '分钟线操作')
                    more.setProperty('dataRowBtn', True)
                    menu = QtWidgets.QMenu(more)
                    menu.addAction('删除全部分钟线（含派生小时线）',
                                   partial(self._delete_minutes, row))
                    more.setMenu(menu)
                    line.addWidget(more)
                line.addStretch()
                self.w.tree.setItemWidget(item,5,actions)
        gaps = value.get('gaps')
        coverage_range = f"日期覆盖    {fmt(value['first'])}  —  {fmt(value['last'])}"
        if gaps:
            coverage_range += f'    ·    橙色 缺少 {gaps:,} 根分钟线'
        self.coverage_range.setText(coverage_range)
        self.coverage_range.setVisible(bool(value['count']))
        self.coverage_bar.set_span(value['first'] if gaps is not None else None,
                                   value['last'], value.get('gap_ranges', []))
        self.coverage_bar.setAccessibleName('范围内存在缺口' if gaps else '分钟线完整覆盖')
        row_index = next((index for index,row in enumerate(self.rows)
                          if row.interval.value == selected_period), 0)
        self._choose_period(row_index)
        self._preview_period(self.w.tree.currentItem())

    def _delete_minutes(self, row):
        if self._safe_api_symbol(row.symbol) != self._symbol:
            return
        buttons = QtWidgets.QMessageBox.StandardButton
        if QtWidgets.QMessageBox.warning(
            self.w, '删除确认', f'清空 {self._symbol} 的全部分钟线和派生小时线？', buttons.Ok | buttons.Cancel,
            buttons.Cancel,
        ) == buttons.Ok:
            self.delete_symbol(row.symbol, 'local')

    def delete_symbol(self, symbol, scope='local'):
        name = self._safe_api_symbol(symbol)
        if not name or scope != 'local':
            self._message('无效的合约或数据来源')
            return 0
        if name in self._sync_symbols or self._loading and self._request_view == (0, name):
            self._message(f'{name} 正在更新，操作完成后可删除')
            return 0
        cache = self._active_cache(symbol=name)
        if cache.symbol != name:
            return 0
        try:
            deleted = cache.delete('1m', suppress_seed=True)
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            self._message(f'{name} 删除失败：{exc}')
            return 0
        self._sync_results.pop(name, None)
        self._inventory_at = float('-inf')
        self._source_cache.pop((0, name), None)
        self._message(f'{name} 已删除 {deleted:,} 根分钟线')
        if (self.mode, self._symbol) == (0, name):
            self.last_result = {}
            self.rows = []
            self.w.tree.clear()
            self.refresh()
        self.context_changed.emit()
        return deleted

    def _choose_period(self, index):
        if 0 <= index < self.w.tree.topLevelItemCount():
            self.w.tree.setCurrentItem(self.w.tree.topLevelItem(index))

    def _preview_period(self, item, *_):
        result = getattr(self,'last_result',None)
        if not result or item is None:
            self._fill_preview([])
            return
        index = self.w.tree.indexOfTopLevelItem(item)
        with QtCore.QSignalBlocker(self.periods):
            self.periods.setCurrentRow(index)
        if result['server']:
            self.preview_label.setText('服务器概况只读')
            self._fill_preview([])
            return
        interval = item.text(1)
        sym_label = self._safe_api_symbol(item.text(0)) or self._symbol
        rows = result.get('hourly' if interval == '1h' else 'preview', [])
        self.preview_label.setText(f'{sym_label} / {interval}    ·    最近 {len(rows)} 根')
        self._fill_preview(rows)

    def _fill_preview(self,rows):
        table=self.w.table
        if not self.w.isVisible():
            table.setRowCount(0);return
        table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            values=[datetime.fromtimestamp(r[0]/1000,BJ).strftime('%Y-%m-%d %H:%M'),*r[1:],'—']
            for j,value in enumerate(values):table.setItem(i,j,numeric_item(str(value)) if j else QtWidgets.QTableWidgetItem(str(value)))

