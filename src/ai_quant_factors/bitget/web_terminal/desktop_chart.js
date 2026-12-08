/* Native viewer chart adapter. Remote account/command transport remains unchanged. */
(function(){
 'use strict';
 if(typeof receive!=='function'||typeof renderCandle!=='function'||typeof state==='undefined')return;
 const history=new ChartHistoryBuffer();let desktop,overlay,preparing,lastWindow;
 const chartUpdates=typeof updateChartData==='function';
 const saved=window.DesktopChartInitial||{expanded:false};
 const warmup=98;
 const initialHistoryTimeout=12000,slowInitialRequests=new WeakMap();
 function repaint(){if(typeof scheduleCharts==='function')scheduleCharts(false);else renderCandle();}
 function period(){return model?.period||'15m';}
 function symbol(){return model?.symbol||'BTCUSDT';}
 function indicatorLookback(){
  if(typeof chartIndicatorWarmup==='function')return chartIndicatorWarmup().prefetch;
  return state.ema?240:warmup;
 }
 function canLoadMore(){
  if(!desktop)return false;
  const entry=history.get(period(),symbol());
  return !entry.exhausted&&!entry.error;
 }
 function isLoadingInitialHistory(){
  const entry=history.get(period(),symbol());
  return state.expanded&&!bars.length&&entry.loading&&slowInitialRequests.get(entry)!==entry.request;
 }
 function remember(){
  const expanded=document.documentElement.dataset.view==='chart';
  if(desktop)desktop.save_chart_view(expanded);
 }
 function status(){
  if(!overlay){overlay=document.createElement('button');overlay.type='button';overlay.id='chartHistoryStatus';overlay.hidden=true;
   overlay.onclick=()=>{history.get(period(),symbol()).error='';lastWindow=null;pump();};document.querySelector('.chart-canvas')?.appendChild(overlay);}
  const entry=history.get(period(),symbol());
  const loadingContent=isLoadingInitialHistory();
  overlay.hidden=!state.expanded||loadingContent||(!entry.error&&!entry.loading&&!entry.exhausted);
  const message=entry.error?'历史加载失败 · 点击重试':entry.loading?'正在补齐 K 线历史…':'已到交易所历史起点';
  if(overlay.textContent!==message)overlay.textContent=message;
  overlay.disabled=!entry.error;
  if(!preparing){
   preparing=document.createElement('div');preparing.id='chartPreparing';
   preparing.className='shimmer-skeleton shimmer-skeleton--chart';
   preparing.setAttribute('role','status');preparing.setAttribute('aria-label','正在准备 K 线与均线');
   document.querySelector('.chart-canvas')?.appendChild(preparing);
  }
  const expanding=document.documentElement.dataset.viewTransition==='to-chart';
  if(loadingContent&&!expanding&&typeof syncChartViewSkeleton==='function')syncChartViewSkeleton();
  preparing.hidden=expanding||!loadingContent||document.getElementById('chartViewSkeleton')?.hidden===false;
 }
 function pump(){
  if(!desktop||!state.expanded)return;
  const key=period(),sym=symbol(),entry=history.get(key,sym),end=state.end??bars.length,lookback=indicatorLookback();
  if(!entry.loading&&!entry.exhausted&&!entry.error){
   const view=[sym,key,entry.bars,end,state.count,lookback];
   if(!lastWindow||view.some((value,i)=>value!==lastWindow[i])){
    lastWindow=view;
    const gap=history.missingBefore(key,end,state.count,lookback,sym);
    const missing=state.count+lookback-end;
    const prefetchMargin=Math.max(state.count,lookback)+lookback;
    if(gap!=null||missing>0||end-state.count<prefetchMargin){
     const gapIndex=gap==null?null:history.anchor(key,gap,sym)-1;
     const required=gapIndex==null?missing:state.count+lookback-(end-gapIndex);
     // Fetch full viewport + indicator warmup on cold paint, plus pan/zoom headroom on backfill.
     const pageSize=512;
     const desired=end===0?Math.max(state.count+lookback,256):(required>0?Math.max(required+lookback,256):pageSize);
     const limit=Math.min(pageSize,Math.max(1,desired));
     const request=history.request(key,gap,limit,sym);
     if(request){
      if(!bars.length&&document.querySelector('html:not([data-page="chart-only"]) #chartViewSkeleton')){
       // Release the workspace if history is slow. Keep the request eligible for a late reply.
       setTimeout(()=>{
        if(entry.request!==request.request_id)return;
        slowInitialRequests.set(entry,request.request_id);
        if(sym===symbol()&&key===period())repaint();
       },initialHistoryTimeout);
      }
      desktop.load_chart_history(JSON.stringify(request));
     }
    }
   }
  }
  status();
 }
 function applyHistory(key,rows,previous,apply,sym=symbol(),prevSym=sym){
  const same=sym===prevSym&&key===previous;
  const at=same&&state.end!=null?bars[state.end-1]?.time:null;
  const dragAt=same&&drag?bars[drag.end-1]?.time:null;
  apply(history.merge(key,rows,sym));
  if(at!=null)state.end=history.anchor(key,at,sym)||state.end;
  if(dragAt!=null&&drag)drag.end=history.anchor(key,dragAt,sym)||drag.end;
  pump();
 }
 let lastSym=symbol();
 if(chartUpdates){
  const originalUpdate=updateChartData;
  updateChartData=(key,rows,previous)=>{
   const curSym=symbol(),prevSym=lastSym;lastSym=curSym;
   applyHistory(key,rows,previous,merged=>originalUpdate(key,merged,previous),curSym,prevSym);
  };
 }else{
  // An installed desktop client can open a hosted terminal with older assets.
  const originalReceive=receive;
  receive=function(raw){
   const next=JSON.parse(raw),previous=model?.period,prevSym=model?.symbol;
   if(prevSym!==next.symbol||previous!==next.period){finishChartDrag();state.end=null;state.hover=null;}
   applyHistory(next.period,next.bars,previous,merged=>originalReceive(JSON.stringify({...next,bars:merged})),next.symbol||'BTCUSDT',prevSym||'BTCUSDT');
  };
 }
 function showHistory(key,rows,sym=symbol()){applyHistory(key,rows,key,merged=>{bars=merged;},sym,sym);}
 const originalRender=renderCandle;
 renderCandle=function(){
  originalRender(chartCandleChange);
  if(!chartUpdates&&state.expanded&&bars.length){
   const sym=symbol(),row=document.querySelector('.ohlc'),hover=document.querySelector('#candleChart [data-cursor-time]');
   const selected=hover?bars[history.anchor(period(),Number(hover.dataset.cursorTime),sym)-1]:bars[(state.end??bars.length)-1];
   const change=chartCandleChange(selected);
   if(row&&change){
    const span=document.createElement('span'),sign=change.difference>0?'+':'';
    const diffText=window.TerminalFormat?.fmtPrice?window.TerminalFormat.fmtPrice(change.difference,sym):n(change.difference,1);
    span.dataset.candleChange=String(selected.time);span.dataset.difference=String(change.difference);span.dataset.percent=String(change.percent);
    span.className=change.difference>=0?'up':'down';span.title='相对本根K线开盘价';
    span.textContent='　'+sign+diffText+' ('+sign+n(change.percent,2)+'%)';row.appendChild(span);
   }
  }
  pump();
 };
 window.DesktopChart={chartUpdates,isLoadingInitialHistory,canLoadMore,attach(target){
  desktop=target;
  target.chart_history.connect(raw=>{
   const page=JSON.parse(raw);if(!history.accept(page))return;
   if((page.symbol||'BTCUSDT')===symbol()&&page.period===period()){lastWindow=null;showHistory(page.period,null,symbol());repaint();}
  });
  if(state.expanded!==saved.expanded)toggleView();
  document.documentElement.dataset.view=state.expanded?'chart':'overview';
  new MutationObserver(remember).observe(document.documentElement,{attributes:true,attributeFilter:['data-view']});
  if(model)showHistory(period(),bars,symbol());else pump();
 },ready(){return !!model&&(!state.expanded||!!bars.length||!!history.get(period(),symbol()).error);},history};
})();
