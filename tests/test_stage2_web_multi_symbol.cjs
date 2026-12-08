const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const webDir = path.resolve(__dirname, '../src/ai_quant_factors/bitget/web_terminal');
const { ChartHistoryBuffer } = require(path.join(webDir, 'chart_history.js'));

// 1. ChartHistoryBuffer multi-symbol isolation
const h = new ChartHistoryBuffer();
h.merge('15m', [{ time: 900, open: 70000, high: 70100, low: 69900, close: 70050, volume: 5 }], 'BTCUSDT');
h.merge('15m', [{ time: 900, open: 3100, high: 3120, low: 3090, close: 3110, volume: 20 }], 'ETHUSDT');
assert.equal(h.get('15m', 'BTCUSDT').bars[0].close, 70050);
assert.equal(h.get('15m', 'ETHUSDT').bars[0].close, 3110);
const ethReq = h.request('15m', 900, 100, 'ETHUSDT');
assert.equal(ethReq.symbol, 'ETHUSDT');
assert.equal(h.accept({ ...ethReq, symbol: 'BTCUSDT', bars: [{ time: 0, open: 1, high: 1, low: 1, close: 1, volume: 1 }] }), false);
assert(h.accept({ ...ethReq, bars: [{ time: 0, open: 3050, high: 3060, low: 3040, close: 3055, volume: 10 }], next_before: 0, exhausted: true }));
assert.equal(h.get('15m', 'ETHUSDT').bars.length, 2);
assert.equal(h.get('15m', 'BTCUSDT').bars.length, 1);

// 2. PaperStream.subscribe & ?symbol= reconnect URL
const fakeSockets = [];
class FakeWS {
  constructor(url) { this.url = url; this.readyState = 1; this.sent = []; fakeSockets.push(this); }
  send(payload) { this.sent.push(payload); }
  close() {}
}
FakeWS.OPEN = 1;
const liveCtx = {
  window: {},
  location: { protocol: 'http:', host: '127.0.0.1:8875', search: '' },
  document: { documentElement: { dataset: {} } },
  URLSearchParams,
  WebSocket: FakeWS,
  performance,
  crypto: require('node:crypto'),
  setTimeout, clearTimeout, setInterval, clearInterval,
};
vm.runInNewContext(fs.readFileSync(path.join(webDir, 'live.js'), 'utf8'), liveCtx);
const ps = new liveCtx.window.PaperStream(() => {}, () => {}, 'SOLUSDT');
ps.connect();
assert.equal(fakeSockets[0].url, 'ws://127.0.0.1:8875/v1/stream?symbol=SOLUSDT');
ps.connected = true;
const subPromise = ps.subscribe('ETHUSDT');
const subFrame = JSON.parse(fakeSockets[0].sent.at(-1));
assert.equal(subFrame.type, 'subscribe');
assert.equal(subFrame.symbol, 'ETHUSDT');
fakeSockets[0].onmessage({ data: JSON.stringify({ type: 'response', id: subFrame.id, status: 200, data: { symbol: 'ETHUSDT' } }) });
Promise.resolve(subPromise).then(res => {
  assert.equal(res.symbol, 'ETHUSDT');
  assert.equal(ps.symbol, 'ETHUSDT');
});

const badPromise = ps.subscribe('BADCOIN');
const badFrame = JSON.parse(fakeSockets[0].sent.at(-1));
fakeSockets[0].onmessage({ data: JSON.stringify({ type: 'response', id: badFrame.id, status: 400, data: { detail: '不支持' } }) });
Promise.allSettled([subPromise, badPromise]).then(([okRes, badRes]) => {
  assert.equal(okRes.status, 'fulfilled');
  assert.equal(badRes.status, 'rejected');
  assert.equal(badRes.reason.status, 400);
  assert.equal(ps.symbol, 'ETHUSDT');
  ps.close();
});

// 3. desktop_dialogs.js multi-symbol & legacy confirmation presentation
function makeEl(tag) {
  const el = {
    tagName: tag.toUpperCase(), classList: { _s: new Set(), add(c) { this._s.add(c); }, contains(c) { return this._s.has(c); }, toggle() {} },
    dataset: {}, children: [], style: {}, textContent: '', hidden: false,
    append(...nodes) { this.children.push(...nodes); },
    after(...nodes) { this._after = nodes; },
    querySelector(sel) {
      if (sel === '.operation-terms') return el._terms;
      if (sel === 'h2') return el._header;
      if (sel === '[data-confirm-yes]') return el._yes;
      return null;
    },
    matches() { return false; },
  };
  return el;
}
function runDialogCase(termsText) {
  const box = makeEl('dialog');
  box.classList.add('operation-confirm');
  box.classList.add('workbench-dialog');
  box._terms = makeEl('p');
  box._terms.textContent = termsText;
  box._header = makeEl('h2');
  box._yes = makeEl('button');
  const ctx = {
    document: {
      head: { appendChild() {} },
      body: {},
      createElement: makeEl,
      querySelectorAll: sel => (sel === 'body > .workbench-dialog' ? [box] : []),
    },
    MutationObserver: class { observe() {} },
  };
  vm.runInNewContext(fs.readFileSync(path.join(webDir, 'desktop_dialogs.js'), 'utf8'), ctx);
  assert.equal(box.dataset.ticketPresented, 'true', `Failed to parse confirmation: ${termsText}`);
  return { terms: box._terms.textContent, after: box._terms._after, yes: box._yes.textContent };
}
const ethDlg = runDialogCase('确认实盘买入开多？\nETHUSDT · 0.5 ETH · 3200.50 USDT');
assert(ethDlg.terms.includes('ETHUSDT') && ethDlg.terms.includes('0.5 ETH'));
assert.equal(ethDlg.after[0].textContent, 'REAL 实盘 · ETHUSDT');
const legacyDlg = runDialogCase('确认实盘卖出平多？ 0.002 BTC · 市价');
assert(legacyDlg.terms.includes('0.002 BTC') && legacyDlg.yes === '确认卖出平多');

// 4. terminal.js formatting helpers & mark filtering (verify contract invariants too)
const terminalSrc = fs.readFileSync(path.join(webDir, 'terminal.js'), 'utf8');
assert(!terminalSrc.includes('random()') && !terminalSrc.includes('const orders=['));
const helperEnd = terminalSrc.indexOf('globalThis.TerminalFormat=') + terminalSrc.slice(terminalSrc.indexOf('globalThis.TerminalFormat=')).indexOf(';') + 1;
const helperPrefix = terminalSrc.slice(0, helperEnd);
const fmtCtx = vm.createContext({
  URLSearchParams,
  location: { search: '' },
  document: {
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    documentElement: { dataset: {} },
  },
  requestAnimationFrame: () => {},
});
vm.runInContext(helperPrefix, fmtCtx);
vm.runInContext(`model = ${JSON.stringify({
  symbol: 'DOGEUSDT',
  instrument_specs: {
    BTCUSDT: { priceMultiplier: '0.1', quantityMultiplier: '0.0001' },
    ETHUSDT: { pricePrecision: 2, quantityPrecision: 3 },
    DOGEUSDT: { priceMultiplier: '0.00001', quantityMultiplier: '1' },
  },
  symbols: [{ symbol: 'PEPEUSDT', price_step: '0.0000001', quantity_step: '100' }],
  form: {},
})};`, fmtCtx);
const TF = fmtCtx.TerminalFormat;
assert.equal(TF.baseCoin('ETHUSDT'), 'ETH');
assert.equal(TF.priceDecimals('BTCUSDT', 70000), 1);
assert.equal(TF.priceDecimals('ETHUSDT', 3200), 2);
assert.equal(TF.priceDecimals('DOGEUSDT', 0.12345), 5);
assert.equal(TF.priceDecimals('PEPEUSDT', 0.0000123), 7);
assert.equal(TF.priceDecimals('SHIBUSDT', 0.00025), 6);
assert.equal(TF.qtyDecimals('DOGEUSDT'), 0);
assert.equal(TF.qtyDecimals('ETHUSDT'), 3);
assert.equal(TF.fmtPrice(0.12345, 'DOGEUSDT'), '0.12345');
assert.equal(TF.fmtMarketPrice(0.000003586, 'PEPEUSDT'), '0.0{5}3586');
assert.equal(TF.fmtCompact(3500000000), '3.5B');
assert.equal(TF.fmtCompact(224460000), '224.46M');
assert(TF.sparklineSvg([100, 102, 101, 105], 5).includes('<svg class="symbol-spark"'));
const indexHtml = fs.readFileSync(path.join(webDir, 'index.html'), 'utf8');
const tickerSection = indexHtml.slice(indexHtml.indexOf('<section class="ticker"'), indexHtml.indexOf('</section>', indexHtml.indexOf('<section class="ticker"')) + 10);
assert(indexHtml.includes('data-view="overview"'), 'Landing page should default to 3-zone overview');
assert(indexHtml.includes('id="marketsView" class="markets-view"'));
assert(indexHtml.includes('id="viewToggle"') && terminalSrc.includes("$('viewToggle').addEventListener('click',toggleView)"));
assert(!indexHtml.includes('symbol-modal-backdrop'));
assert(!tickerSection.includes('id="marketsView"') && !tickerSection.includes('id="symbolList"'));
assert(terminalSrc.includes('data-symbol-kline') && !terminalSrc.includes('data-symbol-detail'));
assert.equal(TF.filterMarks([
  { symbol: 'BTCUSDT', price: 70000 },
  { symbol: 'ETHUSDT', price: 3200 },
  { price: 1 },
], 'ETHUSDT').length, 2);

// 5. gateway.mjs WS pathname check allows /v1/stream?symbol=...
const gwSrc = fs.readFileSync(path.resolve(__dirname, '../frontend/workbench-release/gateway.mjs'), 'utf8');
assert(gwSrc.includes('new URL(req.url, "http://localhost").pathname') && gwSrc.includes('pathname !== "/v1/stream"'));
assert.equal(new URL('/v1/stream?symbol=ETHUSDT', 'http://localhost').pathname, '/v1/stream');

// 6. trigger_progress_chart.js micro-cap price precision (never collapses 0.0000004 -> 0.000000)
const trigEls = {};
const trigCtx = {
  window: {},
  document: {
    documentElement: { dataset: {} },
    getElementById: id => (trigEls[id] ||= {
      addEventListener() {}, querySelectorAll() { return []; }, innerHTML: '', dataset: {}, style: {},
      getBoundingClientRect() { return { width: 320, height: 180, left: 0, top: 0 }; },
      closest() { return null; },
    }),
    addEventListener() {},
  },
  ResizeObserver: class { observe() {} },
  setTimeout, clearTimeout,
};
vm.runInNewContext(fs.readFileSync(path.join(webDir, 'trigger_progress_chart.js'), 'utf8'), trigCtx);
const trigFmt = trigCtx.window.TriggerProgressFormat.fmtPrice;
assert.equal(trigFmt(0.0000004), '0.0000004');
assert.equal(trigFmt(0.00000041), '0.00000041');
assert.notEqual(trigFmt(0.0000004), trigFmt(0.00000041));
assert.equal(trigFmt(0.0000004) === '0.000000', false);

// 7. terminal.js close-tab default only selects active symbol & cancel_all respects #symbolFilter
assert(terminalSrc.includes("activeRows=rows.filter(p=>p.symbol===model.symbol)") && terminalSrc.includes("state.closeId=activeRows[0]?.id||null"));
assert(terminalSrc.includes("send('cancel_all',$('symbolFilter')?.checked&&model?.symbol?{symbol:model.symbol}:{})"));
const closeFnStart = terminalSrc.indexOf('function selectedClose(');
const closeChoiceStart = terminalSrc.indexOf('function renderCloseChoices(');
const closeChoiceEnd = terminalSrc.indexOf('function renderSizing(');
const closeDom = {
  symbolFilter: { checked: false },
  closePosition: { dataset: {}, value: '', innerHTML: '', disabled: false },
  closeSummary: { innerHTML: '' },
};
const closeCtx = vm.createContext({
  URLSearchParams, location: { search: '' },
  document: { getElementById: id => closeDom[id] || null, querySelector: () => null, querySelectorAll: () => [], documentElement: { dataset: {} } },
  requestAnimationFrame: () => {},
});
vm.runInContext(helperPrefix, closeCtx);
vm.runInContext(`
  state.closeId = null;
  state.closeInvalidated = false;
  if (typeof modeName === 'undefined') var modeName = m => m;
  if (typeof esc === 'undefined') var esc = v => String(v ?? '');
  if (typeof displayed === 'undefined') var displayed = () => ({ positions: model.positions });
`, closeCtx);
closeCtx.closeDom = closeDom;
vm.runInContext(terminalSrc.slice(closeChoiceStart, closeChoiceEnd), closeCtx);
vm.runInContext(`model = { symbol: 'ETHUSDT', positionsKnown: true, positions: [
  { id: 'p-btc', symbol: 'BTCUSDT', qty: 0.1, available: 0.1, mode: 'crossed', side: 'long', leverage: 5 },
  { id: 'p-eth', symbol: 'ETHUSDT', qty: 1.5, available: 1.5, mode: 'isolated', side: 'short', leverage: 3 },
], instrument_specs: {}, symbols: [], form: {} }; renderCloseChoices();`, closeCtx);
assert.equal(vm.runInContext('state.closeId', closeCtx), 'p-eth');
vm.runInContext(`state.closeId=null; state.closeInvalidated=false; model.positions = [
  { id: 'p-btc', symbol: 'BTCUSDT', qty: 0.1, available: 0.1, mode: 'crossed', side: 'long', leverage: 5 }
]; renderCloseChoices();`, closeCtx);
assert.equal(vm.runInContext('state.closeId', closeCtx), null);

// 8. workbench.js REAL cancel confirmation identifies contract, side, quantity & order ID
const nowSec = Math.floor(Date.now() / 1000);
const makeWbNode = () => ({ textContent: '', innerHTML: '', dataset: {}, open: false, disabled: false, isConnected: true, getClientRects() { return [1]; }, addEventListener() {}, focus() {}, insertAdjacentHTML() {}, close() { this.open = false; }, showModal() { this.open = true; }, classList: { toggle() {} }, querySelector() { return null; }, querySelectorAll() { return []; } });
const wbDom = {
  workbenchDialog: makeWbNode(), workbenchTitle: makeWbNode(), workbenchBody: makeWbNode(),
  workbenchMessage: makeWbNode(), workbenchDismiss: makeWbNode(),
  realStatus: makeWbNode(), realError: makeWbNode(), realAccountSummary: makeWbNode(),
  connectReal: makeWbNode(), viewReal: makeWbNode(), viewPaper: makeWbNode(),
  editRemoteStrategy: makeWbNode(), accountRoute: makeWbNode(), closePosition: makeWbNode(),
  leverageBtn: makeWbNode(), remoteManage: makeWbNode(), runningStrategy: makeWbNode(),
};
const confirmPrompts = [];
const wbCtx = {
  Event,
  window: { addEventListener() {} },
  mergePollFields: (a, b) => ({ ...(a || {}), ...(b || {}) }),
  document: {
    addEventListener() {}, dispatchEvent() {},
    documentElement: { dataset: {} },
    body: { insertAdjacentHTML() {}, appendChild(box) { confirmPrompts.push(box._terms.textContent); } },
    activeElement: null,
    getElementById: id => wbDom[id] || null,
    querySelector: () => makeWbNode(),
    querySelectorAll: () => [],
    createElement: () => {
      const box = {
        className: '', setAttribute() {}, innerHTML: '', close() {}, remove() {},
        showModal() { this._no.onclick(); },
        _terms: { textContent: '' },
        _no: { onclick() {}, focus() {} },
        _yes: { onclick() {} },
        querySelector(sel) {
          if (sel === '.operation-terms') return box._terms;
          if (sel === '[data-confirm-no]') return box._no;
          if (sel === '[data-confirm-yes]') return box._yes;
          return null;
        },
      };
      return box;
    },
  },
  crypto: require('node:crypto'),
  toast() {},
  setInterval: () => 0, setTimeout, clearTimeout,
};
vm.runInNewContext(fs.readFileSync(path.join(webDir, 'workbench.js'), 'utf8'), wbCtx);
const fakeSnap = {
  server_id: 'srv1', engine_epoch: 1, generated_at: nowSec, symbol: 'BTCUSDT',
  paper_management: { settings: {} }, forms: {}, form: { mode: 'crossed', enabled: true }, marks: [], strategies: [],
  real_account: {
    account_id: 'REAL_1', status: 'READY', received_at: nowSec, positions_valid_until: nowSec + 10, generation: 1,
    manual_trading: { enabled: true }, positions: [], fills: [], account: { equity: 100, available: 100, used: 0, pnl: 0, currency: 'USDT' },
    orders: [
      { id: 'ord-eth-1', symbol: 'ETHUSDT', buy: true, qty: 0.25, price: 3210.5 },
      { id: 'ord-btc-1', symbol: 'BTCUSDT', buy: false, qty: 0.01, price: 70500 },
    ],
  },
};
const wb = wbCtx.window.RemoteWorkbench.start({ snapshot: () => fakeSnap, render() {}, locked: () => false, api: async () => ({}), issue() {} });
wb.command({ action: 'account_route' });
wbDom.viewReal.onclick();
assert.equal(wb.view(), 'REAL');
(async () => {
  wb.command({ action: 'cancel', id: 'ord-eth-1' });
  await new Promise(r => setTimeout(r, 0));
  wb.command({ action: 'cancel', id: 'ord-btc-1' });
  await new Promise(r => setTimeout(r, 0));
  assert.equal(confirmPrompts.length, 2);
  assert(confirmPrompts[0].includes('ETHUSDT') && confirmPrompts[0].includes('0.25 ETH') && confirmPrompts[0].includes('ID:ord-eth-1'));
  assert(confirmPrompts[1].includes('BTCUSDT') && confirmPrompts[1].includes('0.01 BTC') && confirmPrompts[1].includes('ID:ord-btc-1'));
  assert.notEqual(confirmPrompts[0], confirmPrompts[1]);
  assert(terminalSrc.includes("$('priceInput').value='';$('quantityInput').value='';"));

  // 9. Remote PAPER close_position on ETHUSDT from BTCUSDT clears 70000 and adopts 3500 preview
  const fakePaperSnap = {
    server_id: 'srv1', engine_epoch: 1, account_id: 'SIM', generated_at: nowSec, symbol: 'BTCUSDT',
    paper_management: { settings: {} },
    form: { mode: 'crossed', type: 'limit', operation: 'open', price: '70000', quantity: '0.5', enabled: true },
    positions: [{ id: 'pos-eth-paper', symbol: 'ETHUSDT', mode: 'isolated', side: 'long', qty: 1.2, available: 1.2 }],
    marks: [], strategies: [], real_account: { status: 'DISCONNECTED' },
  };
  const previewCalls = [];
  const wbPaper = wbCtx.window.RemoteWorkbench.start({
    snapshot: () => fakePaperSnap,
    render() {},
    locked: () => false,
    api: async (_url, _method, body) => {
      if (body?.action === 'ticket.preview') {
        previewCalls.push(body.ticket);
        return { context: { request_id: body.request_id }, form: { price: '3500', enabled: true, mode: 'isolated' } };
      }
      return { context: { request_id: body?.request_id } };
    },
    issue() {},
  });
  wbPaper.command({ action: 'close_position', id: 'pos-eth-paper' });
  assert.equal(wbPaper.project(fakePaperSnap).form.price, '');
  await new Promise(r => setTimeout(r, 240));
  assert.equal(previewCalls.length, 1);
  assert.equal(previewCalls[0].symbol, 'ETHUSDT');
  assert.equal(previewCalls[0].price, '');
  assert.equal(wbPaper.project(fakePaperSnap).form.price, '3500');

  // 10. remote.js applySnapshot accepts symbol-switch snapshot even with lower snapshot_seq
  const remoteSrc = fs.readFileSync(path.join(webDir, 'remote.js'), 'utf8');
  assert(remoteSrc.includes('snapshot.symbol===next.symbol&&next.snapshot_seq<snapshot.snapshot_seq'));
  assert(remoteSrc.includes('workbench?.symbolChanged?.(snapshot.symbol)'));

  await checkWorkbenchJobs();
  await checkStrategyManager(remoteSrc);
  checkStrategyLabels();
  console.log('Stage 2 multi-symbol Web UI checks passed!');
})().catch(err => {
  console.error(err);
  process.exit(1);
});

async function checkWorkbenchJobs() {
  const database = [
    { symbol: 'BITGET_USDT-FUTURES_ETHUSDT', interval: '1m', count: 42, start: '2026-12-01', end: '2026-12-02' },
    { symbol: 'BTCUSDT', interval: '1h', count: 12, start: '2026-12-03', end: '2026-12-04' },
  ];
  const overview = { status: 'ready', database, archives: { ADAUSDT: { exists: true } } };
  const job = {
    id: 'backtest-eth', kind: 'backtest', symbol: 'ETHUSDT', interval: '1m', class_name: 'TestStrategy',
    state: 'succeeded', start: '2026-12-01T10:00:00Z', end: '2026-12-02T10:00:00Z', has_result: true,
  };
  const snap = {
    ...fakeSnap, symbol: 'ETHUSDT', templates: [{ class_name: 'TestStrategy', title: 'Test strategy', defaults: { fixed_size: 1 } }],
    symbols: [{ symbol: 'ETHUSDT', price_step: '0.01' }, { symbol: 'BTCUSDT' }],
    instrument_specs: { BTCUSDT: { priceMultiplier: '0.1' } }, data_overview: overview,
    jobs: [job, { id: 'batch', kind: 'data.sync_batch', state: 'running', progress: { done: 1, total: 3, current: 'ADAUSDT' } }],
  };
  for (const id of ['jobForm', 'jobSymbol', 'jobCoverage', 'jobClass', 'jobParameters', 'jobTick', 'jobSize',
    'jobStart', 'jobEnd', 'jobInterval', 'jobCapital', 'jobFee', 'jobSlippage', 'jobSlippageRate',
    'jobList', 'jobResult', 'exportBacktest', 'exportBacktestTrades', 'dataOverview', 'databaseOverview',
    'syncBatch', 'importCsv', 'csvFile']) wbDom[id] = makeWbNode();
  const values = { jobSymbol: 'ETHUSDT', jobClass: 'TestStrategy', jobStart: job.start, jobEnd: job.end,
    jobInterval: '1m', jobCapital: '100000', jobFee: '0.0006', jobSize: '2', jobTick: '0.01',
    jobSlippage: '0', jobSlippageRate: '0.2' };
  for (const [id, value] of Object.entries(values)) wbDom[id].value = value;
  const opened = [], issued = [], downloads = [];
  const jobButton = { dataset: { job: job.id } };
  let jobListWrites = 0, jobMarkup = '';
  Object.defineProperty(wbDom.jobList, 'innerHTML', {
    get: () => jobMarkup,
    set: value => { jobListWrites++; jobMarkup = value; },
  });
  wbCtx.document.createComment = () => ({ isConnected: true, remove() { this.isConnected = false; } });
  wbCtx.document.createElement = tag => {
    if (tag === 'a') return { click() { downloads.push({ name: this.download, href: this.href }); } };
    return { ...wbCtx.document.createComment(), setAttribute() {} };
  };
  wbCtx.Blob = Blob;
  wbCtx.URL = { createObjectURL: blob => blob, revokeObjectURL() {} };
  wbCtx.favoriteSymbols = new Set(['SOLUSDT', 'ETHUSDT']);
  wbCtx.Option = function (text, value) { Object.assign(this, { text, value }); };
  const region = { appendChild() {} };
  wbDom.jobResult.appendChild = region.appendChild;
  wbDom.databaseOverview.parentElement = region;
  let refreshOverview;
  wbDom.dataOverview.click = () => { refreshOverview = wbDom.dataOverview.onclick(); };
  const addedSymbols = [];
  wbDom.jobSymbol.add = option => addedSymbols.push(option.value);
  const workbench = wbCtx.window.RemoteWorkbench.start({
    snapshot: () => snap, render() {}, locked: () => false,
    api: async (url, _method, payload) => {
      if (url === '/v1/jobs/backtest-eth') return {
        ...job, result: { symbol: 'ETHUSDT', statistics: {}, daily: [{ date: '2026-12-01' }], trades: [{ price: 3000 }], logs: [] },
      };
      assert.equal(payload.action, 'data.overview');
      return { ...overview, context: { request_id: payload.request_id } };
    },
    issue: (action, data) => issued.push(JSON.parse(JSON.stringify({ action, ...data }))),
  });
  wbCtx.window.RemoteDesktop = { open: raw => opened.push(JSON.parse(raw)) };
  for (const page of ['cta', 'backtest', 'data']) workbench.command({ action: 'nav', page });
  assert.deepEqual(opened, ['cta', 'backtest', 'data'].map(page => ({ action: 'nav', page, view: 'PAPER', symbol: 'ETHUSDT' })));
  delete wbCtx.window.RemoteDesktop;

  workbench.command({ action: 'nav', page: 'backtest' });
  assert.match(wbDom.workbenchBody.innerHTML, /合约乘数<input id="jobSize"[^>]*value="1"/);
  assert.match(wbDom.workbenchBody.innerHTML, /滑点比例 %<input id="jobSlippageRate"[^>]*value="0"/);
  assert.equal(wbDom.jobCoverage.textContent, '可用区间：2026-12-01 至 2026-12-02');
  wbDom.jobTick.value = '0.02';
  wbDom.jobTick.oninput();
  workbench.project(snap);
  assert.equal(wbDom.jobTick.value, '0.02');
  assert.equal(wbDom.jobTick.dataset.manual, '1');
  wbDom.jobSymbol.value = 'BTCUSDT';
  wbDom.jobSymbol.onchange();
  assert.equal(wbDom.jobTick.dataset.manual, '');
  assert.equal(wbDom.jobTick.value, '0.1');
  assert.equal(wbDom.jobCoverage.textContent, '暂无本地 1m 数据');
  wbDom.jobSymbol.value = 'ETHUSDT';
  wbDom.jobSymbol.onchange();
  assert.equal(wbDom.jobTick.value, '0.01');
  assert.match(wbDom.jobCoverage.textContent, /2026-12-01/);
  const submit = () => wbDom.jobForm.onsubmit({ preventDefault() {} });
  submit();
  assert.deepEqual(issued[0].job, {
    kind: 'backtest', symbol: 'ETHUSDT', interval: '1m', start: new Date(job.start).toISOString(), end: new Date(job.end).toISOString(),
    class_name: 'TestStrategy', capital: 100000, rate: 0.0006, slippage: 0, size: 2, slippage_rate: 0.002,
    pricetick: 0.01, parameters: { fixed_size: 1 },
  });
  wbDom.jobSlippage.value = '0.5';
  submit();
  assert.equal(issued.length, 1);
  wbDom.jobSlippageRate.value = '0';
  submit();
  assert.equal(issued[1].job.slippage, 0.5);
  assert(!Object.hasOwn(issued[1].job, 'slippage_rate'));
  assert.match(wbDom.jobList.innerHTML, /ETHUSDT · backtest · TestStrategy · 1m · succeeded/);
  assert.match(wbDom.jobList.innerHTML, /data\.sync_batch · running · 1\/3 · ADAUSDT/);
  const jobListHandler = wbDom.jobList.onclick;
  workbench.refreshDialog();
  snap.jobs = snap.jobs.map(j => ({ ...j }));
  workbench.refreshDialog();
  assert.equal(jobListWrites, 1);
  snap.jobs = [job, { ...snap.jobs[1], progress: { done: 2, total: 3, current: 'ETHUSDT' } }];
  workbench.project(snap);
  assert.equal(jobListWrites, 1);
  workbench.refreshDialog();
  assert.equal(jobListWrites, 2);
  assert.match(wbDom.jobList.innerHTML, /running · 2\/3 · ETHUSDT/);
  assert.equal(wbDom.jobList.onclick, jobListHandler);
  jobListHandler({ target: { closest: selector => selector === '[data-job-cancel]' ? { dataset: { jobCancel: 'batch' } } : null } });
  assert.deepEqual(issued.at(-1), { action: 'job.cancel', job_id: 'batch' });
  jobListHandler({ target: { closest: selector => selector === '[data-job]' ? jobButton : null } });
  await new Promise(setImmediate);
  assert.match(wbDom.jobResult.innerHTML, /<h3>回测结果 · ETHUSDT · TestStrategy · .* 至 .*<\/h3>/);
  wbDom.exportBacktest.onclick();
  wbDom.exportBacktestTrades.onclick();
  assert.deepEqual(downloads.map(file => file.name), ['backtest-ETHUSDT-daily.csv', 'backtest-ETHUSDT-trades.csv']);
  assert.match(await downloads[1].href.text(), /"price","symbol"\r\n"3000","ETHUSDT"/);
  wbDom.workbenchDialog.close();
  snap.jobs = [job];
  workbench.refreshDialog();
  assert.equal(jobListWrites, 2);

  snap.templates = [];
  wbDom.jobClass.value = '';
  workbench.command({ action: 'nav', page: 'backtest' });
  assert.equal(wbDom.jobParameters.value, '{}');
  assert.match(wbDom.workbenchBody.innerHTML, /type="submit" disabled/);

  workbench.command({ action: 'nav', page: 'data' });
  await refreshOverview;
  const markup = wbDom.databaseOverview.innerHTML;
  assert.match(markup, /<table>.*<th>合约<\/th><th>周期<\/th><th>K线数<\/th><th>开始<\/th><th>结束<\/th>/s);
  assert.match(markup, /data-overview-symbol="ETHUSDT".*<td>42<\/td>/s);
  assert.match(markup, /公共归档.*data-overview-symbol="ADAUSDT"/s);
  wbDom.databaseOverview.onclick({ target: { closest: () => ({ dataset: { overviewSymbol: 'ADAUSDT' } }) } });
  assert.equal(wbDom.jobSymbol.value, 'ADAUSDT');
  assert.deepEqual(addedSymbols, ['ADAUSDT']);
  wbDom.syncBatch.onclick();
  assert.deepEqual(issued.at(-1), { action: 'job.start', job: { kind: 'data.sync_batch', symbols: ['SOLUSDT', 'ETHUSDT', 'BTCUSDT', 'ADAUSDT'] } });
}

async function checkStrategyManager(remoteSrc) {
  const nodes = new Map();
  const getNode = id => {
    if (!nodes.has(id)) nodes.set(id, { ...makeWbNode(), value: '' });
    return nodes.get(id);
  };
  const fixedSize = { dataset: { param: 'fixed_size' }, defaultValue: '0.001', value: '0.001' };
  getNode('remoteTemplate').value = 'TestStrategy';
  getNode('remoteParameters').querySelector = selector => selector === '[data-param="fixed_size"]' ? fixedSize : null;
  let receiveSnapshot, symbolTraversals = 0;
  const frames = [];
  const storage = { getItem: () => null };
  const context = {
    Event, URLSearchParams, location: { protocol: 'http:', search: '' }, localStorage: storage, sessionStorage: storage,
    requestAnimationFrame: callback => frames.push(callback),
    receive: (_snapshot, healthy) => { context.document.documentElement.dataset.connected = String(healthy); },
    window: {
      addEventListener() {},
      PaperStream: class {
        constructor(onSnapshot) { receiveSnapshot = onSnapshot; this.connected = true; }
        connect() {}
      },
    },
    document: {
      getElementById: getNode, querySelector: getNode, querySelectorAll: () => [], addEventListener() {}, dispatchEvent() {},
      body: makeWbNode(), documentElement: { dataset: {}, classList: { add() {} } },
    },
  };
  vm.runInNewContext(remoteSrc, context);
  const remote = context.window.PaperRemote.start();
  const strategies = [
    { name: 'btc', symbol: 'BITGET_USDT-FUTURES_BTCUSDT.GLOBAL', state: 'RUNNING', variables: { trading: true } },
    { name: 'eth', symbol: 'BITGET_USDT-FUTURES_ETHUSDT.GLOBAL', state: 'STOPPED', variables: {} },
  ];
  const snapshot = {
    environment: 'PAPER', protocol_version: 1, generated_at: nowSec, market_fresh: true, recovery_blocked: true,
    symbol: 'BTCUSDT', symbols: [{ symbol: 'BTCUSDT' }, { symbol: 'ETHUSDT' }], strategies,
    positions: [{ id: 'pos-eth', symbol: 'ETHUSDT' }],
    templates: [{ class_name: 'TestStrategy', title: 'Test', defaults: { fixed_size: 0.001 } }],
    instrument_specs: {
      BTCUSDT: { minOrderQty: '0.0001', quantityMultiplier: '0.0001', priceMultiplier: '0.1' },
      ETHUSDT: { minOrderQty: '0.001', quantityMultiplier: '0.001', minOrderAmount: '5', priceMultiplier: '0.01' },
    },
    tickers: { ETHUSDT: { last: 3000 } },
  };
  const mapSymbols = snapshot.symbols.map;
  snapshot.symbols.map = function (...args) { symbolTraversals++; return mapSymbols.apply(this, args); };
  await receiveSnapshot(snapshot);
  assert.equal(symbolTraversals, 0);
  assert.equal(frames.length, 0);
  remote.command(JSON.stringify({ action: 'nav', page: 'cta' }));
  assert.equal(getNode('remoteManager').open, true);
  assert.equal(getNode('remoteSelected').textContent, 'btc · BTCUSDT · RUNNING');
  const filter = getNode('remoteInstanceSymbol');
  assert.match(filter.innerHTML, /全部合约.*BTCUSDT.*ETHUSDT/);
  filter.value = 'ETHUSDT';
  filter.onchange();
  assert.equal(getNode('remoteSelected').textContent, 'eth · ETHUSDT · STOPPED');
  assert.match(getNode('remoteInstances').innerHTML, /data-instance="eth"/);
  assert.doesNotMatch(getNode('remoteInstances').innerHTML, /data-instance="btc"/);
  assert.equal(getNode('remoteRecovery').innerHTML, '');

  const createSymbol = getNode('remoteSymbol');
  createSymbol.value = 'ETHUSDT';
  createSymbol.onchange();
  assert.equal(fixedSize.value, '0.002');
  assert.equal(getNode('remoteContractRules').textContent, '最小下单量 0.002 / 价格步长 0.01');
  fixedSize.value = '0.015';
  getNode('remoteParameters').oninput({ target: fixedSize });
  createSymbol.value = 'BTCUSDT';
  createSymbol.onchange();
  assert.equal(fixedSize.value, '0.015');
  assert.equal(getNode('remoteContractRules').textContent, '最小下单量 0.0001 / 价格步长 0.1');
  assert.equal(symbolTraversals, 1);
  await receiveSnapshot({ ...snapshot, symbols: [...snapshot.symbols, { symbol: 'SOLUSDT' }] });
  assert.equal(frames.length, 1);
  frames.shift()();
  assert.match(createSymbol.innerHTML, /SOLUSDT/);
  getNode('remoteManager').close();
  await receiveSnapshot(snapshot);
  assert.equal(symbolTraversals, 1);
  assert.equal(frames.length, 0);
}

function checkStrategyLabels() {
  const elements = {};
  const getNode = id => (elements[id] ||= {
    ...makeWbNode(), hidden: true, removeAttribute() {}, setAttribute() {},
    listeners: {}, addEventListener(event, handler) { this.listeners[event] = handler; },
  });
  const context = vm.createContext({
    URLSearchParams, location: { search: '' }, requestAnimationFrame() {},
    window: { addEventListener() {} },
    document: {
      getElementById: getNode, querySelector: () => null, querySelectorAll: () => [],
      documentElement: { dataset: {} }, addEventListener() {},
    },
    esc: String, setMarkup: (element, html) => { element.innerHTML = html; },
  });
  vm.runInContext(helperPrefix, context);
  vm.runInContext(terminalSrc.slice(terminalSrc.indexOf('const shortStrategySymbol='), terminalSrc.indexOf('function readLayoutPreference(')), context);
  vm.runInContext(`state.sidebar='strategy';
    model = { strategies: [
      { name: 'eth', symbol: 'BITGET_USDT-FUTURES_ETHUSDT.GLOBAL', variables: {}, parameters: {} },
      { name: 'btc', symbol: 'BITGET_USDT-FUTURES_BTCUSDT.GLOBAL', variables: {}, parameters: {} },
    ], marks: [{ strategy: 'old', symbol: 'SOLUSDT' }] }; renderStrategies();`, context);
  assert.match(getNode('strategyDetails').innerHTML, /合约<\/span><b>ETHUSDT<\/b>/);
  assert.match(getNode('runningStrategy').innerHTML, /eth · ETHUSDT.*btc · BTCUSDT/);
  vm.runInContext("model.strategies[0].symbol = 'ADAUSDT'; renderStrategies();", context);
  assert.match(getNode('runningStrategy').innerHTML, /eth · ADAUSDT/);

  vm.runInContext(terminalSrc.slice(terminalSrc.indexOf('(function initChartScopeMenu()'), terminalSrc.indexOf('(function initIndicatorSettingsDialog()')), context);
  getNode('chartScopeBtn').listeners.click();
  assert.match(getNode('chartScopeMenu').innerHTML, /eth \(ADAUSDT\).*btc \(BTCUSDT\).*old \(SOLUSDT\)/);
}
