"""Actual retained DOM: interruption, focus, stable actions and frame scheduling."""
import json
import time

import pytest

from test_position_adjust_click import WEB, terminal


def wait_for_js(js, expression):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if js(expression):
            return
        time.sleep(.01)
    pytest.fail(f'Condition did not become true: {expression}')


def test_sidebar_collapse_reflows_chart_and_position_close_reopens_ticket(terminal):
    app, view, _, js = terminal
    view.show()
    app.processEvents()
    setup_symbol_snapshots(js)
    js("""receive({...window.symbolSnapshot,account:{marginEnabled:true},positionsKnown:true,
      positions:[{id:'p',symbol:'BTCUSDT',mode:'isolated',side:'long',qty:.01,entry:65000}]});
      $('viewToggle').click();stopMarketViewTransition();
      window.sidebarWidth=q('.side-panel').offsetWidth;
      window.columnWidth=q('.market-column').offsetWidth;
      window.chartWidth=$('candleChart').clientWidth;""")
    try:
        assert js("""$('sidebarToggle').focus();$('sidebarToggle').click();
          $('tradeSidebar').inert&&$('sidebarReopen').offsetWidth>0&&
          $('tradeWorkspace').getAnimations().some(a=>a.transitionProperty==='grid-template-columns')&&
          $('sidebarReopen').getAttribute('aria-expanded')==='false'&&
          document.activeElement===$('sidebarReopen')&&localStorage.getItem('kstep.sidebarCollapsed')==='true'""")
        wait_for_js(js, "$('candleChart').viewBox.baseVal.width===chartWidth+sidebarWidth")
        wait_for_js(js, "$('tradeSidebar').hidden&&q('.market-column').offsetWidth===columnWidth+sidebarWidth")
        assert js("""$('sidebarReopen').click();
          q('.side-panel').offsetWidth===sidebarWidth&&$('sidebarReopen').hidden&&
          $('sidebarToggle').getAttribute('aria-expanded')==='true'&&
          document.activeElement===$('sidebarToggle')&&localStorage.getItem('kstep.sidebarCollapsed')==='false'""")
        wait_for_js(js, "$('candleChart').viewBox.baseVal.width===chartWidth")
        assert js("""$('sidebarToggle').click();q('#positions [data-close="p"]').click();
          q('.side-panel').offsetWidth===sidebarWidth&&!$('orderForm').hidden&&
          localStorage.getItem('kstep.sidebarCollapsed')==='false'&&window.__sent.at(-1).action==='close_position'""")
    finally:
        js("localStorage.removeItem('kstep.sidebarCollapsed');")


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_bottom_splitter_resizes_clamps_and_restores_in_both_views(terminal, theme):
    app, view, _, js = terminal
    if theme == 'dark':
        view.resize(1180, 830)
    view.show()
    app.processEvents()
    setup_symbol_snapshots(js)
    js(f"window.symbolSnapshot.theme='{theme}';")
    js("""window.layoutErrors=[];
      const reportError=console.error.bind(console);
      console.error=(...args)=>{layoutErrors.push(args.join(' '));reportError(...args);};
      addEventListener('error',event=>layoutErrors.push(event.message));
      addEventListener('unhandledrejection',event=>layoutErrors.push(String(event.reason)));
      receive(window.symbolSnapshot);""")
    try:
        assert js("""(() => {
          const splitter=$('bottomSplitter'),panels=$('bottomPanels');
          window.bottomHeight=()=>panels.offsetHeight;
          window.initialHeight=bottomHeight();
          let captured=null;
          splitter.setPointerCapture=id=>{captured=id;};
          splitter.hasPointerCapture=id=>captured===id;
          splitter.releasePointerCapture=()=>{captured=null;};
          window.splitterPointer=(type,offset,target=splitter)=>target.dispatchEvent(new PointerEvent(type,
            {bubbles:true,pointerId:41,isPrimary:true,button:0,clientY:initialHeight+offset}));
          splitterPointer('pointerdown',0);splitterPointer('pointermove',-3);splitterPointer('pointerup',-3);
          splitterPointer('pointerdown',0,$('bottomToggle'));splitterPointer('pointerup',-30,$('bottomToggle'));
          return captured===null&&bottomHeight()===initialHeight&&
            localStorage.getItem('kstep.bottomPanelHeight')===null;
        })()""")
        js("splitterPointer('pointerdown',0);splitterPointer('pointermove',-2000);")
        wait_for_js(js, 'bottomHeight()>initialHeight')
        assert js("""splitterPointer('pointerup',-2000);
          bottomHeight()<=Math.ceil($('tradeWorkspace').offsetHeight*.55)&&
          Number(localStorage.getItem('kstep.bottomPanelHeight'))===bottomHeight()&&
          $('bottomSplitter').getBoundingClientRect().top-q('.ticker').getBoundingClientRect().bottom>=240""")
        js("""window.maximumHeight=bottomHeight();
          splitterPointer('pointerdown',0);splitterPointer('pointermove',maximumHeight-100);""")
        wait_for_js(js, 'bottomHeight()===120')
        assert js("""splitterPointer('pointercancel',maximumHeight-100);
          bottomHeight()===maximumHeight&&Number(localStorage.getItem('kstep.bottomPanelHeight'))===maximumHeight""")
        assert js("""window.savedHeight=bottomHeight();
          splitterPointer('pointerdown',0);splitterPointer('pointermove',2000);splitterPointer('pointerup',2000);
          bottomHeight()===0&&localStorage.getItem('kstep.bottomCollapsed')==='true'&&
          Number(localStorage.getItem('kstep.bottomPanelHeight'))===savedHeight""")
        assert js("""$('bottomToggle').click();
          localStorage.getItem('kstep.bottomCollapsed')==='false'""")
        wait_for_js(js, 'bottomHeight()===savedHeight')
        assert js("""(() => {
          const button=$('bottomToggle').getBoundingClientRect();
          return Math.abs(button.top+button.height/2-$('bottomPanels').getBoundingClientRect().top-10)<1;
        })()""")
        assert js("""$('viewToggle').click();stopMarketViewTransition();
          $('bottomToggle').click();$('bottomPanels').inert&&$('bottomToggle').offsetHeight>0&&
          $('bottomToggle').getAttribute('aria-expanded')==='false'&&$('bottomToggle').title==='展开底部面板'""")
        wait_for_js(js, 'bottomHeight()===0')
        wait_for_js(js, "$('candleChart').viewBox.baseVal.height===$('candleChart').clientHeight")
        assert js("""$('bottomToggle').click();
          $('bottomToggle').getAttribute('aria-expanded')==='true'""")
        wait_for_js(js, 'bottomHeight()===savedHeight')
        wait_for_js(js, "$('candleChart').viewBox.baseVal.height===$('candleChart').clientHeight")
        assert js('JSON.stringify(layoutErrors)') == '[]'
    finally:
        js("localStorage.removeItem('kstep.bottomPanelHeight');localStorage.removeItem('kstep.bottomCollapsed');")


def test_collapsed_panels_release_drawings_and_skip_live_updates(terminal):
    app, view, _, js = terminal
    view.show()
    app.processEvents()
    setup_symbol_snapshots(js)
    js("""window.testPosition={id:'visible',symbol:'BTCUSDT',mode:'crossed',side:'long',qty:.01,entry:65000};
      receive({...window.symbolSnapshot,positionsKnown:true,positions:[testPosition]});
      window.sliderReleased=false;window.sliderPaused=false;
      quantumSurface={pause(){sliderPaused=true},destroy(){sliderReleased=true},setState(){}};
      quantumPlaying=true;
      $('sidebarToggle').click();$('bottomToggle').click();""")
    try:
        assert js("sliderPaused&&$('tradeSidebar').inert&&$('bottomPanels').inert")
        wait_for_js(js, "$('tradeSidebar').hidden&&$('bottomPanels').hidden")
        assert js("sliderReleased&&quantumSurface===null&&$('positions').childElementCount===0")
        assert js("""(() => {
          const observer=new MutationObserver(()=>{});
          for(const id of ['tradeSidebar','bottomPanels'])observer.observe($(id),{attributes:true,childList:true,characterData:true,subtree:true});
          for(let i=0;i<3;i++){
            receive({...window.symbolSnapshot,form:{...symbolSnapshot.form,price:70000+i},
              positionsKnown:true,positions:[{...testPosition,id:'latest'+i}]});
            window.__workbench.lock();
          }
          const mutations=observer.takeRecords();observer.disconnect();
          return mutations.length===0&&model.positions[0].id==='latest2';
        })()""")
        assert js("""$('sidebarReopen').click();$('bottomToggle').click();
          !!q('#positions [data-record=latest2]')&&$('priceInput').value==='70002'""")
    finally:
        js("localStorage.removeItem('kstep.sidebarCollapsed');localStorage.removeItem('kstep.bottomCollapsed');")


def test_initial_light_slider_paints_zero_percent_when_first_visible(terminal):
    app, view, _, js = terminal
    view.show()
    app.processEvents()
    js((WEB / 'quantum-noise.js').read_text(encoding='utf-8'))
    assert js("""(() => {
      setTheme('light');
      sizeVisible=false;sizeScale.hidden=false;sizeWidth=sizeScale.clientWidth;
      sizePortion=0;sizeHovered=false;sizeBurstUntil=0;
      const getContext=sizeCanvas.getContext.bind(sizeCanvas);
      sizeCanvas.getContext=(kind,...args)=>kind==='webgl2'?null:getContext(kind,...args);
      paintSizeSlider();
      return sizeWidth>0&&!quantumSurface;
    })()""")
    assert js("""sizeVisible=true;paintSizeSlider();
      quantumSurface?.rendererKind==='2d'&&quantumAttempted&&!quantumPlaying""")
    wait_for_js(js, """sizeCanvas.getContext('2d').getImageData(0,0,sizeCanvas.width,sizeCanvas.height)
      .data.some((channel,index)=>index%4===3&&channel>0)""")


def test_chart_cancel_releases_drag_and_ignores_second_pointer(terminal):
    app, view, recorder, js = terminal
    result = json.loads(js("""JSON.stringify((()=>{
      canvas.setPointerCapture=()=>{};
      canvas.dispatchEvent(new PointerEvent('pointerdown',{pointerId:7,isPrimary:true,button:0,clientX:100}));
      canvas.dispatchEvent(new PointerEvent('pointerdown',{pointerId:8,isPrimary:false,button:0,clientX:700}));
      const x=drag.x;
      canvas.dispatchEvent(new PointerEvent('pointercancel',{pointerId:7,isPrimary:true}));
      return {x,cancelled:drag===null,active:canvas.classList.contains('dragging')};
    })())"""))
    assert result == dict(x=100, cancelled=True, active=False)


def test_pointer_burst_renders_at_most_once_per_frame(terminal):
    app, view, recorder, js = terminal
    result = json.loads(js("""JSON.stringify((()=>{
      window.__frames=[];window.__paints=0;
      window.requestAnimationFrame=callback=>{window.__frames.push(callback);return window.__frames.length;};
      renderCandle=()=>window.__paints++;
      for(let i=0;i<100;i++)canvas.dispatchEvent(new PointerEvent('pointermove',{pointerId:1,isPrimary:true,clientX:i,clientY:100}));
      const pending=window.__frames.length,before=window.__paints;
      window.__frames.splice(0).forEach(callback=>callback());
      return {pending,before,after:window.__paints};
    })())"""))
    assert result == dict(pending=1, before=0, after=1)


def test_chart_retains_plot_on_hover_and_switches_cached_period(terminal):
    _, _, _, js = terminal
    assert js("""(() => {
      const series=step=>Array.from({length:2000},(_,i)=>({time:1800000000+i*step,
        open:100,close:101,high:102,low:99,volume:i+1}));
      const fast=series(60),slow=series(3600),svg=$('candleChart');
      model={period:'15m',symbol:'BTCUSDT',ticker:{last:101},marks:[]};
      state.expanded=true;document.documentElement.dataset.view='chart';state.count=1000;
      switchChartPeriod('1m',fast);renderCandle();
      const plot=svg.firstElementChild,first=plot.firstElementChild;
      const rect=svg.getBoundingClientRect();
      canvas.dispatchEvent(new PointerEvent('pointermove',{isPrimary:true,clientX:rect.left+150,clientY:rect.top+100}));
      renderCandle();
      const hoverOnly=plot.firstElementChild===first&&!!svg.querySelector('[data-cursor-time]');
      canvas.setPointerCapture=()=>{};
      canvas.dispatchEvent(new PointerEvent('pointerdown',{pointerId:1,button:0,isPrimary:true,clientX:rect.left+150}));
      canvas.dispatchEvent(new PointerEvent('pointermove',{pointerId:1,isPrimary:true,clientX:rect.left+350,clientY:rect.top+100}));
      renderCandle();
      const panned=state.end<fast.length&&plot.firstElementChild!==first&&plot.querySelectorAll('path').length<100;
      switchChartPeriod('1h',slow);renderCandle();
      return hoverOnly&&panned&&svg.firstElementChild===plot&&drag===null&&state.end===null&&
        $('periodText').textContent==='1h'&&q('[data-period="60"]').classList.contains('active')&&
        Number(svg.querySelector('[data-chart-volume]').dataset.chartVolume)===slow.at(-1).volume;
    })()""")


def test_position_action_survives_quote_refresh_and_keeps_focus(terminal):
    app, view, recorder, js = terminal
    js("""model={symbol:'BTCUSDT',route:'PAPER',account:{marginEnabled:true},positionsKnown:true,
      orders:[],fills:[],positions:[{id:'p',symbol:'BTCUSDT',mode:'isolated',side:'long',qty:.01,entry:65000,pnl:1,margin:130,leverage:5,
      realized_pnl:0,funding_fee:-.012345,fee_total:-.04,margin_coin:'USDT'}]};
      renderTables();window.__action=document.querySelector('[data-adjust]');window.__action.focus();
      model.positions[0].pnl=2;renderTables();""")
    assert js("window.__action===document.querySelector('[data-adjust]')"), "Quote repaint replaced the action being pressed"
    assert js("document.activeElement===window.__action"), "Quote repaint stole keyboard focus"
    values = json.loads(js("JSON.stringify([...document.querySelectorAll('#positions td')].slice(3,8).map(cell=>cell.textContent))"))
    assert values == ['+2 USDT', '0 USDT', '-0.0123 USDT', '-0.04 USDT', '—']


def test_popup_escape_returns_focus_and_dialog_has_accessible_name(terminal):
    app, view, recorder, js = terminal
    js("""model={form:{pending:false},positions:[]};document.getElementById('marginModeButton').disabled=false;
      document.getElementById('marginModeButton').click();
      document.querySelector('#modeMenu button').focus();
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));""")
    assert js("document.activeElement.id==='marginModeButton'"), "Escape left focus inside a hidden menu"
    js("window.__workbench.command({action:'menu'})")
    assert js("document.getElementById('workbenchDialog').getAttribute('aria-labelledby')") == "workbenchTitle"
    js("document.getElementById('workbenchDismiss').click()")


def test_keyboard_tabs_use_roving_focus_without_press_animation(terminal):
    app, view, recorder, js = terminal
    view.show()
    app.processEvents()
    js("""document.querySelector('button[data-tab=positions]').focus();
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));""")
    assert js("document.activeElement.dataset.tab") == "orders"
    assert js("document.querySelector('button[data-tab=orders]').getAttribute('aria-selected')") == "true"
    assert js("document.documentElement.dataset.input") == "keyboard"
    assert js("document.querySelectorAll('[data-pointer-press]').length") == 0


def test_quote_update_reorders_rows_without_replacing_actions(terminal):
    app, view, recorder, js = terminal
    js("""model={symbol:'BTCUSDT',route:'PAPER',account:{marginEnabled:true},positionsKnown:true,orders:[],fills:[],
      positions:['a','b'].map(id=>({id,symbol:'BTCUSDT',side:'long',mode:'isolated',qty:.01,pnl:1}))};
      renderTables();window.__a=document.querySelector('[data-adjust="a"]');window.__a.title='实时账户状态提示';
      model.positions.reverse();model.positions[1].pnl=8;renderTables();""")
    assert js("document.querySelector('[data-adjust=\"a\"]')===window.__a")
    assert js("document.querySelector('#positions tr').dataset.record") == "b"
    assert "+8" in js("document.querySelector('[data-adjust=\"a\"]').closest('tr').innerText")


def setup_symbol_snapshots(js):
    js("""window.symbolSnapshot = {
        environment:'PAPER', protocol_version:1, generated_at:Date.now()/1000, market_fresh:true,
        route:'PAPER', theme:'light', period:'15m', symbol:'BTCUSDT', bars:[],
        ticker:{last:65000}, account:{}, positions:[], orders:[], fills:[], templates:[], strategies:[],
        form:{mode:'crossed',operation:'open',type:'limit'},
        symbols:[{symbol:'BTCUSDT',last:65000},{symbol:'ETHUSDT',last:3000},{symbol:'SOLUSDT',last:150}]
      };
      window.activeSymbols=()=>qa('#symbolList .symbol-row.active').map(row=>row.dataset.symbol).join(',');""")


@pytest.mark.parametrize(('theme', 'width', 'height'), [('light', 1440, 900), ('dark', 1180, 830)])
def test_expanding_symbol_masks_chart_and_book_until_confirmed(terminal, theme, width, height):
    app, view, _, js = terminal
    view.resize(width, height)
    view.show()
    app.processEvents()
    setup_symbol_snapshots(js)
    js(f"window.symbolSnapshot.theme='{theme}';")
    js("""window.chartErrors=[];
      const consoleError=console.error;
      console.error=(...args)=>{window.chartErrors.push(args.join(' '));consoleError(...args);};
      addEventListener('error',event=>window.chartErrors.push(event.message));
      addEventListener('unhandledrejection',event=>window.chartErrors.push(String(event.reason)));
      window.chartBars=last=>Array.from({length:3},(_,i)=>({time:1800000000+i*900,
        open:last-2,high:last+1,low:last-3,close:last,volume:i+1}));
      receive({...window.symbolSnapshot,bars:window.chartBars(65000)});
      renderSymbolMenu(true);""")
    if theme == 'light':
        assert js("""q('[data-symbol=ETHUSDT]').click();
          $('chartViewSkeleton').hidden&&state.pendingSymbol==='ETHUSDT'""")

    observed = json.loads(js("""JSON.stringify((()=>{
      q('[data-symbol-kline=ETHUSDT]').click();
      const skeleton=$('chartViewSkeleton'),toggle=$('viewToggle');
      const rect=el=>el.getBoundingClientRect(),box=rect(skeleton),header=rect(q('.ticker'));
      const chart=rect(q('.market-upper')),book=rect(q('.book')),splitter=rect($('bottomSplitter'));
      const skChart=rect(q('#chartViewSkeleton .sk-workspace-chart'));
      const skBook=rect(q('#chartViewSkeleton .sk-workspace-book'));
      const button=rect(toggle);
      window.collapseRect=button;
      window.collapseTarget=()=>document.elementFromPoint(button.x+button.width/2,button.y+button.height/2);
      return {loading:!skeleton.hidden&&box.width>0&&box.height>0,
        coverage:box.top===header.top&&box.left===chart.left&&box.right===book.right&&box.bottom===splitter.top,
        chart:skChart.top===chart.top&&skChart.width===chart.width&&skChart.height===chart.height,
        book:skBook.left===book.left&&skBook.width===book.width&&skBook.height===book.height,
        oldChartCovered:getComputedStyle($('candleChart')).visibility==='hidden',
        oldBookCovered:getComputedStyle($('asks')).visibility==='hidden',
        collapseVisible:toggle.contains(window.collapseTarget())&&toggle.textContent.includes('收起 K 线'),
        unaffected:['.topnav','#bottomPanels','.side-panel'].every(selector=>getComputedStyle(q(selector)).visibility==='visible'),
        shimmer:getComputedStyle(skeleton,'::after').backgroundImage.startsWith('linear-gradient(108deg'),
        color:getComputedStyle(skeleton).backgroundColor,
        confirmed:model.symbol,pending:state.pendingSymbol};
    })())"""))
    assert observed == {
        'loading': True, 'coverage': True, 'chart': True, 'book': True,
        'oldChartCovered': True, 'oldBookCovered': True, 'collapseVisible': True,
        'unaffected': True, 'shimmer': True,
        'color': 'rgb(255, 255, 255)' if theme == 'light' else 'rgb(19, 24, 32)',
        'confirmed': 'BTCUSDT', 'pending': 'ETHUSDT',
    }
    assert js("""receive({...window.symbolSnapshot,ticker:{last:65001}});
      !$('chartViewSkeleton').hidden""")
    assert js("""receive({...window.symbolSnapshot,symbol:'ETHUSDT',ticker:{last:3000},
        bars:window.chartBars(3000),asks:[{price:3001,qty:2}],bids:[{price:2999,qty:3}]});
      $('chartViewSkeleton').hidden&&$('chartViewSkeleton').getBoundingClientRect().height===0&&
      state.pendingSymbol===null&&q('.pair-title').textContent==='ETHUSDT'&&
      q('.ohlc b').textContent.startsWith('ETHUSDT')&&!!q('#candleChart [data-chart-volume]')&&
      $('bookQtyLabel').textContent==='数量 ETH'&&
      $('asks').textContent.includes('3,001')&&$('bids').textContent.includes('2,999')&&
      $('viewToggle').contains(window.collapseTarget())&&
      $('viewToggle').getBoundingClientRect().x===window.collapseRect.x&&
      [$('candleChart'),$('asks'),$('bids')].every(el=>getComputedStyle(el).visibility==='visible')""")

    assert js("""$('viewToggle').click();stopMarketViewTransition();
      q('[data-symbol-kline=BTCUSDT]').click();
      !$('chartViewSkeleton').hidden""")
    assert js("""window.collapseTarget().closest('button').click();
      $('chartViewSkeleton').hidden&&document.documentElement.dataset.view==='overview'""")
    assert js("""stopMarketViewTransition();q('[data-symbol-kline=BTCUSDT]').click();
      !$('chartViewSkeleton').hidden&&state.pendingSymbol==='BTCUSDT'""")
    assert js("""revertPendingSymbol('ETHUSDT');
      !$('chartViewSkeleton').hidden""")
    assert js("""revertPendingSymbol('BTCUSDT');
      $('chartViewSkeleton').hidden&&state.expanded&&model.symbol==='ETHUSDT'""")
    assert js("""$('viewToggle').click();stopMarketViewTransition();
      q('[data-symbol-kline=BTCUSDT]').click();
      state.pendingSymbolAt=performance.now()-SYMBOL_SELECTION_TIMEOUT-1;
      receive({...model});
      $('chartViewSkeleton').hidden&&state.pendingSymbol===null""")
    assert json.loads(js("JSON.stringify(window.chartErrors)")) == []


def test_expanded_workspace_uses_one_skeleton_for_desktop_history(terminal):
    app, view, _, js = terminal
    view.show()
    app.processEvents()
    setup_symbol_snapshots(js)
    js("\n".join((WEB / name).read_text(encoding='utf-8') for name in ('chart_history.js', 'desktop_chart.js')))
    js("""window.historyRequests=[];
      DesktopChart.attach({chart_history:{connect:callback=>window.pageHistory=callback},
        load_chart_history:raw=>window.historyRequests.push(JSON.parse(raw)),
        save_chart_view:()=>{}});
      receive(window.symbolSnapshot);renderSymbolMenu(true);
      q('[data-symbol-kline=ETHUSDT]').click();
      receive({...window.symbolSnapshot,symbol:'ETHUSDT',ticker:{last:3000}});""")
    assert js("""state.pendingSymbol===null&&model.symbol==='ETHUSDT'&&
      !$('chartViewSkeleton').hidden&&$('chartPreparing').hidden&&
      !DesktopChart.ready()&&window.historyRequests.at(-1).symbol==='ETHUSDT'""")
    assert js("""window.pageHistory(JSON.stringify({...window.historyRequests.at(-1),exhausted:true,
      bars:[{time:1800000000,open:2999,high:3002,low:2998,close:3000,volume:4}]}));
      DesktopChart.ready()""")
    assert js("""renderCandle();
      $('chartViewSkeleton').hidden&&$('chartPreparing').hidden&&
      q('.ohlc b').textContent.startsWith('ETHUSDT')""")
    assert js("""(()=>{
      const setTimer=window.setTimeout;
      window.setTimeout=(callback,delay,...args)=>delay===12000
        ?(window.expireChartHistory=callback,0):setTimer(callback,delay,...args);
      try{switchChartPeriod('1h',[]);}finally{window.setTimeout=setTimer;}
      return !$('chartViewSkeleton').hidden&&$('chartPreparing').hidden;
    })()""")
    assert js("""window.expireChartHistory();renderCandle();
      $('chartViewSkeleton').hidden&&$('chartPreparing').hidden&&!$('chartHistoryStatus').hidden&&
      !DesktopChart.ready()""")
    assert js("""window.pageHistory(JSON.stringify({...window.historyRequests.at(-1),exhausted:true,
      bars:[{time:1800000000,open:2999,high:3002,low:2998,close:3000,volume:6}]}));
      renderCandle();
      DesktopChart.ready()&&$('chartViewSkeleton').hidden&&$('periodText').textContent==='1h'""")


def test_symbol_selection_highlights_immediately_until_confirmation_or_rollback(terminal):
    _, _, _, js = terminal
    setup_symbol_snapshots(js)
    js("""receive(window.symbolSnapshot);
      renderSymbolMenu(true);
      window.ethRow=q('#symbolList [data-symbol="ETHUSDT"]');""")
    assert js("window.activeSymbols()") == "BTCUSDT"
    assert js("window.ethRow.click();window.activeSymbols()") == "ETHUSDT"
    assert js("window.__sent.at(-1).symbol") == "ETHUSDT"
    assert js("model.symbol") == "BTCUSDT"
    assert js("ticket().symbol") == "BTCUSDT"
    assert js("$('ticketSymbol').textContent") == "BTCUSDT"

    js("""lastSymbolMenuRender=-Infinity;
      receive({...window.symbolSnapshot,ticker:{last:65001}});""")
    assert js("window.activeSymbols()") == "ETHUSDT"
    assert js("window.ethRow===q('#symbolList [data-symbol=\"ETHUSDT\"]')")
    assert js("model.symbol") == "BTCUSDT"

    js("receive({...window.symbolSnapshot,symbol:'ETHUSDT',ticker:{last:3000}})")
    assert js("state.pendingSymbol===null")
    assert js("window.activeSymbols()") == "ETHUSDT"
    assert js("model.symbol") == "ETHUSDT"

    js("""q('[data-symbol=BTCUSDT]').click();
      state.pendingSymbolAt=performance.now()-12001;
      receive({...window.symbolSnapshot,symbol:'ETHUSDT',ticker:{last:3001}});""")
    assert js("state.pendingSymbol===null")
    assert js("window.activeSymbols()") == "ETHUSDT"

    assert js("q('[data-symbol-kline=BTCUSDT]').click();window.activeSymbols()") == "BTCUSDT"
    assert js("state.expanded&&model.symbol==='ETHUSDT'")
    js("window.revertPendingSymbol('ETHUSDT')")
    assert js("window.activeSymbols()") == "BTCUSDT"
    js("window.revertPendingSymbol('BTCUSDT')")
    assert js("window.activeSymbols()") == "ETHUSDT"
    assert js("state.pendingSymbol===null&&model.symbol==='ETHUSDT'")


def test_remote_symbol_subscriptions_supersede_and_roll_back(terminal):
    _, _, _, js = terminal
    setup_symbol_snapshots(js)
    js("""$('remoteManager').remove();$('remoteManage').remove();
      window.RemoteWorkbench=null;
      window.PaperStream=class {
        constructor(state){this.state=state;this.connected=true;this.requests=[];window.symbolStream=this;}
        connect(){}
        subscribe(symbol){
          return new Promise((complete,reject)=>{
            const resolve=()=>{this.symbol=symbol;complete({symbol});};
            this.requests.push({symbol,resolve,reject});
          });
        }
      };""")
    remote_js = (WEB / 'remote.js').read_text(encoding='utf-8')
    js("((location)=>{\n"+remote_js+"\n})({protocol:'http:', search:''})")
    js("""bridge=window.PaperRemote.start();
      window.symbolStream.state(window.symbolSnapshot);
      renderSymbolMenu(true);
      q('[data-symbol=ETHUSDT]').click();
      q('[data-symbol=BTCUSDT]').click();""")
    assert js("window.symbolStream.requests.map(req=>req.symbol).join(',')") == "ETHUSDT,BTCUSDT"

    js("window.symbolStream.state({...window.symbolSnapshot,ticker:{last:65001}})")
    assert js("state.pendingSymbol") == "BTCUSDT"
    js("window.symbolStream.requests[0].resolve()")
    assert js("window.PaperRemote.isSubscribingSymbol('BTCUSDT')")
    js("window.symbolStream.state({...window.symbolSnapshot,symbol:'ETHUSDT',ticker:{last:3000}})")
    assert js("window.activeSymbols()") == "BTCUSDT"
    assert js("model.symbol") == "ETHUSDT"

    js("window.symbolStream.requests[1].resolve()")
    assert js("state.pendingSymbol") == "BTCUSDT"
    js("window.symbolStream.state(window.symbolSnapshot)")
    assert js("window.activeSymbols()") == "BTCUSDT"
    assert js("state.pendingSymbol===null&&model.symbol==='BTCUSDT'")

    js("q('[data-symbol=ETHUSDT]').click();window.symbolStream.requests[2].resolve()")
    assert js("model.symbol") == "BTCUSDT"
    js("q('[data-symbol=BTCUSDT]').click()")
    assert js("window.symbolStream.requests[3]?.symbol") == "BTCUSDT"
    js("""q('[data-symbol=SOLUSDT]').click();
      window.symbolStream.requests[3].reject(Error('superseded'));""")
    assert js("window.activeSymbols()") == "SOLUSDT"
    assert js("$('toast').hidden")
    js("window.symbolStream.requests[4].reject(Error('subscription failed'))")
    assert js("window.activeSymbols()") == "BTCUSDT"
    assert js("q('#toast span').textContent") == "subscription failed"
    assert js("state.pendingSymbol===null&&model.symbol==='BTCUSDT'")
