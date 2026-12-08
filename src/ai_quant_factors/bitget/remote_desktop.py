"""Reuse the mature LOCAL Qt pages with HTTP-backed view adapters."""
import json
import logging
from functools import cache
from pathlib import Path

from PySide6 import QtCore,QtWidgets
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage,QWebEngineScript

from .branding import window_title

from .position_data import real_position_rows
from .remote_client import RemoteMain,RemoteSession
from .workbench_settings import (
    PAGE_OPEN_NEW_WINDOW,
    PAGE_OPEN_SAME_TAB,
    default_connection_profile_path,
    load_workbench_settings,
    normalize_page_open_mode,
)

logger = logging.getLogger('ai_quant_factors.bitget.gui')


@cache
def _terminal_asset(name):
    return Path(__file__).with_name('web_terminal').joinpath(name).read_text(encoding='utf-8')


def normalize_favorite_symbols(value):
    if not isinstance(value,list):raise ValueError('favorites must be a list')
    out=[]
    for item in value:
        symbol=str(item).strip().upper()
        if symbol and len(symbol)<=40 and symbol.replace('_','').replace('-','').replace('.','').isalnum() and symbol not in out:
            out.append(symbol)
    return out[:500]


def load_favorite_symbols(path):
    try:return normalize_favorite_symbols(json.loads(Path(path).read_text(encoding='utf-8')))
    except (OSError,ValueError,TypeError):return []


class ConnectionGuard(QtCore.QObject):
    changed = QtCore.Signal(bool)

    def __init__(self, desktop, parent=None):
        super().__init__(parent)
        self.desktop = desktop
        self.changed.connect(self.update, QtCore.Qt.ConnectionType.QueuedConnection)

    @QtCore.Slot(bool)
    def update(self, connected):
        logger.info('Native stream connection state changed: connected=%s', connected)
        for widget in list(self.desktop.windows.values()):
            try:
                if not widget.property('localResearch'):
                    widget.setEnabled(connected)
            except RuntimeError:
                pass  # An auxiliary window may have closed.

    def eventFilter(self, obj, event):
        if (event.type() == QtCore.QEvent.Type.Show and obj in self.desktop.windows.values()
                and not obj.property('localResearch')):
            obj.setEnabled(self.desktop.session.connected)
        return False


class SameTabTransitionPage(QtWidgets.QWidget):
    """Transition host: animated sliding nav bar above target page shimmer skeleton."""

    def __init__(self, main_engine, parent=None):
        super().__init__(parent)
        self.setObjectName('sameTabTransitionPage')
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        from .secondary_theme import SecondaryHeader, apply_secondary_style
        from .loading_skeleton import PageSkeletonSurface
        self.header = SecondaryHeader(main_engine, 'trade', self)
        self.skeleton = PageSkeletonSurface(mode='backtest', parent=self)
        layout.addWidget(self.header)
        layout.addWidget(self.skeleton, 1)
        apply_secondary_style(self)

    def start_transition(self, from_page, to_page, *, duration_ms=190, on_finished=None):
        self.skeleton.set_mode(to_page)
        self.header.set_active_page(
            to_page,
            animate_from=from_page,
            duration_ms=duration_ms,
            on_finished=on_finished,
        )


class DesktopBridge(QtCore.QObject):
    theme_changed=QtCore.Signal(str)
    management_changed=QtCore.Signal(str)
    chart_history=QtCore.Signal(str)
    paper_account_changed=QtCore.Signal(str)
    _dispatch_management=QtCore.Signal(str)
    _dispatch_paper_account=QtCore.Signal()
    def __init__(self,url,token=None,parent=None,*,offline_chart=False,defer_stream=False):
        super().__init__(parent)
        self._dispatch_management.connect(self._emit_management,QtCore.Qt.ConnectionType.QueuedConnection)
        self._dispatch_paper_account.connect(self._emit_paper_account,QtCore.Qt.ConnectionType.QueuedConnection)
        self.session=RemoteSession(url,token,defer_stream=defer_stream)
        self._paper_account='SIM'
        self.session.on_update.append(self._paper_selection_changed)
        self.main=RemoteMain(self.session)
        self.main.open_secondary_page=self.open_secondary_page
        self.main.management.on_changed.append(lambda result:self._dispatch_management.emit(json.dumps(result)))
        self.main.real_management.on_changed.append(lambda result:self._dispatch_management.emit(json.dumps(result)))
        self._research=None
        self._research_root=Path.cwd()/'research'
        from .client_chart_history import ChartPages
        from .market_storage import data_root, default_archive
        if offline_chart:
            from .client_chart_exchange import SyntheticChartSource
            self.chart_pages=ChartPages([],self,source=SyntheticChartSource(),
                                        cache_path=Path.cwd()/'synthetic-chart-history.sqlite')
        else:
            self.chart_pages=ChartPages([self._research_root/'history.sqlite',
                default_archive()],self,
                cache_path=Path.cwd()/'chart-history.sqlite', data_root=data_root(),
                research_root=self._research_root)
        self.chart_pages.ready.connect(self._emit_chart_history)
        self.chart_preference_path=Path.cwd()/'chart_view.json'
        self.chart_expanded=False
        self.favorites_path=Path.cwd()/'favorite_symbols.json'
        self.favorite_symbols=load_favorite_symbols(self.favorites_path)
        self.settings_path=Path.cwd()/'workbench_settings.json'
        self.connection_path=default_connection_profile_path(Path.cwd())
        self.workbench_settings=load_workbench_settings(self.settings_path)
        self._main_window=None
        self._main_stack=None
        self._home_view=None
        self._home_title=''
        self._embedded_key=None
        self._embedded_widget=None
        self._active_page='trade'
        self._transition_page=None
        self._page_cache={}
        self._max_warm_pages=2
        self._nav_seq=0
        self.windows={};self.channels=[]
        self.local_execution_created=False
        self.main.open_workbench_settings=self.open_workbench_settings
        app=QtWidgets.QApplication.instance()
        if getattr(app,'terminal_theme',None):
            app.terminal_theme.changed.connect(self.theme_changed)

    @property
    def page_open_mode(self):
        return normalize_page_open_mode(self.workbench_settings.get('page_open_mode'))

    def attach_main_window(self, window, stack, home_view):
        self._main_window = window
        self._main_stack = stack
        self._home_view = home_view
        self._home_title = window.windowTitle()
        if self._transition_page is None:
            self._transition_page = SameTabTransitionPage(self.main, stack)
            stack.addWidget(self._transition_page)

    def _can_leave_widget(self, widget):
        controller = getattr(widget, 'controller', None)
        if getattr(controller, 'syncing', False):
            buttons = QtWidgets.QMessageBox.StandardButton
            answer = QtWidgets.QMessageBox.question(
                self._main_window or widget,
                window_title('数据同步进行中'),
                '当前数据同步正在进行，切换页面将取消本次同步并释放该页面，是否继续？',
                buttons.Yes | buttons.No,
                buttons.No,
            )
            return answer == buttons.Yes
        return True

    def _set_web_lifecycle(self, widget, state):
        view = getattr(widget, 'view', None)
        page = view.page() if view is not None and hasattr(view, 'page') else None
        if page is None or not hasattr(page, 'setLifecycleState'):
            return
        try:
            if state == QWebEnginePage.LifecycleState.Frozen and not getattr(widget, '_page_ready', True):
                return
            if page.lifecycleState() != state:
                page.setLifecycleState(state)
        except RuntimeError:
            pass

    def _suspend_cached_page(self, widget):
        if widget is None:
            return
        timer = getattr(widget, 'timer', None)
        if isinstance(timer, QtCore.QTimer):
            timer.stop()
        route_timer = getattr(widget, 'route_timer', None)
        if isinstance(route_timer, QtCore.QTimer):
            route_timer.stop()
        trigger_monitor = getattr(widget, 'trigger_monitor', None)
        if trigger_monitor is not None and hasattr(trigger_monitor, 'set_active'):
            trigger_monitor.set_active(False)
        controller = getattr(widget, 'controller', None)
        if not getattr(controller, 'syncing', False):
            self._set_web_lifecycle(widget, QWebEnginePage.LifecycleState.Frozen)

    def _resume_cached_page(self, widget):
        if widget is None:
            return
        self._set_web_lifecycle(widget, QWebEnginePage.LifecycleState.Active)
        timer = getattr(widget, 'timer', None)
        if isinstance(timer, QtCore.QTimer):
            timer.start()
        poll = getattr(widget, '_poll', None)
        if callable(poll):
            try:
                poll()
            except RuntimeError:
                pass
        if getattr(widget, '_connected', False) and hasattr(widget, '_emit_snapshot'):
            try:
                widget._emit_snapshot()
            except RuntimeError:
                pass
        route_timer = getattr(widget, 'route_timer', None)
        if isinstance(route_timer, QtCore.QTimer):
            route_timer.start()
        trigger_monitor = getattr(widget, 'trigger_monitor', None)
        if trigger_monitor is not None and hasattr(trigger_monitor, 'set_active'):
            trigger_monitor.set_active(True)
        refresh_route = getattr(widget, 'refresh_route', None)
        if callable(refresh_route):
            try:
                refresh_route()
            except RuntimeError:
                pass

    def _destroy_cached_widget(self, key, widget, *, force=False):
        if widget is None:
            return True
        if not force and not self._can_leave_widget(widget):
            return False
        self._set_web_lifecycle(widget, QWebEnginePage.LifecycleState.Active)
        self._page_cache.pop(key, None)
        if self._embedded_widget is widget:
            self._embedded_widget = None
            self._embedded_key = None
        if self.windows.get(key) is widget:
            self.windows.pop(key, None)
        if self._main_stack is not None:
            if self._main_stack.currentWidget() is widget and self._home_view is not None:
                self._main_stack.setCurrentWidget(self._home_view)
            self._main_stack.removeWidget(widget)
        try:
            widget.close()
        except RuntimeError:
            pass
        try:
            widget.setParent(None)
            widget.deleteLater()
        except RuntimeError:
            pass
        return True

    def _evict_overflow_cache(self, *, keep_key=None):
        while len(self._page_cache) > self._max_warm_pages:
            candidate = next(
                (
                    k for k, w in self._page_cache.items()
                    if k != keep_key and not getattr(getattr(w, 'controller', None), 'syncing', False)
                ),
                None,
            )
            if candidate is None:
                break
            self._destroy_cached_widget(candidate, self._page_cache[candidate], force=True)

    def _teardown_embedded(self, *, force=False, clear_cache=True):
        self._nav_seq += 1
        keys = list(self._page_cache.keys()) if clear_cache else ([self._embedded_key] if self._embedded_key else [])
        for key in keys:
            widget = self._page_cache.get(key) or (self._embedded_widget if key == self._embedded_key else None)
            if widget is not None and not self._destroy_cached_widget(key, widget, force=force):
                return False
        if self._embedded_widget is not None:
            if not self._destroy_cached_widget(self._embedded_key, self._embedded_widget, force=force):
                return False
        if self._main_stack is not None and self._home_view is not None:
            self._main_stack.setCurrentWidget(self._home_view)
        self._active_page = 'trade'
        if self._main_window is not None and self._home_title:
            self._main_window.setWindowTitle(self._home_title)
        return True

    def _should_animate_transition(self):
        app = QtWidgets.QApplication.instance()
        if app and app.property('terminalReducedMotion'):
            return False
        return bool(self._main_window is not None and self._main_window.isVisible())

    def _apply_page_open_mode(self, previous_mode):
        current = self.page_open_mode
        if previous_mode == current:
            return
        secondary_keys = ('cta', 'real_cta', 'backtest', 'data')
        if current == PAGE_OPEN_SAME_TAB:
            for key in secondary_keys:
                win = self.windows.get(key)
                if win is not None and win is not self._embedded_widget and key not in self._page_cache:
                    if not self._can_leave_widget(win):
                        continue
                    self.windows.pop(key, None)
                    try:
                        win.close()
                    except RuntimeError:
                        pass
        elif current == PAGE_OPEN_NEW_WINDOW:
            active_key = self._embedded_key
            if self._teardown_embedded(clear_cache=True) and active_key is not None:
                page = 'cta' if active_key == 'real_cta' else active_key
                view = 'REAL' if active_key == 'real_cta' else 'PAPER'
                self.open(json.dumps(dict(action='nav', page=page, view=view)))

    def open_workbench_settings(self):
        from .workbench_settings_ui import WorkbenchSettingsDialog
        previous_mode = self.page_open_mode
        dialog = WorkbenchSettingsDialog(
            self.settings_path,
            self.connection_path,
            parent=self._main_window,
        )
        try:
            if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                return False
            if dialog.saved_workbench:
                self.workbench_settings = dict(dialog.saved_workbench)
            self._apply_page_open_mode(previous_mode)
            if dialog.connection_changed:
                QtWidgets.QMessageBox.information(
                    self._main_window,
                    window_title('工作台设置'),
                    '设置已保存。远程服务器连接配置将在下次重启工作台后生效。',
                )
            return True
        finally:
            dialog.deleteLater()

    @property
    def research(self):
        if self._research is None:
            from .local_research import install_local_research
            self._research=install_local_research(self.main,self._research_root,load_catalog=False)
        return self._research

    def _register_window(self,key,widget):
        widget.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose,True)
        self.windows[key]=widget
        widget.destroyed.connect(lambda *_,k=key,w=widget:self.windows.pop(k,None) if self.windows.get(k) is w else None)
        return widget

    @QtCore.Property(str,notify=theme_changed)
    def theme(self):
        return QtWidgets.QApplication.instance().terminal_theme.theme

    @QtCore.Slot(str)
    def _emit_management(self, payload):
        self.management_changed.emit(payload)

    @QtCore.Slot(str)
    def _emit_chart_history(self, payload):
        self.chart_history.emit(payload)

    @QtCore.Slot()
    def _emit_paper_account(self):
        # A queued stream update may follow a newer selection made in the GUI.
        account = self.session.snapshot.get('account_id', 'SIM')
        if account != self._paper_account:
            self._paper_account = account
            self.paper_account_changed.emit(account)

    def _paper_selection_changed(self, _snapshot):
        self._dispatch_paper_account.emit()

    @QtCore.Property(str,notify=paper_account_changed)
    def paper_account(self):
        return self._paper_account

    @QtCore.Slot(str,result=bool)
    def choose_paper_account(self, account):
        try:
            self.session.select_paper_account(account)
            return True
        except (RuntimeError, ValueError):
            return False

    @QtCore.Slot(str)
    def set_theme(self,theme):
        if theme in {'light','dark'}:QtWidgets.QApplication.instance().terminal_theme.apply(theme)

    def install(self,page):
        channel=QWebChannel(page);channel.registerObject('desktop',self)
        page.setWebChannel(channel);self.channels.append(channel)
        resource=QtCore.QFile(':/qtwebchannel/qwebchannel.js')
        if not resource.open(QtCore.QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError('Qt WebChannel资源不可用')
        source=bytes(resource.readAll()).decode('utf-8');resource.close()
        favorites=QWebEngineScript();favorites.setName('native-favorite-symbols')
        favorites.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        favorites.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        favorites.setSourceCode('window.DesktopFavoriteSymbols='+json.dumps(list(getattr(self,'favorite_symbols',[])))+';')
        page.scripts().insert(favorites)
        coin_icons_script=QWebEngineScript();coin_icons_script.setName('native-coin-icons')
        coin_icons_script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        coin_icons_script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        coin_icons_script.setSourceCode(_terminal_asset('coin_icons.js'))
        page.scripts().insert(coin_icons_script)
        chart_enabled=hasattr(self,'chart_pages')
        if chart_enabled:
            bootstrap=QWebEngineScript();bootstrap.setName('native-chart-initial-view')
            bootstrap.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            bootstrap.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            bootstrap.setSourceCode('window.DesktopChartInitial='+json.dumps(dict(expanded=self.chart_expanded))+';')
            page.scripts().insert(bootstrap)
        fallback_css={name:_terminal_asset(name)
                      for name in ('workbench.css','remote.css','loading_skeleton.css')}
        desktop_css='''
#remoteStatus{display:none!important}
#chartHistoryStatus{position:absolute;left:12px;top:10px;z-index:2;border:1px solid var(--line);
 background:var(--bg,#fff);color:var(--muted);border-radius:5px;padding:6px 10px;font-size:11px}
#chartHistoryStatus[hidden]{display:none}#chartHistoryStatus:disabled{cursor:default}
#chartPreparing{position:absolute;inset:0;z-index:1;display:flex;align-items:center;justify-content:center;
 background-color:var(--bg,#fff);color:var(--muted);font-size:13px}
#chartPreparing[hidden]{display:none}
#chartPreparing.shimmer-skeleton{min-height:0;border-radius:0}
html[data-theme=dark] .workbench-dialog,html[data-theme=dark] #remoteManager,
html[data-theme=dark] .remote-card{background:#131820!important;color:#e7edf5!important;border-color:#2b3543!important}
html[data-theme=dark] .workbench-dialog button,html[data-theme=dark] .workbench-dialog input,
html[data-theme=dark] .workbench-dialog select,html[data-theme=dark] .workbench-dialog textarea,
html[data-theme=dark] #remoteManager button,html[data-theme=dark] #remoteManager input,
html[data-theme=dark] #remoteManager select{background:#202833!important;color:#e7edf5!important;border-color:#2b3543!important}
html[data-theme=dark] .workbench-scroll th{background:#131820!important}
html:not([data-page=chart-only]) .topnav .workbench-settings-btn{display:inline-grid;place-items:center;height:36px;width:36px;min-width:36px;padding:0;color:var(--nav-text,var(--secondary));border:0;border-radius:50%;background:transparent;cursor:pointer}
html:not([data-page=chart-only]) .topnav .workbench-settings-btn:hover{background:var(--surface);color:var(--ink)}
html:not([data-page=chart-only]) .topnav .workbench-settings-btn svg{width:17px;height:17px;display:block}
html[data-page=chart-only] .workbench-settings-btn{display:none!important}
.account-block h3{display:flex;align-items:center;justify-content:space-between}
.account-actions{float:none;display:inline-flex;align-items:center;gap:4px}
.account-actions .account-icon-btn{display:inline-grid;place-items:center;width:26px;height:26px;padding:0;border-radius:6px;color:var(--secondary);text-decoration:none}
.account-actions .account-icon-btn:hover:not(:disabled){background:var(--surface);color:var(--ink);text-decoration:none}
.account-actions .account-icon-btn svg{width:15px;height:15px;display:block}
.symbol-coin.has-icon,.pair-id .coin.has-icon{background:transparent!important;transform:none!important;overflow:hidden;padding:0}
.symbol-coin img.coin-svg,.pair-id .coin img.coin-svg{width:100%;height:100%;display:block;object-fit:cover;border-radius:50%}
.position-table{table-layout:fixed;min-width:1020px!important}
.position-table th,.position-table td{padding-left:7px!important;padding-right:7px!important}
.position-table th:first-child,.position-table td:first-child{padding-left:14px!important}
.position-table th:last-child,.position-table td:last-child{padding-right:12px!important}
.position-table thead th:nth-child(1){width:13.5%!important}
.position-table thead th:nth-child(2){width:6.5%!important}
.position-table thead th:nth-child(3){width:7.5%!important}
.position-table thead th:nth-child(4){width:8.5%!important}
.position-table thead th:nth-child(5){width:8.5%!important}
.position-table thead th:nth-child(6){width:7.5%!important}
.position-table thead th:nth-child(7){width:6.5%!important}
.position-table thead th:nth-child(8){width:6.5%!important}
.position-table thead th:nth-child(9){width:8.0%!important}
.position-table thead th:nth-child(10){width:8.0%!important}
.position-table thead th:nth-child(11){width:8.0%!important}
.position-table thead th:nth-child(12){width:11.0%!important}
'''
        source+='\nconst nativeFallbackStyles='+json.dumps(fallback_css)+';'
        source+='''
const nativeStyle=document.createElement('style');
const nativeMissingStyles=Object.entries(nativeFallbackStyles)
  .filter(([name]) => !document.querySelector(`link[rel~="stylesheet" i][href*="${name}"]`))
  .map(([, css]) => css);
'''
        source+='nativeStyle.textContent=nativeMissingStyles.concat('+json.dumps(desktop_css)+').join("\\n");'
        source+='document.head.appendChild(nativeStyle);'
        if chart_enabled:
            source+='\n'+'\n'.join(_terminal_asset(name) for name in
                ('chart_history.js','desktop_chart.js','desktop_dialogs.js'))
        source+='''
// Desktop clients can connect to servers that still serve the previous header.
const legacyHome=document.querySelector('.topnav .navlinks > span.selected');
if(legacyHome){
  legacyHome.textContent='首页';
  legacyHome.setAttribute('aria-current','page');
  const themeButton=document.getElementById('themeToggle');
  const appMenu=document.getElementById('appMenu');
  const accountRoute=document.getElementById('accountRoute');
  if(themeButton&&appMenu&&accountRoute)themeButton.before(appMenu,accountRoute);
}
if(document.documentElement.dataset.page!=='chart-only'&&!document.getElementById('workbenchSettingsBtn')){
  const themeButton=document.getElementById('themeToggle');
  if(themeButton){
    const btn=document.createElement('button');
    btn.className='workbench-settings-btn motion-round';
    btn.id='workbenchSettingsBtn';
    btn.type='button';
    btn.title='工作台设置';
    btn.setAttribute('aria-label','工作台设置');
    btn.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/></svg>';
    themeButton.before(btn);
  }
}
// Upgrade account action buttons & coin badges cleanly even against an older remote server.
(function upgradeAccountAndCoinIcons(){
  const analysisBtn=document.getElementById('accountAnalysis');
  if(analysisBtn&&!analysisBtn.querySelector('svg')){
    analysisBtn.classList.add('account-icon-btn');
    analysisBtn.title='账户分析';
    analysisBtn.setAttribute('aria-label','账户分析');
    analysisBtn.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16v5"/><path d="M16 14.639V21"/><path d="M20 10.656V21"/><path d="m22 3-8.646 8.646a.5.5 0 0 1-.708 0L9.354 8.354a.5.5 0 0 0-.707 0L2 15"/><path d="M4 18.463V21"/><path d="M8 14.656V21"/></svg>';
  }
  const settingsBtn=document.getElementById('paperSettings');
  if(settingsBtn&&!settingsBtn.querySelector('svg')){
    settingsBtn.classList.add('account-icon-btn');
    settingsBtn.title='编辑账户';
    settingsBtn.setAttribute('aria-label','编辑账户');
    settingsBtn.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 5 4 4"/><path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/></svg>';
  }
  const icons=window.KSTEP_COIN_ICONS;
  if(!icons)return;
  const iconFor=sym=>{
    const b=String(sym||'').replace(/USDT$/i,'').toUpperCase();
    return icons[b]||icons[b.replace(/^10000?/,'')]||'';
  };
  const patchEl=(el,sym)=>{
    if(!el||!sym)return;
    const uri=iconFor(sym);
    if(!uri||el.dataset.coinIcon===uri)return;
    el.dataset.coinIcon=uri;
    el.classList.add('has-icon');
    el.style.background='transparent';
    const img=document.createElement('img');
    img.className='coin-svg';img.src=uri;img.alt='';img.draggable=false;
    el.replaceChildren(img);
  };
  const patchAll=()=>{
    document.querySelectorAll('tr.symbol-row[data-symbol]').forEach(tr=>patchEl(tr.querySelector('.symbol-coin'),tr.dataset.symbol));
    const pair=document.querySelector('.pair-id strong')?.textContent?.trim();
    if(pair)patchEl(document.querySelector('.pair-id .coin'),pair);
  };
  patchAll();
  const list=document.getElementById('symbolList');
  if(list)new MutationObserver(patchAll).observe(list,{childList:true});
  const pairTitle=document.querySelector('.pair-id strong');
  if(pairTitle)new MutationObserver(patchAll).observe(pairTitle,{childList:true,characterData:true,subtree:true});
})();
new QWebChannel(qt.webChannelTransport,function(c){
  window.RemoteDesktop=c.objects.desktop;
  const applyPaper=id=>window.PaperRemote?.selectPaperAccount?.(id,false);
  applyPaper(window.RemoteDesktop.paper_account);
  window.RemoteDesktop.paper_account_changed.connect(applyPaper);
  window.DesktopChart?.attach(window.RemoteDesktop);
  const apply=t=>window.PaperRemote?.setTheme(t);
  apply(window.RemoteDesktop.theme);window.RemoteDesktop.theme_changed.connect(apply);
  window.RemoteDesktop.management_changed.connect(raw=>window.dispatchEvent(new CustomEvent('margin-settings-changed',{detail:JSON.parse(raw)})));
  const accountAnalysis=document.getElementById('accountAnalysis');
  if(accountAnalysis){
    const showRealAnalysis=()=>{
      if(document.documentElement.dataset.accountView==='REAL'&&accountAnalysis.hidden)accountAnalysis.hidden=false;
    };
    const observer=new MutationObserver(showRealAnalysis);
    observer.observe(accountAnalysis,{attributes:true,attributeFilter:['hidden']});
    observer.observe(document.documentElement,{attributes:true,attributeFilter:['data-account-view']});
    showRealAnalysis();
  }
  // The server may still serve the older inline position editor. Route this
  // native-client entry locally, without a server restart or duplicate handler.
  document.addEventListener('click',function(e){
    const settingsBtn=e.target.closest('#workbenchSettingsBtn');
    if(settingsBtn&&!settingsBtn.disabled){
      e.preventDefault();e.stopImmediatePropagation();
      window.RemoteDesktop.open(JSON.stringify({action:'settings'}));
      return;
    }
    const view=document.documentElement.dataset.accountView||'PAPER';
    const analysis=e.target.closest('#accountAnalysis');
    if(analysis&&!analysis.disabled&&view==='REAL'){
      e.preventDefault();e.stopImmediatePropagation();
      window.RemoteDesktop.open(JSON.stringify({action:'account_analysis',view}));
      return;
    }
    const button=e.target.closest('[data-adjust]');
    if(!button||button.disabled)return;
    e.preventDefault();e.stopImmediatePropagation();
    window.RemoteDesktop.open(JSON.stringify({action:'adjust',id:button.dataset.adjust,
      view}));
  },true);
  const body=document.getElementById('workbenchBody');
  if(body){
    const clean=()=>body.querySelectorAll('p').forEach(p=>{
      if(p.textContent.trim().startsWith('后台PID：'))p.remove();
    });
    new MutationObserver(clean).observe(body,{childList:true});clean();
  }
  window.dispatchEvent(new Event('remote-desktop-ready'));
});'''
        script=QWebEngineScript();script.setName('native-remote-pages')
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setSourceCode(source);page.scripts().insert(script)

    @QtCore.Slot(bool)
    def save_chart_view(self,expanded):
        if self.chart_expanded==expanded:return
        self.chart_expanded=expanded
        self.chart_preference_path.write_text(json.dumps(dict(expanded=expanded)),encoding='utf-8')

    @QtCore.Slot(str)
    def save_favorite_symbols(self,raw):
        try:symbols=normalize_favorite_symbols(json.loads(raw))
        except (ValueError,TypeError):return
        if symbols==self.favorite_symbols:return
        self.favorite_symbols=symbols
        # Later pages created in this session receive the latest list at document creation.
        for channel in self.channels:
            page=channel.parent()
            try:
                script=next((s for s in page.scripts().find('native-favorite-symbols')),None)
                if script is not None:
                    page.scripts().remove(script)
                    script.setSourceCode('window.DesktopFavoriteSymbols='+json.dumps(symbols)+';')
                    page.scripts().insert(script)
            except (RuntimeError,AttributeError):pass
        temporary=self.favorites_path.with_name(self.favorites_path.name+'.tmp')
        try:
            temporary.write_text(json.dumps(symbols),encoding='utf-8')
            temporary.replace(self.favorites_path)
        except OSError:pass

    @QtCore.Slot(str)
    def load_chart_history(self,raw):
        try:self.chart_pages.request(raw)
        except (ValueError,TypeError,KeyError):pass

    def open_secondary_page(self, page, *, real=False):
        if page == 'trade':
            use_same_tab = (
                self.page_open_mode == PAGE_OPEN_SAME_TAB
                and self._main_stack is not None
                and self._home_view is not None
            )
            if use_same_tab and (self._embedded_widget is not None or self._active_page != 'trade'):
                from_page = self._active_page
                if self._embedded_widget is not None:
                    self._suspend_cached_page(self._embedded_widget)
                    self._embedded_widget = None
                    self._embedded_key = None
                self._nav_seq += 1
                seq = self._nav_seq
                animate = self._should_animate_transition() and self._transition_page is not None

                def _reveal_home():
                    if seq != self._nav_seq:
                        return
                    self._active_page = 'trade'
                    self._main_stack.setCurrentWidget(self._home_view)
                    if self._main_window is not None and self._home_title:
                        self._main_window.setWindowTitle(self._home_title)

                if animate:
                    self._main_stack.setCurrentWidget(self._transition_page)
                    self._transition_page.start_transition(
                        from_page, 'trade', duration_ms=190, on_finished=_reveal_home
                    )
                else:
                    _reveal_home()
            window = self._main_window or self.parent()
            if isinstance(window, QtWidgets.QApplication):
                window = next((w for w in window.topLevelWidgets()
                               if getattr(w, 'remote_desktop', None) is self), None)
            if isinstance(window, QtWidgets.QWidget):
                window.show()
                window.raise_()
                window.activateWindow()
            return
        self.open(json.dumps(dict(action='nav', page=page, view='REAL' if real else 'PAPER')))

    def _build_secondary_widget(self, page, *, real_cta=False):
        if page == 'cta' and not self.session.snapshot.get('templates'):
            self.session.refresh()
        if page == 'cta':
            from .cta_ui import BitgetCtaManager
            if real_cta:
                from .real_probe_client import RealProbeMain
                if not hasattr(self, 'real_main'):
                    self.real_main = RealProbeMain(self.main)
                    from functools import partial
                    self.real_main.open_secondary_page = partial(self.open_secondary_page, real=True)
                    self.real_main.open_workbench_settings = self.open_workbench_settings
                widget = BitgetCtaManager(self.real_main, self.real_main.event_engine)
                widget.setWindowTitle(window_title('CTA 策略工作台 · 实盘'))
                return widget
            return BitgetCtaManager(self.main, self.main.event_engine)
        if page == 'backtest':
            from vnpy_ctabacktester.ui.widget import BacktesterManager
            from vnpy.trader.utility import get_file_path
            research = self.research
            setting_path = get_file_path(BacktesterManager.setting_filename)
            try:
                configured = bool(json.loads(setting_path.read_text(encoding='utf-8')).get('class_name'))
            except (OSError, ValueError, AttributeError):
                configured = False
            widget = BacktesterManager(self.main, self.main.event_engine)
            if not configured:
                widget.symbol_line.setText('BITGET_USDT-FUTURES_BTCUSDT.GLOBAL')
                widget.interval_combo.setCurrentText('1m'); widget.size_line.setText('1')
                widget.rate_line.setText('.0006'); widget.slippage_line.setText('0')
                widget.pricetick_line.setText('.1'); widget.capital_line.setText('100000')
            from .local_research_ui import configure_local_backtester
            configure_local_backtester(widget, research, self.session, configured)
            from .backtest_terminal import BacktestTerminal
            terminal = BacktestTerminal(widget, research)
            terminal.setProperty('localResearch', True)
            return terminal
        from vnpy_datamanager.ui.widget import ManagerWidget
        self.research
        widget = ManagerWidget(self.main, self.main.event_engine)
        from .local_research_ui import configure_local_data
        configure_local_data(widget, self.session, self.main)
        from .data_terminal import DataTerminal
        terminal = DataTerminal(widget)
        terminal.setProperty('localResearch', True)
        return terminal

    @QtCore.Slot(str)
    def open(self,raw):
        try:
            data=json.loads(raw)
            action=data.get('action');page=data.get('page')
            if action=='settings':
                self.open_workbench_settings()
                return
            if action=='nav' and page in {'cta','backtest','data'}:
                if page == 'cta':
                    self.session.start_stream()
                real_cta=page=='cta' and data.get('view')=='REAL'
                key='real_cta' if real_cta else page
                use_same_tab=(
                    self.page_open_mode == PAGE_OPEN_SAME_TAB
                    and self._main_stack is not None
                    and self._home_view is not None
                )
                symbol = data.get('symbol') or self.session.snapshot.get('symbol')
                if use_same_tab:
                    if self._embedded_key == key and self._embedded_widget is not None and self._main_stack.currentWidget() is self._embedded_widget:
                        widget = self._embedded_widget
                        set_favorites = getattr(widget, 'set_favorite_symbols', None)
                        if callable(set_favorites):
                            set_favorites(list(self.favorite_symbols))
                        sync_symbol = getattr(widget, 'sync_homepage_symbol', None)
                        if symbol and callable(sync_symbol):
                            sync_symbol(symbol)
                        return

                    from_page = self._active_page
                    if self._embedded_widget is not None and self._embedded_key != key:
                        self._suspend_cached_page(self._embedded_widget)
                        self._embedded_widget = None
                        self._embedded_key = None

                    self._nav_seq += 1
                    seq = self._nav_seq
                    animate = self._should_animate_transition() and self._transition_page is not None

                    def _sync_widget_context(widget, *, is_new):
                        set_favorites = getattr(widget, 'set_favorite_symbols', None)
                        if callable(set_favorites):
                            set_favorites(list(self.favorite_symbols))
                        sync_symbol = getattr(widget, 'set_initial_symbol', None) if is_new else None
                        if not callable(sync_symbol):
                            sync_symbol = getattr(widget, 'sync_homepage_symbol', None)
                        if symbol and callable(sync_symbol):
                            sync_symbol(symbol)

                    def _activate_widget(widget, *, is_new):
                        if seq != self._nav_seq:
                            return
                        self._embedded_key = key
                        self._embedded_widget = widget
                        self._active_page = page
                        self.windows[key] = widget
                        self._page_cache.pop(key, None)
                        self._page_cache[key] = widget
                        if not is_new:
                            self._resume_cached_page(widget)
                        _sync_widget_context(widget, is_new=is_new)
                        self._main_stack.setCurrentWidget(widget)
                        page_title = widget.windowTitle()
                        if self._main_window is not None and page_title:
                            self._main_window.setWindowTitle(page_title)
                        self._evict_overflow_cache(keep_key=key)

                    def _after_slide():
                        if seq != self._nav_seq:
                            return
                        cached = self._page_cache.get(key)
                        if cached is not None:
                            _activate_widget(cached, is_new=False)
                            return

                        def _mount_new():
                            if seq != self._nav_seq:
                                return
                            widget = self._build_secondary_widget(page, real_cta=real_cta)
                            widget.setWindowFlags(QtCore.Qt.WindowType.Widget)
                            self._main_stack.addWidget(widget)
                            _activate_widget(widget, is_new=True)

                        if animate:
                            QtCore.QTimer.singleShot(0, _mount_new)
                        else:
                            _mount_new()

                    if animate:
                        self._main_stack.setCurrentWidget(self._transition_page)
                        self._transition_page.start_transition(
                            from_page, page, duration_ms=190, on_finished=_after_slide
                        )
                    else:
                        _after_slide()
                    if self._main_window is not None:
                        self._main_window.show()
                        self._main_window.raise_()
                        self._main_window.activateWindow()
                    return
                created = key not in self.windows
                if created:
                    widget = self._build_secondary_widget(page, real_cta=real_cta)
                    self._register_window(key, widget)
                widget=self.windows[key]
                set_favorites = getattr(widget, 'set_favorite_symbols', None)
                if callable(set_favorites):
                    set_favorites(list(self.favorite_symbols))
                sync_symbol = getattr(widget, 'set_initial_symbol', None) if created else None
                if not callable(sync_symbol):
                    sync_symbol = getattr(widget, 'sync_homepage_symbol', None)
                if symbol and callable(sync_symbol):
                    sync_symbol(symbol)
                widget.show();widget.raise_();widget.activateWindow();return
            if data.get('view')=='REAL' and action=='account_analysis':
                self.session.start_stream()
                from .real_account_analysis import remote_real_snapshot, show_real_analysis
                show_real_analysis(self.windows,self.main,lambda:remote_real_snapshot(self.session.snapshot))
                return
            if data.get('view')=='REAL' and action!='adjust':raise RuntimeError('当前操作不适用于实盘账户')
            if action=='adjust':
                from .margin_management import ManagementScope
                from .margin_management_ui import open_management_dialog
                snapshot=self.session.refresh()
                real=data.get('view')=='REAL'
                if real and 'position_context' in data:
                    account=snapshot.get('real_account') or {}
                    context=[snapshot.get('server_id'),snapshot.get('engine_epoch'),account.get('account_id'),account.get('generation')]
                    if data['position_context']!=context:
                        raise RuntimeError('实盘账户上下文已变化，请重新选择仓位')
                positions=real_position_rows(snapshot) if real else snapshot['positions']
                if data.get('id') and positions is None:
                    raise RuntimeError('实盘仓位暂不可用，请等待同步')
                p=next((p for p in positions or [] if p['id']==data.get('id')),None)
                if data.get('id') and p is None:raise RuntimeError('该仓位已变化或不存在，请刷新仓位后重试')
                mode=p['mode'] if p else data.get('mode','crossed')
                side='both' if mode=='crossed' else p['side'] if p else data.get('side','long')
                if real and p and p.get('category','USDT-FUTURES')!='USDT-FUTURES':raise RuntimeError('当前配置界面仅支持USDT本位合约')
                scope=ManagementScope(p.get('symbol','BTCUSDT') if p else data.get('symbol','BTCUSDT'),mode,side)
                widget=open_management_dialog(self.main,None,scope,route='BITGET' if real else 'PAPER')
                self.windows['management']=widget
                if data.get('target') is not None:
                    widget.action.setCurrentIndex(widget.action.findData('leverage'))
                    widget.value.setValue(float(data['target']));widget.preview_button.click()
                return
            if action in {'paper_settings','account_analysis'}:
                self.session.start_stream()
                if action=='paper_settings':
                    self.main.paper_account_service.refresh()
                if action not in self.windows:
                    from .account_ui import PaperSettingsWidget,AccountAnalysisWidget
                    cls=PaperSettingsWidget if action=='paper_settings' else AccountAnalysisWidget
                    self._register_window(action,cls(self.main,self.main.event_engine))
                widget=self.windows[action];widget.show();widget.raise_();widget.activateWindow();return
            raise ValueError('不支持的原生窗口操作')
        except Exception as exc:
            QtWidgets.QMessageBox.warning(None,'远程工作台',str(exc))

    @QtCore.Slot()
    def cancel_research(self):
        try:
            if self._research is None:
                return
            result=self.main.backtester.cancel()
            self.main.backtester.write_log(result['result']['message'] if result else '当前没有正在运行的回测或优化任务')
        except Exception as exc:self.main.backtester.write_log(str(exc))

    def close(self):
        self.chart_pages.close()
        self._teardown_embedded(force=True)
        for window in list(self.windows.values()):window.close()
        if self._research is not None:self._research.close()
        self.session.close()
