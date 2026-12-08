"""Actual retained DOM and bridge: mode selection, close routing, confirmations, tags."""
import json,time
from pathlib import Path
import pytest
from test_position_adjust_click import terminal as terminal

def wait_js(app,js,code):
    until=time.monotonic()+4
    while time.monotonic()<until:
        app.processEvents()
        if js(code):return
        time.sleep(.01)
    raise AssertionError('UI condition timeout: '+code)

@pytest.mark.parametrize('side',['long','short'])
@pytest.mark.parametrize('kind',['market','limit'])
def test_real_close_buttons_route_to_confirm_and_selected_quote(terminal,side,kind):
    app,view,recorder,js=terminal
    adapter = Path(__file__).resolve().parents[1] / 'src/ai_quant_factors/bitget/web_terminal/desktop_dialogs.js'
    js(adapter.read_text(encoding='utf-8'))
    p=dict(id='selected',symbol='BTCUSDT',category='USDT-FUTURES',mode='isolated',side=side,qty=.002,available=.001,leverage=2)
    now=time.time()
    data=dict(server_id='s',engine_epoch='e',generated_at=now,symbol='BTCUSDT',ticker={'last': 60000},
        marks=[],strategies=[],form={},positions=[],orders=[],fills=[],logs=[],
        real_account=dict(status='READY',received_at=now,account_id='fake',account=dict(available=0),
            positions=[p],orders=[],fills=[],logs=[],settings=dict(holdMode='hedge_mode'),manual_trading=dict(enabled=True)))
    js('model='+json.dumps(data)+''';window.__calls=[];window.__uiErrors=[];window.addEventListener('error',e=>window.__uiErrors.push(e.message));
      if(!document.getElementById('remoteManage'))document.getElementById('remoteManager').insertAdjacentHTML('beforeend','<button id="remoteManage"></button>');
      window.__api=(path,method,b)=>{window.__calls.push({path,b});if(path==='/v1/commands')return Promise.resolve({phase:'live'});
      const t=b.ticket||{},side=t.side||'long';return Promise.resolve({context:{request_id:b.request_id},
        form:{...t,enabled:true},quotes:{[side]:{quote_id:'q-'+side,confirmation_token:'t',ticket:t,
          payload:{side:side==='long'?'sell':'buy',posSide:side,orderType:t.type,qty:t.quantity,price:t.price,marginMode:t.mode}}},errors:{}});};
      window.__workbench.command({action:'account_route'});document.getElementById('viewReal').click();
      document.documentElement.dataset.connected='true';window.__workbench.lock();''')
    assert not js("document.querySelector('[data-operation=close]').disabled")
    assert not js("document.querySelector('[data-type=market]').disabled")
    js("model=window.__workbench.project(model);model.symbol='BTCUSDT';renderTables();window.__workbench.lock();document.querySelector('[data-close]').click()")
    assert not js('window.__uiErrors.join("\\n")'),js('window.__uiErrors.join("\\n")')
    wait_js(app,js,"window.__calls.some(c=>c.b.ticket?.operation==='close')")
    last=json.loads(js("JSON.stringify(window.__calls.filter(c=>c.b.ticket).at(-1).b.ticket)"))
    assert last['positionId']=='selected' and last['side']==side and last['quantity']=='0.001'
    t=dict(action='inputs',operation='close',positionId='selected',side=side,mode='isolated',type=kind,price='60000',quantity='.001')
    count=js('window.__calls.filter(c=>c.b.ticket).length')
    js('window.__workbench.command('+json.dumps(t)+')')
    wait_js(app,js,'window.__calls.filter(c=>c.b.ticket).length>'+str(count))
    js('window.__workbench.command('+json.dumps(dict(t,action='order'))+')')
    wait_js(app,js,"!!document.querySelector('.operation-confirm[data-ticket-presented]')")
    assert ('平多' if side=='long' else '平空') in js("document.querySelector('.operation-terms').textContent")
    assert js("document.activeElement.hasAttribute('data-confirm-no')")
    assert '0.001 BTC' in js("document.querySelector('.ticket-fields').textContent")
    assert ('市价' if kind == 'market' else '60000 USDT') in js("document.querySelector('.ticket-fields').textContent")
    assert not js("window.__calls.some(c=>c.path==='/v1/commands')")
    js("document.querySelector('[data-confirm-no]').click()")
    wait_js(app,js,"!document.querySelector('.operation-confirm')")
    assert not js("window.__calls.some(c=>c.path==='/v1/commands')")
    js('window.__workbench.command('+json.dumps(dict(t,action='order'))+')')
    wait_js(app,js,"!!document.querySelector('.operation-confirm[data-ticket-presented]')")
    js("document.querySelector('[data-confirm-yes]').click()")
    wait_js(app,js,"window.__calls.some(c=>c.path==='/v1/commands')")
    assert js("window.__calls.filter(c=>c.path==='/v1/commands').length")==1
    assert not js('window.__writes.length')

def test_five_order_tags_are_visible_in_both_tables(terminal):
    app,view,recorder,js=terminal
    o=dict(id='fake',symbol='BTCUSDT',mode='crossed',buy=True,close=False,positionSide='long',leverage=2,orderType='limit',marginCoin='USDT',status='new',active=True,qty=.001,price=60000)
    js('model={route:"BITGET"};document.querySelector("#bottomPanels tbody").innerHTML=orderRows('+json.dumps([o])+')')
    assert json.loads(js("JSON.stringify(Array.from(document.querySelectorAll('.order-tag')).map(e=>e.textContent))"))==['开多','2×','全仓','限价','USDT']
    partial=dict(id='paper-old',symbol='BTCUSDT',mode='crossed',buy=False,close=False,leverage=1,category='USDT-FUTURES',status='全部成交',active=False,qty=.0001,price=61147.9)
    js('model={route:"PAPER"};document.querySelector("#bottomPanels tbody").innerHTML=orderRows('+json.dumps([partial])+',true)')
    assert json.loads(js("JSON.stringify(Array.from(document.querySelectorAll('.order-tag')).map(e=>e.textContent))"))==['开空','1×','全仓','USDT']


def test_chart_only_skeleton_hides_home_workspace(terminal):
    app,view,recorder,js=terminal
    js('document.documentElement.dataset.page="chart-only";document.getElementById("terminalSkeleton").hidden=false;')
    chart_display=js('getComputedStyle(document.querySelector(".terminal-skeleton-chart")).display')
    home_display=js('getComputedStyle(document.querySelector(".terminal-skeleton-workspace")).display')
    assert chart_display=='grid' and home_display=='none'
