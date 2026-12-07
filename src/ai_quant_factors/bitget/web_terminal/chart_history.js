/* Client chart buffer: public history pages and live tails have separate lifetimes. */
(function(root){
 'use strict';
 const seconds={'1m':60,'5m':300,'15m':900,'30m':1800,'1h':3600,'4h':14400,'1d':86400};
 function candleChange(bar){
  if(!bar||!Number.isFinite(bar.open)||!Number.isFinite(bar.close)||bar.open<=0)return null;
  const difference=bar.close-bar.open;
  return {difference,percent:difference/bar.open*100};
 }
 function lowerBound(rows,time){
  let lo=0,hi=rows.length;
  while(lo<hi){const mid=(lo+hi)>>>1;if(rows[mid].time<time)lo=mid+1;else hi=mid;}
  return lo;
 }
 class ChartHistoryBuffer {
  constructor(){this.periods=new Map();this.serial=0;}
  get(period,symbol='BTCUSDT'){
   const sym=symbol||'BTCUSDT',key=sym+':'+period;
   if(!this.periods.has(key))this.periods.set(key,{symbol:sym,period,bars:[],loading:false,exhausted:false,cursor:null,error:'',request:null});
   return this.periods.get(key);
  }
  merge(period,rows,symbol='BTCUSDT'){
   const entry=this.get(period,symbol),current=entry.bars,incoming=new Map();
   for(const bar of rows||[])if(Number.isFinite(bar.time))incoming.set(bar.time,bar);
   if(!incoming.size)return current;
   const sorted=[...incoming.values()].sort((a,b)=>a.time-b.time),start=lowerBound(current,sorted[0].time);
   const merged=[];let i=start,changed=false;
   for(const bar of sorted){
    while(i<current.length&&current[i].time<bar.time)merged.push(current[i++]);
    const old=current[i]?.time===bar.time?current[i++]:null;
    if(old&&old.open===bar.open&&old.high===bar.high&&old.low===bar.low&&old.close===bar.close&&old.volume===bar.volume)merged.push(old);
    else{merged.push(bar);changed=true;}
   }
   if(changed)entry.bars=current.slice(0,start).concat(merged,current.slice(i));
   return entry.bars;
  }
  missingBefore(period,end,count,warmup=98,symbol='BTCUSDT'){
   const rows=this.get(period,symbol).bars,stop=end??rows.length;
   for(let i=stop-1;i>Math.max(0,stop-count-warmup);i--)
    if(rows[i]&&rows[i-1]&&rows[i].time-rows[i-1].time!==seconds[period])return rows[i].time;
   return null;
  }
  ready(period,end,count,warmup=98,symbol='BTCUSDT'){
   const entry=this.get(period,symbol),stop=end??entry.bars.length;
   return stop>0&&(stop>=count+warmup||entry.exhausted)&&this.missingBefore(period,stop,count,warmup,symbol)==null;
  }
  request(period,before,limit=512,symbol='BTCUSDT'){
   const sym=symbol||'BTCUSDT',entry=this.get(period,sym);if(entry.loading||entry.exhausted||entry.error)return null;
   entry.loading=true;entry.request=String(++this.serial);
   return {request_id:entry.request,symbol:sym,period,before:before??entry.cursor??entry.bars[0]?.time??null,limit};
  }
  accept(page){
   const sym=page.symbol||'BTCUSDT',entry=this.get(page.period,sym);
   if(page.request_id!==entry.request)return false;
   entry.loading=false;entry.request=null;
   this.merge(page.period,page.bars,sym);
   if(page.error){entry.error=page.error;return true;}
   entry.cursor=Math.min(entry.cursor??Infinity,page.next_before??Infinity,entry.bars[0]?.time??Infinity);
   entry.exhausted=page.exhausted===true;entry.available=page.available;
   return true;
  }
  anchor(period,time,symbol='BTCUSDT'){
   const rows=this.get(period,symbol).bars;
   const index=lowerBound(rows,time);
   return rows[index]?.time===time?index+1:0;
  }
 }
 root.ChartHistoryBuffer=ChartHistoryBuffer;
 root.chartCandleChange=candleChange;
 if(typeof module!=='undefined')module.exports={ChartHistoryBuffer,candleChange};
})(globalThis);
