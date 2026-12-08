'use strict';

(() => {
  const PERIODS = [['15m', '15min'], ['1h', '1h'], ['4h', '4h']];
  const ACTIONS = {entry: '开仓', add: '加仓', reduce: '减仓', exit: '平仓'};
  const HOUR = 3600000;
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const floor = (time, step) => Math.floor(time / step) * step;
  const beijing = time => new Date(time + 8 * HOUR).toISOString();
  const exact = time => time.replace(/\+08:00$/, '');
  const amount = new Intl.NumberFormat('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  function decimalPlaces(step) {
    const n = Number(step);
    if (!(n > 0) || !Number.isFinite(n)) return 0;
    const [digits, exponent] = n.toExponential().split('e');
    return Math.max(0, (digits.split('.')[1]?.length || 0) - Number(exponent));
  }
  function fmtReplayPrice(value, pricetick, minimumPlaces = 0) {
    if (!Number.isFinite(value)) return '—';
    const abs = Math.abs(value);
    const adaptive = abs === 0 || abs >= 100 ? 2 : Math.max(3, 3 - Math.floor(Math.log10(abs)));
    const places = Math.max(decimalPlaces(pricetick) || adaptive, minimumPlaces);
    if (abs > 0 && (abs < 1e-8 || (abs < 0.0001 && places > 8))) {
      return Number(value.toPrecision(7)).toExponential();
    }
    return value.toLocaleString('en-US', {maximumFractionDigits: Math.min(places, 12)});
  }
  const extractSymbol = contract => String(contract || '').toUpperCase()
    .match(/^(?:BITGET_USDT-FUTURES_)?([A-Z0-9]+USDT)(?:\.GLOBAL|\.USDT-FUTURES)?$/)?.[1];
  const lowerBound = (list, time, key) => {
    let lo = 0, hi = list.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (key(list[mid]) < time) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  };

  function duration(ms) {
    const seconds = Math.floor(ms / 1000);
    const parts = [[86400, '天'], [3600, '小时'], [60, '分'], [1, '秒']];
    return parts.map(([unit, label], i) => {
      const count = Math.floor(seconds / unit) % (i ? parts[i - 1][0] / unit : Infinity);
      return count ? count + ' ' + label : '';
    }).filter(Boolean).join(' ') || '不足 1 秒';
  }

  class ReplayChart {
    constructor(panel, trade, onRange) {
      this.plot = panel.querySelector('.replay-plot');
      this.candles = this.plot.querySelector('canvas');
      this.crosshair = this.plot.querySelector('canvas + canvas');
      this.ohlc = panel.querySelector('.replay-ohlc');
      this.tooltip = this.plot.querySelector('.replay-tip');
      this.trade = trade;
      this.onRange = onRange;
      this.size = new ResizeObserver(() => this.schedule());
      this.size.observe(this.plot);
      this.plot.addEventListener('wheel', event => {
        if (!this.geometry) return;
        event.preventDefault();
        const x = clamp((this.point(event).x - this.geometry.left) / this.geometry.width, 0, 1);
        this.zoom(event.deltaY > 0 ? 1.23 : 0.81, x);
      }, {passive: false});
      this.plot.addEventListener('pointerdown', event => {
        if (event.button !== 0 || !this.geometry) return;
        this.drag = {x: event.clientX, start: this.view.start, end: this.view.end, id: event.pointerId};
        this.plot.setPointerCapture(event.pointerId);
      });
      this.plot.addEventListener('pointermove', event => {
        if (this.drag?.id === event.pointerId) {
          const {x, start, end} = this.drag;
          const shift = (x - event.clientX) * (end - start) / this.geometry.width;
          if (Math.abs(x - event.clientX) > 2) this.setRange(start + shift, end + shift);
        }
        this.cursor = this.point(event);
        this.drawCursor();
      });
      this.plot.addEventListener('lostpointercapture', () => { this.drag = null; });
      this.plot.addEventListener('pointerleave', () => {
        this.cursor = null;
        this.drawCursor();
      });
      this.plot.addEventListener('keydown', event => {
        if (!this.view) return;
        const {start, end} = this.view;
        const shift = (end - start) * 0.15;
        if (event.key === '+' || event.key === '=') this.zoom(0.81, 0.5);
        else if (event.key === '-') this.zoom(1.23, 0.5);
        else if (event.key === 'ArrowLeft') this.setRange(start - shift, end - shift);
        else if (event.key === 'ArrowRight') this.setRange(start + shift, end + shift);
        else return;
        event.preventDefault();
      });
    }

    destroy() {
      this.size.disconnect();
      cancelAnimationFrame(this.frame);
    }

    point(event) {
      const rect = this.plot.getBoundingClientRect();
      return {x: event.clientX - rect.left, y: event.clientY - rect.top};
    }

    setPeriod(window, pages, view) {
      this.window = window;
      this.pages = pages;
      this.geometry = this.cursor = null;
      this.setRange(view.start, view.end, false);
    }

    setRange(start, end, manual = true) {
      const bounds = this.window;
      if (!bounds) return;
      const span = clamp(end - start, 8 * bounds.step, bounds.end - bounds.start);
      const left = clamp(start, bounds.start, bounds.end - span);
      this.view = {start: left, end: left + span};
      this.onRange(manual);
      this.schedule();
    }

    zoom(factor, at) {
      const {start, end} = this.view;
      const span = clamp((end - start) * factor, 8 * this.window.step, this.window.end - this.window.start);
      const anchor = start + at * (end - start);
      this.setRange(anchor - at * span, anchor + (1 - at) * span);
    }

    schedule() {
      if (this.frame) return;
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        this.draw();
      });
    }

    draw() {
      const {clientWidth: width, clientHeight: height} = this.plot;
      if (!this.view || width < 100 || !height) return;
      this.dpr = devicePixelRatio || 1;
      for (const canvas of [this.candles, this.crosshair]) {
        const w = Math.round(width * this.dpr), h = Math.round(height * this.dpr);
        if (canvas.width !== w || canvas.height !== h) {
          canvas.width = w;
          canvas.height = h;
        }
      }
      const ctx = this.candles.getContext('2d');
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      const style = getComputedStyle(this.plot);
      const color = name => style.getPropertyValue(name).trim();
      const palette = {grid: color('--replay-grid'), label: color('--replay-axis'),
        up: color('--replay-up'), down: color('--replay-down'), band: color('--replay-band'),
        edge: color('--replay-edge'), cross: color('--replay-cross')};
      const left = 10, top = 16, bottom = height - 27;
      const {start, end} = this.view, {step, start: origin, page_size: size} = this.window;
      const first = Math.floor((start - origin) / (step * size));
      const last = Math.ceil((end - origin) / (step * size));
      const candles = [];
      const candleStart = floor(start, step);
      for (let page = first; page < last; page++) {
        for (const bar of this.pages.get(page)?.candles || []) {
          if (bar[0] >= candleStart && bar[0] < end) candles.push(bar);
        }
      }
      const events = this.trade.events;
      const lo = lowerBound(events, start, e => e.time_ms);
      const hi = lowerBound(events, end, e => e.time_ms);
      let low = Infinity, high = -Infinity;
      for (const bar of candles) {
        low = Math.min(low, bar[3]);
        high = Math.max(high, bar[2]);
      }
      for (let i = lo; i < hi; i++) {
        low = Math.min(low, events[i].price);
        high = Math.max(high, events[i].price);
      }
      ctx.font = '11px ' + color('--mono');
      const priceTicks = [];
      let margin = width < 420 ? 64 : 82;
      if (Number.isFinite(low)) {
        const pad = Math.max((high - low) * 0.09, high * 0.0001);
        low -= pad;
        high += pad;
        const unit = 10 ** Math.floor(Math.log10((high - low) / 5));
        const target = (high - low) / 5 / unit;
        const spacing = (target <= 1 ? 1 : target <= 2 ? 2 : target <= 5 ? 5 : 10) * unit;
        for (let i = Math.ceil(low / spacing); i <= Math.floor(high / spacing); i++) {
          const value = i * spacing;
          const label = fmtReplayPrice(value, this.trade.pricetick, decimalPlaces(unit));
          priceTicks.push({value, label});
          if (label.length > 8) margin = Math.max(margin, Math.ceil(ctx.measureText(label).width) + 16);
        }
      }
      const right = width - Math.min(margin, width / 2);
      const x = time => left + (time - start) * (right - left) / (end - start);
      const marks = [];
      this.geometry = {left, right, top, bottom, width: right - left, x, palette, marks};
      ctx.textBaseline = 'middle';
      ctx.strokeStyle = palette.grid;
      ctx.fillStyle = palette.label;
      ctx.beginPath();
      ctx.moveTo(left, bottom); ctx.lineTo(right, bottom); ctx.lineTo(right, top);
      ctx.stroke();

      const tick = Math.ceil((end - start) / step / Math.max(2, Math.floor((right - left) / 115))) * step;
      ctx.textAlign = 'center';
      for (let time = Math.ceil((start + (end - start) * 38 / (right - left)) / tick) * tick;
           x(time) <= right - 25; time += tick) {
        const stamp = beijing(time);
        const label = end - start >= 10 * 24 * HOUR ? stamp.slice(0, 10) : stamp.slice(5, 16).replace('T', ' ');
        ctx.fillText(label, x(time), bottom + 14);
      }

      if (Number.isFinite(low)) {
        const y = value => bottom - (value - low) * (bottom - top) / (high - low);
        ctx.textAlign = 'left';
        for (const {value, label} of priceTicks) {
          ctx.fillStyle = palette.label;
          ctx.fillText(label, right + 7, y(value), width - right - 9);
          ctx.beginPath();
          ctx.moveTo(left, y(value)); ctx.lineTo(right, y(value));
          ctx.stroke();
        }
        ctx.save();
        ctx.beginPath(); ctx.rect(left, top, right - left, bottom - top); ctx.clip();
        const entry = x(this.trade.entry.time_ms), exit = x(this.trade.exit.time_ms);
        ctx.fillStyle = palette.band;
        ctx.fillRect(entry, top, exit - entry, bottom - top);
        ctx.strokeStyle = palette.edge;
        ctx.setLineDash([3, 4]);
        ctx.beginPath();
        ctx.moveTo(entry, top); ctx.lineTo(entry, bottom); ctx.moveTo(exit, top); ctx.lineTo(exit, bottom);
        ctx.stroke(); ctx.setLineDash([]);
        const body = clamp((right - left) * step / (end - start) * 0.68, 0.55, 14);
        for (const rising of [true, false]) {
          ctx.fillStyle = ctx.strokeStyle = rising ? palette.up : palette.down;
          ctx.beginPath();
          for (const [time, open, high, low, close] of candles) {
            if ((close >= open) !== rising) continue;
            const cx = x(time + step / 2);
            ctx.moveTo(cx, y(high)); ctx.lineTo(cx, y(low));
            if (body >= 1) ctx.fillRect(cx - body / 2, y(Math.max(open, close)), body, Math.max(1, Math.abs(y(open) - y(close))));
          }
          ctx.stroke();
        }
        for (let i = lo; i < hi; i++) {
          const event = events[i], mx = x(event.time_ms), my = y(event.price);
          marks.push({event, x: mx, y: my});
          this.drawMarker(ctx, event, mx, my, palette);
        }
        ctx.restore();
      }
      this.lastCandle = candles.at(-1);
      this.drawCursor();
    }

    drawMarker(ctx, event, x, y, palette) {
      const opening = event.action === 'entry' || event.action === 'add';
      const long = this.trade.side === 1;
      ctx.strokeStyle = ctx.fillStyle = opening === long ? palette.up : palette.down;
      ctx.lineWidth = 2;
      ctx.beginPath();
      if (event.action === 'entry') {
        const tip = long ? -10 : 10;
        ctx.moveTo(x, y + tip); ctx.lineTo(x, y - tip / 2);
        ctx.moveTo(x - 5, y + tip / 2); ctx.lineTo(x, y + tip); ctx.lineTo(x + 5, y + tip / 2);
      } else if (event.action === 'exit') {
        ctx.moveTo(x - 5, y - 5); ctx.lineTo(x + 5, y + 5);
        ctx.moveTo(x - 5, y + 5); ctx.lineTo(x + 5, y - 5);
      } else {
        ctx.rect(x - 5, y - 5, 10, 10);
        ctx.moveTo(x - 3, y); ctx.lineTo(x + 3, y);
        if (opening) { ctx.moveTo(x, y - 3); ctx.lineTo(x, y + 3); }
      }
      ctx.stroke(); ctx.lineWidth = 1;
    }

    drawCursor() {
      if (!this.geometry) return;
      const ctx = this.crosshair.getContext('2d');
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, this.plot.clientWidth, this.plot.clientHeight);
      const {left, right, top, bottom, palette, marks} = this.geometry;
      const point = this.cursor;
      let candle = this.lastCandle, matches = [], cursorTime = null, loaded = false;
      if (point && point.x >= left && point.x <= right && point.y >= top && point.y <= bottom) {
        const {start, end} = this.view;
        const {step, start: origin, page_size: size} = this.window;
        cursorTime = floor(start + (point.x - left) / (right - left) * (end - start), step);
        const page = this.pages.get(Math.floor((cursorTime - origin) / (step * size)));
        loaded = Boolean(page);
        candle = page?.candles.find(bar => bar[0] === cursorTime);
        ctx.strokeStyle = palette.cross;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(point.x, top); ctx.lineTo(point.x, bottom);
        ctx.moveTo(left, point.y); ctx.lineTo(right, point.y);
        ctx.stroke(); ctx.setLineDash([]);
        matches = marks.filter(mark => Math.abs(mark.x - point.x) <= 10 && Math.abs(mark.y - point.y) <= 13);
      }
      const price = value => fmtReplayPrice(value, this.trade.pricetick);
      const readable = candle ? beijing(candle[0]).slice(0, 16).replace('T', ' ') +
        `　开 ${price(candle[1])}　高 ${price(candle[2])}　低 ${price(candle[3])}　收 ${price(candle[4])}` :
        cursorTime === null ? '开 —　高 —　低 —　收 —' :
          beijing(cursorTime).slice(0, 16).replace('T', ' ') + (loaded ? '　该时段行情缺失' : '　等待行情');
      this.ohlc.textContent = readable;
      this.tooltip.hidden = !matches.length;
      if (matches.length) {
        this.tooltip.textContent = matches.slice(0, 6).map(({event}) =>
          `${ACTIONS[event.action]} · ${exact(event.time)}\n成交价 ${price(event.price)}　数量 ${event.quantity}` +
          (event.allocated ? '　配对量 ' + event.allocated : '') + '\n' +
          `成交 ${event.id || '不可用'} · 交易 ${this.trade.id}` +
          (event.reason ? '\n平仓原因 ' + event.reason : '')
        ).concat(matches.length > 6 ? ['其余 ' + (matches.length - 6) + ' 笔，放大视图或展开成交事件查看'] : []).join('\n\n');
        this.tooltip.style.left = clamp(point.x + 15, 4, this.plot.clientWidth - this.tooltip.offsetWidth - 5) + 'px';
        this.tooltip.style.top = clamp(point.y + 13, 4, this.plot.clientHeight - this.tooltip.offsetHeight - 4) + 'px';
      }
    }
  }

  class TradeReplay {
    static formatPrice = fmtReplayPrice;
    static decimalPlaces = decimalPlaces;

    constructor(wrapper, bridge) {
      this.wrapper = wrapper;
      this.bridge = bridge;
      this.cache = new Map();
      this.serial = 0;
      let width = 0;
      const size = new ResizeObserver(() => requestAnimationFrame(() => {
        if (wrapper.clientWidth === width) return;
        width = wrapper.clientWidth;
        if (width) wrapper.style.setProperty('--replay-width', width + 'px');
      }));
      size.observe(wrapper);
    }

    setJob(job) {
      this.close(true);
      if (job !== this.job) this.cache.clear();
      this.job = job;
    }

    close(immediate = false) {
      const state = this.active;
      if (!state) return;
      this.active = null;
      state.chart?.destroy();
      state.row.classList.remove('has-replay');
      state.row.querySelector('button').setAttribute('aria-expanded', 'false');
      state.row.querySelector('button').removeAttribute('aria-controls');
      state.drawer.inert = true;
      state.drawer.classList.remove('is-open');
      if (immediate) state.drawer.remove();
      else setTimeout(() => state.drawer.remove(), 230);
    }

    toggle(row) {
      const selected = this.active?.row === row;
      this.close();
      if (selected) return;
      const drawer = document.createElement('tr');
      drawer.className = 'trade-replay-row';
      drawer.id = 'trade-replay-' + ++this.serial;
      drawer.innerHTML = '<td colspan="8"><div class="replay-collapse"><div><section class="replay-panel" aria-label="交易 K 线复盘"></section></div></div></td>';
      const panel = drawer.querySelector('.replay-panel');
      row.after(drawer);
      row.classList.add('has-replay');
      const button = row.querySelector('button');
      button.setAttribute('aria-expanded', 'true');
      button.setAttribute('aria-controls', drawer.id);
      const state = {row, drawer, panel, id: row.dataset.replay, period: '1h', mode: 'full'};
      this.active = state;
      drawer.getBoundingClientRect();
      drawer.classList.add('is-open');
      if (row.getBoundingClientRect().bottom > innerHeight - 245)
        row.scrollIntoView({block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
      if (!state.id) {
        panel.innerHTML = '<p class="replay-notice" role="status">完整开平仓记录不可用。存档可能仍有未平仓数量，或缺少可关联的成交明细。</p>';
        return;
      }
      panel.innerHTML = '<div class="replay-skeleton shimmer-skeleton" role="status" aria-label="正在读取成交明细"></div>';
      this.bridge()?.replayInfo(this.job, state.id, payload => {
        if (this.active !== state) return;
        if (payload) this.mount(state, JSON.parse(payload));
        else panel.innerHTML = '<p class="replay-notice" role="status">该笔交易的复盘数据已不可用，请重新打开最近结果。</p>';
      });
    }

    mount(state, trade) {
      const {panel} = state;
      panel.innerHTML = `
        <header class="replay-heading"><strong></strong><span></span></header>
        <dl class="replay-summary"></dl>
        <div class="replay-chart">
          <div class="replay-readout"><div class="replay-ohlc"></div><span>北京时间</span></div>
          <div class="replay-plot" tabindex="0" aria-label="复盘 K 线图，方向键平移、加减键缩放">
            <canvas aria-hidden="true"></canvas><canvas aria-hidden="true"></canvas><div class="replay-tip" hidden></div>
            <div class="replay-skeleton shimmer-skeleton" role="status" aria-label="正在读取复盘 K 线"></div>
          </div>
        </div>
        <div class="replay-tools">
          <div class="segmented" role="group" aria-label="K 线周期">${PERIODS.map(([key, label]) =>
            `<button type="button" data-period="${key}">${label}</button>`).join('')}</div>
          <div class="replay-views" role="group" aria-label="图表定位">
            <button type="button" class="filter-btn" data-view="full">完整持仓</button>
            <button type="button" class="filter-btn" data-view="entry">聚焦开仓</button>
            <button type="button" class="filter-btn" data-view="exit">聚焦平仓</button>
            <button type="button" class="filter-btn" data-view="reset">重置视图</button>
          </div>
        </div>
        <div class="replay-foot"><span class="replay-status" role="status"></span>
          <button type="button" class="filter-btn replay-retry" hidden>重新读取</button>
          <details class="replay-events"><summary>成交事件 · ${trade.events.length} 笔</summary><ol></ol></details>
        </div>`;
      const heading = panel.querySelector('.replay-heading');
      heading.firstElementChild.textContent = trade.side === 1 ? '做多' : '做空';
      heading.firstElementChild.className = trade.side === 1 ? 'side-long' : 'side-short';
      heading.lastElementChild.textContent = `${trade.symbol || extractSymbol(trade.contract) || 'BTCUSDT'} 永续` +
        (trade.dataset === 'personal-csv' ? ' · 个人行情' : '') +
        (trade.allocation ? ' · 已实现配对，仓位未全平' : trade.events.length > 2 ? ' · 整笔持仓汇总' : '');
      const summary = panel.querySelector('dl');
      const price = value => fmtReplayPrice(value, trade.pricetick);
      const fields = [
        ['实际开仓 · 均价', exact(trade.entry.time), price(trade.entry_price) + ' USDT'],
        [trade.allocation ? '实际减仓 · 成交价' : '实际平仓 · 均价', exact(trade.exit.time),
          price(trade.exit_price) + ' USDT'],
        [trade.allocation ? '持仓时长 · 配对成交量' : '持仓时长 · 累计开仓成交量',
          duration(trade.exit.time_ms - trade.entry.time_ms), String(trade.quantity)],
        ['净盈亏 · 名义收益率', amount.format(trade.pnl) + ' USDT',
          (trade.return >= 0 ? '+' : '') + (trade.return * 100).toFixed(2) + '%'],
      ];
      if (trade.exit.reason) fields.push(['平仓原因', trade.exit.reason, '']);
      for (const [label, value, secondary] of fields) {
        const item = document.createElement('div');
        item.innerHTML = '<dt></dt><dd></dd><dd></dd>';
        item.children[0].textContent = label;
        item.children[1].textContent = value;
        item.children[2].textContent = secondary;
        item.children[2].hidden = !secondary;
        if (label.startsWith('净盈亏')) {
          item.className = trade.pnl >= 0 ? 'pnl-plus' : 'pnl-minus';
          item.title = '名义收益率 = 净盈亏 ÷ ' + (trade.allocation ? '配对开仓名义金额' : '累计开仓名义金额');
        }
        summary.append(item);
      }
      const details = panel.querySelector('details');
      details.addEventListener('toggle', () => {
        const list = details.querySelector('ol');
        if (!details.open || list.childElementCount) return;
        for (const event of trade.events) {
          const line = document.createElement('li');
          line.textContent = `${ACTIONS[event.action]}　${exact(event.time)}　${price(event.price)} USDT　数量 ${event.quantity}` +
            (event.allocated ? '　配对量 ' + event.allocated : '') + `　成交 ${event.id || '不可用'}`;
          list.append(line);
        }
      });
      state.trade = trade;
      state.chart = new ReplayChart(panel, trade, manual => {
        if (manual) state.mode = 'custom';
        this.update(state);
      });
      panel.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button) return;
        if (button.dataset.period && state.period !== button.dataset.period) {
          state.period = button.dataset.period;
          this.setPeriod(state);
        } else if (button.dataset.view) {
          state.mode = button.dataset.view === 'reset' ? 'full' : button.dataset.view;
          if (button.dataset.view === 'reset') state.chart.cursor = null;
          const view = this.windowFor(state);
          state.chart.setRange(view.start, view.end, false);
        } else if (button.classList.contains('replay-retry')) {
          for (const [index, page] of state.pages) {
            if (page.candles.length < (page.end - page.start) / state.chart.window.step) {
              state.pages.delete(index);
              this.cache.delete(this.cacheKey(state, index));
            }
          }
          state.error = '';
          this.update(state);
        }
      });
      this.setPeriod(state);
    }

    windowFor(state) {
      const range = state.trade.windows[state.period];
      if (state.mode === 'custom') return state.chart.view;
      if (state.mode === 'full') return range;
      const center = floor(state.trade[state.mode].time_ms, range.step);
      return {start: center - 12 * range.step, end: center + 13 * range.step};
    }

    setPeriod(state) {
      state.pages = new Map();
      state.error = '';
      state.chart.setPeriod(state.trade.windows[state.period], state.pages, this.windowFor(state));
    }

    cacheKey(state, index) {
      return JSON.stringify([this.job, state.id, state.period, index]);
    }

    update(state) {
      if (this.active !== state || !state.chart?.view) return;
      const w = state.chart.window, view = state.chart.view;
      const first = Math.floor((view.start - w.start) / w.step), last = Math.ceil((view.end - w.start) / w.step);
      const firstPage = Math.floor(first / w.page_size), endPage = Math.ceil(last / w.page_size);
      let next = null, missing = 0, waiting = 0, available = 0, score = Infinity;
      const entryPage = clamp(Math.floor((state.trade.entry.time_ms - w.start) / (w.page_size * w.step)), firstPage, endPage - 1);
      const exitPage = clamp(Math.floor((state.trade.exit.time_ms - w.start) / (w.page_size * w.step)), firstPage, endPage - 1);
      for (let index = firstPage; index < endPage; index++) {
        const key = this.cacheKey(state, index);
        const cached = this.cache.get(key);
        if (!state.pages.has(index) && cached) {
          this.cache.delete(key);
          this.cache.set(key, cached);
          state.pages.set(index, cached);
        }
        const page = state.pages.get(index);
        const span = Math.min(last, (index + 1) * w.page_size) - Math.max(first, index * w.page_size);
        if (page) {
          const count = lowerBound(page.candles, w.start + last * w.step, bar => bar[0]) -
            lowerBound(page.candles, w.start + first * w.step, bar => bar[0]);
          available += count;
          missing += span - count;
        } else {
          waiting += span;
          const priority = index === entryPage ? -2 : index === exitPage ? -1 : Math.abs(index - entryPage);
          if (priority < score) { next = index; score = priority; }
        }
      }
      const panel = state.panel;
      for (const button of panel.querySelectorAll('[data-period], [data-view]')) {
        if (button.dataset.view === 'reset') continue;
        const pressed = button.dataset.period === state.period || button.dataset.view === state.mode;
        button.classList.toggle('active', pressed);
        button.setAttribute('aria-pressed', String(pressed));
      }
      const loadingContent = !available && Boolean(waiting) && !state.error;
      panel.querySelector('.replay-skeleton').hidden = !loadingContent;
      panel.querySelector('.replay-retry').hidden = !state.error && (!missing || Boolean(waiting));
      const status = panel.querySelector('.replay-status');
      const message = state.error || (loadingContent ? '' : waiting ? `正在读取历史 K 线 · ${last - first - waiting} / ${last - first}` :
        !available ? '此范围暂无完整历史 K 线。成交标记来自回测记录。' :
          missing ? `可视范围缺少 ${missing} 根完整 K 线，图中保留缺口。` : '');
      if (status.textContent !== message) status.textContent = message;
      state.chart.schedule();
      if (next === null || this.inflight || state.error || !this.bridge()) return;
      this.inflight = {token: ++this.serial, job: this.job, state, period: state.period,
        index: next, key: this.cacheKey(state, next)};
      this.bridge().replayPage(this.inflight.token, this.job, state.id, state.period, next);
    }

    receive(token, payload) {
      const request = this.inflight;
      if (request?.token !== token) return;
      this.inflight = null;
      const page = JSON.parse(payload);
      const current = this.active === request.state && request.period === this.active.period && request.job === this.job;
      if (request.job === this.job && !page.error) {
        this.cache.set(request.key, page);
        if (this.cache.size > 128) this.cache.delete(this.cache.keys().next().value);
        if (current) this.active.pages.set(request.index, page);
      } else if (current) this.active.error = page.error;
      if (this.active) this.update(this.active);
    }

    repaint() {
      this.active?.chart?.schedule();
    }
  }

  window.TradeReplay = TradeReplay;
})();
