'use strict';
(function(){
  const holder = document.querySelector('.chart-holder');
  const axisNote = document.getElementById('primaryAxisNote');
  const modeGroup = document.getElementById('chartModeSwitches');
  const visible = {equity:true, drawdown:true};
  const roundTrim = (v, d = 4) => { const f = 10 ** d, r = Math.round(Number(v) * f) / f; return r === 0 ? 0 : r; };
  const nf = v => roundTrim(v, 4).toLocaleString('en-US', {minimumFractionDigits:0, maximumFractionDigits:4});
  const usd = x => { const r = roundTrim(x, 4); return `${r > 0 ? '+' : ''}${nf(r)} USDT`; };
  const toNum = v => v != null && Number.isFinite(Number(v)) ? Number(v) : NaN;
  let mode = 'equity';
  let userSelectedMode = false;
  let supportsReturnMode = false;
  let data = {dates:[], rawEquity:[], drawdown:[], dailyPnlValues:[], cumulativePnl:[], returnPercent:[], chartReturn:[], chartDrawdown:[], curveStatus:[], cashFlow:[], hasCumulativePnl:false};

  function syncModeUi(){
    if(modeGroup) modeGroup.hidden = !supportsReturnMode;
    const isReturn = supportsReturnMode && mode === 'return';
    if(axisNote) axisNote.textContent = isReturn ? '左轴 · 累计收益率（%）' : '左轴 · 账户权益（USDT）';
    if(modeGroup){
      for(const button of modeGroup.querySelectorAll('button[data-mode]')){
        const active = button.dataset.mode === (isReturn ? 'return' : 'equity');
        button.classList.toggle('active', active);
        button.setAttribute('aria-pressed', String(active));
      }
    }
  }

  function draw(){
    const isReturn = supportsReturnMode && mode === 'return';
    drawPerformanceChart(holder, {
      dates: data.dates,
      equity: isReturn ? data.chartReturn : data.rawEquity,
      drawdown: data.chartDrawdown,
      dailyPnlValues: data.dailyPnlValues,
      visible,
      breakOnGaps: true,
      pnlLabel: '当日净盈亏',
      primaryFormat: isReturn ? 'percent' : 'usdt',
      primaryLabel: isReturn ? '累计收益率' : '账户权益',
      primaryTooltipLabel: ix => isReturn && data.curveStatus[ix] === 'flat_carry' ? '曲线延续值' : isReturn ? '累计收益率' : '账户权益',
      emptyMessage: isReturn && data.dates.length ? '资金流水不完整或净投入本金不为正，暂无法计算累计收益率' : '暂无账户权益与回撤数据',
      extraTooltip: ix => {
        const lines = [];
        if(data.curveStatus[ix] === 'flat_carry'){
          lines.push('<div class="tooltip-line minor curve-continuity-note">净投入本金不为正且净盈亏未变；本日收益率不适用，曲线沿用上一有效值。</div>');
        }
        if(data.hasCumulativePnl){
          const cum = data.cumulativePnl[ix];
          if(Number.isFinite(cum)){
            const r = roundTrim(cum, 4);
            lines.push(`<div class="tooltip-line minor"><span>累计净盈亏</span><b class="${r>=0?'green-ink':'red-ink'}">${usd(r)}</b></div>`);
          }else{
            lines.push('<div class="tooltip-line minor"><span>累计净盈亏</span><b>—</b></div>');
          }
        }
        if(isReturn && Number.isFinite(data.rawEquity[ix])){
          lines.push(`<div class="tooltip-line minor"><span>账户权益</span><b>${nf(data.rawEquity[ix])} USDT</b></div>`);
        }else if(!isReturn && Number.isFinite(data.returnPercent[ix])){
          const r = roundTrim(data.returnPercent[ix], 4);
          lines.push(`<div class="tooltip-line minor"><span>累计收益率</span><b class="${r>=0?'green-ink':'red-ink'}">${r>0?'+':''}${nf(r)}%</b></div>`);
        }
        if(Number.isFinite(data.cashFlow[ix]) && Math.abs(data.cashFlow[ix]) > 1e-9){
          lines.push(`<div class="tooltip-line minor"><span>当日净出入金</span><b>${usd(data.cashFlow[ix])}</b></div>`);
        }
        return lines;
      },
    });
  }

  if(modeGroup){
    for(const button of modeGroup.querySelectorAll('button[data-mode]')){
      button.addEventListener('click', () => {
        if(!supportsReturnMode) return;
        mode = button.dataset.mode === 'return' ? 'return' : 'equity';
        userSelectedMode = true;
        syncModeUi();
        draw();
      });
    }
  }

  window.renderAccountPerformance = (points, theme, options = {}) => {
    document.documentElement.dataset.theme = theme;
    document.getElementById('accountChartLoading').hidden = true;
    const opts = options && typeof options === 'object' ? options : {};
    supportsReturnMode = Boolean(opts.supportsReturnMode);
    if(!supportsReturnMode){
      mode = 'equity';
      userSelectedMode = false;
    }else if(!userSelectedMode){
      mode = opts.defaultMode === 'return' ? 'return' : 'equity';
    }
    const carry = point => !Number.isFinite(toNum(point[4])) && point[6] && point[6].curve_status === 'flat_carry' && Number.isFinite(toNum(point[6].curve_return_percent));
    const hasCumulativePnl = points.some(point => point[6] && Object.prototype.hasOwnProperty.call(point[6], 'cumulative_pnl'));
    data = {
      chartReturn: points.map(point => Number.isFinite(toNum(point[4])) ? toNum(point[4]) : carry(point) && Number.isFinite(toNum(point[6].curve_return_percent)) ? toNum(point[6].curve_return_percent) : NaN),
      chartDrawdown: points.map(point => Number.isFinite(toNum(point[2])) ? toNum(point[2]) : carry(point) && Number.isFinite(toNum(point[6].curve_drawdown_percent)) ? toNum(point[6].curve_drawdown_percent) : NaN),
      curveStatus: points.map(point => carry(point) ? 'flat_carry' : 'observed'),
      dates: points.map(([day]) => new Date(day + 'T00:00:00Z')),
      rawEquity: points.map(point => toNum(point[1])),
      drawdown: points.map(point => toNum(point[2])),
      dailyPnlValues: points.map(point => toNum(point[3])),
      cumulativePnl: points.map(point => point[6] ? toNum(point[6].cumulative_pnl) : NaN),
      hasCumulativePnl,
      returnPercent: points.map(point => point.length > 4 ? toNum(point[4]) : NaN),
      cashFlow: points.map(point => point.length > 5 ? toNum(point[5]) : NaN),
    };
    syncModeUi();
    draw();
  };

  bindPerformanceSeries(document.querySelector('.series-switches'), visible, draw);
  new ResizeObserver(draw).observe(holder);
})();
