"""Reuse the mature LOCAL Qt pages with HTTP-backed view adapters."""
import json
import logging
from functools import cache
from pathlib import Path

from PySide6 import QtCore,QtWidgets
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineScript

from .branding import window_title

from .position_data import real_position_rows
from .remote_client import RemoteMain,RemoteSession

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
        self._dispatch_paper_account.connect(self._emit_paper_account)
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
        from .market_storage import default_archive
        if offline_chart:
            from .client_chart_exchange import SyntheticChartSource
            self.chart_pages=ChartPages([],self,source=SyntheticChartSource(),
                                        cache_path=Path.cwd()/'synthetic-chart-history.sqlite')
        else:
            self.chart_pages=ChartPages([self._research_root/'history.sqlite',
                default_archive()],self,
                cache_path=Path.cwd()/'chart-history.sqlite')
        self.chart_pages.ready.connect(self._emit_chart_history)
        self.chart_preference_path=Path.cwd()/'chart_view.json'
        self.chart_expanded=False
        self.favorites_path=Path.cwd()/'favorite_symbols.json'
        self.favorite_symbols=load_favorite_symbols(self.favorites_path)
        self.windows={};self.channels=[]
        self.local_execution_created=False
        app=QtWidgets.QApplication.instance()
        if getattr(app,'terminal_theme',None):
            app.terminal_theme.changed.connect(self.theme_changed)

    @property
    def research(self):
        if self._research is None:
            from .local_research import install_local_research
            self._research=install_local_research(self.main,self._research_root)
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
            window = self.parent()
            if isinstance(window, QtWidgets.QApplication):
                window = next((w for w in window.topLevelWidgets()
                               if getattr(w, 'remote_desktop', None) is self), None)
            if isinstance(window, QtWidgets.QWidget):
                window.show()
                window.raise_()
                window.activateWindow()
            return
        self.open(json.dumps(dict(action='nav', page=page, view='REAL' if real else 'PAPER')))

    @QtCore.Slot(str)
    def open(self,raw):
        try:
            data=json.loads(raw)
            action=data.get('action');page=data.get('page')
            if action=='nav' and page in {'cta','backtest','data'}:
                if page == 'cta':
                    self.session.start_stream()
                real_cta=page=='cta' and data.get('view')=='REAL'
                key='real_cta' if real_cta else page
                if key not in self.windows:
                    if page=='cta' and not self.session.snapshot.get('templates'):
                        self.session.refresh()
                    if page=='cta':
                        from .cta_ui import BitgetCtaManager
                        if real_cta:
                            from .real_probe_client import RealProbeMain
                            if not hasattr(self,'real_main'):
                                self.real_main=RealProbeMain(self.main)
                                from functools import partial
                                self.real_main.open_secondary_page=partial(self.open_secondary_page,real=True)
                            widget=BitgetCtaManager(self.real_main,self.real_main.event_engine)
                            widget.setWindowTitle(window_title('CTA 策略工作台 · 实盘'))
                        else:widget=BitgetCtaManager(self.main,self.main.event_engine)
                    elif page=='backtest':
                        from vnpy_ctabacktester.ui.widget import BacktesterManager
                        from vnpy.trader.utility import get_file_path
                        setting_path=get_file_path(BacktesterManager.setting_filename)
                        try:configured=bool(json.loads(setting_path.read_text(encoding='utf-8')).get('class_name'))
                        except (OSError,ValueError,AttributeError):configured=False
                        widget=BacktesterManager(self.main,self.main.event_engine)
                        if not configured:
                            widget.symbol_line.setText('BITGET_USDT-FUTURES_BTCUSDT.GLOBAL')
                            widget.interval_combo.setCurrentText('1m');widget.size_line.setText('1')
                            widget.rate_line.setText('.0006');widget.slippage_line.setText('0')
                            widget.pricetick_line.setText('.1');widget.capital_line.setText('100000')
                        from .local_research_ui import configure_local_backtester
                        configure_local_backtester(widget,self.research,self.session,configured)
                        from .backtest_terminal import BacktestTerminal
                        widget=BacktestTerminal(widget,self.research)
                    else:
                        from vnpy_datamanager.ui.widget import ManagerWidget
                        widget=ManagerWidget(self.main,self.main.event_engine)
                        from .local_research_ui import configure_local_data
                        configure_local_data(widget,self.session,self.main)
                        from .data_terminal import DataTerminal
                        widget=DataTerminal(widget)
                    self._register_window(key,widget)
                widget=self.windows[key];widget.show();widget.raise_();widget.activateWindow();return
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
        for window in list(self.windows.values()):window.close()
        if self._research is not None:self._research.close()
        self.session.close()
