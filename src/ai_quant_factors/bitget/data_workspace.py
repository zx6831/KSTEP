"""A local-first layout around the original DataManager table/dialog methods."""
from datetime import datetime,timezone,timedelta
from functools import partial
import threading
from types import SimpleNamespace

from PySide6 import QtCore,QtWidgets

from .bitget_local_sync import bootstrap_local,sync_latest
from .gateway import api_symbol, native_symbol
from .local_history import MINUTE,Cancelled
from .market_storage import available_symbols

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

    def __init__(self,widget,session=None,main_engine=None):
        super().__init__(widget)
        self.w=widget;self.session=session;self.backend=widget.engine.backtester
        self.main_engine=main_engine
        self._symbol='BTCUSDT'
        self.busy=False;self.syncing=False;self.generation=0;self.stop=threading.Event();self.rows=[];self.pending_refresh=False
        self._source_cache={};self._display_mode=None
        self.finished.connect(self._finished);self.message.connect(self._message);self.progressed.connect(self._progress)
        widget.setProperty('localResearch',True);widget.setObjectName('localDataWorkspace')
        widget.setWindowTitle(window_title('数据管理'));widget.resize(1400,900)
        widget.engine.view_cache=self.backend.server_cache
        for name in ('show_data','output_data','delete_data','import_data'):
            method=getattr(widget,name)
            def guarded(*args,method=method,**kwargs):
                if self.mode==2:self._message('服务器概况只读，不提供明细下载、导入、导出或删除');return
                return method(*args,**kwargs)
            setattr(widget,name,guarded)
        self._layout()
        widget.refresh_tree=self.refresh
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.stop.set)
        QtCore.QTimer.singleShot(0,self.refresh)

    @property
    def mode(self):return self.source.currentData()

    @property
    def symbol(self):return self._symbol

    @staticmethod
    def _safe_api_symbol(value):
        text = str(value or '').strip()
        if not text:
            return ''
        if '.' in text and not text.endswith('.GLOBAL'):
            return ''
        try:
            return api_symbol(text.removesuffix('.GLOBAL'))
        except ValueError:
            return ''

    def available_symbols(self):
        source = getattr(self.backend, 'source', None)
        try:
            symbols = available_symbols(root=source, allow_fallback_scan=False)
        except TypeError:
            symbols = available_symbols(allow_fallback_scan=False)
        ordered = []
        for item in list(symbols or []) + [self._symbol]:
            clean = self._safe_api_symbol(item)
            if clean and clean not in ordered:
                ordered.append(clean)
        return ordered or ['BTCUSDT']

    def _active_cache(self, personal=None):
        if personal is None:
            personal = (self.mode == 1)
        if hasattr(self.backend, 'get_cache'):
            return self.backend.get_cache(self._symbol, personal=personal)
        return self.backend.personal_cache if personal else self.backend.server_cache

    def _has_any_personal(self):
        try:
            if self.backend.personal_cache.overview()[2]:
                return True
        except Exception:
            pass
        for cache in getattr(self.backend, '_personal_caches', {}).values():
            try:
                if cache.overview()[2]:
                    return True
            except Exception:
                pass
        root = getattr(self.backend, 'root', None)
        if root is not None:
            symbols_dir = root / 'symbols'
            if symbols_dir.is_dir():
                for path in symbols_dir.glob('*/manual-history.sqlite'):
                    if path.is_file():
                        try:
                            import sqlite3
                            from contextlib import closing
                            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
                                if db.execute('SELECT 1 FROM candles LIMIT 1').fetchone():
                                    return True
                        except Exception:
                            pass
        return False

    def select_symbol(self, symbol):
        clean = self._safe_api_symbol(symbol) or 'BTCUSDT'
        if self.busy or clean == self._symbol:
            return
        self._symbol = clean
        self.rows = []
        self.last_result = {}
        self.w.tree.clear()
        self.periods.clear()
        if self.mode < 2:
            self.w.engine.view_cache = self._active_cache(personal=(self.mode == 1))
        if self.mode == 0 and hasattr(self.backend, 'select_symbol'):
            self.backend.select_symbol(clean)
        self.refresh()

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
        if self._has_any_personal():
            self.source.addItem('导入的 CSV 数据',1)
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
        self.import_button = identify(QtWidgets.QPushButton('导入 CSV'),'dataImport')
        self.import_button.clicked.connect(self._import)
        self.sync_button = identify(QtWidgets.QPushButton('同步最新'),'syncLatest','同步最新K线')
        self.sync_button.setProperty('secondaryRole','primary')
        self.sync_button.clicked.connect(self.sync)
        for button in (self.refresh_button,self.import_button,self.sync_button):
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

    def _message(self,text):
        self.logs.appendPlainText(datetime.now().strftime('%H:%M:%S')+'  '+text);self.status.setText(text)

    def _progress(self,item):
        self.progress.show()
        self.progress.setRange(0,100);self.progress.setValue(item['percent'])
        self.progress.setFormat(f"已补齐 {item['done']:,} / {item['total']:,} 根 · %p%")

    def _show_source(self):
        with QtCore.QSignalBlocker(self.sources.selectionModel()):
            self.sources.setCurrentIndex(self.source.model().index(self.source.currentIndex(), 0))

    def _cache_key(self,mode):
        if mode==2:
            state=getattr(self.session,'snapshot',{}) or {}
            return (mode,self._symbol,state.get('server_id'),state.get('engine_epoch'),state.get('account_id'),state.get('paper_epoch'))
        cache=self._active_cache(personal=(mode==1))
        return (mode,str(cache.path),cache.version())

    def _select(self,index):
        self._show_source()
        index=self.source.itemData(index)
        cached=self._source_cache.get(index)
        if cached and cached['key']!=self._cache_key(index):cached=None
        if cached and not self.busy:
            if index<2:self.w.engine.view_cache=self._active_cache(personal=(index==1))
            self.sync_button.setEnabled(index==0);self.import_button.setEnabled(index!=2)
            self.refresh_button.setText('刷新服务器概况' if index==2 else '刷新本地')
            self.w.table.setVisible(index!=2);self.tabs.setTabText(0,'概况说明' if index==2 else 'K线预览')
            self.preview_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter if index==2 else QtCore.Qt.AlignmentFlag.AlignLeft)
            self.last_result=cached['value'];self._display_mode=index
            self._render(self.last_result);self._message(cached['status']+' · 已加载缓存，点击刷新可更新')
            return
        self.last_result={};self.rows=[]
        self.count.setText('—');self.coverage.setText('—');self.latest.setText('—')
        self.count.caption.setText('服务器分钟线' if index==2 else '本地分钟线')
        self.w.tree.clear();self.w.table.setRowCount(0)
        self.periods.clear()
        self.coverage_range.hide()
        self.coverage_bar.hide()
        self.preview_label.setText('服务器概况只显示统计，不下载K线明细。' if index==2 else '本地 K 线预览')
        self.w.table.setVisible(index!=2)
        self.tabs.setTabText(0,'概况说明' if index==2 else 'K线预览')
        self.preview_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter if index==2 else QtCore.Qt.AlignmentFlag.AlignLeft)
        self.refresh_button.setText('刷新服务器概况' if index==2 else '刷新本地')
        self.sync_button.setEnabled(index==0);self.import_button.setEnabled(index!=2)
        if index<2:
            self.w.engine.view_cache=self._active_cache(personal=(index==1))
        self.refresh()

    def _import(self):
        self.w.import_data()
        personal_cache=self._active_cache(personal=True)
        if personal_cache.overview()[2] and self.source.findData(1)<0:self.source.insertItem(1,'导入的 CSV 数据',1)
        self.source.blockSignals(True);self.source.setCurrentIndex(self.source.findData(1 if self.w.engine.cache is personal_cache else 0));self.source.blockSignals(False)
        self.refresh()

    def _run(self,work,*,sync=False):
        if self.busy:self._message('已有任务正在处理，请等待或取消同步');return
        self.busy=True;self.syncing=sync;self.stop.clear();self.generation+=1;generation=self.generation
        self.source.setEnabled(False);self.refresh_button.setEnabled(False);self.sync_button.setEnabled(False);self.import_button.setEnabled(False);self.w.tree.setEnabled(False)
        self.sources.setEnabled(False)
        loading_inventory = not self.w.tree.topLevelItemCount()
        loading_preview = not self.w.table.rowCount() and self.mode != 2
        self.inventory_loading.set_loading(loading_inventory)
        self.preview_loading.set_loading(loading_preview)
        self.status.setVisible(not (loading_inventory or loading_preview))
        self.progress.hide();self.cancel_button.setVisible(sync)
        self.cancel_button.setEnabled(sync)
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
        key=(1 if cache is self.backend.personal_cache else 0,str(cache.path),version) if version==cache.version() else None
        return dict(_cache_key=key,rows=overviews,first=first,last=last,count=count,gaps=gaps,gap_ranges=gap_ranges,preview=preview,
                    hourly=list(reversed(hourly)),server=False)

    def refresh(self):
        if self.mode<2:
            personal_cache=self._active_cache(personal=True)
            self.source.blockSignals(True);self.source.setCurrentIndex(self.source.findData(1 if self.w.engine.cache is personal_cache else 0));self.source.blockSignals(False)
        self._show_source()
        mode=self.mode;self._message('正在读取服务器概况（仅统计，不下载历史K线）…' if mode==2 else '正在刷新本地数据…')
        if self.busy:self.pending_refresh=True;return
        if mode==2:
            sym=self._symbol
            target_native=native_symbol(sym)
            def work():
                if self.session is None:raise RuntimeError('服务器未连接；可切回本地数据继续使用')
                data=self.session.query('data.overview')
                rows=[SimpleNamespace(symbol=r['symbol'],interval=SimpleNamespace(value=r['interval']),count=r['count'],
                                      start=server_time(r['start']),end=server_time(r['end']))
                      for r in data.get('database',[])
                      if r.get('symbol') in (target_native, sym)]
                minute=next((r for r in rows if r.interval.value=='1m'),None)
                return dict(_cache_key=self._cache_key(mode),rows=rows,count=minute.count if minute else 0,first=int(minute.start.timestamp()*1000) if minute else None,
                            last=int(minute.end.timestamp()*1000) if minute else None,server=True,preview=[],gaps=None)
        else:
            cache=self._active_cache(personal=(mode==1))
            self.w.engine.view_cache=cache
            def work():
                if mode==0:bootstrap_local(cache,stop=self.stop,output=self.message.emit)
                return self._local(cache)
        self._run(work)

    def sync(self):
        if self.mode!=0:self._message('同步仅更新本地公共行情；服务器概况与个人CSV只读');return
        cache=self._active_cache(personal=False)
        self._message('正在连接Bitget公共行情，检查本地缺口…')
        def work():
            report=sync_latest(cache,stop=self.stop,output=self.message.emit,progress=self.progressed.emit)
            value=self._local(cache);value['sync_report']=report;return value
        self._run(work,sync=True)

    def cancel(self):
        self.stop.set();self.cancel_button.setEnabled(False);self._message('正在取消，已保存的K线会保留…')

    def _finished(self,generation,value,error):
        if generation!=self.generation:return
        self.busy=False;self.syncing=False;self.source.setEnabled(True);self.refresh_button.setEnabled(True)
        self.sources.setEnabled(True)
        self.sync_button.setEnabled(self.mode==0);self.import_button.setEnabled(self.mode!=2);self.w.tree.setEnabled(True);self.cancel_button.setEnabled(False)
        self.progress.hide();self.cancel_button.hide()
        self.inventory_loading.set_loading(False)
        self.preview_loading.set_loading(False)
        self.status.show()
        self.progress.setRange(0,100)
        if self.pending_refresh:
            self.pending_refresh=False;self.refresh();return
        if error:
            self.progress.setValue(0);self.progress.setFormat('已取消' if isinstance(error,Cancelled) else '失败，可重试')
            self._message(('同步已取消；已保存的批次保留。' if isinstance(error,Cancelled) else '操作失败：'+str(error)))
            return
        self.progress.setValue(100 if value.get('sync_report') else 0)
        self.progress.setFormat('同步完成 · 100%' if value.get('sync_report') else '就绪')
        self.last_result=value
        self._render(value)
        if value.get('sync_report'):
            r=value['sync_report'];self._message(f"同步完成：新增 {r['inserted']:,} 根，检查范围无缺口。数据来自Bitget公共行情。")
        elif value['server']:self._message('服务器概况已刷新 · '+datetime.now().strftime('%H:%M:%S')+'。时间已换算为北京时间；未下载任何历史K线。')
        elif value['count']:self._message('本地数据已刷新 · '+datetime.now().strftime('%H:%M:%S')+' · '+f"本地内部缺少 {value['gaps']:,} 根分钟线")
        else:self._message('本地暂无数据。点击“同步最新K线”获取最近7天行情，或导入个人CSV。')
        self._display_mode=self.mode
        key=value.get('_cache_key')
        if key is not None and key==self._cache_key(self.mode):
            self._source_cache[self.mode]=dict(key=key,value=value,status=self.status.text())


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
        from vnpy.trader.constant import Exchange
        self.w.delete_data(row.symbol, Exchange.GLOBAL, row.interval)
        self.refresh()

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

