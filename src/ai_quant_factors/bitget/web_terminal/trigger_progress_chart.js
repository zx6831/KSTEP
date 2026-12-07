'use strict';
(function () {
  const STEP = 900;
  const DAY = 86400;
  const NS = 'http://www.w3.org/2000/svg';
  const holder = document.getElementById('triggerHolder');
  const sv = document.getElementById('triggerProgressChart');
  const tooltip = document.getElementById('triggerTooltip');

  let points = [];
  let times = [];
  let viewLeft = 0;
  let viewRight = 0;
  let minLimit = 0;
  let maxLimit = 0;
  let canLoadOlder = false;
  let bridge = null;
  let dragging = false;
  let dragStartX = 0;
  let dragStartLeft = 0;
  let dragStartRight = 0;
  let lastHoverIndex = -1;

  if (window.qt && window.qt.webChannelTransport && typeof QWebChannel === 'function') {
    new QWebChannel(window.qt.webChannelTransport, channel => {
      bridge = channel.objects.triggerBridge || null;
    });
  }

  const el = (tag, attrs = {}, text) => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const setAttrs = (node, attrs) => {
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    return node;
  };
  const esc = s => String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
  const fmtPct = score => (score === 100 ? '100%' : `${Math.min(99.9, Number(score)).toFixed(1)}%`);
  const fmtPrice = v => {
    const num = Number(v);
    if (!Number.isFinite(num)) return '—';
    const abs = Math.abs(num);
    if (abs === 0) return '0.00';
    if (abs < 0.01) {
      const leadingZeros = Math.max(0, -Math.floor(Math.log10(abs)) - 1);
      const d = Math.min(12, Math.max(6, leadingZeros + 4));
      return num.toFixed(d).replace(/(\.\d*?[1-9])0+$/, '$1');
    }
    const d = abs < 1 ? 4 : abs < 100 ? 2 : 1;
    return num.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
  };
  const baseCoin = sym => String(sym || 'BTCUSDT').replace(/USDT$/i, '') || 'BTC';
  const fmtBj = (stamp, full = false) => {
    const d = new Date((Number(stamp) + 8 * 3600) * 1000);
    const pad = n => String(n).padStart(2, '0');
    const md = `${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
    const hm = `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
    return full ? `${d.getUTCFullYear()}-${md} ${hm}` : `${md} ${hm}`;
  };

  function clampRange(left, right) {
    const span = Math.max(STEP * 4, Math.min(DAY, right - left));
    let l = left;
    let r = left + span;
    if (r > maxLimit) {
      r = maxLimit;
      l = r - span;
    }
    if (l < minLimit) {
      l = minLimit;
      r = Math.min(maxLimit, l + span);
    }
    return [l, r];
  }

  function syncBridgeRange() {
    if (bridge && typeof bridge.onRangeChanged === 'function') {
      bridge.onRangeChanged(viewLeft, viewRight);
    }
    if (canLoadOlder && times.length && viewLeft <= times[0] + STEP) {
      if (bridge && typeof bridge.requestOlder === 'function') {
        bridge.requestOlder();
      }
    }
  }

  function buildTooltipHtml(pt) {
    const score = Number(pt.score);
    const lines = [];
    const cooling = Boolean(pt.cooldown);
    lines.push(
      `<div class="tooltip-line"><span><i class="tooltip-dot green"></i>触发进度</span>` +
      `<b class="${score >= 80 ? 'green-ink' : ''}">${cooling ? '冷却中' : fmtPct(score)}</b></div>`
    );
    if (Number.isFinite(pt.price)) {
      lines.push(`<div class="tooltip-line"><span>决策价</span><b>${fmtPrice(pt.price)} USDT</b></div>`);
    }
    if (cooling) {
      lines.push(`<div class="tooltip-line minor wrap"><span>预计可评估开仓</span><b>${fmtBj(pt.cooldown.eligible_at, true)} 北京时间</b></div>`);
    }
    const actionText = cooling ? '主仓冷却' : (pt.trade || pt.action || '—');
    lines.push(`<div class="tooltip-line wrap"><span>决策动作</span><b>${esc(actionText)}</b></div>`);
    if (score !== 100 && pt.condition) {
      lines.push(`<div class="tooltip-line minor wrap"><span>触发条件</span><b>${esc(pt.condition)}</b></div>`);
    }
    if (pt.source === 'real' && pt.pricing === 'archive_replay') {
      lines.push(`<div class="tooltip-line minor"><span>复算口径</span><b>实盘决策账本 + 行情归档</b></div>`);
    }
    if (Array.isArray(pt.fills)) {
      for (const f of pt.fills) {
        const label = pt.source === 'real' ? '实盘成交' : '模拟成交';
        const qty = Math.abs(Number(f.quantity));
        const coin = baseCoin(f.symbol || pt.symbol || 'BTCUSDT');
        lines.push(
          `<div class="tooltip-line minor"><span>${label}</span>` +
          `<b class="green-ink">${qty} ${esc(coin)} @ ${fmtPrice(f.price)}</b></div>`
        );
      }
    }
    return `<strong>${fmtBj(pt.time, true)}</strong>` + lines.join('');
  }

  function draw() {
    const W = holder.clientWidth;
    const H = holder.clientHeight;
    if (!W || !H) return;
    sv.setAttribute('viewBox', `0 0 ${W} ${H}`);
    sv.replaceChildren();
    tooltip.style.display = 'none';
    lastHoverIndex = -1;

    if (!points.length || viewRight <= viewLeft) {
      sv.append(el('text', {
        x: W / 2,
        y: H / 2,
        'text-anchor': 'middle',
        fill: 'var(--axis-label, #8895a6)',
        'font-size': '13',
      }, '暂无触发进度数据'));
      return;
    }

    const small = W < 580;
    const m = { left: small ? 46 : 54, right: 20, top: 20, bottom: 34 };
    const pw = Math.max(1, W - m.left - m.right);
    const ph = Math.max(1, H - m.top - m.bottom);
    const span = Math.max(1, viewRight - viewLeft);

    const xOf = stamp => m.left + ((stamp - viewLeft) / span) * pw;
    const yOf = score => m.top + ((108 - score) / 108) * ph;
    const yBase = yOf(0);
    const y100 = yOf(100);

    const defs = el('defs');
    const grad = el('linearGradient', { id: 'trigger-area-grad', x1: '0', y1: '0', x2: '0', y2: '1' });
    grad.append(
      el('stop', { offset: '0%', 'stop-color': 'var(--plot-equity)', 'stop-opacity': '.16' }),
      el('stop', { offset: '100%', 'stop-color': 'var(--plot-equity)', 'stop-opacity': '0' })
    );
    defs.append(grad);
    const clip = el('clipPath', { id: 'trigger-clip' });
    clip.append(el('rect', { x: m.left, y: m.top - 4, width: pw, height: ph + 8 }));
    defs.append(clip);
    sv.append(defs);

    const root = el('g');
    sv.append(root);

    // Horizontal gridlines (0%, 25%, 50%, 75%, 100%)
    for (const val of [0, 25, 50, 75, 100]) {
      const yy = yOf(val);
      const isTrigger = val === 100;
      root.append(el('line', {
        x1: m.left,
        y1: yy,
        x2: W - m.right,
        y2: yy,
        stroke: isTrigger ? 'var(--plot-equity)' : 'var(--plot-grid, #293342)',
        'stroke-opacity': isTrigger ? '.45' : '1',
        'stroke-width': isTrigger ? '1.1' : '.8',
        'stroke-dasharray': val === 0 ? '0' : (isTrigger ? '4 4' : '3 5'),
      }));
      root.append(el('text', {
        x: m.left - 10,
        y: yy + 4,
        'text-anchor': 'end',
        fill: isTrigger ? 'var(--plot-equity)' : 'var(--axis-label, #8895a6)',
        'font-size': '11',
        'font-family':'var(--kstep-numeric-font)',
      }, `${val}%`));
    }

    // X-axis time ticks aligned to Beijing time spacing
    const targetTicks = Math.max(2, Math.floor(pw / 115));
    const minStep = span / targetTicks;
    const spacings = [900, 1800, 3600, 7200, 10800, 14400, 21600, 28800, DAY];
    const spacing = spacings.find(s => s >= minStep) || DAY;
    const firstTick = Math.ceil((viewLeft + 28800) / spacing) * spacing - 28800;
    for (let t = firstTick; t <= viewRight; t += spacing) {
      const xx = xOf(t);
      if (xx < m.left + 8 || xx > W - m.right - 8) continue;
      root.append(el('line', {
        x1: xx,
        y1: m.top,
        x2: xx,
        y2: H - m.bottom,
        stroke: 'var(--plot-grid-x, #222c39)',
        'stroke-width': '.65',
      }));
      root.append(el('text', {
        x: xx,
        y: H - 12,
        'text-anchor': 'middle',
        fill: 'var(--axis-label, #8895a6)',
        'font-size': '11',
        'font-family':'var(--kstep-numeric-font)',
      }, fmtBj(t, false)));
    }

    // Split curve into contiguous 15-minute segments (break on gaps > STEP)
    const segments = [];
    let seg = [];
    for (let i = 0; i < points.length; i++) {
      const pt = points[i];
      if (seg.length && pt.time > seg[seg.length - 1].time + STEP) {
        segments.push(seg);
        seg = [];
      }
      seg.push(pt);
    }
    if (seg.length) segments.push(seg);

    for (const s of segments) {
      if (s.length === 1) {
        const pt = s[0];
        if (pt.time >= viewLeft - STEP && pt.time <= viewRight + STEP) {
          root.append(el('circle', {
            cx: xOf(pt.time),
            cy: yOf(pt.score),
            r: '3.5',
            fill: 'var(--plot-equity)',
            'clip-path': 'url(#trigger-clip)',
          }));
        }
        continue;
      }
      const d = s.map((pt, j) => `${j ? 'L' : 'M'}${xOf(pt.time).toFixed(2)} ${yOf(pt.score).toFixed(2)}`).join(' ');
      const xStart = xOf(s[0].time).toFixed(2);
      const xEnd = xOf(s[s.length - 1].time).toFixed(2);
      root.append(el('path', {
        d: `${d} L ${xEnd} ${yBase.toFixed(2)} L ${xStart} ${yBase.toFixed(2)} Z`,
        fill: 'url(#trigger-area-grad)',
        'clip-path': 'url(#trigger-clip)',
      }));
      root.append(el('path', {
        d,
        stroke: 'var(--plot-equity)',
        'stroke-width': '2.3',
        fill: 'none',
        'stroke-linejoin': 'round',
        'stroke-linecap': 'round',
        'clip-path': 'url(#trigger-clip)',
      }));
    }

    // Fired trade markers (score === 100)
    const fired = points.filter(p => p.score === 100 && p.time >= viewLeft - STEP && p.time <= viewRight + STEP);
    fired.forEach((pt, idx) => {
      const cx = xOf(pt.time);
      root.append(el('circle', {
        cx,
        cy: y100,
        r: '4.5',
        fill: 'var(--panel)',
        stroke: 'var(--plot-equity)',
        'stroke-width': '2.2',
        'clip-path': 'url(#trigger-clip)',
      }));
      const tag = (pt.trade || '').split(' · ')[0];
      if (tag && cx >= m.left + 12 && cx <= W - m.right - 12) {
        const ty = y100 + 18 + (idx % 2) * 16;
        root.append(el('text', {
          x: cx,
          y: ty,
          'text-anchor': cx < m.left + 44 ? 'start' : cx > W - m.right - 44 ? 'end' : 'middle',
          fill: 'var(--plot-equity)',
          'font-size': '11',
          'font-weight': '600',
        }, tag));
      }
    });

    // Crosshair + Hover dot (identical to performance_chart.js)
    const cross = el('line', {
      y1: m.top,
      y2: H - m.bottom,
      stroke: 'var(--crosshair, #8895a6)',
      'stroke-width': '.9',
      'stroke-dasharray': '3 4',
      opacity: '0',
    });
    const dot = el('circle', {
      r: '5',
      fill: 'var(--plot-equity)',
      stroke: 'var(--panel)',
      'stroke-width': '2',
      opacity: '0',
    });
    root.append(cross, dot);

    const hit = el('rect', {
      x: m.left,
      y: m.top,
      width: pw,
      height: ph,
      fill: 'transparent',
      style: 'cursor:crosshair',
    });
    root.append(hit);

    const hideHover = () => {
      lastHoverIndex = -1;
      cross.setAttribute('opacity', '0');
      dot.setAttribute('opacity', '0');
      tooltip.style.display = 'none';
    };

    const showHover = (ev) => {
      if (dragging || !times.length) return;
      const rect = sv.getBoundingClientRect();
      const mouseX = ((ev.clientX - rect.left) * W) / rect.width;
      const stamp = viewLeft + ((mouseX - m.left) / pw) * span;
      let lo = 0;
      let hi = times.length - 1;
      while (lo < hi) {
        const mid = Math.floor((lo + hi) / 2);
        if (times[mid] < stamp) lo = mid + 1;
        else hi = mid;
      }
      const ix = lo > 0 && stamp - times[lo - 1] < times[lo] - stamp ? lo - 1 : lo;
      if (Math.abs(stamp - times[ix]) > STEP) {
        hideHover();
        return;
      }
      const pt = points[ix];
      const fx = xOf(pt.time);
      if (fx < m.left || fx > W - m.right) {
        hideHover();
        return;
      }
      setAttrs(cross, { x1: fx, x2: fx, opacity: '1' });
      setAttrs(dot, { cx: fx, cy: yOf(pt.score), opacity: '1' });
      if (lastHoverIndex !== ix) {
        lastHoverIndex = ix;
        tooltip.innerHTML = buildTooltipHtml(pt);
      }
      tooltip.style.display = 'block';
      const maxL = Math.max(8, holder.clientWidth - tooltip.offsetWidth - 8);
      const anchor = (fx * rect.width) / W;
      const rightPos = anchor + 16;
      const tx = Math.max(8, Math.min(maxL, rightPos <= maxL ? rightPos : anchor - tooltip.offsetWidth - 16));
      const ty = Math.max(8, Math.min(holder.clientHeight - tooltip.offsetHeight - 8, (ev.clientY - rect.top) - 36));
      tooltip.style.left = `${tx}px`;
      tooltip.style.top = `${ty}px`;
    };

    hit.addEventListener('pointerdown', ev => {
      if (ev.button !== 0) return;
      dragging = true;
      dragStartX = ev.clientX;
      dragStartLeft = viewLeft;
      dragStartRight = viewRight;
      hit.style.cursor = 'grabbing';
      hit.setPointerCapture(ev.pointerId);
      hideHover();
    });

    hit.addEventListener('pointermove', ev => {
      if (dragging) {
        const rect = sv.getBoundingClientRect();
        const dxPx = ev.clientX - dragStartX;
        const dt = (-dxPx / Math.max(1, (pw * rect.width) / W)) * (dragStartRight - dragStartLeft);
        const [l, r] = clampRange(dragStartLeft + dt, dragStartRight + dt);
        if (Math.abs(l - viewLeft) > 1 || Math.abs(r - viewRight) > 1) {
          viewLeft = l;
          viewRight = r;
          draw();
          syncBridgeRange();
        }
        return;
      }
      showHover(ev);
    });

    const endDrag = () => {
      if (!dragging) return;
      dragging = false;
      hit.style.cursor = 'crosshair';
    };
    hit.addEventListener('pointerup', endDrag);
    hit.addEventListener('pointercancel', endDrag);
    hit.addEventListener('pointerleave', () => {
      endDrag();
      hideHover();
    });

    hit.addEventListener('wheel', ev => {
      const delta = Math.abs(ev.deltaX) > Math.abs(ev.deltaY) ? ev.deltaX : 0;
      if (!delta) return;
      ev.preventDefault();
      const dt = (delta / Math.max(1, pw)) * (viewRight - viewLeft);
      const [l, r] = clampRange(viewLeft + dt, viewRight + dt);
      viewLeft = l;
      viewRight = r;
      draw();
      syncBridgeRange();
    }, { passive: false });
  }

  window.renderTriggerProgress = function (payload, theme) {
    if (theme) document.documentElement.dataset.theme = theme;
    const data = payload || {};
    points = Array.isArray(data.points) ? data.points : [];
    const gauge = document.getElementById('triggerGauge');
    const current = points[points.length - 1];
    if (gauge) {
      gauge.hidden = !current;
      if (current) {
        gauge.dataset.value = String(current.score);
        gauge.dataset.status = current.cooldown ? '冷却中' : '';
      }
    }
    times = points.map(p => Number(p.time));
    viewLeft = Number(data.left || 0);
    viewRight = Number(data.right || 0);
    minLimit = Number(data.minLimit ?? viewLeft);
    maxLimit = Number(data.maxLimit ?? viewRight);
    canLoadOlder = Boolean(data.more);
    draw();
  };

  window.setTriggerRange = function (left, right) {
    const [l, r] = clampRange(Number(left), Number(right));
    viewLeft = l;
    viewRight = r;
    draw();
  };

  window.TriggerProgressFormat = { fmtPrice };
  new ResizeObserver(draw).observe(holder);
})();
