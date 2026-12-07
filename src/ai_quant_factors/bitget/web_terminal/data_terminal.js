'use strict';
(function () {
  const $ = s => document.querySelector(s);
  const $$ = s => Array.from(document.querySelectorAll(s));
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

  const PAGE_SIZE = 30;
  let bridge = null;
  let demoMode = false;
  let state = {
    mode: 0,
    hasPersonal: false,
    busy: false,
    syncing: false,
    status: '正在读取本地行情…',
    statusTone: 'busy',
    symbol: 'BTCUSDT',
    symbols: ['BTCUSDT'],
    rows: [],
    selectedPeriod: '1m',
    count: 0,
    first: null,
    last: null,
    gaps: null,
    gapRanges: [],
    preview: [],
    hourly: [],
    server: false,
    logs: [],
    progress: null,
  };

  let activeTab = 'preview';
  let searchQuery = '';
  let currentPage = 1;
  let pendingDeleteRow = null;
  let deleteTrigger = null;
  let toastTimer = null;
  let demoSyncTimer = null;

  function toast(msg) {
    const el = $('#toast');
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 3200);
  }

  function fmtInt(n) {
    return Number.isFinite(n) ? Math.round(n).toLocaleString('zh-CN') : '—';
  }

  function fmtPrice(v) {
    const num = Number(v);
    if (!Number.isFinite(num)) return '—';
    if (Math.abs(num) >= 0.01 || num === 0) {
      return num.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 2 });
    }
    const decimals = Math.min(12, Math.max(4, Math.ceil(-Math.log10(Math.abs(num))) + 4));
    return num.toFixed(decimals).replace(/(\.\d*?[1-9])0+$/, '$1').replace(/\.0+$/, '');
  }

  function fmtVol(v) {
    const num = Number(v);
    if (!Number.isFinite(num)) return '—';
    if (num >= 1000) return num.toLocaleString('en-US', { maximumFractionDigits: 2 });
    return num.toLocaleString('en-US', { minimumFractionDigits: 3, maximumFractionDigits: 4 });
  }

  function fmtTurnover(v) {
    const num = Number(v);
    if (!Number.isFinite(num)) return '—';
    return num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtBj(ms, dateOnly = false) {
    if (!Number.isFinite(ms)) return '—';
    const d = new Date(ms + 8 * 3600 * 1000);
    const pad = n => String(n).padStart(2, '0');
    const y = d.getUTCFullYear();
    const m = pad(d.getUTCMonth() + 1);
    const day = pad(d.getUTCDate());
    if (dateOnly) return `${y}-${m}-${day}`;
    return `${y}-${m}-${day} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
  }

  function fmtSpanDays(first, last) {
    if (!Number.isFinite(first) || !Number.isFinite(last) || last <= first) return '等待数据范围';
    const days = Math.max(1, Math.round((last - first) / 86400000));
    if (days >= 365) {
      return `覆盖约 ${(days / 365).toFixed(1)} 年（${days.toLocaleString('zh-CN')} 天）`;
    }
    return `覆盖约 ${days.toLocaleString('zh-CN')} 天`;
  }

  function setTheme(theme) {
    document.documentElement.dataset.theme = theme === 'light' ? 'light' : 'dark';
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = theme === 'light' ? '#f7f9fa' : '#131820';
  }

  function renderHeaderActions() {
    const mode = state.mode;
    const busy = state.busy;
    const activeSym = state.symbol || 'BTCUSDT';
    const symbols = Array.isArray(state.symbols) && state.symbols.length ? state.symbols : [activeSym];
    const contractSelect = $('#contractSelect');
    if (contractSelect) {
      const merged = symbols.includes(activeSym) ? symbols : [...symbols, activeSym];
      contractSelect.replaceChildren(...merged.map(sym => new Option(`${sym} · 永续`, sym)));
      contractSelect.value = activeSym;
      contractSelect.disabled = busy;
    }
    $('#refreshBtnText').textContent = mode === 2 ? '刷新服务器概况' : '刷新本地';
    $('#refreshBtn').disabled = busy;
    $('#importBtn').disabled = busy || mode === 2;
    $('#syncBtn').disabled = busy || mode !== 0;

    $$('.source-tab').forEach(btn => {
      const m = Number(btn.dataset.mode);
      const selected = m === mode;
      btn.classList.toggle('active', selected);
      btn.setAttribute('aria-selected', String(selected));
      btn.disabled = busy;
    });
    $('#sourceTag1').textContent = state.hasPersonal ? '已导入' : '未导入';

    const pill = $('#statusPill');
    pill.className = 'status-pill ' + (state.statusTone || '');
    $('#statusText').textContent = state.status || '就绪';
  }

  function renderSyncBanner() {
    const banner = $('#syncBanner');
    if (!state.syncing) {
      banner.hidden = true;
      return;
    }
    banner.hidden = false;
    const p = state.progress || { percent: 0, done: 0, total: 0 };
    const pct = Math.max(0, Math.min(100, Number(p.percent) || 0));
    $('#syncBannerPct').textContent = pct + '%';
    $('#syncProgressBar').setAttribute('aria-valuenow', String(pct));
    $('#syncProgressFill').style.width = pct + '%';
    $('#syncBannerDetail').textContent = p.total
      ? `已补齐 ${fmtInt(p.done)} / ${fmtInt(p.total)} 根分钟线`
      : (state.status || '正在连接 Bitget 公共行情…');
    $('#cancelSyncBtn').disabled = Boolean(state.cancelling);
    $('#cancelSyncBtn').querySelector('span').textContent = state.cancelling ? '正在取消…' : '取消同步';
  }

  function renderMetrics() {
    const hasData = Number(state.count) > 0;
    $('#metricCountCaption').textContent = state.server ? '服务器分钟线总量' : (state.mode === 1 ? '个人 CSV 分钟线' : '本地分钟线总量');
    $('#metricCount').textContent = hasData ? `${fmtInt(state.count)} 根` : (state.statusTone === 'error' ? '—' : '0 根');
    $('#metricCountFoot').textContent = state.server
      ? '服务端数据库统计（只读）'
      : (state.mode === 1 ? '独立 CSV 数据集 · 不参与公共同步' : '1m 原始 K 线 · 1h 自动派生');

    $('#metricStart').textContent = hasData ? fmtBj(state.first) : '—';
    $('#metricSpanFoot').textContent = hasData ? fmtSpanDays(state.first, state.last) : '等待数据范围';

    $('#metricLatest').textContent = hasData ? fmtBj(state.last) : '—';
    $('#metricLatestFoot').textContent = state.server ? '已换算为北京时间' : '北京时间 · 仅收录已收盘柱';

    const gapCard = $('#metricGapCard');
    const gapVal = $('#metricGaps');
    const gapFoot = $('#metricGapFoot');
    gapCard.classList.remove('has-gap');
    gapVal.classList.remove('ok', 'warn');

    if (state.server) {
      gapVal.textContent = '仅统计';
      gapFoot.textContent = '服务器概况不执行本地缺口扫描';
    } else if (!hasData) {
      gapVal.textContent = '—';
      gapFoot.textContent = '导入或同步后自动校验连续性';
    } else if (state.gaps === 0) {
      gapVal.textContent = '完整 · 0 缺口';
      gapVal.classList.add('ok');
      gapFoot.textContent = '首尾区间内 1m K 线连续无缺失';
    } else if (Number.isFinite(state.gaps)) {
      gapVal.textContent = `缺少 ${fmtInt(state.gaps)} 根`;
      gapVal.classList.add('warn');
      gapCard.classList.add('has-gap');
      gapFoot.textContent = `共 ${(state.gapRanges || []).length} 处缺口 · 点击同步可自动补齐`;
    } else {
      gapVal.textContent = '—';
      gapFoot.textContent = '等待校验';
    }
  }

  function renderCoverageTimeline() {
    const wrap = $('#coverageWrap');
    const hasSpan = !state.server && Number.isFinite(state.first) && Number.isFinite(state.last) && state.count > 0;
    wrap.hidden = !hasSpan;
    if (!hasSpan) return;

    const gaps = Number(state.gaps) || 0;
    const ranges = state.gapRanges || [];
    const rangeText = `日期覆盖  ${fmtBj(state.first)}  —  ${fmtBj(state.last)}` +
      (gaps > 0 ? `  ·  存在 ${fmtInt(gaps)} 根缺口` : '  ·  区间连续完整');
    $('#coverageRangeText').textContent = rangeText;

    const toggleBtn = $('#toggleGapsBtn');
    const gapList = $('#gapList');
    toggleBtn.hidden = ranges.length === 0;
    if (ranges.length === 0) {
      gapList.hidden = true;
    } else {
      gapList.innerHTML = ranges.slice(0, 24).map(([l, r]) => {
        const mins = Math.max(1, Math.round((r - l) / 60000));
        return `<span class="gap-chip">${fmtBj(l)} → ${fmtBj(r)}（缺 ${fmtInt(mins)} 根）</span>`;
      }).join('') + (ranges.length > 24 ? `<span class="gap-chip">其余 ${ranges.length - 24} 处…</span>` : '');
    }

    const svg = $('#coverageSvg');
    const box = $('#coverageRailBox');
    const w = Math.max(300, Math.round(box.clientWidth || 800));
    const first = state.first;
    const end = state.last + 60000;
    const span = Math.max(60000, end - first);
    const pad = 2;
    const trackW = w - pad * 2;
    const daySpan = state.last - first >= 86400000;

    const gapRects = ranges.map(([l, r], idx) => {
      const x = pad + ((l - first) / span) * trackW;
      const rw = Math.max(3, ((r - l) / span) * trackW);
      const mins = Math.max(1, Math.round((r - l) / 60000));
      return `<rect class="cov-gap" data-gap="${idx}" data-tip="缺口：${fmtBj(l)} → ${fmtBj(r)}（${fmtInt(mins)} 根）" x="${x.toFixed(1)}" y="6" width="${rw.toFixed(1)}" height="12" rx="1.5" fill="var(--amber)" />`;
    }).join('');

    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f, i) => {
      const x = pad + f * trackW;
      const ms = first + (state.last - first) * f;
      const label = daySpan ? fmtBj(ms, true) : fmtBj(ms).slice(11);
      const anchor = i === 0 ? 'start' : (i === 4 ? 'end' : 'middle');
      return `<line x1="${x.toFixed(1)}" y1="21" x2="${x.toFixed(1)}" y2="26" stroke="var(--stroke-strong)" stroke-width="1"/>` +
        `<text x="${x.toFixed(1)}" y="39" text-anchor="${anchor}" fill="var(--muted)" font-family="var(--mono)" font-size="10">${label}</text>`;
    }).join('');

    svg.setAttribute('viewBox', `0 0 ${w} 44`);
    svg.innerHTML =
      `<rect x="${pad}" y="6" width="${trackW}" height="12" rx="4" fill="var(--accent)" opacity="0.88" />` +
      gapRects + ticks;
  }

  function renderInventory() {
    const showSkeleton = state.busy && !state.rows.length;
    $('#inventorySkeleton').hidden = !showSkeleton;
    const hasRows = state.rows.length > 0;
    $('#inventoryTableWrap').hidden = showSkeleton || !hasRows;
    $('#inventoryEmpty').hidden = showSkeleton || hasRows;

    if (!hasRows && !showSkeleton) {
      const title = $('#inventoryEmptyTitle');
      const desc = $('#inventoryEmptyDesc');
      const actions = $('#inventoryEmptyActions');
      if (state.mode === 1) {
        title.textContent = '尚未导入个人 CSV 数据';
        desc.textContent = '个人 CSV 保存在独立数据库中，不会影响本地公共行情，也不参与 Bitget 增量同步。';
        actions.innerHTML = `<button type="button" class="btn btn-primary" data-empty-action="import">导入 CSV</button>`;
      } else if (state.mode === 2) {
        title.textContent = '暂无服务器概况数据';
        desc.textContent = state.statusTone === 'error' ? state.status : '服务器暂未返回数据库统计记录，可点击刷新重试。';
        actions.innerHTML = `<button type="button" class="btn btn-outline" data-empty-action="refresh">刷新服务器概况</button>`;
      } else {
        title.textContent = '本地公共行情暂无数据';
        desc.textContent = '点击“同步最新”从 Bitget 公共行情拉取历史分钟线，或导入个人 CSV。';
        actions.innerHTML =
          `<button type="button" class="btn btn-primary" data-empty-action="sync">同步最新</button>` +
          `<button type="button" class="btn btn-outline" data-empty-action="import">导入 CSV</button>`;
      }
      return;
    }

    const tbody = $('#inventoryBody');
    tbody.innerHTML = state.rows.map((row, idx) => {
      const selected = row.interval === state.selectedPeriod;
      const derived = row.interval === '1h';
      const actionHtml = state.server
        ? `<span class="source-tag readonly">只读统计</span>`
        : `<div class="row-actions">
            <button type="button" class="btn btn-outline btn-sm" data-row-action="view" data-index="${idx}" title="打开原生区间明细查看">
              <svg class="icon icon-xs" aria-hidden="true"><use href="#ic-eye"/></svg>查看
            </button>
            <button type="button" class="btn btn-outline btn-sm" data-row-action="export" data-index="${idx}" title="导出为 CSV 文件">
              <svg class="icon icon-xs" aria-hidden="true"><use href="#ic-download"/></svg>导出
            </button>
            ${row.interval === '1m' ? `<button type="button" class="icon-btn" data-row-action="more" data-index="${idx}" aria-label="分钟线更多操作" aria-haspopup="menu"><svg class="icon icon-xs" aria-hidden="true"><use href="#ic-more"/></svg></button>` : ''}
          </div>`;
      const symLabel = String(row.symbol || state.symbol || 'BTCUSDT')
        .replace(/^BITGET_USDT-FUTURES_/, '')
        .replace(/\.GLOBAL$/, '');
      return `<tr class="${selected ? 'selected' : ''}" data-period="${esc(row.interval)}" data-index="${idx}">
        <td class="mono">${esc(symLabel)}</td>
        <td><span class="period-badge ${derived ? 'derived' : ''}">${esc(row.interval)}</span></td>
        <td class="num mono">${fmtInt(row.count)}</td>
        <td class="mono">${esc(row.start)}</td>
        <td class="mono">${esc(row.end)}</td>
        <td class="actions-col">${actionHtml}</td>
      </tr>`;
    }).join('');
  }

  function getActiveCandles() {
    if (state.server) return [];
    const base = state.selectedPeriod === '1h' ? (state.hourly || []) : (state.preview || []);
    if (!searchQuery) return base;
    const q = searchQuery.toLowerCase();
    return base.filter(r => r.time.toLowerCase().includes(q));
  }

  function renderPreview() {
    $('#tabPreviewTitle').textContent = state.server ? '概况说明' : 'K 线预览';
    const isServer = state.server;
    $('#serverReadonlyNotice').hidden = !isServer;
    $('#previewTools').hidden = isServer || activeTab !== 'preview';

    const showSkeleton = !isServer && state.busy && !state.preview.length;
    $('#previewSkeleton').hidden = !showSkeleton;
    $('#candlesTableWrap').hidden = isServer || showSkeleton;
    $('#candlesFooter').hidden = isServer || showSkeleton;

    const allSource = state.selectedPeriod === '1h' ? (state.hourly || []) : (state.preview || []);
    $('#previewCountBadge').textContent = isServer ? '只读' : String(allSource.length);
    $('#previewContextChip').textContent = `${state.symbol || 'BTCUSDT'} / ${state.selectedPeriod || '1m'} · 最近 ${allSource.length} 根`;

    if (isServer || showSkeleton) return;

    const filtered = getActiveCandles();
    const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
    if (currentPage > totalPages) currentPage = totalPages;
    const start = (currentPage - 1) * PAGE_SIZE;
    const slice = filtered.slice(start, start + PAGE_SIZE);

    const tbody = $('#candlesBody');
    if (!slice.length) {
      tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:var(--muted);padding:28px 16px;">${
        searchQuery ? `未找到包含 “${esc(searchQuery)}” 的 K 线记录` : '暂无可预览的 K 线明细'
      }</td></tr>`;
    } else {
      tbody.innerHTML = slice.map(r => {
        const chg = r.open ? ((r.close - r.open) / r.open) * 100 : 0;
        const cls = chg >= 0 ? 'price-up' : 'price-down';
        const sign = chg >= 0 ? '+' : '';
        return `<tr>
          <td class="mono">${esc(r.time)}</td>
          <td class="num mono">${fmtPrice(r.open)}</td>
          <td class="num mono">${fmtPrice(r.high)}</td>
          <td class="num mono">${fmtPrice(r.low)}</td>
          <td class="num mono ${cls}">${fmtPrice(r.close)}</td>
          <td class="num mono ${cls}">${sign}${chg.toFixed(2)}%</td>
          <td class="num mono">${fmtVol(r.volume)}</td>
          <td class="num mono">${fmtTurnover(r.turnover)}</td>
        </tr>`;
      }).join('');
    }

    $('#pageIndicator').textContent = `${currentPage} / ${totalPages}`;
    $('#prevPageBtn').disabled = currentPage <= 1;
    $('#nextPageBtn').disabled = currentPage >= totalPages;
    $('#candlesFooterInfo').textContent = filtered.length
      ? `第 ${start + 1}–${start + slice.length} 根 / 共 ${filtered.length} 根预览 · 点击上方“查看”可浏览全库任意日期`
      : '共 0 根预览';
  }

  function renderLogs() {
    $('#logCountBadge').textContent = String(state.logs.length);
    const box = $('#logsConsole');
    if (!state.logs.length) {
      box.innerHTML = '<div class="log-line"><span class="log-time">--:--:--</span><span class="log-msg">暂无同步与操作日志</span></div>';
      return;
    }
    box.innerHTML = state.logs.map(entry =>
      `<div class="log-line"><span class="log-time">${esc(entry.time)}</span><span class="log-msg">${esc(entry.text)}</span></div>`
    ).join('');
    box.scrollTop = box.scrollHeight;
  }

  function renderTabs() {
    $$('.detail-tab').forEach(btn => {
      const sel = btn.dataset.tab === activeTab;
      btn.classList.toggle('active', sel);
      btn.setAttribute('aria-selected', String(sel));
    });
    $('#panePreview').hidden = activeTab !== 'preview';
    $('#paneLogs').hidden = activeTab !== 'logs';
    $('#previewTools').hidden = state.server || activeTab !== 'preview';
  }

  function renderAll() {
    renderHeaderActions();
    renderSyncBanner();
    renderMetrics();
    renderCoverageTimeline();
    renderInventory();
    renderTabs();
    renderPreview();
    renderLogs();
  }

  /* Action Dispatchers (Bridge or Demo) */
  function callSelectSource(mode) {
    if (state.busy || mode === state.mode) return;
    currentPage = 1;
    searchQuery = '';
    $('#candleSearch').value = '';
    if (bridge) {
      bridge.selectSource(mode);
    } else if (demoMode) {
      demoSwitchSource(mode);
    }
  }

  function callRefresh() {
    if (state.busy) return;
    if (bridge) {
      bridge.refresh();
    } else if (demoMode) {
      demoRefresh();
    }
  }

  function callSync() {
    if (state.busy || state.mode !== 0) return;
    if (bridge) {
      bridge.syncLatest();
    } else if (demoMode) {
      demoSync();
    }
  }

  function callCancelSync() {
    if (!state.syncing) return;
    state.cancelling = true;
    renderSyncBanner();
    if (bridge) {
      bridge.cancelSync();
    } else if (demoMode) {
      clearInterval(demoSyncTimer);
      state.busy = false;
      state.syncing = false;
      state.cancelling = false;
      state.status = '同步已取消；已保存的批次保留。';
      state.statusTone = 'warn';
      pushLog(state.status);
      toast(state.status);
      renderAll();
    }
  }

  function callImport() {
    if (state.busy || state.mode === 2) return;
    if (bridge) {
      bridge.importCsv();
    } else if (demoMode) {
      toast('演示模式：在客户端中将打开 CSV 导入向导');
      pushLog('演示模式：触发 CSV 导入对话框');
      renderLogs();
    }
  }

  function callRowAction(action, idx) {
    const row = state.rows[idx];
    if (!row) return;
    const sym = state.symbol || 'BTCUSDT';
    if (action === 'view') {
      if (bridge) bridge.viewData(row.interval);
      else toast(`演示模式：打开 ${sym} / ${row.interval} 完整区间查看`);
    } else if (action === 'export') {
      if (bridge) bridge.exportData(row.interval);
      else toast(`演示模式：导出 ${sym} / ${row.interval} 为 CSV`);
    }
  }

  function openDeleteModal(row) {
    pendingDeleteRow = row;
    deleteTrigger = document.activeElement;
    const sym = state.symbol || 'BTCUSDT';
    const dsName = state.mode === 1 ? '个人 CSV 独立数据集' : '本地公共行情缓存';
    $('#deleteModalDesc').textContent =
      `即将清空【${dsName}】中 ${sym} 的全部 ${fmtInt(row.count)} 根 1m 分钟线，派生的 1h 小时线也会同步清空。此操作不可撤销。`;
    $('#deleteModal').hidden = false;
    $('#cancelDeleteBtn').focus();
  }

  function closeDeleteModal() {
    pendingDeleteRow = null;
    $('#deleteModal').hidden = true;
    if (deleteTrigger?.isConnected) deleteTrigger.focus({preventScroll:true});
    deleteTrigger = null;
  }

  function confirmDelete() {
    const row = pendingDeleteRow;
    closeDeleteModal();
    if (!row) return;
    const sym = String(row.symbol || state.symbol || 'BTCUSDT')
      .replace(/^BITGET_USDT-FUTURES_/, '')
      .replace(/\.GLOBAL$/, '');
    if (bridge) {
      bridge.deleteMinutes(sym);
    } else if (demoMode) {
      state.rows = [];
      state.count = 0;
      state.preview = [];
      state.hourly = [];
      state.gaps = 0;
      state.gapRanges = [];
      state.status = '本地分钟线及派生小时线已清空。';
      pushLog(state.status);
      toast(state.status);
      renderAll();
    }
  }

  function pushLog(text) {
    const now = new Date();
    const pad = n => String(n).padStart(2, '0');
    const time = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
    state.logs.push({ time, text });
    if (state.logs.length > 500) state.logs.shift();
  }

  /* Event Wiring */
  $('#refreshBtn').addEventListener('click', callRefresh);
  $('#importBtn').addEventListener('click', callImport);
  $('#syncBtn').addEventListener('click', callSync);
  $('#cancelSyncBtn').addEventListener('click', callCancelSync);

  $('#sourceTabs').addEventListener('click', e => {
    const btn = e.target.closest('.source-tab');
    if (btn) callSelectSource(Number(btn.dataset.mode));
  });

  const contractSelectEl = $('#contractSelect');
  if (contractSelectEl) {
    contractSelectEl.addEventListener('change', e => {
      const sym = e.target.value;
      if (!sym || sym === state.symbol || state.busy) return;
      state.symbol = sym;
      state.rows = [];
      state.count = 0;
      state.gaps = null;
      state.gapRanges = [];
      state.preview = [];
      state.hourly = [];
      currentPage = 1;
      renderAll();
      if (bridge) {
        bridge.selectSymbol(sym);
      }
    });
  }

  $('#toggleGapsBtn').addEventListener('click', () => {
    const list = $('#gapList');
    const open = list.hidden;
    list.hidden = !open;
    $('#toggleGapsBtn').textContent = open ? '收起缺口明细' : '查看缺口明细';
  });

  $('#coverageRailBox').addEventListener('mousemove', e => {
    const gap = e.target.closest('.cov-gap');
    const tip = $('#coverageTooltip');
    if (!gap) {
      tip.hidden = true;
      return;
    }
    const rect = $('#coverageRailBox').getBoundingClientRect();
    tip.textContent = gap.dataset.tip || '';
    tip.style.left = Math.max(80, Math.min(rect.width - 80, e.clientX - rect.left)) + 'px';
    tip.hidden = false;
  });
  $('#coverageRailBox').addEventListener('mouseleave', () => {
    $('#coverageTooltip').hidden = true;
  });

  const actionMenu = $('#actionMenu');
  let menuRowIndex = null;
  function hideActionMenu() {
    actionMenu.hidden = true;
    menuRowIndex = null;
  }

  $('#inventoryBody').addEventListener('click', e => {
    const btn = e.target.closest('[data-row-action]');
    if (btn) {
      e.stopPropagation();
      const action = btn.dataset.rowAction;
      const idx = Number(btn.dataset.index);
      if (action === 'more') {
        const rect = btn.getBoundingClientRect();
        menuRowIndex = idx;
        actionMenu.style.top = (rect.bottom + 6) + 'px';
        actionMenu.style.left = Math.max(12, rect.right - 224) + 'px';
        actionMenu.hidden = false;
        return;
      }
      callRowAction(action, idx);
      return;
    }
    const tr = e.target.closest('tr[data-period]');
    if (!tr) return;
    const period = tr.dataset.period;
    if (period !== state.selectedPeriod) {
      state.selectedPeriod = period;
      currentPage = 1;
      renderInventory();
      renderPreview();
      if (bridge) bridge.selectPeriod(period);
    }
  });

  $('#menuDeleteMinutes').addEventListener('click', () => {
    const row = menuRowIndex !== null ? state.rows[menuRowIndex] : null;
    hideActionMenu();
    if (row) openDeleteModal(row);
  });

  document.addEventListener('click', e => {
    if (!actionMenu.hidden && !e.target.closest('#actionMenu') && !e.target.closest('[data-row-action="more"]')) {
      hideActionMenu();
    }
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      hideActionMenu();
      if (!$('#deleteModal').hidden) closeDeleteModal();
    }
  });

  $('#closeDeleteModal').addEventListener('click', closeDeleteModal);
  $('#cancelDeleteBtn').addEventListener('click', closeDeleteModal);
  $('#confirmDeleteBtn').addEventListener('click', confirmDelete);
  $('#deleteModal').addEventListener('click', e => {
    if (e.target === $('#deleteModal')) closeDeleteModal();
  });
  $('#deleteModal').addEventListener('keydown', e => {
    if (e.key !== 'Tab') return;
    const first = $('#closeDeleteModal'), last = $('#confirmDeleteBtn');
    if (e.shiftKey && e.target === first) {e.preventDefault();last.focus();}
    if (!e.shiftKey && e.target === last) {e.preventDefault();first.focus();}
  });

  $('#inventoryEmpty').addEventListener('click', e => {
    const btn = e.target.closest('[data-empty-action]');
    if (!btn) return;
    const act = btn.dataset.emptyAction;
    if (act === 'sync') callSync();
    else if (act === 'import') callImport();
    else if (act === 'refresh') callRefresh();
  });

  $$('.detail-tab').forEach(btn => {
    btn.addEventListener('click', () => {
      activeTab = btn.dataset.tab;
      renderTabs();
    });
  });

  $('#candleSearch').addEventListener('input', e => {
    searchQuery = e.target.value.trim();
    currentPage = 1;
    renderPreview();
  });

  $('#prevPageBtn').addEventListener('click', () => {
    if (currentPage > 1) { currentPage--; renderPreview(); }
  });
  $('#nextPageBtn').addEventListener('click', () => {
    currentPage++;
    renderPreview();
  });
  $('#clearLogsBtn').addEventListener('click', () => {
    state.logs = [];
    renderLogs();
  });

  window.addEventListener('resize', () => renderCoverageTimeline());

  /* Qt WebChannel Connection */
  function applySnapshot(jsonStr) {
    let payload;
    try { payload = JSON.parse(jsonStr); } catch (_) { return; }
    Object.assign(state, payload);
    if (state.rows.length && !state.rows.some(r => r.interval === state.selectedPeriod)) {
      state.selectedPeriod = state.rows[0].interval;
    }
    renderAll();
  }

  /* Demo Mode Data (used when opened directly in browser outside Qt for inspection/verification) */
  function buildDemoCandles(count, stepMs, basePrice) {
    const now = Date.UTC(2026, 10, 17, 4, 9, 0); // 2026-11-17 12:09 BJ
    const out = [];
    let p = basePrice;
    for (let i = 0; i < count; i++) {
      const ts = now - i * stepMs;
      const drift = Math.sin(i * 0.37) * 42 + Math.cos(i * 0.13) * 18;
      const close = +(p + drift * 0.15).toFixed(1);
      const open = +(close - Math.sin(i * 0.9) * 28).toFixed(1);
      const high = +(Math.max(open, close) + 12 + (i % 7) * 4.5).toFixed(1);
      const low = +(Math.min(open, close) - 11 - (i % 5) * 4.2).toFixed(1);
      const vol = +(12.4 + (i % 19) * 3.17).toFixed(4);
      const turnover = +(vol * close).toFixed(2);
      out.push({ time: fmtBj(ts), open, high, low, close, volume: vol, turnover });
      p = open;
    }
    return out;
  }

  function bootDemo() {
    demoMode = true;
    $('#bridgeModeLabel').textContent = 'PREVIEW MODE · 静态审核与交互演示';
    const first = Date.UTC(2023, 10, 12, 10, 35, 0);
    const last = Date.UTC(2026, 10, 17, 4, 9, 0);
    state = {
      mode: 0,
      hasPersonal: false,
      busy: false,
      syncing: false,
      cancelling: false,
      status: '本地数据已刷新 · 16:30:12 · 本地内部缺少 12 根分钟线',
      statusTone: 'warn',
      rows: [
        { symbol: 'BITGET_USDT-FUTURES_BTCUSDT', interval: '1m', count: 1585055, start: '2023-11-12 18:35', end: '2026-11-17 12:09' },
        { symbol: 'BITGET_USDT-FUTURES_BTCUSDT', interval: '1h', count: 26417, start: '2023-11-12 19:00', end: '2026-11-17 11:00' },
      ],
      selectedPeriod: '1m',
      count: 1585055,
      first,
      last,
      gaps: 12,
      gapRanges: [
        [Date.UTC(2025, 3, 14, 2, 10, 0), Date.UTC(2025, 3, 14, 2, 17, 0)],
        [Date.UTC(2026, 6, 3, 14, 40, 0), Date.UTC(2026, 6, 3, 14, 45, 0)],
      ],
      preview: buildDemoCandles(240, 60000, 91480.5),
      hourly: buildDemoCandles(120, 3600000, 91480.5),
      server: false,
      logs: [
        { time: '16:30:10', text: '正在刷新本地数据…' },
        { time: '16:30:12', text: '本地数据已刷新 · 16:30:12 · 本地内部缺少 12 根分钟线' },
      ],
      progress: null,
    };
    renderAll();
  }

  function demoSwitchSource(mode) {
    state.mode = mode;
    if (mode === 2) {
      state.server = true;
      state.count = 1585200;
      state.first = Date.UTC(2023, 10, 12, 10, 35, 0);
      state.last = Date.UTC(2026, 10, 17, 6, 34, 0);
      state.gaps = null;
      state.gapRanges = [];
      state.rows = [
        { symbol: 'BITGET_USDT-FUTURES_BTCUSDT', interval: '1m', count: 1585200, start: '2023-11-12 18:35', end: '2026-11-17 14:34' },
      ];
      state.selectedPeriod = '1m';
      state.status = '服务器概况已刷新 · 时间已换算为北京时间；未下载任何历史 K 线。';
      state.statusTone = '';
      pushLog(state.status);
    } else if (mode === 1) {
      state.server = false;
      state.rows = [];
      state.count = 0;
      state.first = null;
      state.last = null;
      state.gaps = 0;
      state.gapRanges = [];
      state.preview = [];
      state.hourly = [];
      state.status = '个人 CSV 数据集为空，点击“导入 CSV”加载独立历史行情。';
      state.statusTone = '';
      pushLog(state.status);
    } else {
      bootDemo();
      return;
    }
    renderAll();
  }

  function demoRefresh() {
    state.status = state.mode === 2 ? '服务器概况已刷新 · 刚刚' : '本地数据已刷新 · 刚刚';
    pushLog(state.status);
    toast(state.status);
    renderAll();
  }

  function demoSync() {
    state.busy = true;
    state.syncing = true;
    state.cancelling = false;
    state.status = '正在连接 Bitget 公共行情，检查本地缺口…';
    state.statusTone = 'busy';
    state.progress = { percent: 8, done: 12, total: 150 };
    pushLog(state.status);
    renderAll();
    let step = 1;
    demoSyncTimer = setInterval(() => {
      step++;
      const pct = Math.min(100, step * 25);
      state.progress = { percent: pct, done: Math.round(150 * pct / 100), total: 150 };
      renderSyncBanner();
      if (pct >= 100) {
        clearInterval(demoSyncTimer);
        state.busy = false;
        state.syncing = false;
        state.gaps = 0;
        state.gapRanges = [];
        state.count += 150;
        state.rows[0].count = state.count;
        state.status = '同步完成：新增 150 根，检查范围无缺口。数据来自 Bitget 公共行情。';
        state.statusTone = '';
        pushLog(state.status);
        toast(state.status);
        renderAll();
      }
    }, 350);
  }

  if (window.qt && window.qt.webChannelTransport && typeof QWebChannel === 'function') {
    new QWebChannel(window.qt.webChannelTransport, channel => {
      bridge = channel.objects.dataBridge;
      bridge.snapshot.connect(applySnapshot);
      bridge.theme.connect(setTheme);
      bridge.progress.connect(jsonStr => {
        try {
          state.progress = JSON.parse(jsonStr);
          state.syncing = true;
          renderSyncBanner();
        } catch (_) {}
      });
      bridge.logLine.connect((time, text) => {
        state.logs.push({ time, text });
        if (state.logs.length > 2000) state.logs.shift();
        state.status = text;
        $('#statusText').textContent = text;
        renderLogs();
      });
      bridge.toast.connect(toast);
      bridge.ready();
    });
  } else {
    bootDemo();
  }
})();
