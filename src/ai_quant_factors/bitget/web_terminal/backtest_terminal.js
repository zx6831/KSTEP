'use strict';
(function(){
  const $=s=>document.querySelector(s);
  const $$=s=>Array.from(document.querySelectorAll(s));
  const fmt=(x,n=2)=>Number(x).toFixed(n);
  const dateFmt=d=>`${d.getUTCFullYear()}-${String(d.getUTCMonth()+1).padStart(2,'0')}-${String(d.getUTCDate()).padStart(2,'0')}`;
  const shortFmt=d=>`${d.getUTCFullYear()}.${String(d.getUTCMonth()+1).padStart(2,'0')}`;
  const pct=x=>`${x>=0?'+':''}${fmt(x*100)}%`;
  const usd=x=>`${x>=0?'+':''}${fmt(x)} USDT`;
  let toastTimeout;
  function toast(message){const el=$('#toast');el.textContent=message;el.classList.add('show');clearTimeout(toastTimeout);toastTimeout=setTimeout(()=>el.classList.remove('show'),3200)}
  const MS=86400000;
  const missing='—';
  const show=(value,format)=>Number.isFinite(value)?format(value):missing;
  let dates=[], equity=[], drawdown=[], dailyPnlValues=[];
  let tradePreview={}, tradeMode='closed', tradeJob, pageRequest=0, page=1;
  let bridge, reportConfig, pairingAvailable=true, taskActive=false;
  let symbolMeta={}, reportPriceStep, reportQuantityStep, configured=false;
  const esc=value=>String(value).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);

  const beijing=value=>value?value.replace(/\+08:00$/,''):missing;
  const orderNumber=value=>value?String(value).replace(/^BACKTESTING\./,''):missing;
  const rawDirections={long:'买入',short:'卖出','多':'买入','空':'卖出'};
  const rawOffsets={open:'开仓',close:'平仓',closetoday:'平今',closeyesterday:'平昨','开':'开仓','平':'平仓','平今':'平今','平昨':'平昨'};
  const pairedColumns=['平仓单号','开仓下单时间（北京时间）','方向','开仓价 (USDT)','平仓价 (USDT)','持仓时长','净收益 (USDT)','状态'];
  const fillColumns=['订单编号','下单时间（北京时间）','成交时间（北京时间）','买卖','开平','成交价 (USDT)','成交量','成交编号'];
  const cell=(value,style='mono')=>'<td class="'+style+'">'+esc(value??missing)+'</td>';
  const replay=new TradeReplay($('.table-wrapper'),()=>bridge);
  const tradeBody=$('#tradeTableBody');
  const replayRow=t=>'<tr data-replay="'+esc(t.replay_id||'')+'">';
  const tradeIdCell=value=>'<td class="mono"><button type="button" class="replay-trigger" aria-expanded="false" '+
    'aria-label="交易复盘 '+esc(orderNumber(value))+'">'+esc(orderNumber(value))+'</button></td>';

  tradeBody.addEventListener('click',event=>{
    const row=event.target.closest('tr[data-replay]');
    if(row)replay.toggle(row);
  });

  function renderTrades(data){
    replay.close(true);
    const raw=tradeMode==='fills';
    $('.table-wrapper').classList.toggle('raw-fills',raw);
    $('#tradeTableHead').innerHTML=(raw?fillColumns:pairedColumns).map(x=>'<th scope="col">'+x+'</th>').join('');
    $('#tradeTableBody').innerHTML=data.rows.map(t=>{
      if(raw){
        const side=rawDirections[String(t.direction).toLowerCase()]||t.direction;
        const offset=rawOffsets[String(t.offset).toLowerCase()]||t.offset;
        return replayRow(t)+tradeIdCell(t.orderid)+cell(beijing(t.order_time))+cell(beijing(t.time))+
          cell(side,'')+cell(offset,'')+cell(show(t.price,fmtPrice))+cell(show(t.volume,fmtQty))+cell(orderNumber(t.id))+'</tr>';
      }
      const side='<span class="'+(t.direction==='多头'?'side-long':'side-short')+'">'+esc(t.direction)+'</span>';
      return replayRow(t)+tradeIdCell(t.id)+cell(beijing(t.entry_order_time))+'<td>'+side+'</td>'+
        cell(show(t.entry_price,fmtPrice))+cell(show(t.exit_price,fmtPrice))+cell(t.duration)+
        cell(usd(t.pnl),'mono '+(t.pnl>=0?'pnl-plus':'pnl-minus'))+
        '<td><span style="color:var(--positive,#a4c3b0);font-size:10px">● 已平仓</span></td></tr>';
    }).join('');
    if(!data.rows.length){
      const reason=!raw&&!pairingAvailable?'存档缺少配对所需明细，可查看原始成交':
        raw?'暂无原始成交':'暂无符合条件的平仓配对';
      $('#tradeTableBody').innerHTML='<tr><td colspan="8">'+reason+'</td></tr>';
    }
    page=data.page;
    $('#tradePage').value=page;
    $('#tradePage').max=data.pages;
    $('#tradePage').disabled=data.pages<=1;
    $('#tradePageTotal').textContent='/ '+data.pages;
    $('#prevTrades').disabled=page<=1;
    $('#nextTrades').disabled=page>=data.pages;
    $('#tableCount').textContent=data.total?
      '第 '+data.first+'–'+data.last+' 条 / 共 '+data.total+' 条':'共 0 条';
    $('#exportBtn').disabled=!(raw?tradePreview.fills?.total:tradePreview.closed?.total);
    $$('[data-trades]').forEach(button=>{
      const selected=tradeMode===button.dataset.trades;
      button.classList.toggle('active',selected);
      button.setAttribute('aria-pressed',String(selected));
    });
  }

  function showTradePage(requested){
    const serial=++pageRequest, job=tradeJob, mode=tradeMode;
    if(!job||!tradePreview[mode])return;
    const target=Math.max(1,Math.min(tradePreview[mode].pages,requested));
    if(target===1){renderTrades(tradePreview[mode]);return}
    bridge.tradePage(job,mode,target,payload=>{
      if(serial===pageRequest&&tradeJob===job&&payload)renderTrades(JSON.parse(payload));
    });
  }

  let reportAvailable=false, restoring=false;
  let connecting=Boolean(window.qt&&typeof QWebChannel==='function');
  function updateReportLoading(){
    const loadingContent=!reportAvailable&&(connecting||restoring);
    const empty=$('#reportEmpty');
    empty.hidden=reportAvailable||loadingContent;
    if(!empty.hidden)empty.textContent=taskActive?'正在运行回测…':'运行回测后显示结果';
    $('#reportLoading').hidden=!loadingContent;
    $('#configStatus').toggleAttribute('data-loading-content',loadingContent);
  }
  function renderReport(result){
    replay.setJob(result?.job);
    const available=Boolean(result?.metrics);
    $$('[data-report]').forEach(node=>{node.hidden=!available});
    reportAvailable=available;
    restoring=false;
    updateReportLoading();
    if(!available){
      reportConfig=null;
      tradeJob=null;
      updateHistorySelection();
      pageRequest++;
      dates=[];
      $('#performanceChart').replaceChildren();
      $('#pnlChart').replaceChildren();
      $('#exportBtn').disabled=true;
      configChanged();
      return;
    }
    const r=result||{}, daily=r.daily||[], metrics=r.metrics||{};
    reportConfig={...r.config,contract:r.config?.contract||r.contract||r.symbol||'BTCUSDT'};
    reportPriceStep=r.pricetick||reportConfig?.tick;
    reportQuantityStep=r.quantity_step;
    dates=daily.map(row=>new Date(row.date+'T00:00:00Z'));
    equity=daily.map(row=>row.balance);
    drawdown=daily.map(row=>row.drawdown);
    dailyPnlValues=daily.map(row=>row.pnl);
    tradePreview=r.trade_pages||{};
    tradeJob=r.job;
    updateHistorySelection();
    tradeMode=tradePreview.closed?.total||!tradePreview.fills?.total?'closed':'fills';
    $('.table-wrapper').style.setProperty('--trade-rows',Math.max(1,
      tradePreview.closed?.rows.length||0,tradePreview.fills?.rows.length||0));
    pairingAvailable=r.pairing_available!==false;
    $('#mCagr').textContent=show(metrics.cagr,pct);
    $('#mCagr').classList.toggle('positive',metrics.cagr>=0&&metrics.cagr!==null);
    $('#mSharpe').textContent=show(metrics.sharpe,fmt);
    $('#mMdd').textContent=show(metrics.drawdown,x=>fmt(x,2)+'%');
    $('#mCalmar').textContent=show(metrics.calmar,fmt);
    $('#mWin').textContent=show(metrics.win,x=>fmt(x*100,1)+'%');
    $('#mTrades').textContent=show(metrics.frequency,x=>fmt(x,0));
    $('#finalEquity').textContent=show(metrics.end,x=>nf(x)+' USDT');
    $('#totalReturn').textContent=show(metrics.return,pct);
    $('#dailyPnl').textContent=show(metrics.mean_pnl,usd);
    $('#reportScope').textContent=r.scope||'暂无回测结果';
    const annual=r.annual||[];
    const biggest=Math.max(.25,...annual.map(row=>Math.abs(row.value)));
    $('#annualList').innerHTML=annual.map(row=>
      '<div class="year-row"><span class="year-label">'+row.year+(row.partial?'*':'')+'</span>'+
      '<div class="year-track"><span class="bar '+(row.value<0?'loss':'win')+'" style="width:'+
      (Math.abs(row.value)/biggest*49).toFixed(2)+'%"></span></div>'+
      '<span class="year-return '+(row.value>=0?'plus':'minus')+'">'+pct(row.value)+'</span><span class="year-split"></span></div>'
    ).join('');
    if(!annual.length)$('#annualList').innerHTML='<div class="panel-sub">暂无年度收益数据</div>';
    $('#annualRange').textContent=annual.length?annual[0].year+' — '+annual.at(-1).year:'';
    $('#annualNote').textContent=annual.some(row=>row.partial)?'* 标记年度只覆盖回测区间内日期。':'';
    if(!visible.equity&&!visible.drawdown){
      visible.equity=true;
      const equitySwitch=$('[data-series=equity]');
      equitySwitch.classList.add('active');
      equitySwitch.setAttribute('aria-pressed','true');
    }
    showTradePage(1);drawChart();drawPnl();
    configChanged();
  }

  $$('[data-trades]').forEach(button=>button.addEventListener('click',()=>{
    if(tradeMode===button.dataset.trades)return;
    tradeMode=button.dataset.trades;
    showTradePage(1);
  }));
  $('#prevTrades').addEventListener('click',()=>showTradePage(page-1));
  $('#nextTrades').addEventListener('click',()=>showTradePage(page+1));
  $('#tradePage').addEventListener('keydown',event=>{
    if(event.key!=='Enter')return;
    event.preventDefault();
    const value=Number(event.currentTarget.value);
    showTradePage(Number.isSafeInteger(value)&&value>0?value:page);
  });
  const NS='http://www.w3.org/2000/svg';
  const e=(tag,attrs={},childText)=>{const node=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);if(childText!==undefined)node.textContent=childText;return node};
  function emptyPlot(svg, tip, width, height, message){
    svg.setAttribute('viewBox','0 0 '+width+' '+height);
    svg.replaceChildren(e('text',{x:width/2,y:height/2,'text-anchor':'middle',fill:'var(--axis-label,#93a7a7)','font-size':'13'},message));
    tip.style.display='none';
  }

  let visible={equity:true,drawdown:false},range='all',pnlMode='daily';
  const sv=$('#performanceChart');
  const nf=v=>Number(v).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
  function fmtPrice(v){
    const step=reportPriceStep||symbolMeta[reportConfig?.contract]?.price_step;
    return TradeReplay.formatPrice(v,step);
  }
  function fmtQty(v){
    const step=reportQuantityStep||symbolMeta[reportConfig?.contract]?.quantity_step;
    const decimals=step?TradeReplay.decimalPlaces(step):12;
    const formatted=v.toLocaleString('en-US',{maximumFractionDigits:Math.min(decimals, 12),useGrouping:false});
    return v!==0&&Number(formatted)===0?v.toExponential():formatted;
  }
  function drawChart(){
    drawPerformanceChart($('#chartHolder'), {dates, equity, drawdown, dailyPnlValues, visible, range});
  }
  bindPerformanceSeries($('#chartSeries'), visible, drawChart);
  $$('#chartRange button').forEach(b=>b.addEventListener('click',()=>{
    range=b.dataset.range;$$('#chartRange button').forEach(x=>x.classList.toggle('active',x===b));drawChart();
  }));

  const pnlSvg=$('#pnlChart'),pnlTip=$('#pnlTooltip');
  let animatedDates, animatedPnlMode, lastPnlWidth=0, lastPnlHeight=0;
  function drawPnl(){
    const holder=$('#pnlHolder'),W=holder.clientWidth,H=holder.clientHeight,small=W<520;
    if(!W||!H)return;
    lastPnlWidth=W;lastPnlHeight=H;
    const m={left:small?40:53,right:small?14:24,top:24,bottom:37},pw=W-m.left-m.right,ph=H-m.top-m.bottom;
    if(!dates.length){
      emptyPlot(pnlSvg,pnlTip,W,H,'暂无每日净盈亏数据');
      $('#pnlSummary').textContent='—';return;
    }
    pnlSvg.replaceChildren();pnlSvg.setAttribute('viewBox',`0 0 ${W} ${H}`);
    const root=e('g');pnlSvg.append(root);
    const enter=dates!==animatedDates||pnlMode!==animatedPnlMode;
    animatedDates=dates;animatedPnlMode=pnlMode;
    const bars=[];
    const appendBar=(bar,index,negative=false)=>{
      bar.dataset.motionBar=negative?'negative':'positive';
      bar.dataset.motionBarEnter=String(enter);
      if(enter&&index<18)bar.style.setProperty('--motion-bar-delay',(.55+index*.07)+'s');
      bars.push(bar);
      root.append(bar);
    };
    let activeBar;
    const highlightBar=index=>{
      if(activeBar===bars[index])return;
      activeBar?.classList.remove('motion-bar-hover');
      activeBar=bars[index];
      activeBar?.classList.add('motion-bar-hover');
    };
    const tipShow=(html,x,y)=>{pnlTip.innerHTML=html;pnlTip.style.display='block';pnlTip.style.left=Math.min(holder.clientWidth-180,Math.max(7,x+11))+'px';pnlTip.style.top=Math.min(holder.clientHeight-105,Math.max(8,y-78))+'px'};
    const hideTip=()=>pnlTip.style.display='none';
    if(pnlMode==='daily'){
      const vals=dailyPnlValues,lo=Math.min(0,...vals),hi=Math.max(0,...vals),span=Math.max(1,hi-lo);
      const min=lo-span*.12,max=hi+span*.12;
      const y=v=>m.top+(max-v)/(max-min)*ph,x=j=>m.left+(j+.5)*pw/vals.length,zero=y(0);
      for(let i=0;i<=4;i++){const v=max-i*(max-min)/4,yy=y(v);
        root.append(e('line',{x1:m.left,y1:yy,x2:W-m.right,y2:yy,stroke:'var(--plot-grid,#26343b)','stroke-width':'.8','stroke-dasharray':'3 5'}));
        root.append(e('text',{x:m.left-8,y:yy+4,'text-anchor':'end',fill:'var(--axis-label,#85979a)','font-size':'10','font-family':'var(--kstep-numeric-font)'},fmt(v,0)));
      }
      root.append(e('line',{x1:m.left,y1:zero,x2:W-m.right,y2:zero,stroke:'var(--plot-zero,#75898a)','stroke-width':'1.1'}));
      const bw=Math.min(28,pw/vals.length*.85);
      vals.forEach((v,j)=>{const yy=y(v),top=Math.min(yy,zero),bh=Math.max(1,Math.abs(zero-yy));
        const r=e('rect',{x:x(j)-bw/2,y:top,width:bw,height:bh,rx:'.6',fill:v>0?'var(--bar-win,#82d1aa)':v<0?'var(--bar-loss,#e28f88)':'var(--bar-zero,#4b5b61)','fill-opacity':v===0?'.72':'.91'});
        appendBar(r,j,v<0);
      });
      const steps=Math.min(4,vals.length-1);
      const monthOnly=dates.at(-1)-dates[0]>=365*MS;
      for(let i=0;i<=steps;i++){const j=Math.round((vals.length-1)*i/(steps||1));
        const label=monthOnly?shortFmt(dates[j]):dateFmt(dates[j]).slice(5).replace('-','.');
        root.append(e('text',{x:x(j),y:H-13,'text-anchor':i===0?'start':i===steps?'end':'middle',fill:'var(--axis-label,#80949a)','font-size':'10','font-family':'var(--kstep-numeric-font)'},label));
      }
      const marker=e('line',{x1:0,x2:0,y1:m.top,y2:H-m.bottom,stroke:'var(--crosshair,#a9bbad)','stroke-dasharray':'3 4',strokeWidth:'1',opacity:'0'});
      root.append(marker);
      const hit=e('rect',{x:m.left,y:m.top,width:pw,height:ph,fill:'transparent',style:'cursor:crosshair'});root.append(hit);
      hit.addEventListener('pointermove',ev=>{
        const b=pnlSvg.getBoundingClientRect(),xx=(ev.clientX-b.left)/b.width*W;
        const j=Math.min(vals.length-1,Math.max(0,Math.floor((xx-m.left)/pw*vals.length))),v=vals[j];
        highlightBar(j);
        marker.setAttribute('x1',x(j));marker.setAttribute('x2',x(j));marker.setAttribute('opacity','1');
        tipShow(`<strong>${dateFmt(dates[j])}</strong><div class="tooltip-line"><span>日净盈亏</span><b class="${v>=0?'green-ink':'red-ink'}">${usd(v)}</b></div><div class="tooltip-line minor"><span>当日权益</span><b>${nf(equity[j])} USDT</b></div>`,x(j)*b.width/W,(ev.clientY-b.top));
      });
      hit.addEventListener('pointerleave',()=>{marker.setAttribute('opacity','0');highlightBar(-1);hideTip()});
      const sum=vals.reduce((a,b)=>a+b,0),wins=vals.filter(v=>v>0).length;
      $('#pnlSummary').textContent=`全区间累计 ${usd(sum)}   ·   盈利日 ${wins} / ${vals.length}`;
    }else{
      const sorted=dailyPnlValues.map(Math.abs).sort((a,b)=>a-b);
      const cap=Math.max(.01,sorted[Math.floor(sorted.length*.98)]||1),bins=23;
      const bucket=Array.from({length:bins},(_,i)=>({i,count:0}));
      for(const v of dailyPnlValues){const i=Math.max(0,Math.min(bins-1,Math.floor((v+cap)/(cap*2)*bins)));bucket[i].count++}
      const maxN=Math.max(...bucket.map(v=>v.count)),step=pw/bins,bw=step*.72;
      const y=c=>m.top+ph*(1-c/maxN);
      for(let i=0;i<=4;i++){const v=maxN*i/4,yy=y(v);
        root.append(e('line',{x1:m.left,y1:yy,x2:W-m.right,y2:yy,stroke:'var(--plot-grid,#26343b)','stroke-width':'.8','stroke-dasharray':'3 5'}));
        root.append(e('text',{x:m.left-8,y:yy+4,'text-anchor':'end',fill:'var(--axis-label,#87979c)','font-size':'10','font-family':'var(--kstep-numeric-font)'},fmt(v,0)));
      }
      bucket.forEach(({i,count})=>{const x=m.left+i*step+(step-bw)/2;
        const r=e('rect',{x,y:y(count),width:bw,height:Math.max(1,m.top+ph-y(count)),rx:'1',fill:i<11?'var(--bar-loss,#e0988e)':i===11?'var(--bar-zero,#85999b)':'var(--bar-win,#8bd4ac)'});
        appendBar(r,i);
      });
      const labels=[{s:'−'+fmt(cap,0),j:0},{s:'0',j:11.5},{s:'+'+fmt(cap,0),j:23}];
      for(const {s,j} of labels)root.append(e('text',{x:m.left+j*step,y:H-13,'text-anchor':j===0?'start':j===23?'end':'middle',fill:'var(--axis-label,#85999a)','font-size':'10','font-family':'var(--kstep-numeric-font)'},s));
      root.append(e('text',{x:W-m.right,y:15,'text-anchor':'end',fill:'var(--axis-label,#798c92)','font-size':'10'},'天数 / 日净盈亏（USDT）'));
      const hit=e('rect',{x:m.left,y:m.top,width:pw,height:ph,fill:'transparent',style:'cursor:crosshair'});root.append(hit);
      const marker=e('rect',{x:0,y:m.top,width:step,height:ph,fill:'var(--bar-hover,#dfeee5)','fill-opacity':'.09',opacity:'0','pointer-events':'none'});root.append(marker);
      hit.addEventListener('pointermove',ev=>{
        const b=pnlSvg.getBoundingClientRect(),px=(ev.clientX-b.left)*W/b.width;
        const j=Math.max(0,Math.min(bins-1,Math.floor((px-m.left)/step))),count=bucket[j].count;
        highlightBar(j);
        marker.setAttribute('x',m.left+j*step);marker.setAttribute('opacity','1');
        const a=-cap+j*2*cap/bins,c=-cap+(j+1)*2*cap/bins;
        const label=j===0?`≤ ${fmt(c,2)} USDT`:j===bins-1?`≥ ${fmt(a,2)} USDT`:`${fmt(a,2)} ~ ${fmt(c,2)} USDT`;
        tipShow(`<strong>日净盈亏区间</strong><div class="tooltip-line"><span>${label}</span></div><div class="tooltip-line"><span>样本天数</span><b>${count} 天</b></div><div class="tooltip-line minor"><span>全样本占比</span><b>${fmt(count/dailyPnlValues.length*100,1)}%</b></div>`,m.left+j*step,ev.clientY-b.top);
      });
      hit.addEventListener('pointerleave',()=>{marker.setAttribute('opacity','0');highlightBar(-1);hideTip()});
      $('#pnlSummary').textContent=`共 ${dailyPnlValues.length} 个日样本   ·   极端值归入边缘分组`;
    }
    pnlTip.style.display='none';
  }
  $$('#pnlMode button').forEach(b=>b.addEventListener('click',()=>{
    pnlMode=b.dataset.pnl;$$('#pnlMode button').forEach(x=>{x.classList.toggle('active',x===b);x.setAttribute('aria-pressed',String(x===b))});drawPnl();
  }));
  function formConfig(){
    return Object.fromEntries(['strategy','contract','symbol','startDate','endDate','capital','fee','slip','multiplier','tick'].map(id=>[id,$('#'+id).value]));
  }
  function status(message, modified=false){
    const node=$('#configStatus');
    node.classList.toggle('modified',modified);
    node.hidden=!message;
    const dot=document.createElement('span');dot.className='config-state-dot';
    node.replaceChildren(dot,document.createTextNode(message));
  }
  function configChanged(){
    const config=formConfig();
    const combined=Number(config.fee)+Number(config.slip);
    $('#combinedCost').textContent=config.fee!==''&&config.slip!==''&&
      Number(config.fee)>=0&&Number(config.slip)>=0&&Number.isFinite(combined)?
      Number(combined.toPrecision(12))+'%':missing;
    if(taskActive)return;
    const modified=reportConfig&&Object.entries(config).some(([key,value])=>{
      const saved=reportConfig[key];
      if(saved===null||saved===undefined)return false;
      if(typeof saved!=='number')return String(saved)!==value;
      return value===''||Math.abs(saved-Number(value))>Math.abs(saved)*1e-12;
    });
    status(modified?'参数已修改；报告仍显示上一次结果':'',modified);
  }
  let historyItems=[];
  function updateHistorySelection(){
    $$('#historyList button').forEach(button=>{
      button.disabled=!bridge||taskActive;
      button.setAttribute('aria-current',String(button.dataset.job===tradeJob));
    });
  }
  function renderHistory(items){
    historyItems=Array.isArray(items)?items:[];
    const filter=$('#historySymbolFilter'), selected=filter.value;
    const symbols=[...new Set(historyItems.map(item=>item.symbol||'BTCUSDT'))].sort();
    filter.replaceChildren(new Option('全部合约',''),...symbols.map(symbol=>new Option(symbol,symbol)));
    filter.value=symbols.includes(selected)?selected:'';
    filter.disabled=!symbols.length;
    const visibleItems=historyItems.filter(item=>!filter.value||(item.symbol||'BTCUSDT')===filter.value);
    const list=$('#historyList');list.replaceChildren();
    if(!visibleItems.length){
      const empty=document.createElement('div');empty.className='history-empty';empty.textContent='暂无本地回测记录';list.append(empty);return;
    }
    visibleItems.forEach(item=>{
      const button=document.createElement('button');button.type='button';button.className='history-item';button.dataset.job=item.job_id;button.dataset.motionCard='';
      const main=document.createElement('span');main.className='history-main';
      const name=document.createElement('span');name.className='history-name';name.textContent=item.strategy||'回测结果';
      const badge=document.createElement('span');badge.className='history-symbol';badge.textContent=item.symbol||'BTCUSDT';
      const meta=document.createElement('span');meta.className='history-meta';meta.textContent=[item.start+' 至 '+item.end+'（不含）',item.interval].filter(Boolean).join(' · ');
      const time=document.createElement('span');time.className='history-time';
      time.textContent=new Date(item.finished_at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
      main.append(name,badge,meta);button.append(main,time);
      button.addEventListener('click',()=>{
        if(!bridge||restoring||taskActive)return;
        restoring=true;updateReportLoading();bridge.restoreHistory(item.job_id);
      });
      list.append(button);
    });
    updateHistorySelection();
  }
  const runButton=$('#startBtn'),recentButton=$('#recentBtn');
  function setTask(active,message){
    taskActive=active;
    updateReportLoading();
    runButton.lastChild.textContent=active?'取消回测':'运行回测';
    runButton.disabled=!bridge;
    recentButton.disabled=!bridge||active;
    updateHistorySelection();
    if(message)status(message,!active);
    else configChanged();
  }
  function setConfig(config){
    const previous=configured?formConfig():null;
    const previousTick=symbolMeta[previous?.contract]?.price_step;
    symbolMeta=config.symbolMeta||{};
    const strategy=$('#strategy');
    const strategies=config.strategies||[];
    strategy.replaceChildren(...strategies.map(name=>new Option(name,name)));
    const contract=$('#contract');
    const symbols=config.symbols?.length?config.symbols:['BTCUSDT'];
    contract.replaceChildren(...symbols.map(sym=>new Option(sym+' · 永续',sym)));
    const values={...config.values,...previous};
    const requested=config.selectContract||values.contract;
    values.contract=symbols.includes(requested)?requested:symbols[0];
    if(!strategies.includes(values.strategy))values.strategy=config.values?.strategy||strategies[0]||'';
    for(const [key,value] of Object.entries(values)){
      const node=$('#'+key);if(node)node.value=value;
    }
    const switched=Boolean(previous&&previous.contract!==values.contract);
    const newTick=symbolMeta[values.contract]?.price_step;
    const followTick=!previous||switched||(previousTick!==newTick&&Number(previous.tick)===previousTick);
    updateContract(followTick);
    configured=true;
  }
  function updateContract(useInstrumentTick=false){
    const meta=symbolMeta[$('#contract').value]||{};
    if(useInstrumentTick&&meta.price_step>0)$('#tick').value=meta.price_step;
    configChanged();
  }
  $$('.param-content input,.param-content select').forEach(el=>el.addEventListener('input',configChanged));
  $('#contract').addEventListener('change',()=>updateContract(true));
  $('#historySymbolFilter').addEventListener('change',()=>renderHistory(historyItems));
  const costToggle=$('#costToggle');
  costToggle.addEventListener('click',()=>{
    const expanded=costToggle.getAttribute('aria-expanded')==='true';
    costToggle.setAttribute('aria-expanded',String(!expanded));
    $('#costContent').inert=expanded;
  });
  const chartHolder=$('#chartHolder'),pnlHolder=$('#pnlHolder');
  const sizes=new ResizeObserver(entries=>{
    for(const entry of entries){
      if(entry.target===chartHolder)drawChart();
      else if(pnlHolder.clientWidth!==lastPnlWidth||pnlHolder.clientHeight!==lastPnlHeight)drawPnl();
    }
  });
  sizes.observe(chartHolder,{box:'border-box'});
  sizes.observe(pnlHolder,{box:'border-box'});
  runButton.addEventListener('click',()=>{
    if(!bridge)return;
    if(taskActive){bridge.cancel();return}
    bridge.run(formConfig());
  });
  recentButton.addEventListener('click',()=>{
    if(!bridge||restoring||taskActive)return;
    restoring=true;updateReportLoading();
    bridge.restoreLatest();
  });
  $('#exportBtn').addEventListener('click',()=>bridge?.exportCsv(tradeMode));
  renderReport(null);
  if(window.qt&&typeof QWebChannel==='function'){
    new QWebChannel(qt.webChannelTransport,channel=>{
      bridge=channel.objects.research;
      bridge.configuration.connect(payload=>{
        connecting=false;updateReportLoading();setConfig(JSON.parse(payload));
      });
      bridge.report.connect(payload=>renderReport(JSON.parse(payload)));
      bridge.history.connect(payload=>renderHistory(JSON.parse(payload)));
      bridge.replayPageReady.connect((request,payload)=>replay.receive(request,payload));
      bridge.task.connect(setTask);
      bridge.message.connect(message=>{
        if(restoring){restoring=false;updateReportLoading();}
        toast(message);
      });
      bridge.theme.connect(theme=>{
        document.documentElement.dataset.theme=theme;
        replay.repaint();
        $('meta[name="theme-color"]').setAttribute('content',theme==='light'?'#f7f9fa':'#0b1015');
      });
      bridge.ready();
    });
  }else status('请在桌面客户端打开本机回测');
})();
