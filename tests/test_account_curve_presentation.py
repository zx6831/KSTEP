import json,re,time
import pytest
from PySide6 import QtCore,QtWidgets
from PySide6.QtTest import QTest
from ai_quant_factors.bitget.account_performance_chart import AccountPerformanceChart


def wait(app,predicate):
    end=time.monotonic()+8
    while time.monotonic()<end:
        app.processEvents()
        if predicate():return
        QTest.qWait(15)
    raise AssertionError('Account chart presentation timed out')


@pytest.fixture
def chart():
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    view=AccountPerformanceChart();view.resize(900,430);view.show()
    wait(app,lambda:view._loaded)
    def js(code):
        values=[];view.page().runJavaScript(code,values.append)
        wait(app,lambda:bool(values));return values[0]
    yield app,view,js
    view.close();view.deleteLater();app.sendPostedEvents(None,QtCore.QEvent.Type.DeferredDelete);app.processEvents()


def colors(value):
    if value.startswith('color(srgb'):
        return [float(x) for x in re.findall(r'[0-9.]+',value)[:3]]
    return [float(x)/255 for x in re.findall(r'[0-9.]+',value)[:3]]


def luminance(value):
    channels=colors(value)
    return sum(w*(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4) for w,v in zip((.2126,.7152,.0722),channels))


def test_dark_and_light_mode_pills_are_visible_and_theme_scoped(chart):
    app,_,js=chart
    points=[['2026-12-01',103.24,0,0,3.24,0]]
    for theme in ['dark','light']:
        js('renderAccountPerformance('+json.dumps(points)+','+json.dumps(theme)+',{supportsReturnMode:true,defaultMode:"return"})')
        wait(app,lambda:js("!!document.querySelector('#chartModeSwitches .terminal-motion-marker')"))
        QTest.qWait(50)
        result=json.loads(js("JSON.stringify((()=>{const g=document.getElementById('chartModeSwitches'),b=g.querySelector('button.active'),m=g.querySelector('.terminal-motion-marker');return {text:getComputedStyle(b).color,fill:getComputedStyle(m).backgroundColor,radius:parseFloat(getComputedStyle(g).borderRadius),buttonRadius:parseFloat(getComputedStyle(b).borderRadius),pressed:b.getAttribute('aria-pressed')};})())"))
        light,dark=sorted([luminance(result['text']),luminance(result['fill'])],reverse=True)
        assert (light+.05)/(dark+.05)>=4.5,(theme,result)
        assert result['radius']>=14 and result['buttonRadius']>=14 and result['pressed']=='true'
    js("document.querySelector('[data-mode=equity]').click()")
    assert js("document.querySelector('[data-mode=equity]').getAttribute('aria-pressed')")=='true'


def test_idle_carry_is_plotted_and_labeled_while_raw_return_stays_unavailable(chart):
    _,_,js=chart
    points=[['2026-12-01',103.24,0,0,3.24,0],
            ['2026-12-02',3.24,None,0,None,-100,{'curve_status':'flat_carry','curve_return_percent':3.24,'curve_drawdown_percent':0}],
            ['2026-12-03',3.24,None,0,None,0,{'curve_status':'flat_carry','curve_return_percent':3.24,'curve_drawdown_percent':0}],
            ['2026-12-04',103.74,0,.5,3.74,100]]
    js("window.__drawOriginal=window.drawPerformanceChart;window.drawPerformanceChart=(h,a)=>{window.__drawArgs=a;return __drawOriginal(h,a)}")
    js('renderAccountPerformance('+json.dumps(points)+',"dark",{supportsReturnMode:true,defaultMode:"return"})')
    assert json.loads(js('JSON.stringify(__drawArgs.equity)'))==[3.24,3.24,3.24,3.74]
    assert json.loads(js('JSON.stringify(__drawArgs.drawdown)'))==[0,0,0,0]
    assert js('__drawArgs.primaryTooltipLabel(1)')=='曲线延续值'
    assert '不适用' in js('__drawArgs.extraTooltip(1).join("")')
    js("document.querySelector('[data-mode=equity]').click()")
    assert json.loads(js('JSON.stringify(__drawArgs.equity)'))==[103.24,3.24,3.24,103.74]


def test_tooltip_always_displays_daily_and_cumulative_pnl_even_when_missing(chart):
    _,_,js=chart
    points=[
        ['2026-11-19',100,0,None,0,0,{'cumulative_pnl':0}],
        ['2026-12-01',103.24,0,3.24,3.24,0,{'cumulative_pnl':3.24}],
        ['2026-12-02',101.5,-1.68,-1.74,1.5,0,{'cumulative_pnl':None}],
    ]
    js('renderAccountPerformance('+json.dumps(points)+',"dark",{supportsReturnMode:true,defaultMode:"return"})')
    hover=lambda frac:js(f"""(()=>{{
        const hit=document.querySelector('svg rect[fill="transparent"]');
        const b=hit.getBoundingClientRect();
        hit.dispatchEvent(new PointerEvent('pointermove',{{clientX:b.left+b.width*{frac}}}));
        return document.querySelector('.chart-tooltip').textContent;
    }})()""")
    tip_first=hover(0.02)
    assert '当日净盈亏—' in tip_first
    assert '累计净盈亏0 USDT' in tip_first
    tip_mid=hover(0.75)
    assert '当日净盈亏+3.24 USDT' in tip_mid
    assert '累计净盈亏+3.24 USDT' in tip_mid
    tip_last=hover(0.98)
    assert '当日净盈亏-1.74 USDT' in tip_last
    assert '累计净盈亏—' in tip_last
