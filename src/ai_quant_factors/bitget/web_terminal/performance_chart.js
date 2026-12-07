'use strict';
(function(){
  const roundTrim=(x,d=4)=>{const f=10**d,r=Math.round(Number(x)*f)/f;return r===0?0:r};
  const fmt=(x,n=4)=>roundTrim(x,Math.min(4,n)).toLocaleString('en-US',{minimumFractionDigits:0,maximumFractionDigits:Math.min(4,n)});
  const dateFmt=d=>`${d.getUTCFullYear()}-${String(d.getUTCMonth()+1).padStart(2,'0')}-${String(d.getUTCDate()).padStart(2,'0')}`;
  const shortFmt=d=>`${d.getUTCFullYear()}.${String(d.getUTCMonth()+1).padStart(2,'0')}`;
  const usd=x=>{const r=roundTrim(x,4);return `${r>0?'+':''}${fmt(r,4)} USDT`};
  const MS=86400000;
  const NS='http://www.w3.org/2000/svg';
  const e=(tag,attrs={},childText)=>{const node=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);if(childText!==undefined)node.textContent=childText;return node};
  const fillAttrs=(node,attrs)=>{for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);return node};
  const nf=v=>fmt(v,4);
  function emptyPlot(svg, tip, width, height, message){
    svg.setAttribute('viewBox','0 0 '+width+' '+height);
    svg.replaceChildren(e('text',{x:width/2,y:height/2,'text-anchor':'middle',fill:'var(--axis-label,#93a7a7)','font-size':'13'},message));
    tip.style.display='none';
  }

  const chartColours={equity:'var(--plot-equity)',drawdown:'var(--plot-drawdown)'};
  window.bindPerformanceSeries = function(controls, visible, redraw) {
    for (const button of controls.querySelectorAll('button[data-series]')) {
      button.addEventListener('click', () => {
        const series = button.dataset.series;
        visible[series] = !visible[series];
        button.classList.toggle('active', visible[series]);
        button.setAttribute('aria-pressed', String(visible[series]));
        redraw();
      });
    }
  };

  window.drawPerformanceChart = function(holder, {dates, equity, drawdown, dailyPnlValues,
      visible, range = 'all', breakOnGaps = false, pnlLabel = '当日净盈亏',
      primaryFormat = 'usdt', primaryLabel = '账户权益', primaryTooltipLabel = null,
      emptyMessage = '暂无账户权益与回撤数据', extraTooltip = null}) {
    const sv = holder.querySelector('svg');
    const tooltip = holder.querySelector('.chart-tooltip');
    const W=holder.clientWidth,H=holder.clientHeight,small=W<600;
    if(!W||!H)return;
    const m={left:small?49:62,right:small?53:62,top:16,bottom:37};
    const pw=W-m.left-m.right,ph=H-m.top-m.bottom;
    if(!dates.length){emptyPlot(sv,tooltip,W,H,emptyMessage);return}
    const cutoff=dates.at(-1).getTime()-(range==='1y'?365:1095)*MS;
    const first=range==='all'?0:Math.max(0,dates.findIndex(date=>date.getTime()>=cutoff));
    const last=dates.length-1;
    const density=Math.max(1,Math.ceil((last-first)/Math.max(300,Math.floor(pw*1.2))));
    const equitySlice=equity.slice(first,last+1).filter(Number.isFinite),ddSlice=drawdown.slice(first,last+1).filter(Number.isFinite);
    if(!equitySlice.length&&!ddSlice.length){emptyPlot(sv,tooltip,W,H,emptyMessage);return}
    let nMin=equitySlice.length?Math.min(...equitySlice):0,nMax=equitySlice.length?Math.max(...equitySlice):1;
    const nPad=primaryFormat==='percent'?Math.max(.2,(nMax-nMin)*.12):Math.max(.12,(nMax-nMin)*.12);
    nMin-=nPad;nMax+=nPad;
    const equityAxisDigits=Math.abs(nMax)>=10000?0:Math.abs(nMax)>=1000?1:2;
    const dMin=Math.min(-1,...ddSlice)*1.10,dMax=0;
    const span = breakOnGaps ? dates[last] - dates[first] : last - first;
    const offset = ix => breakOnGaps ? dates[ix] - dates[first] : ix - first;
    const x = ix => m.left + pw * (span ? offset(ix) / span : .5);
    const prefix = sv.id || 'performance';
    const clipId = prefix + '-clip';
    const clipPath = 'url(#'+clipId+')';
    const yN=v=>m.top+(nMax-v)/(nMax-nMin)*ph;
    const yD=v=>m.top+(dMax-v)/(dMax-dMin)*ph;
    const series = [
      {key:'equity', values:equity, y:yN, base:yN(nMin), opacity:'.14', width:'2.3'},
      {key:'drawdown', values:drawdown, y:yD, base:yD(0), opacity:'.12', width:'2'},
    ];
    sv.replaceChildren();sv.setAttribute('viewBox',`0 0 ${W} ${H}`);
    const defs=e('defs');
    for (const {key, opacity} of series) {
      const g=e('linearGradient',{id:prefix+'-'+key,x1:'0',y1:'0',x2:'0',y2:'1'});
      g.append(e('stop',{offset:'0%','stop-color':chartColours[key],'stop-opacity':opacity}),
        e('stop',{offset:'100%','stop-color':chartColours[key],'stop-opacity':'0'}));
      defs.append(g);
    }
    const clip=e('clipPath',{id:clipId});
    clip.append(e('rect',{x:m.left,y:m.top,width:pw,height:ph}));
    defs.append(clip);sv.append(defs);
    const root=e('g');sv.append(root);
    for(let t=0;t<=4;t++){
      const yy=m.top+t/4*ph;
      root.append(e('line',{x1:m.left,y1:yy,x2:W-m.right,y2:yy,stroke:'var(--plot-grid,#2a3940)','stroke-width':'.8','stroke-dasharray':t===4?'0':'3 5'}));
      const n=nMax-(nMax-nMin)*t/4,d=dMax+(dMin-dMax)*t/4;
      const leftTick=primaryFormat==='percent'?(n>0?'+':'')+fmt(n,2)+'%':n.toLocaleString('en-US',{minimumFractionDigits:equityAxisDigits,maximumFractionDigits:equityAxisDigits});
      root.append(e('text',{x:m.left-12,y:yy+4,'text-anchor':'end',fill:visible.equity?'var(--axis-label,#869a99)':'var(--axis-disabled,#4c5c63)','font-size':'10.5','font-family':'var(--kstep-numeric-font)'},leftTick));
      root.append(e('text',{x:W-m.right+12,y:yy+4,'text-anchor':'start',fill:visible.drawdown?'var(--axis-label,#bd908a)':'var(--axis-disabled,#52616a)','font-size':'10.5','font-family':'var(--kstep-numeric-font)'},fmt(d,1)+'%'));
    }
    const steps=Math.min(last-first,small?3:6);
    for(let t=0;t<=steps;t++){
      const ix=Math.round(first+(last-first)*t/(steps||1)),xx=x(ix);
      root.append(e('line',{x1:xx,y1:m.top,x2:xx,y2:H-m.bottom,stroke:'var(--plot-grid-x,#243139)','stroke-width':'.65'}));
      const label=dates[last]-dates[first]<180*MS?dateFmt(dates[ix]).slice(5):range!=='all'||dates[last]-dates[first]<730*MS?shortFmt(dates[ix]):String(dates[ix].getUTCFullYear());
      root.append(e('text',{x:xx,y:H-13,'text-anchor':t===0?'start':t===steps?'end':'middle',fill:'var(--axis-label,#83969a)','font-size':'10.5','font-family':'var(--kstep-numeric-font)'},label));
    }
    for (const {key, values, y, base, width} of series) {
      if (!visible[key]) continue;
      let segment = [];
      const paintSegment = () => {
        if (!segment.length) return;
        const start = segment[0], end = segment.at(-1);
        if (start === end) {
          root.append(e('circle',{cx:x(start),cy:y(values[start]),r:'3',fill:chartColours[key],'data-plot':key}));
        } else {
          const path = segment.filter((_, j)=>j%density===0 || j===segment.length-1)
            .map((ix,j)=>(j?'L':'M')+x(ix).toFixed(2)+' '+y(values[ix]).toFixed(2)).join(' ');
          root.append(e('path',{d:path+` L ${x(end)} ${base} L ${x(start)} ${base} Z`,
            fill:'url(#'+prefix+'-'+key+')','clip-path':clipPath}));
          root.append(e('path',{d:path,stroke:chartColours[key],'stroke-width':width,fill:'none',
            'stroke-linejoin':'round','stroke-linecap':'round','clip-path':clipPath,'data-plot':key}));
        }
        segment = [];
      };
      for (let ix=first; ix<=last; ix++) {
        if (!Number.isFinite(values[ix]) || (breakOnGaps && ix>first && dates[ix]-dates[ix-1]>MS)) paintSegment();
        if (Number.isFinite(values[ix])) segment.push(ix);
      }
      paintSegment();
    }
    if(!visible.equity&&!visible.drawdown){
      root.append(e('text',{x:W/2,y:H/2,'text-anchor':'middle',fill:'var(--axis-label,#93a7a7)','font-size':'13'},'点击「净值」或「回撤」显示曲线'));
    }
    const cross=e('line',{y1:m.top,y2:H-m.bottom,stroke:'var(--crosshair,#aec2b7)','stroke-width':'.9','stroke-dasharray':'3 4',opacity:'0'});
    const dotN=e('circle',{r:'5',fill:chartColours.equity,stroke:'var(--panel,#132019)','stroke-width':'2',opacity:'0'});
    const dotD=e('circle',{r:'5',fill:chartColours.drawdown,stroke:'var(--panel,#281d1d)','stroke-width':'2',opacity:'0'});
    root.append(cross,dotN,dotD);
    const hit=e('rect',{x:m.left,y:m.top,width:pw,height:ph,fill:'transparent',style:'cursor:crosshair'});root.append(hit);
    hit.addEventListener('pointermove',ev=>{
      if(!visible.equity&&!visible.drawdown)return;
      const rect=sv.getBoundingClientRect(),mouseX=(ev.clientX-rect.left)*W/rect.width;
      let lo=first, hi=last;
      while (lo<hi) {
        const mid=Math.floor((lo+hi)/2);
        if (x(mid)<mouseX) lo=mid+1;
        else hi=mid;
      }
      const ix=lo>first && mouseX-x(lo-1)<x(lo)-mouseX ? lo-1 : lo;
      const fx=x(ix);
      fillAttrs(cross,{x1:fx,x2:fx,opacity:'1'});
      const hasEquity = visible.equity && Number.isFinite(equity[ix]);
      fillAttrs(dotN,{cx:fx,cy:hasEquity?yN(equity[ix]):0,opacity:hasEquity?'1':'0'});
      const hasDrawdown = visible.drawdown && Number.isFinite(drawdown[ix]);
      fillAttrs(dotD,{cx:fx,cy:hasDrawdown?yD(drawdown[ix]):0,opacity:hasDrawdown?'1':'0'});
      const pointLabel = typeof primaryTooltipLabel === 'function' ? primaryTooltipLabel(ix) : primaryLabel;
      const lines=[];
      if(primaryFormat==='percent'){
        if(Number.isFinite(equity[ix]))lines.push(`<div class="tooltip-line"><span>${visible.equity?'<i class="tooltip-dot green"></i>':''}${pointLabel}</span><b class="${equity[ix]>=0?'green-ink':'red-ink'}">${equity[ix]>0?'+':''}${fmt(equity[ix],2)}%</b></div>`);
        else lines.push(`<div class="tooltip-line"><span>${visible.equity?'<i class="tooltip-dot green"></i>':''}${pointLabel}</span><b>—</b></div>`);
      }else if(Number.isFinite(equity[ix])){
        lines.push(`<div class="tooltip-line"><span>${visible.equity?'<i class="tooltip-dot green"></i>':''}${pointLabel}</span><b>${nf(equity[ix])} USDT</b></div>`);
      }
      if(hasDrawdown)lines.push(`<div class="tooltip-line"><span><i class="tooltip-dot red"></i>当前回撤</span><b>${fmt(drawdown[ix],2)}%</b></div>`);
      else if(visible.drawdown)lines.push(`<div class="tooltip-line"><span><i class="tooltip-dot red"></i>当前回撤</span><b>—</b></div>`);
      if(Array.isArray(dailyPnlValues)&&dailyPnlValues.length){
        if(Number.isFinite(dailyPnlValues[ix]))lines.push(`<div class="tooltip-line minor"><span>${pnlLabel}</span><b class="${dailyPnlValues[ix]>=0?'green-ink':'red-ink'}">${usd(dailyPnlValues[ix])}</b></div>`);
        else lines.push(`<div class="tooltip-line minor"><span>${pnlLabel}</span><b>—</b></div>`);
      }
      if(typeof extraTooltip==='function'){for(const extra of extraTooltip(ix)||[])lines.push(extra);}
      tooltip.innerHTML=`<strong>${dateFmt(dates[ix])}</strong>`+lines.join('');
      tooltip.style.display='block';
      const maxL=Math.max(8,holder.clientWidth-tooltip.offsetWidth-8);
      const anchor=fx*rect.width/W;
      const right=anchor+18;
      const tx=Math.max(8,Math.min(maxL,right<=maxL?right:anchor-tooltip.offsetWidth-18));
      tooltip.style.left=tx+'px';tooltip.style.top=Math.max(8,Math.min(holder.clientHeight-tooltip.offsetHeight-8,(ev.clientY-rect.top)-40))+'px';
    });
    hit.addEventListener('pointerleave',()=>{cross.setAttribute('opacity','0');dotN.setAttribute('opacity','0');dotD.setAttribute('opacity','0');tooltip.style.display='none'});
    tooltip.style.display='none';
  };
})();
