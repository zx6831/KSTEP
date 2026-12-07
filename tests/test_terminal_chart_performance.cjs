const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { performance } = require('node:perf_hooks');
const { ChartHistoryBuffer, candleChange } = require('../src/ai_quant_factors/bitget/web_terminal/chart_history.js');

const path = 'src/ai_quant_factors/bitget/web_terminal/';
const terminal = fs.readFileSync(path + 'terminal.js', 'utf8').split("$('orderForm').addEventListener")[0];
const desktop = fs.readFileSync(path + 'desktop_chart.js', 'utf8');
function element() {
  return {
    writes: 0, clientWidth: 1200, clientHeight: 540, attributes: {}, children: [], dataset: {},
    set innerHTML(value) { this.markup = value; this.writes++; },
    get innerHTML() { return this.markup || ''; },
    setAttribute(name, value) { this.attributes[name] = value; },
    append(...children) { this.children.push(...children); },
    appendChild(child) { this.append(child); },
    replaceChildren(...children) { this.children = children; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
}
const svg = element(), ohlc = element(), footer = element(), canvas = element();
const document = {
  documentElement: element(),
  getElementById: id => id === 'candleChart' ? svg : element(),
  querySelector: selector => ({ '.ohlc': ohlc, '.chart-canvas': canvas, '.chart-footer>span:last-child': footer })[selector],
  querySelectorAll: () => [],
  createElement: element, createElementNS: element, addEventListener() {},
};
const makeBars = (count, step = 900) => Array.from({ length: count }, (_, i) => ({
  time: 1_800_000_000 + i * step, high: 102 + i % 7, low: 98, open: 100, close: 99 + i % 4, volume: i % 20,
}));
class Observer { observe() {} }
const context = vm.createContext({ URLSearchParams, document, location: { search: '?view=chart' },
  window: {}, ChartHistoryBuffer, chartCandleChange: candleChange, MutationObserver: Observer,
  ResizeObserver: Observer, IntersectionObserver: Observer, requestAnimationFrame() {}, data: makeBars(3_000), requests: [],
});
const run = expression => vm.runInContext(expression, context);
run(terminal);
run("bars = data; model = {symbol:'BTCUSDT', period:'15m', ticker:{last:100}, marks:[]}; state.count=2_000; renderCandle()");
const originalLayers = svg.children.slice();
const geometry = originalLayers[0] || svg;
const initialWrites = geometry.writes;
const start = performance.now();
run('for(let i=0;i<30;i++){state.hover={x:30+i*20,y:150};renderCandle()}');
console.log(`30 hover paints: ${(performance.now()-start).toFixed(1)} ms, plot writes: ${geometry.writes-initialWrites}`);
assert.equal(geometry.writes, initialWrites, 'hover must update the crosshair without rewriting the plot');
assert.match(svg.children[1].innerHTML, /data-cursor-time/);
run('state.end=2_900;renderCandle()');
assert.equal(svg.children[0], originalLayers[0], 'drag keeps the plot container');
assert.equal(geometry.writes, initialWrites + 1, 'drag updates the visible plot');
assert((geometry.innerHTML.match(/<(?:path|rect)\b/g) || []).length < 100, 'candles and volume must use batched paths');

run("model.period='1h'; bars=[]; state.end=null; state.hover=null; state.count=144;");
run(desktop);
run('window.DesktopChart.attach({chart_history:{connect(callback){window.accept=callback}},load_chart_history:raw=>requests.push(JSON.parse(raw))})');
assert.equal(context.requests[0].limit, 100, 'a cold switch can paint after one public history page');
context.firstPage = makeBars(100, 3600);
run('window.accept(JSON.stringify({...requests[0],bars:firstPage,next_before:firstPage[0].time}));renderCandle()');
assert.match(geometry.innerHTML, /data-axis-label/);
assert.match(ohlc.innerHTML, /data-candle-change/);
assert.equal(context.requests[1].limit, 144 + 98 - 100, 'the next page fills the remaining viewport and MA warmup');
run("switchChartPeriod('15m',data);renderCandle()");
assert.match(ohlc.innerHTML, /id="periodText">15m</);
run("window.accept(JSON.stringify({...requests[1],bars:[],error:'retry'}));renderCandle()");
assert.match(ohlc.innerHTML, /id="periodText">15m</, 'a late page cannot switch the visible period');
run("switchChartPeriod('1h',[]);renderCandle()");
assert.match(ohlc.innerHTML, /id="periodText">1h</);
assert.match(ohlc.innerHTML, /data-candle-change/, 'cached candles appear even when an earlier page failed');
canvas.children[0].onclick();
assert.equal(context.requests[2].period, '1h');

run("switchChartPeriod('15m',data);state.end=2500;drag={end:2600};");
const visibleTime = run('bars[state.end-1].time');
const dragTime = run('bars[drag.end-1].time');
run("updateChartData('15m',[{...data[0],time:data[0].time-900},{...data.at(-1),time:data.at(-1).time+900}],'15m');");
assert.equal(run('bars[state.end-1].time'), visibleTime, 'prepended history keeps the visible timestamp');
assert.equal(run('bars[drag.end-1].time'), dragTime, 'new live bars do not move the drag anchor');
run("drag=null;state.count=120;switchChartPeriod('5m',data.slice(0,121).map((bar,i)=>({...bar,time:data[0].time+i*300})).filter((_,i)=>i!==60));renderCandle();");
const average = geometry.innerHTML.match(/d="([^"]*)" fill="none" stroke="#e1b85e"/)[1];
assert.equal((average.match(/M/g) || []).length, 2, 'MA7 starts a separate line after a history gap');
console.log('TERMINAL_CHART_PERFORMANCE_OK');
