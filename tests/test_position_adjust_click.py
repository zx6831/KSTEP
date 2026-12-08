"""Actual DOM button -> retained JS router -> real Qt WebChannel regression."""
import json
import os
from pathlib import Path
import re
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--no-sandbox --disable-gpu')

import pytest
from PySide6 import QtCore, QtWidgets
from PySide6.QtWebEngineWidgets import QWebEngineView
from ai_quant_factors.bitget.remote_desktop import DesktopBridge

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'src/ai_quant_factors/bitget/web_terminal'


class Recorder(DesktopBridge):
    def __init__(self):
        QtCore.QObject.__init__(self)
        self.channels=[]
        self.calls = []
        self._paper_account = 'SIM'

    @QtCore.Slot(str)
    def open(self, raw):
        self.calls.append(json.loads(raw))


@pytest.fixture(params=[False,True],ids=['current-server-js','old-server-js'])
def terminal(request):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    view = QWebEngineView()
    recorder = Recorder()
    original_theme=getattr(app,'terminal_theme',None)
    if original_theme is None:
        from types import SimpleNamespace
        app.terminal_theme=SimpleNamespace(theme='light')
    recorder.install(view.page())
    html = re.sub(r'<script\b[^>]*>.*?</script>', '', (WEB/'index.html').read_text(encoding='utf-8'), flags=re.S)
    setup = '''window.TerminalRemote=true;window.__writes=[];window.__sent=[];
window.ResizeObserver=class {observe(){}};
window.PaperRemote={setTheme:()=>{},start:()=>({command:raw=>{const data=JSON.parse(raw);window.__sent.push(data);window.__workbench.command(data);}})};
document.body.insertAdjacentHTML('beforeend','<div id="remoteManager"><div class="remote-actions"></div><button id="remoteCreate"></button></div><button id="remoteManage"></button>');'''
    wiring = '''window.__workbench=window.RemoteWorkbench.start({snapshot:()=>model,selected:()=>'',render:()=>{},locked:()=>!!window.__locked,api:(...args)=>window.__api(...args),issue:(...args)=>window.__writes.push(args)});'''
    terminal_js=(WEB/'terminal.js').read_text(encoding='utf-8')
    if request.param:
        terminal_js=terminal_js.replace("if(window.TerminalRemote)send('adjust',{id:p.id,symbol:p.native||p.symbol,mode:p.mode,side:p.side});else openEditor(p);",'openEditor(p);')
    html = html.replace('</body>', '<script>'+setup+'</script><script>'+terminal_js+'</script><script>'+(WEB/'workbench.js').read_text(encoding='utf-8')+'</script><script>'+wiring+'</script></body>')
    view.resize(1440, 900)
    view.setHtml(html, QtCore.QUrl.fromLocalFile(str(WEB/'index.html')))

    def js(code):
        values=[]
        view.page().runJavaScript(code, lambda value: values.append(value))
        deadline=time.monotonic()+5
        while not values and time.monotonic()<deadline:
            app.processEvents();time.sleep(.005)
        assert values, 'JavaScript callback timeout'
        return values[0]

    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if js('!!window.RemoteDesktop&&!!window.__workbench'):break
        app.processEvents();time.sleep(.01)
    else:raise AssertionError('Qt WebChannel not ready')
    yield app,view,recorder,js
    view.close();view.deleteLater();app.processEvents()
    if original_theme is None:del app.terminal_theme


@pytest.mark.parametrize('mode,side', [('crossed','long'),('crossed','short'),('isolated','short')])
def test_position_adjust_click_opens_native_management(terminal, mode, side):
    app,view,recorder,js=terminal
    position=dict(id='selected',symbol='BTCUSDT',native='BITGET_USDT-FUTURES_BTCUSDT',
                  mode=mode,side=side,qty=.01,entry=65000,leverage=5)
    data=dict(symbol='BTCUSDT',route='PAPER',account=dict(marginEnabled=True),
              orders=[],positions=[position],positionsKnown=True,form=dict(mode='crossed'))
    js('model='+json.dumps(data)+';renderTables();document.getElementById("openScope").hidden=true;document.querySelector("[data-adjust]").click()')
    deadline=time.monotonic()+.5
    while not recorder.calls and time.monotonic()<deadline:app.processEvents();time.sleep(.005)
    assert len(recorder.calls)==1, 'Position Adjust click never reached the native dialog'
    assert recorder.calls[0]['action']=='adjust' and recorder.calls[0]['id']=='selected'
    assert recorder.calls[0]['view']=='PAPER'
    assert not js('window.__writes.length'), 'Opening a dialog must not submit a mutation'


def test_pending_paper_command_cannot_be_bypassed_by_editing_ticket(terminal):
    _, _, _, js = terminal
    assert js("""(() => {
      window.__locked=true;
      document.documentElement.dataset.connected='true';
      const paper={server_id:'s',engine_epoch:'e',account_id:'SIM',environment:'PAPER',
        route:'PAPER',symbol:'BTCUSDT',marks:[],positions:[],orders:[],fills:[],account:{},
        form:{enabled:true,mode:'crossed',operation:'open',type:'limit',quantity:'.001',
              buyLimits:{known:true,minimum:.0001},sellLimits:{known:true,minimum:.0001}}};
      model=window.__workbench.project(paper);
      window.__workbench.lock();
      document.getElementById('quantityInput').value='.002';
      document.getElementById('quantityInput').dispatchEvent(new Event('input',{bubbles:true}));
      return document.getElementById('longAction').disabled;
    })()""")


def test_switching_ticket_operation_keeps_paper_account_label(terminal):
    _, _, _, js = terminal
    labels = json.loads(js("""JSON.stringify((() => {
      const paper={server_id:'server',engine_epoch:'epoch',account_id:'SIM',
        account_name:'模拟账户1',environment:'PAPER',route:'PAPER',symbol:'BTCUSDT',
        account:{currency:'USDT',marginEnabled:true}, ticker:{last:65000},
        marks:[],positions:[],orders:[],fills:[],
        form:{enabled:true,mode:'crossed',operation:'open',type:'limit',price:'65000',
              quantity:'',quantityStep:.0001}};
      model=window.__workbench.project(paper);
      document.documentElement.dataset.connected='true';
      renderAccount();
      window.__workbench.lock();
      const label=()=>document.getElementById('accountRoute').textContent.trim();
      const before=label();
      document.querySelector('[data-operation=close]').click();
      const whileClosing=label();
      document.querySelector('[data-operation=open]').click();
      return [before,whileClosing,label()];
    })())"""))
    assert labels == ["模拟账户1"] * 3


def test_position_return_uses_gain_loss_colors_and_margin_uses_neutral_amount(terminal):
    _, _, _, js = terminal
    for theme in ('light', 'dark'):
        js(f"document.documentElement.dataset.theme='{theme}'")
        for rate, text, tone in ((8.79, '+8.79%', 'up'), (-8.79, '-8.79%', 'down'), (0, '0.00%', '')):
            result = json.loads(js(f'''JSON.stringify((()=>{{
                model={{symbol:'BTCUSDT',route:'BITGET',account:{{}},orders:[],positionsKnown:true,
                    positions:[{{id:'p',symbol:'BTCUSDT',side:'short',profit_rate_percent:{rate},
                                margin:-4.03446899,margin_coin:'USDT',pnl:.35468}}]}};
                renderTables();
                const roi=document.querySelector('.position-return'), row=roi.closest('tr');
                const margin=roi.parentElement.nextElementSibling, pnl=row.querySelector('.pnl');
                const styles=element=>getComputedStyle(element);
                return {{roi:roi.textContent, tone:roi.classList[1]||'', margin:margin.textContent,
                         roiColor:styles(roi).color, pnlColor:styles(pnl).color,
                         marginColor:styles(margin).color, rowColor:styles(row).color,
                         roiSize:parseFloat(styles(roi).fontSize),pnlSize:parseFloat(styles(pnl).fontSize)}};
            }})())'''))
            assert (result['roi'], result['tone'], result['margin']) == (text, tone, '4.03446899 USDT')
            assert result['marginColor'] == result['rowColor']
            assert result['roiSize'] > result['pnlSize']
            assert (result['roiColor'] == result['rowColor']) is (rate == 0)
            assert (result['roiColor'] == result['pnlColor']) is (rate > 0)


def test_home_poll_retains_display_and_disables_stale_position_actions(terminal):
    _, _, _, js = terminal
    position = dict(id='short', symbol='BTCUSDT', side='short', mode='crossed', qty=.001,
                    margin_coin='USDT', pnl=2.25, profit_rate_percent=8.79, available=.001)
    snapshot = dict(guard=['REAL', 'epoch', 'a'], account_id='a', theme='light', period='15m', bars=[],
                    route='BITGET', environment='REAL', symbol='BTCUSDT', positions=[position], positionsKnown=True,
                    orders=[], fills=[], marks=[], account=dict(currency='USD', display_equity=102.48, available=70),
                    asks=[dict(price=60420, qty=1)], bids=[], ticker=dict(last=60417, mark_price=60416),
                    form=dict(mode='crossed', operation='open', type='limit', price='60000', quantity='0.001',
                              leverage='3×', costBuy=.5, costSell=.6, enabled=False, quantityStep='0.0001'))

    def update(**changes):
        payload = dict(snapshot, **changes)
        js('receive('+json.dumps(json.dumps(payload))+');paintHome()')

    js("performance.now=()=>100;lastLocalInput=0")
    update()
    assert js("document.getElementById('quantityInput').value") == '0.001'
    update(positions=[], positionsKnown=False, account=dict(currency='USD'), asks=[], ticker={},
           form=dict(snapshot['form'], leverage='—', costBuy=None, costSell=None))
    assert js("document.querySelector('.position-return').textContent") == '+8.79%'
    assert js("document.querySelector('[data-close]').disabled&&model.positions.length===0")
    assert js("document.querySelector('.last-price').textContent") == '60,417.0'
    assert js("document.querySelector('.account-balance').textContent.includes('102.48')")
    assert js("Number(document.getElementById('longEstimate').textContent)") == 0.5
    update(positions=[dict(position, pnl=None, profit_rate_percent=-1.25)],
           account=dict(currency='USD', display_equity=99), ticker=dict(last=60123))
    assert js("document.querySelector('.position-return').textContent") == '-1.25%'
    assert js("document.querySelector('#positions [data-record]').cells[3].textContent") == '—'
    assert js("document.querySelector('.last-price').textContent") == '60,123.0'
    update(positions=[])
    assert js("!document.querySelector('#positions [data-record]')")
    update(guard=['REAL', 'epoch', 'b'], account_id='b', positions=[], positionsKnown=False, account={})
    assert js("!document.querySelector('.account-balance').textContent.includes('102.48')")


def test_native_layer_uses_real_positions_and_rejects_stale_ids(terminal, monkeypatch):
    from types import SimpleNamespace
    from ai_quant_factors.bitget.remote_desktop import DesktopBridge
    from ai_quant_factors.bitget import margin_management_ui
    app,view,recorder,js=terminal
    desktop=DesktopBridge.__new__(DesktopBridge);QtCore.QObject.__init__(desktop)
    desktop.windows={};desktop.main=object();calls=[];warnings=[];opened=[]
    p=dict(id='selected',symbol='ETHUSDT',category='USDT-FUTURES',mode='isolated',side='short')
    def snapshot():
        now=time.time()
        calls.append('refresh')
        return dict(server_id='server',generated_at=now,positions=[],
                    real_account=dict(account_id='REAL_fixture',status='READY',received_at=now,positions=[p]))
    desktop.session=SimpleNamespace(refresh=snapshot)
    monkeypatch.setattr(QtWidgets.QMessageBox,'warning',lambda parent,title,message:warnings.append(message))
    monkeypatch.setattr(margin_management_ui,'open_management_dialog',lambda main,parent,scope,route:opened.append((scope,route)) or object())
    desktop.open(json.dumps(dict(action='adjust',view='REAL',id='selected')))
    assert len(opened)==1 and opened[0][1]=='BITGET' and opened[0][0].pos_side=='short'
    assert opened[0][0].symbol=='ETHUSDT'
    desktop.open(json.dumps(dict(action='adjust',view='PAPER',id='gone')))
    desktop.open(json.dumps(dict(action='adjust',view='REAL',id='selected',
                                position_context=['server',None,'REAL_previous',None])))
    assert len(opened)==1 and calls==['refresh','refresh','refresh']
    assert len(warnings)==2 and '上下文已变化' in warnings[-1]


def test_web_dialog_uses_theme_surfaces_and_omits_runtime_notes(terminal):
    app,view,recorder,js=terminal
    js("document.documentElement.dataset.theme='dark';window.__workbench.command({action:'menu'})")
    result=json.loads(js("JSON.stringify((()=>{const d=document.getElementById('workbenchDialog'),s=getComputedStyle(d);return {bg:s.backgroundColor,color:s.color,text:d.innerText};})())"))
    assert result['bg'] not in ('rgb(255, 255, 255)','rgba(0, 0, 0, 0)')
    assert '后台PID' not in result['text'] and '关闭此GUI' not in result['text']
    assert '账户切换' in result['text']


@pytest.mark.parametrize('trigger',['native-confirmation','settings-push'])
def test_confirmed_settings_invalidate_cached_form_without_another_user_input(terminal,trigger):
    app,view,recorder,js=terminal
    js('''model={server_id:'s',engine_epoch:'e',marks:[],strategies:[],real_account:{status:'READY'},
        paper_management:{settings:{symbolConfigList:[{marginMode:'crossed',leverage:'1'}]}},
        form:{mode:'crossed',enabled:true,leverage:'1×',leverageLong:1,leverageShort:1}};
        window.__priceCalls=0;window.__backendLeverage=1;
        window.__api=(path,method,body)=>{window.__priceCalls++;return Promise.resolve({
            context:{server_id:'s',engine_epoch:'e',request_id:body.request_id},
            form:{mode:'crossed',enabled:true,leverage:window.__backendLeverage+'×',leverageLong:window.__backendLeverage}});};
        window.__workbench.project(model);window.__workbench.command({action:'inputs',mode:'crossed'});''')
    def wait_for(code):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            app.processEvents()
            if js(code):return
            time.sleep(.01)
        raise AssertionError('Leverage form did not refresh')
    wait_for('window.__priceCalls===1')
    assert js('window.__workbench.project(model).form.leverage')=='1×'
    js('window.__backendLeverage=10')
    if trigger=='native-confirmation':
        recorder.management_changed.emit(json.dumps(dict(status='confirmed',view='PAPER',account_id='SIM',server_id='s',engine_epoch='e')))
    else:
        js("model.paper_management.settings.symbolConfigList[0].leverage='10';window.__workbench.project(model)")
    wait_for('window.__priceCalls===2')
    assert js('window.__workbench.project(model).form.leverage')=='10×'
    recorder.management_changed.emit(json.dumps(dict(status='confirmed',view='REAL',account_id='other',server_id='s',engine_epoch='e')))
    deadline=time.monotonic()+.25
    while time.monotonic()<deadline:app.processEvents();time.sleep(.01)
    assert js('window.__priceCalls')==2 and not js('window.__writes.length')


def test_real_projection_does_not_inherit_paper_form_logs_or_orders(terminal):
    app,view,recorder,js=terminal
    data=dict(server_id='s',engine_epoch='e',generated_at=time.time(),environment='PAPER',account_id='SIM',route='PAPER',
        positions=[],orders=[dict(id='PAPER.fake')],fills=[],logs=[dict(source='PAPER',message='paper-only')],
        strategies=[],marks=[],form=dict(costBuy=999,leverage='50×',quantityStep='.01'),paper_management=dict(fake=True),
        real_account=dict(status='READY',received_at=time.time(),account_id='REAL_fake',account=dict(equity=4.99,display_equity=5,available=5),
            positions=[],orders=[dict(id='REAL.fake')],fills=[],logs=[dict(source='BITGET',message='real-only')],manual_trading=dict(enabled=True)))
    js('model='+json.dumps(data)+';window.__workbench.command({action:"account_route"});document.getElementById("viewReal").click()')
    result=json.loads(js('JSON.stringify(window.__workbench.project(model))'))
    assert result['environment']=='REAL' and result['account_id']=='REAL_fake'
    assert result['orders']==[dict(id='REAL.fake')] and result['logs']==[dict(source='BITGET',message='real-only')]
    assert result['paper_management'] is None and result['strategies']==[]
    assert result['form']['leverage']=='—' and 'costBuy' not in result['form']
    js('model.route="BITGET";model.form.pending=false;document.getElementById("leverageBtn").disabled=false;document.getElementById("leverageBtn").click()')
    deadline=time.monotonic()+1
    while not recorder.calls and time.monotonic()<deadline:app.processEvents();time.sleep(.005)
    assert recorder.calls and recorder.calls[-1]['action']=='adjust' and recorder.calls[-1]['view']=='REAL'


def test_web_real_adjust_uses_selected_instrument_and_disables_stale_rows(terminal):
    _, _, _, js = terminal
    js("""window.RemoteDesktop=null;
       window.__api=(path,method,body)=>{
         window.__previews??=[];
         window.__commits??=[];
         if(body.action==='real.margin.preview')window.__previews.push(body.ticket.scope);
         if(body.action==='real.margin.commit')window.__commits.push(body);
         return Promise.resolve({context:{request_id:body.request_id},before:'3',expected:'5',
                                 currency:'x',message:'stub',form:{}});
       };
       const stamp=Date.now()/1000;
       model={server_id:'s',engine_epoch:'e',generated_at:stamp,symbol:'BTCUSDT',
         marks:[],strategies:[],form:{mode:'crossed'},real_account:{account_id:'REAL_fixture',
         status:'READY',received_at:stamp,positions_valid_until:stamp+15,
         positions:[{id:'eth',symbol:'ETHUSDT',category:'USDT-FUTURES',mode:'isolated',side:'long'}],
         orders:[],fills:[]}};
       window.__workbench.command({action:'account_route'});
       document.getElementById('viewReal').click();
       window.__workbench.command({action:'adjust',id:'eth',symbol:'BTCUSDT',side:'short'});
       document.getElementById('marginForm').dispatchEvent(new Event('submit',{cancelable:true}));
    """)
    assert json.loads(js("JSON.stringify(window.__previews)")) == [
        dict(symbol='ETHUSDT',margin_mode='isolated',pos_side='long')]
    assert js("document.getElementById('managementMode').disabled")
    assert js("document.getElementById('managementSide').disabled")
    assert js("!document.getElementById('confirmManagement').disabled")
    js("""document.getElementById('confirmManagement').click();
          model.real_account.received_at-=60;
          document.querySelector('[data-confirm-yes]').click();""")
    assert js("window.__commits.length") == 0
    js("document.getElementById('marginForm').dispatchEvent(new Event('submit',{cancelable:true}))")
    assert js("window.__previews.length") == 1
    assert js("document.getElementById('confirmManagement').disabled")
    assert not js("window.__workbench.project(model).positionsKnown")
    js("""model.real_account.received_at=Date.now()/1000;
          model.generated_at=model.real_account.received_at;
          model.real_account.positions=[];""")
    assert js("window.__workbench.project(model).positionsKnown")
    assert js("window.__workbench.project(model).positions.length")==0
