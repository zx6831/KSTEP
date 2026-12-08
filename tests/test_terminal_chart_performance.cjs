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
assert(context.requests[0].limit >= 144 + 98, 'a cold switch fetches full viewport plus MA99 warmup in the first page');
context.firstPage = makeBars(context.requests[0].limit, 3600);
run('window.accept(JSON.stringify({...requests[0],bars:firstPage,next_before:firstPage[0].time}));renderCandle()');
assert.match(geometry.innerHTML, /data-axis-label/);
assert.match(ohlc.innerHTML, /data-candle-change/);
const ma99Cold = geometry.innerHTML.match(/data-indicator="ma-99" d="([^"]*)"/)[1];
assert.equal((ma99Cold.match(/[ML]/g) || []).length, 144, 'MA99 covers every single visible bar after the first page');
assert(context.requests[1].limit >= 256, 'background prefetch loads generous pan/zoom headroom');
run("switchChartPeriod('15m',data);renderCandle()");
assert.match(ohlc.innerHTML, /id="periodText">15m</);
run("window.accept(JSON.stringify({...requests[1],bars:[],error:'retry'}));renderCandle()");
assert.match(ohlc.innerHTML, /id="periodText">15m</, 'a late page cannot switch the visible period');
run("switchChartPeriod('1h',[]);renderCandle()");
assert.match(ohlc.innerHTML, /id="periodText">1h</);
assert.match(ohlc.innerHTML, /data-candle-change/, 'cached candles appear even when an earlier page failed');
canvas.children[0].onclick();
assert.equal(context.requests[2].period, '1h');

// Verify EMA & BOLL full-viewport rendering, Y-axis containment, and hover legend without plot rewrites
run("switchChartPeriod('15m',data);state.end=null;state.count=144;state.ma=true;state.ema=true;state.boll=true;renderCandle();");
for (const tag of ['ma-7', 'ma-25', 'ma-99', 'ema-7', 'ema-25', 'ema-99', 'boll-up', 'boll-mb', 'boll-dn']) {
  const match = geometry.innerHTML.match(new RegExp(`data-indicator="${tag}" d="([^"]*)"`));
  assert(match, `expected indicator path ${tag}`);
  assert.equal((match[1].match(/[ML]/g) || []).length, 144, `${tag} must span all 144 visible bars`);
}
assert.match(geometry.innerHTML, /data-indicator="boll-fill"/, 'BOLL translucent band fill renders');
assert.match(svg.children[1].innerHTML, /data-indicator-legend="ma"/);
assert.match(svg.children[1].innerHTML, /data-indicator-legend="ema"/);
assert.match(svg.children[1].innerHTML, /data-indicator-legend="boll"/);
const indCheck = run(`(() => {
  const g = candlePlot.geometry, b = g.indicators.boll;
  const maxUp = Math.max(...b.up.values), minDn = Math.min(...b.dn.values);
  return { lo: g.lo, hi: g.hi, maxUp, minDn, mavolCount: g.indicators.mavol.length };
})()`);
assert(indCheck.hi >= indCheck.maxUp && indCheck.lo <= indCheck.minDn, 'Y-axis bounds must contain BOLL upper and lower bands');
assert.equal(indCheck.mavolCount, 2, 'default VOL computes MAVOL1 and MAVOL2');
assert.match(geometry.innerHTML, /data-indicator="mavol-0"/);
assert.match(geometry.innerHTML, /data-indicator="mavol-1"/);
const beforeHoverWrites = geometry.writes;
run('state.hover={x:200,y:180};renderCandle();');
assert.equal(geometry.writes, beforeHoverWrites, 'hovering with MA+EMA+BOLL updates legend without rewriting plot');
// Enabling EMA on a short buffer requests deeper warmup (240 bars)
run("state.ma=false;state.ema=true;state.boll=false;switchChartPeriod('4h',[]);renderCandle();");
assert(context.requests.at(-1).limit >= 144 + 240, 'cold switch with EMA requests full EMA warmup');
run("state.ma=true;state.ema=false;state.boll=false;");

run("switchChartPeriod('15m',data);state.end=2500;drag={end:2600};");
const visibleTime = run('bars[state.end-1].time');
const dragTime = run('bars[drag.end-1].time');
run("updateChartData('15m',[{...data[0],time:data[0].time-900},{...data.at(-1),time:data.at(-1).time+900}],'15m');");
assert.equal(run('bars[state.end-1].time'), visibleTime, 'prepended history keeps the visible timestamp');
assert.equal(run('bars[drag.end-1].time'), dragTime, 'new live bars do not move the drag anchor');
run("drag=null;state.count=120;switchChartPeriod('5m',data.slice(0,121).map((bar,i)=>({...bar,time:data[0].time+i*300})).filter((_,i)=>i!==60));renderCandle();");
const average = geometry.innerHTML.match(/data-indicator="ma-7" d="([^"]*)"/)[1];
assert.equal((average.match(/M/g) || []).length, 2, 'MA7 starts a separate line after a history gap');
console.log('TERMINAL_CHART_PERFORMANCE_OK');
