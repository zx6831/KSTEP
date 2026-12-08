"""Remote viewer using original Qt pages; no local execution engine or shutdown."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import subprocess
import time
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DLL_HANDLES = []
logger = logging.getLogger('ai_quant_factors.bitget.gui')


def _configure_logging(client_root: Path | None) -> None:
    root_logger = logging.getLogger()
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] [%(threadName)s] %(name)s: %(message)s')
    if not root_logger.handlers:
        root_logger.setLevel(logging.INFO)
        stderr_handler = logging.StreamHandler(sys.stderr)
        stderr_handler.setFormatter(fmt)
        root_logger.addHandler(stderr_handler)
    if client_root is not None:
        try:
            client_root.mkdir(parents=True, exist_ok=True)
            log_path = client_root / 'gui.log'
            if not any(isinstance(h, RotatingFileHandler) and Path(getattr(h, 'baseFilename', '')) == log_path
                       for h in root_logger.handlers):
                file_handler = RotatingFileHandler(log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding='utf-8')
                file_handler.setFormatter(fmt)
                root_logger.addHandler(file_handler)
        except OSError:
            pass
    for noisy in ('httpx', 'httpcore', 'urllib3'):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main(smoke_hook=None):
    parser = argparse.ArgumentParser(description="PAPER远程终端；关闭窗口不停止后台")
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--data-root", default=str(ROOT / ".paper-server"), help="仅本机自动登录用的独立后台目录")
    parser.add_argument("--smoke-report", help="自动检查页面并退出，将结果写到此文件")
    parser.add_argument("--capture", help="smoke时保存窗口截图")
    parser.add_argument("--no-start-server",action="store_true",help="后台未启动时不自动启动本机后台")
    parser.add_argument('--browser-pages',action='store_true',help='使用浏览器备用面板；默认复用成熟原生Qt页面')
    parser.add_argument('--client-root',default=str(ROOT/'.remote-client'),help='仅保存本机界面偏好，不保存交易账户')
    parser.add_argument('--local-test',action='store_true',help='本机隔离工作台，桌面行情使用合成测试数据')
    args = parser.parse_args()
    url = urlparse(args.url)
    if url.username or url.password or url.query or url.fragment or url.path not in ("", "/"):
        parser.error("--url只接受服务根地址，不能携带凭证、参数或路径")
    if url.scheme not in {"http", "https"} or not url.hostname:
        parser.error("必须使用HTTP(S)地址")
    local = url.hostname in {"127.0.0.1", "localhost"}
    if args.local_test and not (local and args.no_start_server):
        parser.error('--local-test 需要现有的本机隔离后台')
    if args.local_test:
        os.environ['LOCAL_RESEARCH_OFFLINE']='1'
    if sys.platform == 'win32':
        os.environ.setdefault('QSG_RHI_BACKEND', 'd3d11')
    args.data_root=str(Path(args.data_root).resolve())
    if args.smoke_report:
        args.smoke_report=str(Path(args.smoke_report).resolve())
    if args.capture:
        args.capture=str(Path(args.capture).resolve())
    if url.scheme == "http" and not local:
        parser.error("非本机连接必须使用HTTPS，或先建立本机SSH/VPN隧道")

    # The familiar GUI entry may start a detached service, never own its lifetime.
    if local and not args.no_start_server and (url.port or 80)==8765:
        import httpx
        def alive():
            try:
                with httpx.Client(trust_env=False,timeout=.7) as client:
                    return client.get(args.url.rstrip('/')+'/health/live').status_code==200
            except httpx.HTTPError:return False
        if not alive():
            data_root=Path(args.data_root).resolve();data_root.mkdir(parents=True,exist_ok=True)
            with (data_root/'launcher.log').open('a',encoding='utf-8') as stream:
                flags=(subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP) if os.name=='nt' else 0
                subprocess.Popen([sys.executable,str(ROOT/'scripts/run_paper_server.py'),'--data-root',str(data_root)],
                    cwd=ROOT,stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,
                    creationflags=flags,start_new_session=os.name!='nt')
            deadline=time.monotonic()+30
            while time.monotonic()<deadline and not alive():time.sleep(.25)

    sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
    from ai_quant_factors.bitget.qt_env import ensure_overlay_scrollbars_flag
    ensure_overlay_scrollbars_flag()

    import PySide6
    from PySide6.QtCore import QCoreApplication, Qt, QTimer, QUrl
    if not (sys.platform == 'win32' and args.local_test):
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    pyside = Path(PySide6.__file__).resolve().parent
    plugins = pyside / "plugins"
    os.environ["QT_PLUGIN_PATH"] = str(plugins)
    os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins / "platforms")
    os.environ["PATH"] = str(pyside) + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        DLL_HANDLES.append(os.add_dll_directory(str(pyside)))
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QStackedWidget
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
    from PySide6.QtWebEngineWidgets import QWebEngineView

    sys.path[:0] = [str(ROOT / 'src'), str(ROOT)]
    from ai_quant_factors.bitget.branding import PRODUCT_NAME, set_app_brand, set_taskbar_identity, window_title

    set_taskbar_identity()
    app = QApplication(sys.argv[:1])
    set_app_brand(app)
    # Explicit fonts also keep the native loading surface readable in Windows previews.
    from PySide6.QtGui import QColor, QFontDatabase
    for filename in ('msyh.ttc','msyhbd.ttc','bahnschrift.ttf'):
        font_path=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/filename
        if font_path.is_file():QFontDatabase.addApplicationFont(str(font_path))
    desktop=None
    client_root=None if args.browser_pages else Path(args.client_root).resolve()
    token_path = Path(args.data_root) / 'api_token'
    auto_login = local and token_path.is_file()
    # Let loopback login and WebEngine's first snapshot use the tunnel first.
    defer_stream = client_root is not None and auto_login
    _configure_logging(client_root)
    logger.info('GUI starting: url=%s local_test=%s browser_pages=%s client_root=%s',
                args.url, args.local_test, args.browser_pages, client_root)
    token = token_path.read_text(encoding='utf-8').strip() if auto_login else None
    if client_root is not None:
        (client_root/'.vntrader').mkdir(parents=True,exist_ok=True)
        os.chdir(client_root)
        from ai_quant_factors.bitget.terminal_design import apply_terminal_theme,install_secondary_page_styles
        apply_terminal_theme(app).set_preference(client_root/'appearance.json');install_secondary_page_styles()
        from ai_quant_factors.bitget.remote_desktop import ConnectionGuard, DesktopBridge
        desktop=DesktopBridge(args.url,token,app,offline_chart=args.local_test,defer_stream=defer_stream)
        app.aboutToQuit.connect(desktop.close)
        app.stream_connection_guard=ConnectionGuard(desktop, app)
        app.installEventFilter(app.stream_connection_guard)
        desktop.session.on_connection.append(app.stream_connection_guard.changed.emit)

    def start_deferred_stream(trigger):
        if defer_stream and desktop.session.start_stream():
            logger.info('Starting deferred native stream: trigger=%s', trigger)

    if client_root is None:
        profile = QWebEngineProfile(app)
    else:
        # Qt requires a named profile for disk caching. Keep roots isolated.
        profile_id = sha256(os.fsencode(os.path.normcase(client_root))).hexdigest()
        profile = QWebEngineProfile('paper-remote-'+profile_id, app)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    if client_root is not None:
        profile.setCachePath(str(client_root / 'web-cache'))
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    if desktop:
        # HTTPS login happens in the retained board. Share its HttpOnly session
        # with native HTTP facades through Qt, never through page JavaScript.
        def native_cookie(cookie,removed=False):
            if bytes(cookie.name())!=b'paper_session' or cookie.domain().lstrip('.')!=url.hostname:return
            if removed:
                desktop.session.http.cookies.clear()
            else:
                desktop.session.http.cookies.set('paper_session',bytes(cookie.value()).decode('ascii'),
                    domain=url.hostname,path='/')
        profile.cookieStore().cookieAdded.connect(native_cookie)
        profile.cookieStore().cookieRemoved.connect(lambda c:native_cookie(c,True))
    def download(request):
        path,_=QFileDialog.getSaveFileName(None,'保存导出数据',request.suggestedFileName(),'CSV (*.csv);;All files (*)')
        if path:
            target=Path(path)
            request.setDownloadDirectory(str(target.parent));request.setDownloadFileName(target.name);request.accept()
        else:request.cancel()
    profile.downloadRequested.connect(download)
    windows = []
    errors = []

    class Page(QWebEnginePage):
        def acceptNavigationRequest(self,target,kind,is_main):
            if not is_main:return True
            allowed=(target.scheme(),target.host(),target.port(443 if target.scheme()=='https' else 80))==(
                url.scheme,url.hostname,url.port or (443 if url.scheme=='https' else 80))
            if allowed:
                owner=self.parent()
                overlay=getattr(owner.window(),'loading_overlay',None) if owner is not None and hasattr(owner,'window') else None
                if overlay is not None:
                    overlay.set_mode('chart' if 'view=chart' in target.query() else 'terminal')
            return allowed

        def javaScriptConsoleMessage(self, level, message, line, source):
            if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
                logger.error('WebEngine JS error: %s:%s: %s', source, line, message)
                errors.append(f"{source}:{line}: {message}")

        def createWindow(self, _kind):
            return window(chart_only=True).centralWidget().page()

    class PageHostStack(QStackedWidget):
        def __init__(self, home_view, parent=None):
            super().__init__(parent)
            self.home_view = home_view
            self.addWidget(home_view)

        def page(self):
            return self.home_view.page()

        def setUrl(self, target_url):
            return self.home_view.setUrl(target_url)

        def url(self):
            return self.home_view.url()

    class ClientWindow(QMainWindow):
        def closeEvent(self,event):
            super().closeEvent(event)
            if event.isAccepted() and windows and self is windows[0]:app.quit()

    def window(chart_only=False):
        win = ClientWindow()
        win.setWindowIcon(app.windowIcon())
        view = QWebEngineView(win)
        view.setPage(Page(profile, view))
        from ai_quant_factors.bitget.appearance import colors as _theme_colors
        _tc = getattr(app, 'terminal_theme', None)
        _init_theme = (_tc.theme if _tc is not None else app.property('terminalTheme')) or 'light'
        def _sync_page_theme(t, p=view.page()):
            p.setBackgroundColor(QColor(_theme_colors(t)['bg']))
            scripts = p.scripts()
            for old in scripts.find('kstep-initial-theme'):
                scripts.remove(old)
            sc = QWebEngineScript()
            sc.setName('kstep-initial-theme')
            sc.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            sc.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            sc.setSourceCode(f"window.ctaTheme = {json.dumps(t)};")
            scripts.insert(sc)
        _sync_page_theme(_init_theme)
        if _tc is not None:
            _tc.changed.connect(_sync_page_theme)
        view.page().windowCloseRequested.connect(win.close)
        if desktop:desktop.install(view.page())
        section = 'K 线' if chart_only else '交易工作台'
        win.setWindowTitle(window_title(section, local_test=args.local_test))
        if not chart_only and desktop is not None:
            stack = PageHostStack(view, win)
            win.page_stack = stack
            win.home_view = view
            win.setCentralWidget(stack)
            desktop.attach_main_window(win, stack, view)
        else:
            win.home_view = view
            win.setCentralWidget(view)
        if chart_only:
            def update_chart_title(title):
                if title.startswith(PRODUCT_NAME + ' · ') and title.endswith(' · K 线'):
                    win.setWindowTitle(title + ' · 本地测试' if args.local_test else title)

            view.titleChanged.connect(update_chart_title)
        if desktop or auto_login:
            from ai_quant_factors.bitget.client_loading import ClientLoadingOverlay
            win.loading_overlay=ClientLoadingOverlay(view, mode='chart' if chart_only else 'terminal')
            win.loading_timer=QTimer(win);win.loading_timer.setInterval(250)
            loading_check=[False]

            def loading_checked(raw):
                loading_check[0]=False
                if raw:
                    logger.info('WebEngine workspace ready; hiding loading overlay (chart_only=%s)', chart_only)
                    win.loading_timer.stop();win.loading_overlay.finish()
                    if not chart_only:
                        start_deferred_stream('workspace_ready')

            def check_loading():
                if loading_check[0]:return
                loading_check[0]=True
                view.page().runJavaScript("""
                    (() => {
                      const login = document.getElementById('remoteLogin');
                      return !!((login && !login.hidden) ||
                        (document.documentElement?.dataset.connected === 'true' &&
                          (!window.DesktopChart || window.DesktopChart.ready())));
                    })()
                """,loading_checked)

            def page_loaded(ok):
                logger.info('WebEngine page loadFinished: ok=%s chart_only=%s url=%s', ok, chart_only, view.url().toString())
                if ok:
                    win.loading_overlay.set_stage('正在同步行情与图表','等待首个可用图表画面')
                    win.loading_timer.start()
                else:
                    win.loading_timer.stop()
                    win.loading_overlay.finish()
                    if not chart_only:
                        start_deferred_stream('page_load_failed')

            win.loading_timer.timeout.connect(check_loading)
            view.loadFinished.connect(page_loaded)
        if desktop:
            view.loadFinished.connect(lambda ok:win.statusBar().showMessage('连接失败；Ctrl+Alt+B 打开回测，Ctrl+Alt+D 打开数据管理。') if not ok else win.statusBar().clearMessage())
        if desktop:
            research_menu=win.menuBar().addMenu('本地研究')
            win.research_menu=research_menu
            win.research_actions=[]
            for title,key in (('回测与策略开发','backtest'),('历史数据管理','data')):
                action=research_menu.addAction(title)
                action.setShortcut('Ctrl+Alt+B' if key=='backtest' else 'Ctrl+Alt+D');win.addAction(action)
                win.research_actions.append(action)
                action.triggered.connect(lambda checked=False,key=key:desktop.open(json.dumps(dict(action='nav',page=key))))
            win.menuBar().hide()
        win.resize(1500, 940)
        windows.append(win)
        win.show()
        return win

    win = window()
    win.remote_desktop=desktop
    win.paper_console_errors = errors
    # Only the loopback launcher reads this existing credential. A transient
    # login failure must not strand an otherwise connected client at a token form.
    if auto_login:
        from ai_quant_factors.bitget.client_autologin import LoopbackAutoLogin
        login = LoopbackAutoLogin(profile.cookieStore(), args.url, token, app, timeout=15)
        win.auto_login = login
        loaded = [False]

        def authenticated():
            logger.info('Loopback auto-login ready; navigating WebEngine to %s', args.url)
            win.statusBar().clearMessage()
            if hasattr(win,'loading_overlay'):
                win.loading_overlay.set_stage('正在加载工作台','连接已建立')
            if not loaded[0]:
                loaded[0] = True
                if defer_stream:
                    QTimer.singleShot(15000, lambda: start_deferred_stream('workspace_timeout'))
                win.centralWidget().setUrl(QUrl(args.url))

        login.ready.connect(authenticated)
        if hasattr(win,'loading_overlay'):
            login.retrying.connect(lambda text:win.loading_overlay.set_stage('正在重新连接',text))
        else:
            login.retrying.connect(win.statusBar().showMessage)
        app.aboutToQuit.connect(login.stop)
        QTimer.singleShot(0, login.start)
    else:
        QTimer.singleShot(250, lambda: win.centralWidget().setUrl(QUrl(args.url)))
    if smoke_hook is not None:
        smoke_hook(win, app)
    if args.smoke_report:
        attempts = [0]
        def checked(raw):
            data = json.loads(raw) if raw else {}
            attempts[0] += 1
            if not data.get("connected") and attempts[0] < 80:
                QTimer.singleShot(250, check)
                return
            data.update(console_errors=errors, vnpy_imports=[n for n in sys.modules if n.startswith("vnpy")],
                        native_pages=desktop is not None,local_execution_created=False)
            Path(args.smoke_report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.smoke_report).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            if args.capture:
                win.grab().save(args.capture)
            local_ok = not args.local_test or (data.get('market_source') == 'SYNTHETIC_OFFLINE'
                                              and data.get('chart_switch'))
            logger.info('Smoke check completed: connected=%s attempts=%d errors=%d local_ok=%s',
                        data.get('connected'), attempts[0], len(errors), local_ok)
            app.exit(0 if data.get("connected") and not errors and local_ok else 1)
        def check():
            summary = "{connected:document.documentElement?.dataset.connected==='true',status:document.getElementById('remoteStatus')?.textContent,manager:!!document.getElementById('remoteManager'),market:document.querySelector('.market-price')?.textContent,strategies:document.getElementById('strategyDetails')?.textContent}"
            if args.local_test:
                probe = """(() => {
                  const report = SUMMARY;
                  if (report.connected) {
                    report.market_source = model.market_source;
                    report.chart_periods = Object.keys(model.charts);
                    if (!state.expanded) toggleView();
                    const hour = document.querySelector('[data-period="60"]');
                    hour.click();
                    renderCandle();
                    report.chart_switch = hour.classList.contains('active') && model.period === '1h' &&
                      !!document.querySelector('#candleChart [data-chart-volume]');
                  }
                  return JSON.stringify(report);
                })()"""
                script = probe.replace('SUMMARY', summary)
            else:
                script = 'JSON.stringify(' + summary + ')'
            win.centralWidget().page().runJavaScript(script, checked)
        QTimer.singleShot(1500, check)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
