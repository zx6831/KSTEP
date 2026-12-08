'use strict';
const $=id=>document.getElementById(id),q=s=>document.querySelector(s),qa=s=>[...document.querySelectorAll(s)];
const searchParams=new URLSearchParams(location.search);
const state={expanded:searchParams.get('view')==='chart',theme:'light',tab:'positions',ma:true,ema:false,boll:false,volume:true,side:'long',count:144,end:null,hover:null,sidebar:'trade',strategy:null,markFilter:'',ratio:null,sizeSide:'long',closeId:null,closeInvalidated:false,closeSizing:'percent',backendCloseId:null,limitPrice:null,
 pendingSymbol:null,pendingSymbolAt:0};
const EMA_WARMUP=240,CHART_MAX_COUNT=500,INDICATOR_STORAGE_KEY='kstep.chartIndicators.v1';
const MA_DEFAULT_COLORS=['var(--kstep-ma-7)','var(--kstep-ma-25)','var(--kstep-ma-99)','#22c55e','#e11d48','#06b6d4'];
const EMA_DEFAULT_COLORS=['var(--kstep-ema-7)','var(--kstep-ema-25)','var(--kstep-ema-99)','#22c55e','#6366f1','#eab308'];
const BOLL_DEFAULT_COLORS={up:'var(--kstep-boll-up)',mb:'var(--kstep-boll-mb)',dn:'var(--kstep-boll-dn)'};
const MAVOL_DEFAULT_COLORS=['var(--kstep-mavol-1)','var(--kstep-mavol-2)'];
const LINE_WIDTH_OPTIONS=[0.85,1.2,1.6,2.2,3];
function defaultIndicatorConfig(){
 return {
  ma:[
   {enabled:true,period:7,width:0.85,color:''},
   {enabled:true,period:25,width:0.85,color:''},
   {enabled:true,period:99,width:0.85,color:''},
   {enabled:false,period:10,width:0.85,color:''},
   {enabled:false,period:30,width:0.85,color:''},
   {enabled:false,period:200,width:0.85,color:''},
  ],
  ema:[
   {enabled:true,period:7,width:0.85,color:''},
   {enabled:true,period:25,width:0.85,color:''},
   {enabled:true,period:99,width:0.85,color:''},
   {enabled:false,period:12,width:0.85,color:''},
   {enabled:false,period:26,width:0.85,color:''},
   {enabled:false,period:200,width:0.85,color:''},
  ],
  boll:{
   period:20,mult:2,fill:true,
   up:{enabled:true,width:0.85,color:''},
   mb:{enabled:true,width:0.85,color:''},
   dn:{enabled:true,width:0.85,color:''},
  },
  vol:{
   longStyle:'solid',shortStyle:'solid',
   lines:[
    {id:'MAVOL1',enabled:true,period:5,width:0.85,color:''},
    {id:'MAVOL2',enabled:true,period:10,width:0.85,color:''},
   ],
  },
 };
}
function clampPeriod(value,fallback,min=1,max=500){
 const n=Math.round(Number(value));
 return Number.isFinite(n)&&n>=min&&n<=max?n:fallback;
}
function clampWidth(value,fallback=0.85){
 const n=Number(value);
 return Number.isFinite(n)&&n>=0.5&&n<=5?Math.round(n*100)/100:fallback;
}
function sanitizeColor(value){
 return typeof value==='string'&&/^#[0-9a-fA-F]{6}$/.test(value.trim())?value.trim():'';
}
function normalizeIndicatorConfig(raw){
 const base=defaultIndicatorConfig();
 if(!raw||typeof raw!=='object')return base;
 if(Array.isArray(raw.ma))base.ma=base.ma.map((def,i)=>{
  const src=raw.ma[i]||{};
  return {enabled:typeof src.enabled==='boolean'?src.enabled:def.enabled,period:clampPeriod(src.period,def.period),width:clampWidth(src.width,def.width),color:sanitizeColor(src.color)};
 });
 if(Array.isArray(raw.ema))base.ema=base.ema.map((def,i)=>{
  const src=raw.ema[i]||{};
  return {enabled:typeof src.enabled==='boolean'?src.enabled:def.enabled,period:clampPeriod(src.period,def.period),width:clampWidth(src.width,def.width),color:sanitizeColor(src.color)};
 });
 if(raw.boll&&typeof raw.boll==='object'){
  base.boll.period=clampPeriod(raw.boll.period,20,2,200);
  const mult=Number(raw.boll.mult);
  base.boll.mult=Number.isFinite(mult)&&mult>=0.5&&mult<=5?Math.round(mult*10)/10:2;
  base.boll.fill=typeof raw.boll.fill==='boolean'?raw.boll.fill:true;
  for(const band of ['up','mb','dn']){
   const src=raw.boll[band]||{};
   base.boll[band]={enabled:typeof src.enabled==='boolean'?src.enabled:true,width:clampWidth(src.width,0.85),color:sanitizeColor(src.color)};
  }
 }
 if(raw.vol&&typeof raw.vol==='object'){
  base.vol.longStyle=raw.vol.longStyle==='hollow'?'hollow':'solid';
  base.vol.shortStyle=raw.vol.shortStyle==='hollow'?'hollow':'solid';
  if(Array.isArray(raw.vol.lines))base.vol.lines=base.vol.lines.map((def,i)=>{
   const src=raw.vol.lines[i]||{};
   return {id:def.id,enabled:typeof src.enabled==='boolean'?src.enabled:def.enabled,period:clampPeriod(src.period,def.period,1,200),width:clampWidth(src.width,def.width),color:sanitizeColor(src.color)};
  });
 }
 return base;
}
function loadIndicatorConfig(){
 try{if(typeof localStorage!=='undefined')return normalizeIndicatorConfig(JSON.parse(localStorage.getItem(INDICATOR_STORAGE_KEY)||'null'));}catch{}
 return defaultIndicatorConfig();
}
function saveIndicatorConfig(cfg){
 try{if(typeof localStorage!=='undefined')localStorage.setItem(INDICATOR_STORAGE_KEY,JSON.stringify(cfg));}catch{}
}
let indicatorConfig=loadIndicatorConfig(),indicatorVersion=1;
function indicatorStroke(customColor,fallback){return customColor||fallback;}
function chartIndicatorWarmup(){
 const maxMa=state.ma?Math.max(0,...indicatorConfig.ma.filter(x=>x.enabled).map(x=>x.period)):0;
 const maxEma=state.ema?Math.max(0,...indicatorConfig.ema.filter(x=>x.enabled).map(x=>x.period)):0;
 const maxBoll=state.boll?indicatorConfig.boll.period:0;
 const maxVol=state.volume?Math.max(0,...indicatorConfig.vol.lines.filter(x=>x.enabled).map(x=>x.period)):0;
 const required=Math.max(0,maxMa-1,maxEma-1,maxBoll-1,maxVol-1);
 const prefetch=state.ema?Math.max(EMA_WARMUP,maxEma*3,required):Math.max(98,required);
 return {required,prefetch};
}
function chartWarmupFloor(){
 const {required}=chartIndicatorWarmup();
 if(!required||!window.DesktopChart?.canLoadMore?.())return 0;
 return bars.length>20+required?required:0;
}
let bridge=null,model=null,bars=[],toastTimer,inputTimer,lastLocalInput=0,drag=null;
let display=null;
let chartFrame=null,paintMini=false,deferredCharts=false;
const markupCache=new WeakMap();
const marketBadgeColors=new WeakMap();
function setProperty(element,key,value){if(element[key]!==value)element[key]=value;}
function setText(element,value){setProperty(element,'textContent',String(value));}
function setAttribute(element,key,value){if(element.getAttribute(key)!==value)element.setAttribute(key,value);}
function scheduleCharts(includeMini=true){
 paintMini=paintMini||includeMini;
 if(homeCovered())return;
 if(marketViewTransition){deferredCharts=true;return;}
 if(chartFrame!=null||homeDirty.has('chart'))return;
 chartFrame=requestAnimationFrame(()=>{
  chartFrame=null;
  if(homeCovered())return;
  const mini=paintMini;paintMini=false;
  if(mini)renderMini();
  renderCandle();
 });
}
function setMarkup(element,markup){
 const previous=markupCache.get(element);
 if(previous?.markup===markup&&previous.first===element.firstChild&&previous.last===element.lastChild)return;
 element.innerHTML=markup;
 markupCache.set(element,{markup,first:element.firstChild,last:element.lastChild});
}
function setRows(element,markup){
 const previous=markupCache.get(element);
 if(previous?.markup===markup&&previous.first===element.firstChild&&previous.last===element.lastChild)return;
 const template=document.createElement('template');template.innerHTML='<table><tbody>'+markup+'</tbody></table>';
 const existing=new Map([...element.children].map(row=>[row.dataset.record,row]).filter(([key])=>key));
 let cursor=element.firstElementChild;
 for(const fresh of [...template.content.querySelector('tbody').children]){
  const row=existing.get(fresh.dataset.record);
  if(row&&row.cells.length===fresh.cells.length){
   if(row.className!==fresh.className)row.className=fresh.className;
   for(let i=0;i<row.cells.length;i++){
    const cell=row.cells[i],source=fresh.cells[i].innerHTML;
    if(cell._terminalMarkup!==source){cell.innerHTML=source;cell._terminalMarkup=source;}
    if(cell.className!==fresh.cells[i].className)cell.className=fresh.cells[i].className;
   }
   if(row!==cursor)element.insertBefore(row,cursor);
   cursor=row.nextElementSibling;
  }else{for(const cell of fresh.cells)cell._terminalMarkup=cell.innerHTML;element.insertBefore(fresh,cursor);}
 }
 while(cursor){const next=cursor.nextElementSibling;cursor.remove();cursor=next;}
 markupCache.set(element,{markup,first:element.firstChild,last:element.lastChild});
}
const chartOnly=state.expanded;
function homeCovered(){return Boolean($('workbenchDialog')?.open||$('remoteManager')?.open);}
function overviewVisible(){
 const panel=$('overviewView');
 return !chartOnly&&!state.expanded&&!homeCovered()&&Boolean(panel&&!panel.hidden&&!panel.inert);
}
if(chartOnly)document.documentElement.dataset.page='chart-only';
const n=(value,d=2)=>value===null||value===undefined||!Number.isFinite(Number(value))?'—':Number(value).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
const roundTrim=(value,maxDecimals=4)=>{
 if(value===null||value===undefined||!Number.isFinite(Number(value)))return null;
 const factor=10**maxDecimals,rounded=Math.round(Number(value)*factor)/factor;
 return rounded===0?0:rounded;
};
const fmtTrim=(value,maxDecimals=4)=>{
 const r=roundTrim(value,maxDecimals);
 return r===null?'—':r.toLocaleString('en-US',{minimumFractionDigits:0,maximumFractionDigits:maxDecimals});
};
const financialAmount=(value,maxDecimals=4)=>fmtTrim(value,Math.min(4,maxDecimals));
const baseCoin=sym=>String(sym||model?.symbol||'BTCUSDT').replace(/USDT$/i,'')||'BTC';
const coinBadge=sym=>{const b=baseCoin(sym);return b==='BTC'?'₿':b==='ETH'?'Ξ':b.slice(0,3);};
function coinIconUri(sym){
 const map=window.KSTEP_COIN_ICONS;
 if(!map)return '';
 const b=baseCoin(sym).toUpperCase();
 return map[b]||map[b.replace(/^10000?/,'')]||'';
}
function applyCoinVisual(el,sym){
 if(!el)return;
 const uri=coinIconUri(sym);
 if(uri){
  el.classList.add('has-icon');
  el.style.background='transparent';
  if(el.dataset.coinIcon!==uri){
   el.dataset.coinIcon=uri;
   const img=document.createElement('img');
   img.className='coin-svg';
   img.src=uri;
   img.alt='';
   img.draggable=false;
   el.replaceChildren(img);
  }
  return;
 }
 el.classList.remove('has-icon');
 delete el.dataset.coinIcon;
 const text=coinBadge(sym);
 if(el.textContent!==text||el.firstElementChild)el.textContent=text;
 const color=coinColor(sym);
 if(marketBadgeColors.get(el)!==color){el.style.background=color;marketBadgeColors.set(el,color);}
}
const COIN_COLORS={BTC:'#f7931a',ETH:'#627eea',SOL:'#8b5cf6',BNB:'#f0b90b',XRP:'#2563eb',DOGE:'#c2a633',PEPE:'#3fa34d',AVAX:'#e84142',SUI:'#3898ff',ADA:'#0033ad',LINK:'#2a5ada',DOT:'#e6007a',LTC:'#345d9d',ARB:'#28a0f0',OP:'#ff0420',ZEC:'#eab308',STRK:'#1e3a8a'};
function coinColor(sym){
 const b=baseCoin(sym).toUpperCase();
 if(COIN_COLORS[b])return COIN_COLORS[b];
 let h=0;for(let i=0;i<b.length;i++)h=(h*31+b.charCodeAt(i))%360;
 return 'hsl('+h+',58%,46%)';
}
function fmtCompact(v){
 if(v===null||v===undefined||!Number.isFinite(Number(v)))return '—';
 const num=Number(v),abs=Math.abs(num);
 const clean=(val,suffix)=>Number(val.toFixed(2)).toString()+suffix;
 if(abs>=1e9)return clean(num/1e9,'B');
 if(abs>=1e6)return clean(num/1e6,'M');
 if(abs>=1e3)return clean(num/1e3,'K');
 return n(num,2);
}
function fmtMarketPrice(v,sym){
 if(v===null||v===undefined||!Number.isFinite(Number(v)))return '—';
 const num=Number(v),abs=Math.abs(num);
 if(abs>0&&abs<0.001){
  const fixed=abs.toFixed(12).replace(/0+$/,'');
  const m=/^0\.(0{4,})([1-9]\d*)$/.exec(fixed);
  if(m){const sign=num<0?'-':'';return sign+'0.0{'+m[1].length+'}'+m[2].slice(0,4);}
 }
 return fmtPrice(num,sym);
}
function fmtMarketPriceHtml(v,sym){
 const text=fmtMarketPrice(v,sym);
 const m=/^(-?0\.0)\{(\d+)\}(\d+)$/.exec(text);
 if(!m)return text;
 return m[1]+'<sub class="symbol-price-sub">{'+m[2]+'}</sub>'+m[3];
}
function sparklineSvg(values,changePct){
 const pts=(Array.isArray(values)?values:[]).map(Number).filter(Number.isFinite);
 if(pts.length<2)return '<span class="muted">—</span>';
 const lo=Math.min(...pts),hi=Math.max(...pts),span=hi-lo||Math.abs(hi)*0.001||1;
 const coords=pts.map((val,i)=>{
  const x=(2+(i/(pts.length-1))*88).toFixed(1);
  const y=(23-((val-lo)/span)*20).toFixed(1);
  return x+','+y;
 }).join(' ');
 const up=changePct!=null?Number(changePct)>=0:pts.at(-1)>=pts[0];
 const color=up?'var(--kstep-up)':'var(--kstep-down)';
 return '<svg class="symbol-spark" viewBox="0 0 92 26" aria-hidden="true"><polyline points="'+coords+'" fill="none" stroke="'+color+'" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
}
function stepDecimals(step){
 if(step===null||step===undefined||step==='')return null;
 const num=Number(step);
 if(!Number.isFinite(num)||num<=0)return null;
 const raw=String(num).toLowerCase(),parts=raw.split('e');
 return Math.min(10,Math.max(0,(parts[0].split('.')[1]||'').length-(Number(parts[1])||0)));
}
let symbolMapSource=null,symbolMapCache=new Map();
function symbolMeta(sym){
 const s=sym||model?.symbol||'BTCUSDT';
 const spec=model?.instrument_specs?.[s];
 const list=model?.symbols;
 if(list!==symbolMapSource){
  symbolMapSource=list;
  symbolMapCache=new Map();
  if(Array.isArray(list))for(const r of list)if(r?.symbol)symbolMapCache.set(r.symbol,r);
 }
 return {spec,entry:symbolMapCache.get(s)};
}
function priceDecimals(sym,samplePrice){
 const {spec,entry}=symbolMeta(sym);
 const pPrec=spec?.pricePrecision??entry?.price_precision;
 if(pPrec!==undefined&&pPrec!==null&&Number.isInteger(Number(pPrec))&&Number(pPrec)>=0)return Math.min(10,Number(pPrec));
 const pStep=stepDecimals(spec?.priceMultiplier??entry?.price_step??((sym||model?.symbol)===model?.symbol?(model?.form?.buyLimits?.priceStep??model?.form?.sellLimits?.priceStep):null));
 if(pStep!==null)return pStep;
 if(samplePrice!==undefined&&samplePrice!==null&&Number.isFinite(Number(samplePrice))){
  const abs=Math.abs(Number(samplePrice));
  if(abs===0)return 2;
  if(abs<0.001)return 6;
  if(abs<1)return 4;
  if(abs<100)return 2;
  return 1;
 }
 return (!sym||sym==='BTCUSDT')?1:2;
}
function qtyDecimals(sym){
 const {spec,entry}=symbolMeta(sym);
 const qPrec=spec?.quantityPrecision??entry?.quantity_precision;
 if(qPrec!==undefined&&qPrec!==null&&Number.isInteger(Number(qPrec))&&Number(qPrec)>=0)return Math.min(10,Number(qPrec));
 const qStep=stepDecimals(spec?.quantityMultiplier??entry?.quantity_step??((sym||model?.symbol)===model?.symbol?(model?.form?.quantityStep??model?.form?.buyLimits?.step):null));
 return qStep!==null?qStep:4;
}
const fmtPrice=(v,sym)=>n(v,priceDecimals(sym,v));
const fmtQty=(v,sym)=>n(v,qtyDecimals(sym));
const filterMarks=(marks,sym,strategy='')=>(marks||[]).filter(m=>(!m?.symbol||!sym||m.symbol===sym)&&(!strategy||m.strategy===strategy));
globalThis.TerminalFormat={baseCoin,stepDecimals,priceDecimals,qtyDecimals,fmtPrice,fmtQty,filterMarks,coinColor,fmtCompact,fmtMarketPrice,sparklineSvg};
function mergePollFields(previous,current){
 return {...previous,...Object.fromEntries(Object.entries(current||{}).filter(([,value])=>value!=null&&value!==''&&value!=='—'&&value!=='-'))};
}
function mergePollRows(previous,current,key){
 if(!Array.isArray(current))return previous||[];
 const old=new Map((previous||[]).map(row=>[key(row),row]));
 return current.map(row=>mergePollFields(old.get(key(row)),row));
}
function ticketDisplayKey(form){
 return JSON.stringify([form.mode,form.operation,form.type,form.type==='market'?'':String(form.price??''),
  String(form.quantity??''),form.closePosition??form.positionId??null]);
}
function acceptDisplay(next){
 const accountKey=JSON.stringify([next.guard,next.server_id,next.route,next.account_id,next.accountGeneration]);
 const marketKey=JSON.stringify([next.server_id,next.symbol,next.market_source]);
 const account=display?.accountKey===accountKey?display:{};
 const market=display?.marketKey===marketKey?display:{};
 const positionKey=p=>JSON.stringify([p.id,p.created_ms,p.margin_coin,p.side]);
 const accountValues=mergePollFields(account.account,next.account);
 const funding=next.fundingAccount;
 const fundingAccount=funding?.status==='READY'?{
  ...mergePollFields(account.fundingAccount,funding),assets:mergePollRows(account.fundingAccount?.assets,funding.assets,row=>row.coin),
 }:account.fundingAccount;
 const book=side=>next[side]?.some(row=>row.price>0)?next[side]:market[side]||[];
 const ordersKnown=next.ordersKnown??true,fillsKnown=next.fillsKnown??true;
 const ticketKey=ticketDisplayKey(next.form),leverageKey=JSON.stringify([next.symbol,next.form.mode]);
 const {costBuy,costSell,leverage,leverageLong,leverageShort}=next.form;
 return {source:next,accountKey,marketKey,account:accountValues,fundingAccount,
  positions:next.positionsKnown===false||!Array.isArray(next.positions)?account.positions||[]:
   next.environment==='REAL'?next.positions:mergePollRows(account.positions,next.positions,positionKey),
  orders:mergePollRows(account.orders,ordersKnown?next.orders:null,row=>row.id),
  fills:mergePollRows(account.fills,fillsKnown?next.fills:null,row=>row.id),
  ticker:mergePollFields(market.ticker,next.ticker),asks:book('asks'),bids:book('bids'),
  marks:next.marks??account.marks??[],ticketKey,leverageKey,
  costs:mergePollFields(account.ticketKey===ticketKey&&account.leverageKey===leverageKey?account.costs:null,{costBuy,costSell}),
  leverage:mergePollFields(account.leverageKey===leverageKey?account.leverage:null,{leverage,leverageLong,leverageShort}),
 };
}
function displayed(){return display?.source===model?display:model;}
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function dateParts(value){const d=new Date((typeof value==='number'?value*1000:new Date(value).getTime())+28800000);if(!Number.isFinite(d.getTime()))return null;return {year:d.getUTCFullYear(),month:d.getUTCMonth()+1,day:d.getUTCDate(),hour:d.getUTCHours(),minute:d.getUTCMinutes(),second:d.getUTCSeconds(),weekday:d.getUTCDay()};}
const two=v=>String(v).padStart(2,'0');
function formatStamp(value){if(value==null)return '—';const p=dateParts(value);return p?p.year+'-'+two(p.month)+'-'+two(p.day)+' '+two(p.hour)+':'+two(p.minute)+':'+two(p.second):'—';}
function calendarTicks(candles,period,width){
 const daily=['4h','1d'].includes(period),gap=70,candidates=[];
 if(!candles.length)return [];
 const minutes=(candles.at(-1).time-candles[0].time)/60;
 const step=[1,5,15,30,60,120,180,360,720,1440].find(v=>v>=minutes/Math.max(1,width/85))||1440;
 let previous=null;
 for(let i=0;i<candles.length;i++){
  const p=dateParts(candles[i].time),prev=previous;
  previous=p;
  let kind,label,priority;
  if(!prev){kind='start';label=p.year+'-'+two(p.month)+'-'+two(p.day);priority=1;}
  else if(p.year!==prev.year){kind='year';label=p.year+'年';priority=4;}
  else if(p.month!==prev.month){kind='month';label=p.month+'月';priority=3;}
  else if(p.day!==prev.day){kind='day';label=two(p.month)+'-'+two(p.day);priority=2;}
  else if(!daily&&(p.hour*60+p.minute)%step===0){kind='time';label=two(p.hour)+':'+two(p.minute);priority=0;}
  else continue;
  candidates.push({index:i,kind,label,priority});
 }
 const chosen=[];
 for(const tick of candidates.sort((a,b)=>b.priority-a.priority||a.index-b.index)){
  if(chosen.every(other=>Math.abs(other.index-tick.index)*width/candles.length>=gap))chosen.push(tick);
 }
 return chosen.sort((a,b)=>a.index-b.index);
}
const marketTime=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hour12:false});
const marketClock=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
const localTime=t=>marketTime.format(t*1000);
function send(action,data={}){
 // The model already has the new guard while the controls still show the old context.
 const controlsStale=resetBottom||resetTicket||document.documentElement.dataset.connected==='false';
 if(controlsStale&&['order','cancel','cancel_all','adjust','close_position','inputs','fraction','bbo'].includes(action))return;
 if(action==='order'&&model?.form?.enabled===false)return;
 if(bridge)bridge.command(JSON.stringify({action,guard:model?.guard,...data}));
}
let toastRemaining=0,toastStarted=0,toastHovered=false;
function pauseToast(){clearTimeout(toastTimer);if(toastStarted)toastRemaining=Math.max(0,toastRemaining-(performance.now()-toastStarted));toastStarted=0;}
function resumeToast(){
 if(document.hidden||toastHovered||$('toast').contains(document.activeElement)||$('toast').hidden)return;
 clearTimeout(toastTimer);toastStarted=performance.now();toastTimer=setTimeout(()=>{$('toast').hidden=true;toastStarted=0;},toastRemaining);
}
function toast(text){
 const target=$('toast');clearTimeout(toastTimer);target.replaceChildren();
 const content=document.createElement('span');content.textContent=text;
 const dismiss=document.createElement('button');dismiss.type='button';dismiss.textContent='×';dismiss.setAttribute('aria-label','关闭通知');dismiss.onclick=()=>{pauseToast();target.hidden=true;};
 target.append(content,dismiss);target.hidden=false;toastRemaining=2800;toastStarted=0;resumeToast();
}
function selectedClose(){return model?.positions.find(p=>p.id===state.closeId);}
function ticket(){const close=q('[data-operation].active')?.dataset.operation==='close',p=close?selectedClose():null;return {symbol:p?.symbol||model?.symbol,mode:p?.mode||$('marginMode').value,positionId:close?state.closeId:null,operation:close?'close':'open',type:q('[data-type].active')?.dataset.type||'limit',price:$('priceInput').value,quantity:$('quantityInput').value};}
function sizedQuantity(maximum,portion,step,exactFull=false){if(maximum==null||!Number.isFinite(Number(maximum)))return '';if(exactFull&&Number(portion)===100)return String(maximum);const unit=Number(step)||.00000001;return (Math.floor((Number(maximum)*portion/100+unit*1e-9)/unit)*unit).toFixed(Math.min(12,Math.max(0,Math.ceil(-Math.log10(unit))+2))).replace(/(\.\d*?)0+$/,'$1').replace(/\.$/,'');}
function sizingLimits(){return state.sizeSide==='long'?model?.form.buyLimits:model?.form.sellLimits;}
function sizeMaximum(){if(ticket().operation==='close')return selectedClose()?.available;const limits=sizingLimits(),maximum=state.sizeSide==='long'?model?.form.maxBuy:model?.form.maxSell;if(!limits?.known||maximum==null)return null;return limits.maximum?Math.min(maximum,Number(limits.maximum)):maximum;}
const sizeScale=$('sizeScale'),sizeRange=$('sizeRange');
let sizeCanvas=q('#sizeScale .size-quantum');
const sizeNodes=[...sizeScale.querySelectorAll('span')];
const sizeInset=14,sizeSnapRadius=2;
let sizeDrag=null,quantumSurface=null,quantumAttempted=false,quantumPlaying=false;
let sizeVisible=false,sizeWidth=0,sizeStyleKey='',sizePortion=0,sizeHovered=false,sizeBurstUntil=0,sizeBurstTimer=null;
function pulseSizeSlider(ms=450){
 if($('tradeSidebar').inert)return;
 const until=performance.now()+ms;
 if(until>sizeBurstUntil)sizeBurstUntil=until;
 clearTimeout(sizeBurstTimer);
 sizeBurstTimer=setTimeout(()=>{sizeBurstTimer=null;paintSizeSlider();},sizeBurstUntil-performance.now()+30);
 paintSizeSlider();
}
function paintSizeSlider(){
 if($('tradeSidebar').inert||homeCovered())return;
 const position=sizeDrag?.position??sizePortion/100;
 const dark=document.documentElement.dataset.theme==='dark';
 const active=sizeDrag!==null||sizeHovered||performance.now()<sizeBurstUntil;
 const mounted=sizeVisible&&!document.hidden&&!sizeScale.hidden&&sizeWidth>2*sizeInset;
 const playing=mounted&&active;
 const key=[position,dark,sizeWidth,mounted,playing].join('/');
 if(key===sizeStyleKey)return;
 sizeStyleKey=key;
 sizeScale.style.setProperty('--size-position',position);
 sizeNodes.forEach((node,i)=>{node.dataset.reached=String(position>=i/(sizeNodes.length-1));});
 const quantum=window.__agQuantumNoise;
 if(!quantum)return;
 const preset=quantum.samplePosition(position);
 sizeScale.style.setProperty('--size-accent',dark?preset.accentDark:preset.accentLight);
 if(mounted&&!quantumAttempted){
  quantumAttempted=true;
  quantumSurface=quantum.createQuantumNoiseSurface({canvas:sizeCanvas,position,isLight:!dark});
  quantumPlaying=!!quantumSurface;
 }
 if(!quantumSurface)return;
 quantumSurface.setState({position,preset,front:quantum.computeFrontFromPct(position,sizeWidth-2,sizeInset-1),
  isLight:!dark,backgroundColor:getComputedStyle(sizeScale,'::before').backgroundColor,immediate:true});
 if(playing&&!quantumPlaying){quantumSurface.start();quantumPlaying=true;}
 else if(!playing&&quantumPlaying){quantumSurface.pause();quantumPlaying=false;}
}
function pauseSidebarSlider(){
 clearTimeout(sizeBurstTimer);sizeBurstTimer=null;sizeBurstUntil=0;sizeHovered=false;
 quantumSurface?.pause();quantumPlaying=false;sizeStyleKey='';
}
function releaseSidebarGraphics(){
 if(quantumSurface){
  quantumSurface.destroy();
  const empty=sizeCanvas.cloneNode(false);
  empty.width=empty.height=0;
  sizeCanvas.replaceWith(empty);sizeCanvas=empty;
 }
 quantumSurface=null;quantumAttempted=false;sizeStyleKey='';
 clearPanelMarkup($('strategyDetails'),$('runningStrategy'),$('closePosition'));
 delete $('runningStrategy').dataset.names;
 delete $('closePosition').dataset.options;
}
function cancelSizeSlider(restore=false){
 if(!sizeDrag)return;
 const {pointerId,prior,quantity}=sizeDrag;
 sizeDrag=null;
 sizeScale.classList.remove('dragging');
 if(sizeRange.hasPointerCapture(pointerId))sizeRange.releasePointerCapture(pointerId);
 if(restore){
  state.ratio=prior;
  if(prior==null)$('quantityInput').value=quantity;
  renderTicket();
 }
}
function moveSizeSlider(event,release=false){
 const rect=sizeScale.getBoundingClientRect();
 const width=rect.width-2*sizeInset;
 if(width<=0||sizeRange.disabled)return;
 const position=Math.min(1,Math.max(0,(event.clientX-rect.left-sizeInset)/width));
 const node=Math.round(position*4)/4;
 sizeDrag.position=release&&Math.abs(position-node)*width<=sizeSnapRadius?node:position;
 state.ratio=Math.round(100*sizeDrag.position);
 lastLocalInput=performance.now();
 renderTicket();
}
 function renderCloseChoices(){
 const rows=(displayed().positions||[]).filter(p=>p.qty>0&&['crossed','isolated'].includes(p.mode));
 if(model.positionsKnown!==false&&state.closeId&&!rows.some(p=>p.id===state.closeId)){state.closeId=null;state.closeInvalidated=true;}
 const activeRows=rows.filter(p=>p.symbol===model.symbol);
 if(!state.closeId&&!state.closeInvalidated)state.closeId=activeRows[0]?.id||null;
 const select=$('closePosition'),options='<option value="">'+(model.positionsKnown?'请选择仓位':'仓位待同步')+'</option>'+['crossed','isolated'].map(mode=>'<optgroup label="'+modeName(mode)+'">'+rows.filter(p=>p.mode===mode).map(p=>'<option value="'+esc(p.id)+'">'+esc(p.symbol)+' · '+modeName(mode)+' · '+(p.side==='long'?'多仓':'空仓')+' · '+n(p.leverage,0)+'×</option>').join('')+'</optgroup>').join('');
 if(select.dataset.options!==options){select.innerHTML=options;select.dataset.options=options;}setProperty(select,'value',state.closeId||'');
 setProperty(select,'disabled',model.positionsKnown===false);
 const p=rows.find(row=>row.id===state.closeId);
 const coin=baseCoin(p?.symbol||model.symbol);
 setMarkup($('closeSummary'),p?'<span>持仓<b>'+fmtQty(p.qty,p.symbol)+'</b></span><span>可平<b>'+fmtQty(p.available,p.symbol)+' '+esc(coin)+'</b></span>':'<span>暂无可选仓位</span>');
}
function renderSizing(){
 const close=ticket().operation==='close',p=close?selectedClose():null,sym=p?.symbol||model.symbol,coin=baseCoin(sym),maximum=sizeMaximum(),step=model.form.quantityStep;
 const realOpening=!close&&model.environment==='REAL';
 const quantity=$('quantityInput'),limits=sizingLimits(),paperClose=close&&model.route==='PAPER';
 if(model.environment==='REAL'&&state.ratio!=null&&(sizeDrag||(realOpening&&maximum==null)))setProperty(quantity,'value','');
 if(state.ratio!=null&&maximum!=null&&model.environment!=='REAL'){let qty=sizedQuantity(maximum,state.ratio,step,paperClose)||'0';if(!close&&Number(qty)<Number(limits?.minimum||0))qty='0';setProperty(quantity,'value',qty);}
 setProperty(quantity,'step',paperClose?'any':String(step));setProperty(quantity,'min',String(paperClose?0:close?step:(limits?.minimum||step)));
 const rule=$('quantityRule'),previewError=model.environment==='REAL'&&model.form.previewError;
 setProperty(rule,'hidden',close&&!previewError);setText(rule,previewError||(limits?.known?'最小 '+limits.minimum+' '+coin:'规格 / 盘口待同步'));setProperty(rule,'title',limits?.known?'数量步长 '+limits.step+' '+coin+'；最低名义额 '+limits.minNotional+' USDT':'');
 if(limits?.priceStep){const price=$('priceInput'),priceStep=String(limits.priceStep);setProperty(price,'step',priceStep);setProperty(price,'min',priceStep);}
 const qUnit=$('quantityUnit');if(qUnit&&qUnit.textContent!==coin)qUnit.textContent=coin;
 const portion=state.ratio??(maximum>0?Math.min(100,Math.max(0,Number($('quantityInput').value)/maximum*100)):0);
 setProperty(sizeRange,'value',String(Math.round(portion)));setText($('sizeBubble'),Math.round(portion)+'%');
 if(sizeScale.style.getPropertyValue('--portion')!==portion+'%')sizeScale.style.setProperty('--portion',portion+'%');
 setProperty(sizeRange,'disabled',!realOpening&&(maximum==null||maximum<=0));
 setAttribute(sizeScale,'aria-disabled',String(sizeRange.disabled));
 setProperty(sizeScale,'hidden',close&&state.closeSizing==='quantity');
 sizePortion=portion;
 if(sizeScale.hidden||sizeRange.disabled)cancelSizeSlider();
 paintSizeSlider();
 setAttribute(sizeRange,'aria-label',close?'平仓比例':state.sizeSide==='long'?'买入使用可用余额比例':'卖出使用可用余额比例');
 const closePercent=close&&state.closeSizing==='percent',percent=$('closePercent'),quantitySummary=$('closeQuantity');
 setProperty($('quantityField'),'hidden',closePercent);setProperty($('quantityLabel'),'hidden',closePercent);
 setProperty($('percentField'),'hidden',!closePercent);if(document.activeElement!==percent)setProperty(percent,'value',String(state.ratio??100));
 setProperty(quantitySummary,'hidden',!closePercent);setMarkup(quantitySummary,'<span>平仓数量</span><b>'+fmtQty(quantity.value||null,sym)+' '+esc(coin)+'</b>');
 qa('[data-sizing]').forEach(b=>b.classList.toggle('active',b.dataset.sizing===state.closeSizing));qa('[data-size-side]').forEach(b=>b.classList.toggle('active',b.dataset.sizeSide===state.sizeSide));
}
function commitFraction(){clearTimeout(inputTimer);lastLocalInput=performance.now();send('fraction',{...ticket(),value:state.ratio??0,side:ticket().operation==='close'?selectedClose()?.side:state.sizeSide});}
function changed(){lastLocalInput=performance.now();clearTimeout(inputTimer);inputTimer=setTimeout(()=>send('inputs',ticket()),160);renderTicket();}
function modeName(mode){return mode==='crossed'?'全仓':mode==='isolated'?'逐仓':'PAPER';}
let marketViewTransition=null;
function stopMarketViewTransition(flush=true){
 if(marketViewTransition){
  const current=marketViewTransition;
  marketViewTransition=null;
  if(current.timer)clearTimeout(current.timer);
  for(const anim of current.animations)anim.cancel();
  delete document.documentElement.dataset.viewTransition;
 }
 if(!flush)return;
 syncChartViewSkeleton();
 scheduleHome();
 if(deferredCharts){deferredCharts=false;scheduleCharts(paintMini);}
}
function animateMarketView(expanded){
 stopMarketViewTransition(false);
 const cover=$('marketReveal');if(cover)cover.hidden=true;
 const skeleton=$('terminalSkeleton');
 if(chartOnly||document.hidden||(skeleton&&!skeleton.hidden)||(!expanded&&$('chartViewSkeleton')?.hidden===false)||
    (typeof matchMedia==='function'&&matchMedia('(prefers-reduced-motion: reduce)').matches)){
  stopMarketViewTransition(true);
  return;
 }
 const list=$('marketsView'),ticker=q('.ticker'),upper=q('.market-upper'),book=q('.book');
 if(!list||!upper||typeof list.animate!=='function'){
  stopMarketViewTransition(true);
  return;
 }
 const easeOut='cubic-bezier(0.22, 1, 0.36, 1)';
 document.documentElement.dataset.viewTransition=expanded?'to-chart':'to-overview';
 const animations=[];
 const run=(el,frames,duration)=>{
  if(!el||typeof el.animate!=='function')return;
  animations.push(el.animate(frames,{duration,easing:easeOut}));
 };
 if(expanded){
  run(ticker,[
   {opacity:.25,transform:'translate3d(0,-6px,0)'},
   {opacity:1,transform:'translate3d(0,0,0)'}
  ],190);
  for(const el of [upper,book])run(el,[
   {opacity:.2,transform:'translate3d(0,10px,0)'},
   {opacity:1,transform:'translate3d(0,0,0)'}
  ],210);
 }else{
  run(list,[
   {opacity:.25,transform:'translate3d(0,-8px,0)'},
   {opacity:1,transform:'translate3d(0,0,0)'}
  ],190);
 }
 if(!animations.length){stopMarketViewTransition(true);return;}
 const transition={animations,timer:0};
 marketViewTransition=transition;
 transition.timer=setTimeout(()=>{if(marketViewTransition===transition)stopMarketViewTransition(true);},450);
 Promise.all(animations.map(a=>a.finished.catch(()=>{}))).then(()=>{
  if(marketViewTransition!==transition)return;
  stopMarketViewTransition(true);
 });
}
function syncChartViewSkeleton(){
 const skeleton=$('chartViewSkeleton');
 if(!skeleton)return false;
 if(state.expanded&&document.documentElement.dataset.viewTransition==='to-chart'){
  setProperty(skeleton,'hidden',true);
  if($('chartPreparing'))$('chartPreparing').hidden=true;
  return false;
 }
 const loading=state.expanded&&!chartOnly&&
  Boolean(state.pendingSymbol||window.DesktopChart?.isLoadingInitialHistory?.());
 setProperty(skeleton,'hidden',!loading);
 if(loading&&$('chartPreparing'))$('chartPreparing').hidden=true;
 return loading;
}
function toggleView(){
 if(chartOnly)return;
 const control=$('viewToggle'),focus=document.activeElement;
 const focusFromList=$('marketsView').contains(focus),focusFromChart=focus===control;
 state.expanded=!state.expanded;
 document.documentElement.dataset.view=state.expanded?'chart':'overview';
 control.setAttribute('aria-expanded',String(state.expanded));
 control.querySelector('span').textContent=state.expanded?'收起 K 线':'展开 K 线';
 if(state.expanded){
  if($('chartViewSkeleton'))$('chartViewSkeleton').hidden=true;
  if($('chartPreparing'))$('chartPreparing').hidden=true;
  animateMarketView(true);
  if(focusFromList)control.focus({preventScroll:true});
  if(bookDirty&&model)renderBook();
  if(model)renderCandle();
  else scheduleCharts(false);
  syncChartViewSkeleton();
 }else{
  syncChartViewSkeleton();
  const list=$('symbolList');
  if(!list.firstElementChild)renderSymbolMenu(true);
  else{
   // Reveal the existing rows first; the next quote refresh can reconcile prices and sort order.
   lastSymbolMenuRender=performance.now();
   applyActiveSymbolRow(state.pendingSymbol||model?.symbol);
  }
  markHome('symbols');
  if(focusFromChart)(q('.symbol-row.active:not([hidden]) .symbol-act-kline')||$('symbolSearchTrigger')||$('symbolSearch')).focus({preventScroll:true});
  animateMarketView(false);
 }
}
let themeFadeTimer=null;
let themeTransitionSeq=0;
function setTheme(theme){
 const next=theme==='dark'?'dark':'light';
 try{localStorage.setItem('kstep-theme',next);}catch{}
 const root=document.documentElement;
 const prev=root.dataset.theme;
 if(prev===next&&state.theme===next)return;
 state.theme=next;
 const reduceMotion=typeof window.matchMedia==='function'&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
 const animate=Boolean(model)&&(prev==='dark'||prev==='light')&&prev!==next&&!reduceMotion&&document.visibilityState==='visible'&&!marketViewTransition;
 const applyNow=(syncCharts,instant)=>{
  if(instant)root.dataset.themeSwitching='true';
  root.dataset.theme=next;
  if(instant){void root.offsetHeight;delete root.dataset.themeSwitching;}
  const target=next==='dark'?'浅色':'深色',button=$('themeToggle');
  if(button){
   button.querySelector('.theme-label').textContent=target;
   button.querySelector('.theme-icon').textContent=next==='dark'?'☀':'☾';
   button.title='切换到'+target+'主题';button.setAttribute('aria-label',button.title);
  }
  paintSizeSlider();
  if(syncCharts&&model&&!marketViewTransition){
   if(chartFrame!=null){cancelAnimationFrame(chartFrame);chartFrame=null;paintMini=false;}
   renderMini();renderCandle();
  }else{
   scheduleCharts();
  }
 };
 if(animate&&typeof document.startViewTransition==='function'){
  clearTimeout(themeFadeTimer);delete root.dataset.themeFading;
  const seq=++themeTransitionSeq;
  root.dataset.themeTransition='fade';
  try{
   const vt=document.startViewTransition(()=>applyNow(true,true));
   vt.finished.finally(()=>{if(themeTransitionSeq===seq)delete root.dataset.themeTransition;});
   return;
  }catch{
   if(themeTransitionSeq===seq)delete root.dataset.themeTransition;
  }
 }
 if(animate){
  clearTimeout(themeFadeTimer);
  root.dataset.themeFading='true';
  applyNow(true,false);
  themeFadeTimer=setTimeout(()=>{delete root.dataset.themeFading;themeFadeTimer=null;},260);
  return;
 }
 applyNow(false,true);
}
function currentRows(rows){return $('symbolFilter').checked?rows.filter(p=>p.symbol===model.symbol):rows;}
function empty(text,cols){return '<tr><td colspan="'+cols+'" class="bridge-empty">'+esc(text)+'</td></tr>';}
function orderTags(o){
 const side=o.positionSide||(o.close?(o.buy?'short':'long'):(o.buy?'long':'short'));
 const direction=(o.close?'平':'开')+(side==='long'?'多':'空');
 const items=[[direction,side==='long'?'up':'down']];
 if(o.leverage!=null)items.push([n(o.leverage,0)+'×','']);
 if(o.mode)items.push([modeName(o.mode),'']);
 const orderType=o.orderType==='market'?'市价':o.orderType==='limit'?'限价':o.orderType==='stop'?'条件':'';
 if(orderType)items.push([orderType,'']);
 const coin=o.marginCoin||(o.category==='USDT-FUTURES'?'USDT':'');
 if(coin)items.push([coin,'']);
 return '<span class="order-tags">'+items.map(([v,cls])=>'<span class="order-tag'+(cls?' '+cls:'')+'">'+esc(v)+'</span>').join('')+'</span>';
}
function orderRows(rows,history=false){return rows.map(o=>'<tr data-record="'+esc(o.id)+'"><td>'+esc(o.symbol)+orderTags(o)+'</td><td class="'+(o.buy?'up':'down')+'"><span class="direction">'+(o.buy?'买入':'卖出')+(o.close?'平仓':'开仓')+'</span></td><td>'+fmtPrice(o.price,o.symbol)+'</td><td>'+fmtQty(o.qty,o.symbol)+'</td><td><span class="chip">'+esc(o.status)+'</span></td><td>'+(!history&&o.active?'<button class="link-btn" data-cancel="'+esc(o.id)+'"'+(model.ordersKnown===false?' disabled':'')+'>撤单</button>':history?esc(formatStamp(o.time)):'—')+'</td></tr>').join('');}
function positionAmount(value,coin,maxDecimals=4){
 const r=roundTrim(value,Math.min(4,maxDecimals));
 if(r===null)return '<td>—</td>';
 const amount=fmtTrim(r,Math.min(4,maxDecimals)),tone=r>0?'up':r<0?'down':'';
 return '<td><span class="pnl '+tone+'">'+(r>0?'+':'')+amount+'</span>'+(coin?' <span class="muted">'+esc(coin)+'</span>':'')+'</td>';
}
function positionFee(value,coin){
 const r=roundTrim(value,4);
 if(r===null)return '<td>—</td>';
 const amount=fmtTrim(r,4),tone=r>0?'up':r<0?'down':'',sign=r>0?'+':'';
 return '<td><span class="pnl '+tone+'">'+sign+amount+'</span>'+(coin?' <span class="muted">'+esc(coin)+'</span>':'')+'</td>';
}
function positionReturn(value){
 const r=roundTrim(value,4);
 if(r===null)return '<td>—</td>';
 const tone=r>0?' up':r<0?' down':'';
 return '<td><strong class="position-return'+tone+'">'+(r>0?'+':'')+fmtTrim(r,4)+'%</strong></td>';
}
function positionMargin(value,coin){
 const r=value==null?null:roundTrim(Math.abs(Number(value)),4);
 if(r===null)return '<td>—</td>';
 return '<td>'+fmtTrim(r,4)+(coin?' <span class="muted">'+esc(coin)+'</span>':'')+'</td>';
}
function renderTables(){
 if(!model||homeCovered())return;
 const bottomOpen=!$('bottomPanels').inert&&!chartOnly;
 const overviewOpen=overviewVisible();
 if(!bottomOpen&&!overviewOpen)return;
 const data=displayed(),active=currentRows(data.orders.filter(o=>o.active)),positions=currentRows(data.positions),filterOn=$('symbolFilter').checked;
 if(overviewOpen){
  q('.orders-panel .mini-meta').textContent=(model.positionsKnown===false&&positions.length?'仓位待更新 · ':'')+(filterOn?'当前合约':'全部合约');
  $('overviewQtyHead').textContent=filterOn?'数量 '+baseCoin(model.symbol):'数量';
  setRows($('overviewOrders'),orderRows(active)||empty('暂无当前委托',6));
  q('.orders-panel h2 span').textContent='('+active.length+')';
 }
 if(!bottomOpen)return;
 if(state.tab==='orders')setRows($('bottomOrders'),orderRows(active)||empty('暂无当前委托',6));
 setText(q('button[data-tab=orders] span'),'('+active.length+')');setText(q('button[data-tab=positions] span'),'('+positions.length+')');
 if(state.tab==='positions')setRows($('positions'),positions.map(p=>'<tr data-record="'+esc(p.id)+'"><td><div class="pos-name">'+esc(p.symbol)+' <span class="pos-chip">'+modeName(p.mode)+(p.leverage!=null?' '+n(p.leverage,0)+'×':'')+'</span></div><span class="pos-sub '+(p.side==='long'?'up':'down')+'">'+(p.side==='long'?'多仓':'空仓')+'<span class="muted"> · '+esc(p.category==='USDT-FUTURES'?'USDT 永续':p.category||'UTA 合约')+'</span></span></td><td>'+fmtTrim(p.qty,4)+'</td><td>'+fmtPrice(p.entry,p.symbol)+'</td>'
  +positionAmount(p.pnl,p.margin_coin,4)+positionAmount(p.realized_pnl,p.margin_coin,4)+positionAmount(p.funding_fee,p.margin_coin,4)+positionFee(p.fee_total,p.margin_coin)
  +positionReturn(p.profit_rate_percent)+positionMargin(p.margin,p.margin_coin)
  +'<td>'+(p.mmr==null?'—':fmtTrim(p.mmr*100,4)+'%')+'</td><td>'+fmtPrice(p.liquidation,p.symbol)+'</td><td>'+(model.route==='BITGET'||model.account.marginEnabled?'<button data-adjust="'+esc(p.id)+'"'+(model.positionsKnown===false?' disabled':'')+'>调整</button><button data-close="'+esc(p.id)+'"'+(model.positionsKnown===false?' disabled':'')+'>平仓</button>':'—')+'</td></tr>').join('')||empty(model.positionsKnown?'暂无持仓':'仓位待同步',12));
 if(state.tab==='fills'||state.tab==='history'){
  const history=state.tab==='history',rows=history?currentRows(data.orders):currentRows(data.fills);
  const target=history?$('historyRecords'):$('emptyRecords');
  const qtyCol=filterOn?'数量 '+baseCoin(model.symbol):'数量';
  setMarkup(target,'<table class="data-table"><thead><tr><th>合约</th><th>方向</th><th>价格 USDT</th><th>'+esc(qtyCol)+'</th><th>'+(history?'状态':'成交时间')+'</th><th>'+(history?'委托时间':'成交编号')+'</th></tr></thead><tbody>'+(history?orderRows(rows,true):rows.map(f=>'<tr><td>'+esc(f.symbol)+'</td><td class="'+(f.buy?'up':'down')+'">'+(f.buy?'买入':'卖出')+'</td><td>'+fmtPrice(f.price,f.symbol)+'</td><td>'+fmtQty(f.qty,f.symbol)+'</td><td>'+esc(formatStamp(f.time))+'</td><td>'+esc(f.id)+'</td></tr>').join(''))+(rows.length?'':empty(history?'暂无委托历史':'暂无成交记录',6))+'</tbody></table>');
 }
 if(state.tab==='logs'){
  const logs=[...(model.logs||[])].sort((a,b)=>b.time-a.time);
  setMarkup($('logRecords'),'<table class="data-table"><thead><tr><th>时间</th><th>等级</th><th>来源</th><th style="text-align:left">内容</th></tr></thead><tbody>'+logs.map(l=>'<tr><td>'+formatStamp(l.time)+'</td><td>'+esc(l.level)+'</td><td>'+esc(l.source)+'</td><td class="system-log-message">'+esc(l.message)+'</td></tr>').join('')+(logs.length?'':empty('暂无系统日志',4))+'</tbody></table>');
 }

}
let bookDirty=false;
function renderBook(){
 if(homeCovered()||(!state.expanded&&!chartOnly)){bookDirty=true;return;}
 bookDirty=false;
 const data=displayed(),sym=model?.symbol||'BTCUSDT',coin=baseCoin(sym);
 const qLbl=$('bookQtyLabel'),tLbl=$('bookTotalLabel');
 if(qLbl&&qLbl.textContent!=='数量 '+coin)qLbl.textContent='数量 '+coin;
 if(tLbl&&tLbl.textContent!=='累计 '+coin)tLbl.textContent='累计 '+coin;
 for(const [kind,side]of [['asks','ask'],['bids','bid']]){
  let total=0;const rows=(data?.[kind]||[]).filter(r=>r.price>0).map(r=>({...r,total:total+=r.qty}));
  if(kind==='asks')rows.reverse();
  setMarkup($(kind),rows.map(r=>'<div class="book-row '+side+'" style="--depth:'+(total?r.total/total*100:0)+'%"><span>'+fmtPrice(r.price,sym)+'</span><span>'+fmtQty(r.qty,sym)+'</span><span>'+fmtQty(r.total,sym)+'</span></div>').join('')||'<div class="muted">—</div>');
 }
 const ask=(data?.asks||[]).reduce((s,r)=>s+r.qty,0),bid=(data?.bids||[]).reduce((s,r)=>s+r.qty,0),ratio=ask+bid?bid/(ask+bid)*100:null;
 q('.book-price strong').textContent=fmtPrice(data?.ticker.last,sym);q('.book-price small').textContent=fmtPrice(data?.ticker.mark_price,sym);q('.book-price>span').textContent='';
 q('.depth-ratio>span:first-child').textContent=ratio==null?'—':'B '+n(ratio,0)+'%';q('.depth-ratio>span:last-child').textContent=ratio==null?'—':n(100-ratio,0)+'% S';
 q('.ratio-track').style.background=ratio==null?'var(--surface)':'linear-gradient(to right,var(--kstep-candle-up) '+ratio+'%,var(--kstep-candle-down) '+ratio+'%)';
}
function renderAccount(){
 if(homeCovered())return;
 const live=model.route==='BITGET';
 const routeName=live?(model.environment==='SIMULATED'?'离线模拟':model.environment==='DEMO'?'Demo':'实盘账户'):(model.account_name||'模拟账户1');
 const routeLabel=$('accountRoute').lastChild;
 if(routeLabel.textContent!==' '+routeName)routeLabel.textContent=' '+routeName;
 if($('tradeSidebar').inert)return;
 const real=live&&model.environment==='REAL',funding=real&&window.accountPocket==='spot',rows=qa('.account-block>.account-row');
 const data=displayed(),f=data.fundingAccount||{},usdt=(f.assets||[]).find(r=>r.coin==='USDT'),known=f.status==='READY';
 const a=funding?{equity:known?(usdt?.balance??(f.usdt_available===0?0:null)):null,available:known?f.usdt_available:null,used:known?(usdt?.frozen??(f.usdt_available===0?0:null)):null,pnl:null,currency:'USDT'}:data.account;
 setProperty($('accountPockets'),'hidden',!real);
 qa('[data-account-pocket]').forEach(b=>{const selected=b.dataset.accountPocket===(funding?'spot':'uta');setAttribute(b,'aria-selected',String(selected));setProperty(b,'tabIndex',selected?0:-1);});
 const transfer=$('accountTransfer');setProperty(transfer,'hidden',!real);setProperty(transfer,'disabled',!model.manualTransfers?.enabled||document.documentElement.dataset.connected!=='true');
 setText(q('.account-block h3').firstChild,live?(model.environment==='SIMULATED'?'离线模拟账户':model.environment==='DEMO'?'Demo 账户':'账户'):'模拟账户');
 setProperty($('paperSettings'),'hidden',live);
 setProperty($('accountAnalysis'),'hidden',live&&(!real||!!(window.TerminalRemote&&!window.RemoteDesktop)));
 setText(q('.account-balance-label'),funding?'USDT 余额':'账户权益');setMarkup(q('.account-balance'),fmtTrim(real&&!funding?a.display_equity:a.equity,4)+' <small>'+esc(real&&!funding?a.display_currency:a.currency)+'</small>');
 const labels=[live?'USDT可用余额':'可用余额',funding?'冻结':live||a.marginEnabled?'占用保证金':'冻结',live?'未实现盈亏':'浮动盈亏'];
 const acctVals=[a.available,a.used,a.pnl];
 for(let i=0;i<3;i++){const rv=roundTrim(acctVals[i],4),value=rows[i].querySelector('b');setText(rows[i].querySelector('span'),labels[i]);setMarkup(value,(i===2&&rv>0?'+':'')+fmtTrim(rv,4)+' <span class="currency">'+(i===0?'USDT':a.currency)+'</span>');setProperty(value,'className',i===2&&rv>0?'up':i===2&&rv<0?'down':'');}
 setProperty(rows[2],'hidden',funding);
 setProperty(q('.account-details'),'hidden',funding||!(live||a.marginEnabled));
 const detail=qa('.account-details .account-row b');setMarkup(detail[0],fmtTrim(a.effective,4)+' <span class="currency">'+esc(a.currency)+'</span>');setMarkup(detail[1],fmtTrim(a.maintenance,4)+' <span class="currency">'+esc(a.currency)+'</span>');
}
function renderTicket(){
 if(!model||homeCovered()||$('tradeSidebar').inert||state.sidebar!=='trade')return;
 if(ticket().operation==='close'&&state.closeSizing==='percent'&&state.ratio==null)state.ratio=100;
 renderCloseChoices();renderSizing();
 const f=model.form,t=ticket(),close=t.operation==='close',p=selectedClose(),live=model.route==='BITGET',margin=live||model.account.marginEnabled;
 const symbol=t.symbol||'—';
 const label=$('ticketSymbol');
 if(label.textContent!==symbol)label.textContent=symbol;
 const data=displayed(),cost=data.ticketKey===ticketDisplayKey(t)?data.costs:f;
 const leverage=t.mode===f.mode?data.leverage||f:f;
 const leverageButton=$('leverageBtn'),mode=$('marginMode'),market=t.type==='market',price=$('priceInput');
 setText(leverageButton,t.mode==='crossed'&&leverage.leverageLong!=null?n(leverage.leverageLong,0)+'×':leverage.leverage??'—');setProperty(leverageButton,'disabled',!margin);setProperty(mode,'disabled',!margin);
 setProperty($('marginModeButton'),'disabled',!margin);setText(q('#marginModeButton>span'),modeName(mode.value));qa('[data-mode]').forEach(b=>setAttribute(b,'aria-checked',String(b.dataset.mode===mode.value)));
 setProperty($('openScope'),'hidden',close);setProperty($('closeSelection'),'hidden',!close);setProperty($('closeSizing'),'hidden',!close);setProperty($('sizeSide'),'hidden',close);
 if(market)setProperty(price,'value',data.ticker.last>0?String(data.ticker.last):'');
 setProperty(price,'disabled',market);$('priceField').classList.toggle('disabled',market);setProperty($('bboBtn'),'disabled',market);
 setProperty(q('.available'),'hidden',close);setText(q('.available>span'),close?'可平':'可用');
 const closeSym=p?.symbol||model.symbol,closeCoin=baseCoin(closeSym);
 setText(q('.available b'),close?fmtTrim(p?.available,4)+' '+closeCoin:fmtTrim(data.account.available,4)+' USDT');
 const qty=Number($('quantityInput').value),value=Number(price.value)*qty,notional=$('notional');setText(notional,value>0?fmtTrim(value,4)+' USDT':'—');
 setProperty(notional.closest('.cost-line'),'hidden',close);
 const selected=data.positions.filter(p=>p.symbol===model.symbol&&(!margin||p.mode===t.mode));
 const caption=$('estimateCaption');setText(caption,close?'可平数量（多 / 空）':margin?'开仓成本（多 / 空）':'开仓成本');
 setText($('longEstimate'),close?fmtTrim(selected.find(p=>p.side==='long')?.available,4):margin?fmtTrim(cost.costBuy,4):'—');
 setText($('shortEstimate'),close?fmtTrim(selected.find(p=>p.side==='short')?.available,4):margin?fmtTrim(cost.costSell,4):'—');setText($('estimateUnit'),close?' '+baseCoin(model.symbol):' USDT');
 setProperty(caption.closest('.cost-line'),'hidden',close);
 for(const [id,label,buy]of [['longAction',close?'卖出平多':'买入开多',!close],['shortAction',close?'买入平空':'卖出开空',close]]){
  const button=$(id),long=id==='longAction',limits=long?f.buyLimits:f.sellLimits,real=model.environment==='REAL';
  if(button.textContent!==label)button.replaceChildren(Object.assign(document.createElement('span'),{textContent:label}));
  setProperty(button,'className',buy?'buy':'sell');
  setProperty(button,'disabled',!f.enabled||(close?(!p||!(p.available>0)||qty<=0):(!limits?.known||qty<Number(limits.minimum)||qty<=0))||(real&&!(long?f.buyEnabled:f.sellEnabled)));
  setProperty(button,'hidden',close&&(long?p?.side==='short':!p||p.side!=='short'));
  if(real)setProperty(button,'title',(long?f.sideErrors?.long:f.sideErrors?.short)||'');
 }
 q('.trade-actions').classList.toggle('single',close);
}
function loadFavSymbols(){
 const norm=arr=>new Set(Array.isArray(arr)?arr.map(s=>String(s).trim().toUpperCase()).filter(Boolean):[]);
 // The native client stores the list in a file; WebEngine storage there is not durable.
 if(Array.isArray(globalThis.window?.DesktopFavoriteSymbols)){
  const fromDesktop=norm(window.DesktopFavoriteSymbols);
  if(fromDesktop.size)return fromDesktop;
 }
 try{const raw=localStorage.getItem('kstepFavoriteSymbols');return norm(raw?JSON.parse(raw):[]);}catch{return new Set();}
}
function saveFavSymbols(set){
 const list=[...set];
 window.DesktopFavoriteSymbols=list;
 try{localStorage.setItem('kstepFavoriteSymbols',JSON.stringify(list));}catch{}
 try{window.RemoteDesktop?.save_favorite_symbols?.(JSON.stringify(list));}catch{}
}
const favoriteSymbols=loadFavSymbols();
const symbolPickerState={tab:'all',sortKey:'turnover_24h',sortDir:'desc'};
const symbolRowCache=new Map();
const SYMBOL_SELECTION_TIMEOUT=12000;
let activeSymbolRow=null,pendingSymbolTimer=null;
function applyActiveSymbolRow(targetSym){
 const row=symbolRowCache.get(targetSym)?.tr||null;
 if(row===activeSymbolRow)return;
 activeSymbolRow?.classList.remove('active');
 row?.classList.add('active');
 activeSymbolRow=row;
}
function clearPendingSymbol(){
 clearTimeout(pendingSymbolTimer);
 pendingSymbolTimer=null;
 state.pendingSymbol=null;
 state.pendingSymbolAt=0;
}
function revertPendingSymbol(failedSym){
 if(!state.pendingSymbol||failedSym!==state.pendingSymbol)return;
 clearPendingSymbol();
 applyActiveSymbolRow(model?.symbol);
 syncChartViewSkeleton();
}
window.revertPendingSymbol=revertPendingSymbol;
function selectMarketSymbol(sym){
 if(!bridge||!sym||sym===(state.pendingSymbol||model?.symbol))return;
 clearTimeout(pendingSymbolTimer);
 state.pendingSymbol=sym;
 state.pendingSymbolAt=performance.now();
 applyActiveSymbolRow(sym);
 pendingSymbolTimer=setTimeout(()=>revertPendingSymbol(sym),SYMBOL_SELECTION_TIMEOUT);
 syncChartViewSkeleton();
 send('symbol',{symbol:sym});
}
const SYMBOL_OVERSCAN=10;
const SYMBOL_CACHE_MAX=120;
let symbolRowHeight=54,symbolRowHeightMeasured=false;
let symbolSortedRows=[];
let symbolFilteredRows=[];
let symbolWindowRange={start:-1,end:-1,symbols:[]};
let symbolTopSpacer=null,symbolBottomSpacer=null,symbolEmptyRow=null,symbolScrollRaf=null;
let symbolRefreshTimer=null;
function ensureSymbolSpacer(kind){
 const existing=kind==='top'?symbolTopSpacer:symbolBottomSpacer;
 if(existing)return existing;
 const tr=document.createElement('tr');
 tr.className='symbol-spacer';
 tr.setAttribute('aria-hidden','true');
 const td=document.createElement('td');
 td.colSpan=8;
 tr.appendChild(td);
 if(kind==='top')symbolTopSpacer=tr;
 else symbolBottomSpacer=tr;
 return tr;
}
function ensureSymbolEmptyRow(list){
 if(!symbolEmptyRow){
  symbolEmptyRow=document.createElement('tr');
  symbolEmptyRow.className='symbol-empty-row';
  symbolEmptyRow.hidden=true;
  const td=document.createElement('td');
  td.colSpan=8;
  symbolEmptyRow.appendChild(td);
 }
 if(symbolEmptyRow.parentNode!==list)list.appendChild(symbolEmptyRow);
 return symbolEmptyRow;
}
function updateSymbolRow(rec,r){
 const sym=rec.sym;
 rec.base=String(r.base||baseCoin(sym)).toUpperCase();
 const fav=favoriteSymbols.has(sym);
 if(rec.fav!==fav){
  rec.fav=fav;
  rec.favBtn.setAttribute('aria-pressed',String(fav));
  rec.favBtn.title=fav?'取消自选':'加入自选';
  rec.favBtn.textContent=fav?'★':'☆';
 }
 const lastHtml=fmtMarketPriceHtml(r.last,sym);
 if(rec.last!==lastHtml){rec.last=lastHtml;rec.lastTd.innerHTML=lastHtml;}
 const chg=r.change_percent==null||!Number.isFinite(Number(r.change_percent))?null:Number(r.change_percent)*100;
 const chgText=chg==null?'—':(chg>=0?'+':'')+chg.toFixed(2)+'%';
 const chgCls='symbol-chg '+(chg==null?'muted':chg>=0?'up':'down');
 if(rec.chg!==chgText){rec.chg=chgText;rec.chgTd.textContent=chgText;}
 if(rec.chgCls!==chgCls){rec.chgCls=chgCls;rec.chgTd.className=chgCls;}
 const highHtml=fmtMarketPriceHtml(r.high_24h,sym);
 if(rec.high!==highHtml){rec.high=highHtml;rec.highTd.innerHTML=highHtml;}
 const lowHtml=fmtMarketPriceHtml(r.low_24h,sym);
 if(rec.low!==lowHtml){rec.low=lowHtml;rec.lowTd.innerHTML=lowHtml;}
 const turnText=fmtCompact(r.turnover_24h);
 if(rec.turn!==turnText){rec.turn=turnText;rec.turnTd.textContent=turnText;}
 const sparkKey=(Array.isArray(r.sparkline)?r.sparkline.join(','):'')+'|'+(chg==null?'n':chg>=0?'u':'d');
 if(rec.spark!==sparkKey){rec.spark=sparkKey;rec.sparkTd.innerHTML=sparklineSvg(r.sparkline,chg);}
 if(rec.tr.hidden)rec.tr.hidden=false;
}
function mountSymbolWindow(force=false){
 const list=$('symbolList');
 if(!list||homeCovered())return;
 const total=symbolFilteredRows.length;
 const topSp=ensureSymbolSpacer('top'),botSp=ensureSymbolSpacer('bottom'),empty=ensureSymbolEmptyRow(list);
 if(total===0){
  const favOnly=symbolPickerState.tab==='fav';
  const msg=favOnly?'暂无自选合约，可点击交易对左侧 ★ 添加自选':'暂无匹配的已下载完整合约';
  if(empty.firstChild.textContent!==msg)empty.firstChild.textContent=msg;
  setProperty(empty,'hidden',false);
  setProperty(topSp,'hidden',true);setProperty(botSp,'hidden',true);
  if(list.children.length!==1||list.firstElementChild!==empty)list.replaceChildren(empty);
  symbolWindowRange={start:0,end:0,symbols:[]};
  return;
 }
 const wrap=q('.markets-table-wrap');
 const scrollTop=wrap?wrap.scrollTop:0;
 const viewH=wrap?.clientHeight||0;
 let start=0,end=Math.min(total,40);
 if(viewH>0){
  start=Math.max(0,Math.floor(scrollTop/symbolRowHeight)-SYMBOL_OVERSCAN);
  end=Math.min(total,Math.ceil((scrollTop+viewH)/symbolRowHeight)+SYMBOL_OVERSCAN);
 }
 const {start:mountedStart,end:mountedEnd,symbols}=symbolWindowRange;
 const topH=start*symbolRowHeight,botH=Math.max(0,(total-end)*symbolRowHeight);
 setProperty(empty,'hidden',true);
 setProperty(topSp,'hidden',topH<=0);setProperty(topSp.firstChild.style,'height',topH+'px');
 setProperty(botSp,'hidden',botH<=0);setProperty(botSp.firstChild.style,'height',botH+'px');
 if(!force&&start===mountedStart&&end===mountedEnd&&(symbolWindowRange.total>end||total===end)&&list.childElementCount>0&&
    symbols.every((sym,index)=>sym===String(symbolFilteredRows[start+index].symbol||''))){
  for(let i=start;i<end;i++){
   const r=symbolFilteredRows[i],sym=String(r.symbol||'');
   const rec=symbolRowCache.get(sym);
   if(rec)updateSymbolRow(rec,r);
  }
  return;
 }
 symbolWindowRange={start,end,total,symbols:[]};
 const frag=document.createDocumentFragment();
 if(!topSp.hidden)frag.appendChild(topSp);
 const mounted=new Set();
 for(let i=start;i<end;i++){
  const r=symbolFilteredRows[i],sym=String(r.symbol||'');
  symbolWindowRange.symbols.push(sym);
  if(!sym)continue;
  mounted.add(sym);
  let rec=symbolRowCache.get(sym);
  if(!rec){rec=createSymbolRow(sym);symbolRowCache.set(sym,rec);}
  updateSymbolRow(rec,r);
  frag.appendChild(rec.tr);
 }
 if(!botSp.hidden)frag.appendChild(botSp);
 frag.appendChild(empty);
 list.replaceChildren(frag);
 applyActiveSymbolRow(state.pendingSymbol||model?.symbol);
 if(symbolRowCache.size>SYMBOL_CACHE_MAX){
  for(const sym of symbolRowCache.keys()){
   if(!mounted.has(sym)){
    symbolRowCache.delete(sym);
    if(symbolRowCache.size<=SYMBOL_CACHE_MAX)break;
   }
  }
 }
}
function measureSymbolRowHeight(list){
 if(symbolRowHeightMeasured)return;
 const height=list.querySelector('.symbol-row')?.offsetHeight;
 if(height>=32){
  symbolRowHeightMeasured=true;
  if(Math.abs(height-symbolRowHeight)>=2){symbolRowHeight=height;mountSymbolWindow(true);}
 }
}
q('.markets-table-wrap')?.addEventListener('scroll',()=>{
 if(symbolScrollRaf!=null)return;
 symbolScrollRaf=requestAnimationFrame(()=>{symbolScrollRaf=null;if(!state.expanded&&!chartOnly)mountSymbolWindow(false);});
},{passive:true});
function createSymbolRow(sym){
 const tr=document.createElement('tr');
 tr.className='symbol-row';
 tr.dataset.record=sym;
 tr.dataset.symbol=sym;
 const tdPair=document.createElement('td');tdPair.className='symbol-cell-pair';
 const box=document.createElement('div');box.className='symbol-pair-box';
 const favBtn=document.createElement('button');favBtn.type='button';favBtn.className='symbol-fav';favBtn.dataset.favSymbol=sym;favBtn.setAttribute('aria-label','自选 '+sym);
 const coinEl=document.createElement('span');coinEl.className='symbol-coin';applyCoinVisual(coinEl,sym);
 const nameWrap=document.createElement('span');nameWrap.className='symbol-name-wrap';
 const strong=document.createElement('strong');strong.textContent=sym;
 const perp=document.createElement('span');perp.className='symbol-perp-tag';perp.textContent='永续';
 nameWrap.append(strong,perp);
 box.append(favBtn,coinEl,nameWrap);
 tdPair.appendChild(box);
 const lastTd=document.createElement('td');
 const chgTd=document.createElement('td');
 const highTd=document.createElement('td');
 const lowTd=document.createElement('td');
 const turnTd=document.createElement('td');
 const sparkTd=document.createElement('td');sparkTd.className='symbol-spark-cell';
 const actTd=document.createElement('td');actTd.className='symbol-actions-cell';
 const actBtn=document.createElement('button');actBtn.type='button';actBtn.className='symbol-act-kline';actBtn.dataset.symbolKline=sym;actBtn.textContent='展开 K 线';
 actTd.appendChild(actBtn);
 tr.append(tdPair,lastTd,chgTd,highTd,lowTd,turnTd,sparkTd,actTd);
 return {tr,sym,base:baseCoin(sym).toUpperCase(),favBtn,lastTd,chgTd,highTd,lowTd,turnTd,sparkTd,last:'',chg:'',chgCls:'',high:'',low:'',turn:'',spark:'',fav:null};
}
function applySymbolFilter(resetScroll=false,forceMount=true){
 const list=$('symbolList');
 if(!list)return;
 const query=($('symbolSearch')?.value||'').trim().toUpperCase();
 const favOnly=symbolPickerState.tab==='fav';
 symbolFilteredRows=symbolSortedRows.filter(r=>{
  const sym=String(r.symbol||'');
  if(!sym)return false;
  const base=String(r.base||baseCoin(sym)).toUpperCase();
  return (!favOnly||favoriteSymbols.has(sym))&&(!query||sym.includes(query)||base.includes(query));
 });
 if(resetScroll){const wrap=q('.markets-table-wrap');if(wrap)wrap.scrollTop=0;}
 mountSymbolWindow(forceMount);
 measureSymbolRowHeight(list);
}
function marketSymbolRows(){
 if(Array.isArray(model?.symbols))return model.symbols;
 const sym=model?.symbol;
 if(!sym)return [];
 const t=displayed()?.ticker||{};
 const chg=t.last!=null&&t.open>0?(t.last-t.open)/t.open:null;
 return [{symbol:sym,base:baseCoin(sym),last:t.last,change_percent:chg,high_24h:t.high,low_24h:t.low,turnover_24h:t.turnover,sparkline:Array.isArray(model?.mini)?model.mini:[]}];
}
function toggleFavoriteSymbol(sym){
 const clean=String(sym||'').toUpperCase();
 if(!clean)return;
 const nextFav=!favoriteSymbols.has(clean);
 if(nextFav)favoriteSymbols.add(clean);
 else favoriteSymbols.delete(clean);
 saveFavSymbols(favoriteSymbols);
 const rec=symbolRowCache.get(clean);
 if(rec){
  rec.fav=nextFav;
  rec.favBtn.setAttribute('aria-pressed',String(nextFav));
  rec.favBtn.title=nextFav?'取消自选':'加入自选';
  rec.favBtn.textContent=nextFav?'★':'☆';
 }
 const allRows=marketSymbolRows();
 const favCountEl=$('symbolFavCount');
 if(favCountEl)favCountEl.textContent=String(allRows.filter(r=>favoriteSymbols.has(r.symbol)).length);
 applySymbolFilter();
}
function sortSymbolRows(rows){
 const key=symbolPickerState.sortKey,dir=symbolPickerState.sortDir==='asc'?1:-1;
 return [...rows].sort((a,b)=>{
  const va=a?.[key],vb=b?.[key];
  const na=va!==null&&va!==undefined&&Number.isFinite(Number(va))?Number(va):null;
  const nb=vb!==null&&vb!==undefined&&Number.isFinite(Number(vb))?Number(vb):null;
  if(na===null&&nb===null)return String(a.symbol||'').localeCompare(String(b.symbol||''));
  if(na===null)return 1;
  if(nb===null)return -1;
  if(na!==nb)return (na-nb)*dir;
  const ta=Number(a?.turnover_24h||0),tb=Number(b?.turnover_24h||0);
  if(ta!==tb)return tb-ta;
  return String(a.symbol||'').localeCompare(String(b.symbol||''));
 });
}
let lastSymbolMenuRender=0;
function renderSymbolMenu(force=false){
 const list=$('symbolList'),view=$('marketsView');
 if(!list||!view||state.expanded||chartOnly||homeCovered())return;
 const nowMs=performance.now();
 const delay=250-(nowMs-lastSymbolMenuRender);
 if(!force&&delay>0){
  if(symbolRefreshTimer==null)symbolRefreshTimer=setTimeout(()=>{
   symbolRefreshTimer=null;markHome('symbols');
  },delay);
  return;
 }
 clearTimeout(symbolRefreshTimer);symbolRefreshTimer=null;
 lastSymbolMenuRender=nowMs;
 const allRows=marketSymbolRows();
 const allCountEl=$('symbolAllCount'),favCountEl=$('symbolFavCount');
 if(allCountEl)setText(allCountEl,allRows.length);
 if(favCountEl)setText(favCountEl,allRows.filter(r=>favoriteSymbols.has(r.symbol)).length);
 qa('[data-symbol-tab]').forEach(btn=>{
  const active=btn.dataset.symbolTab===symbolPickerState.tab;
  btn.classList.toggle('active',active);
  setAttribute(btn,'aria-selected',String(active));
 });
 qa('.symbol-table th.sortable').forEach(th=>{
  const arrow=th.querySelector('.sort-arrows');
  if(th.dataset.sort===symbolPickerState.sortKey){
   setProperty(th.dataset,'sortDir',symbolPickerState.sortDir);
   setAttribute(th,'aria-sort',symbolPickerState.sortDir==='asc'?'ascending':'descending');
   if(arrow)setText(arrow,symbolPickerState.sortDir==='asc'?'▲':'▼');
  }else{
   delete th.dataset.sortDir;
   th.removeAttribute('aria-sort');
   if(arrow)setText(arrow,'⇅');
  }
 });
 symbolSortedRows=sortSymbolRows(allRows);
 applySymbolFilter(false,force);
}
function renderMarket(){
 if(homeCovered())return;
 const overviewOpen=overviewVisible();
 const sym=model.symbol||'BTCUSDT',coin=baseCoin(sym);
 if(chartOnly){
  const title='KSTEP 刻阶 · '+sym+' · K 线';
  if(document.title!==title)document.title=title;
 }
 const badge=q('.pair-id .coin');
 if(badge)applyCoinVisual(badge,sym);
 const vLbl=$('volume24hLabel');if(vLbl&&vLbl.textContent!=='24h 成交量 '+coin)vLbl.textContent='24h 成交量 '+coin;
 const t=displayed().ticker,last=fmtPrice(t.last,sym);qa('.pair-id strong,.chart-only-title').forEach(e=>{if(e.matches('.chart-only-title'))setMarkup(e,esc(sym)+' <small>永续</small> <b class="num">'+last+'</b>');else if((e.dataset.motionRevealedText??e.textContent)!==sym){delete e.dataset.motionRevealedText;e.textContent=sym;}});
 setText(q('.last-price'),last);const delta=t.last&&t.open?t.last-t.open:null,pct=delta==null?null:delta/t.open*100;
 const change=q('.last-change');setText(change,delta==null?'—':(delta>0?'+':'')+fmtPrice(delta,sym)+' ('+(pct>0?'+':'')+n(pct)+'%)');setProperty(change,'className','last-change '+(delta>=0?'up':'down'));
 const metrics=qa('.quote-metric b');setText(metrics[0],fmtPrice(t.high,sym));setText(metrics[1],fmtPrice(t.low,sym));setText(metrics[2],fmtQty(t.volume,sym));setText($('turnover24h'),n(t.turnover));
 renderFunding(t,metrics[4]);
 if(overviewOpen){
  setText($('thumbPairLabel'),coin+' / USDT');
  const now=Date.now()/1000;
  qa('.thumb-caption span').forEach((e,i)=>setText(e,i===4?last:localTime(now-(24-i*6)*3600)));
 }
}
function renderFunding(t,target=qa('.quote-metric b')[4]){
 const seconds=t.next_funding_time?Math.max(0,Math.floor((t.next_funding_time-Date.now())/1000)):null;
 setText(target,(t.funding_rate==null?'—':(t.funding_rate>=0?'+':'')+n(t.funding_rate*100,4)+'%')+' / '+(seconds==null?'—':[Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(v=>String(v).padStart(2,'0')).join(':')));
}
const shortStrategySymbol=value=>String(value??'').replace(/^BITGET_USDT-FUTURES_/,'').replace(/\.GLOBAL$/,'');
function renderStrategies(){
 if(homeCovered()||$('tradeSidebar').inert)return;
 if(state.sidebar!=='strategy')return;
 const rows=model.strategies||[],select=$('runningStrategy');
 if(!rows.some(s=>s.name===state.strategy))state.strategy=rows[0]?.name||null;
 const options=rows.map(s=>[s.name,shortStrategySymbol(s.symbol)]),signature=JSON.stringify(options);
 if(select.dataset.names!==signature){
  select.innerHTML=options.map(([name,sym])=>`<option value="${esc(name)}">${esc(sym?`${name} · ${sym}`:name)}</option>`).join('');
  select.dataset.names=signature;
 }
 select.value=state.strategy||'';select.hidden=rows.length<2;
 const strategy=rows.find(s=>s.name===state.strategy);
 if(!strategy){setMarkup($('strategyDetails'),'<div class="bridge-empty">当前没有运行中的策略</div>');return;}
 const labels={inited:'已初始化',trading:'正在托管',pos:'策略持仓',health_status:'策略诊断',adapter_status:'策略诊断',last_reason:'最近决策',last_action:'最近动作',heartbeat_count:'实时 Tick 数量',live_bar_count:'完整实时 K 线',last_bar_time:'最后收盘 K 线',last_bar_close:'最后收盘价',signal_evaluations:'信号评估次数',entry_signal_count:'入场信号次数',exit_signal_count:'退出信号次数',order_count:'委托数量',trade_count:'成交数量',round_trips:'开平轮次',bound_gateway_name:'绑定账户',execution_blocked:'下单闭锁',restart_blocked:'重启闭锁',capital_source:'资金来源'};
 const display=value=>typeof value==='object'?JSON.stringify(value):typeof value==='boolean'?(value?'是':'否'):String(value??'—');
 const list=(values,names)=>Object.entries(values).map(([key,value])=>'<div class="strategy-row"><span title="'+esc(key)+'">'+esc(names[key]||key)+'</span><b>'+esc(display(value))+'</b></div>').join('');
 const parametersOpen=!!q('#strategyDetails .strategy-parameters[open]');setMarkup($('strategyDetails'),'<h3>'+esc(strategy.name)+'</h3><div class="strategy-status '+(strategy.blocked?'down':'up')+'">'+esc(strategy.state)+'</div><div class="strategy-row"><span>合约</span><b>'+esc(shortStrategySymbol(strategy.symbol)||'—')+'</b></div><div class="strategy-row"><span>账户</span><b>'+esc(strategy.route||'—')+'</b></div><div class="strategy-row"><span>策略模板</span><b>'+esc(strategy.className)+'</b></div><h4>运行详情</h4>'+list(strategy.variables,labels)+'<details class="strategy-parameters"><summary>策略参数</summary>'+list(strategy.parameters,strategy.parameterLabels||{})+'</details>');if(parametersOpen)q('#strategyDetails .strategy-parameters')?.setAttribute('open','');
}
function readLayoutPreference(key){
 try{return localStorage.getItem(key);}catch{return null;}
}
function saveLayoutPreference(key,value){
 try{localStorage.setItem(key,value);}catch{}
}
const layoutTransitions=new WeakMap();
function clearPanelMarkup(...elements){
 for(const element of elements){markupCache.delete(element);element.replaceChildren();}
}
function updatePanelVisibility(panel,layout,property,collapsed,animate,onHide){
 panel.inert=collapsed;
 if(!collapsed)panel.hidden=false;
 const transition=animate&&layout.getAnimations?.().find(animation=>animation.transitionProperty===property);
 layoutTransitions.set(panel,transition);
 const finish=()=>{
  if(layoutTransitions.get(panel)!==transition)return;
  panel.hidden=collapsed;
  if(collapsed)onHide();
  if(transition)scheduleCharts(false);
 };
 if(transition)transition.finished.then(finish,finish);else finish();
}
function setSidebarCollapsed(collapsed,persist=true){
 const workspace=$('tradeWorkspace'),sidebar=$('tradeSidebar'),toggle=$('sidebarToggle'),reopen=$('sidebarReopen');
 const moveFocus=collapsed?sidebar.contains(document.activeElement):document.activeElement===reopen;
 if(collapsed){cancelSizeSlider(true);pauseSidebarSlider();closeScopePopovers();}
 workspace.dataset.sidebarCollapsed=String(collapsed);
 reopen.hidden=!collapsed;
 [toggle,reopen].forEach(button=>button.setAttribute('aria-expanded',String(!collapsed)));
 if(moveFocus&&collapsed)reopen.focus({preventScroll:true});
 updatePanelVisibility(sidebar,workspace,'grid-template-columns',collapsed,persist,releaseSidebarGraphics);
 if(moveFocus&&!collapsed)toggle.focus({preventScroll:true});
 if(persist){
  if(!collapsed&&model){syncTicketInputs();renderAccount();renderTicket();renderStrategies();}
  sidebar.dispatchEvent(new Event('workbench:panel-visibility',{bubbles:true}));
  saveLayoutPreference('kstep.sidebarCollapsed',collapsed);scheduleCharts(false);
 }
}
function initWorkspaceLayout(){
 if(chartOnly){$('tradeSidebar').inert=$('bottomPanels').inert=true;return;}
 const workspace=$('tradeWorkspace'),panels=$('bottomPanels'),splitter=$('bottomSplitter'),toggle=$('bottomToggle');
 const heightProperty='--bottom-panel-height',heightKey='kstep.bottomPanelHeight',collapsedKey='kstep.bottomCollapsed';
 const savedHeight=Number(readLayoutPreference(heightKey));
 let resize=null,frame=null;
 const setHeight=height=>{
  if(height)workspace.style.setProperty(heightProperty,height);
  else workspace.style.removeProperty(heightProperty);
  scheduleCharts(false);
 };
 const setBottomCollapsed=(collapsed,persist=true)=>{
  if(collapsed&&panels.contains(document.activeElement))toggle.focus({preventScroll:true});
  const label=collapsed?'展开底部面板':'收起底部面板';
  workspace.dataset.bottomCollapsed=String(collapsed);
  updatePanelVisibility(panels,splitter.parentElement,'grid-template-rows',collapsed,persist,
   ()=>clearPanelMarkup($('positions'),$('bottomOrders'),$('emptyRecords'),$('historyRecords'),$('logRecords')));
  toggle.setAttribute('aria-expanded',String(!collapsed));
  toggle.setAttribute('aria-label',label);
  toggle.title=label;
  if(persist){
   if(!collapsed){renderTables();panels.dispatchEvent(new Event('workbench:panel-visibility',{bubbles:true}));}
   saveLayoutPreference(collapsedKey,collapsed);scheduleCharts(false);
  }
 };
 const toggleBottom=()=>{if(!resize)setBottomCollapsed(!panels.inert);};
 const finishResize=(event,cancelled=false)=>{
  if(resize?.pointerId!==event.pointerId)return;
  const {pointerId,startY,startHeight,previous,moved}=resize;
  resize=null;
  if(frame!==null){cancelAnimationFrame(frame);frame=null;}
  const delta=startY-event.clientY;
  if(cancelled)setHeight(previous);
  else if(moved||Math.abs(delta)>=4){
   const height=startHeight+delta;
   if(height<80){setHeight(previous);setBottomCollapsed(true);}
   else{
    setHeight(`${height}px`);
    const actualHeight=panels.offsetHeight;
    setHeight(`${actualHeight}px`);
    saveLayoutPreference(heightKey,actualHeight);
   }
  }
  // Apply the final dragged size while the grid transition is still disabled.
  splitter.getBoundingClientRect();
  delete workspace.dataset.bottomResizing;
  if(splitter.hasPointerCapture(pointerId))splitter.releasePointerCapture(pointerId);
 };
 setSidebarCollapsed(readLayoutPreference('kstep.sidebarCollapsed')==='true',false);
 if(Number.isFinite(savedHeight)&&savedHeight>0)workspace.style.setProperty(heightProperty,`${savedHeight}px`);
 setBottomCollapsed(readLayoutPreference(collapsedKey)==='true',false);
 workspace.dataset.layoutReady='';
 $('sidebarToggle').addEventListener('click',()=>setSidebarCollapsed(true));
 $('sidebarReopen').addEventListener('click',()=>setSidebarCollapsed(false));
 toggle.addEventListener('click',toggleBottom);
 splitter.addEventListener('dblclick',toggleBottom);
 splitter.addEventListener('pointerdown',event=>{
  if(resize||panels.inert||!event.isPrimary||event.button!==0)return;
  splitter.setPointerCapture(event.pointerId);
  resize={pointerId:event.pointerId,startY:event.clientY,startHeight:panels.offsetHeight,
   previous:workspace.style.getPropertyValue(heightProperty),moved:false,height:0};
  workspace.dataset.bottomResizing='';
  event.preventDefault();
 });
 splitter.addEventListener('pointermove',event=>{
  if(resize?.pointerId!==event.pointerId)return;
  const delta=resize.startY-event.clientY;
  if(!resize.moved&&Math.abs(delta)<4)return;
  resize.moved=true;
  resize.height=Math.max(0,resize.startHeight+delta);
  if(frame===null)frame=requestAnimationFrame(()=>{frame=null;setHeight(`${resize.height}px`);});
 });
 splitter.addEventListener('pointerup',event=>finishResize(event));
 splitter.addEventListener('pointercancel',event=>finishResize(event,true));
 splitter.addEventListener('lostpointercapture',event=>finishResize(event,true));
}
function selectSidebar(tab){
 const previous=state.sidebar;
 if(tab==='trade'&&!chartOnly&&$('tradeSidebar').inert)setSidebarCollapsed(false);
 if(tab!=='trade')cancelSizeSlider(true);
 state.sidebar=tab;
 qa('[data-sidebar]').forEach(b=>{b.classList.toggle('active',b.dataset.sidebar===tab);b.setAttribute('aria-selected',String(b.dataset.sidebar===tab));b.tabIndex=b.dataset.sidebar===tab?0:-1;});
 $('orderForm').hidden=tab!=='trade';$('strategyPanel').hidden=tab!=='strategy';
 if(model&&tab!==previous){
  if(tab==='trade'){syncTicketInputs();renderAccount();renderTicket();}
  else renderStrategies();
  document.dispatchEvent(new Event('workbench:controls-rendered'));
 }
}
const chartPeriods={1:'1m',5:'5m',15:'15m',60:'1h',240:'4h',1440:'1d'};
function updateChartData(period,rows,previousPeriod){
 if(previousPeriod!==period){finishChartDrag();state.end=null;state.hover=null;}
 if(Array.isArray(rows)){bars=rows;if(state.end!=null)state.end=Math.min(state.end,bars.length);}
 model.period=period;
}
function switchChartPeriod(period,rows){
 if(!model)return;
 updateChartData(period,rows,model.period);
 markHome('chart','period');
}
let ticketSyncTimer=null;
function syncTicketInputs(){
 if(homeCovered()||$('tradeSidebar').inert||state.sidebar!=='trade')return;
 clearTimeout(ticketSyncTimer);ticketSyncTimer=null;
 const delay=lastLocalInput?350-(performance.now()-lastLocalInput):0;
 if(delay>0){
  ticketSyncTimer=setTimeout(()=>{ticketSyncTimer=null;markHome('inputs','ticket');},delay);
  return;
 }
 const f=model.form;
 setProperty($('marginMode'),'value',String(f.mode??''));
 for(const [key,id]of [['price','priceInput'],['quantity','quantityInput']]){
  const input=$(id);
  if(document.activeElement!==input&&!(id==='priceInput'&&f.type==='market'))setProperty(input,'value',String(f[key]??''));
 }
 qa('[data-operation]').forEach(e=>e.classList.toggle('active',e.dataset.operation===f.operation));
 qa('[data-type]').forEach(e=>e.classList.toggle('active',e.dataset.type===f.type));
 if(f.type==='limit')state.limitPrice=f.price;
}
const homeDirty=new Set();
let homeFrame=null,resetBottom=false,resetTicket=false,clearTicketValues=false,forceSymbolRefresh=false;
function markHome(...panels){
 for(const panel of panels)homeDirty.add(panel);
 scheduleHome();
}
function scheduleHome(){
 if(!model||!homeDirty.size||homeFrame!=null||homeCovered()||marketViewTransition)return;
 homeFrame=requestAnimationFrame(()=>{
  homeFrame=null;
  if(!homeCovered()&&!marketViewTransition)paintHome();
 });
}
function paintHome(){
 const dirty=new Set(homeDirty);homeDirty.clear();
 if(dirty.has('theme'))setTheme(model.theme);
 if(dirty.has('chart')){
  if(chartFrame!=null){cancelAnimationFrame(chartFrame);chartFrame=null;}
  if(paintMini||dirty.has('mini'))renderMini();
  paintMini=false;
  renderCandle();
 }
 if(dirty.has('period'))qa('[data-period]').forEach(button=>button.classList.toggle('active',chartPeriods[button.dataset.period]===model.period));
 if(dirty.has('activeSymbol')){applyActiveSymbolRow(state.pendingSymbol||model.symbol);syncChartViewSkeleton();}
 if(dirty.has('symbols')){renderSymbolMenu(forceSymbolRefresh);forceSymbolRefresh=false;}
 if(resetBottom&&!$('bottomPanels').inert)clearPanelMarkup($('positions'),$('bottomOrders'),$('emptyRecords'),$('historyRecords'),$('logRecords'));
 if(resetTicket&&!$('tradeSidebar').inert)$('leverageEditor').hidden=true;
 if(clearTicketValues&&!$('tradeSidebar').inert){$('priceInput').value='';$('quantityInput').value='';}
 resetBottom=resetTicket=clearTicketValues=false;
 if(dirty.has('market'))renderMarket();
 else if(dirty.has('clock')&&displayed().ticker?.next_funding_time)renderFunding(displayed().ticker);
 if(dirty.has('clock')&&!dirty.has('chart')&&state.expanded)renderChartClock();
 if(dirty.has('book'))renderBook();
 if(dirty.has('account'))renderAccount();
 if(dirty.has('inputs'))syncTicketInputs();
 if(dirty.has('ticket'))renderTicket();
 if(dirty.has('tables'))renderTables();
 if(dirty.has('strategies'))renderStrategies();
 if(dirty.has('lock')||['account','ticket','tables','strategies'].some(panel=>dirty.has(panel)))
  document.dispatchEvent(new Event('workbench:controls-rendered'));
 if($('terminalSkeleton'))setProperty($('terminalSkeleton'),'hidden',true);
}
const sameValue=(a,b)=>a===b||JSON.stringify(a)===JSON.stringify(b);
function receive(input,connected=true){
 const next=typeof input==='string'?JSON.parse(input):input,previous=model;
 const previousPeriod=previous?.period,previousDisplay=displayed();
 const guardChanged=!!previous&&!sameValue(previous.guard,next.guard);
 const symbolChanged=previous?.symbol!==next.symbol;
 const contextChanged=!previous||guardChanged||symbolChanged;
 if(guardChanged){
  finishChartDrag();cancelSizeSlider();
  resetBottom=resetTicket=true;
  state.adjustId=null;state.closeId=null;state.closeInvalidated=false;state.backendCloseId=null;state.ratio=null;state.limitPrice=null;clearTimeout(inputTimer);
 }
 if(previous&&symbolChanged){
  finishChartDrag();cancelSizeSlider();clearTimeout(inputTimer);lastLocalInput=0;state.limitPrice=null;
  resetTicket=clearTicketValues=true;
  state.end=null;state.hover=null;state.ratio=null;state.closeId=null;state.closeInvalidated=false;bars=[];candlePlot=null;
 }
 display=acceptDisplay(next);model=next;
 const periodChanged=previousPeriod!==next.period;
 const barsChanged=contextChanged||periodChanged||previous?.bars!==next.bars;
 if(barsChanged)updateChartData(next.period,next.bars,previousPeriod);
 const pendingSymbol=state.pendingSymbol;
 // A tick for the already-confirmed symbol can arrive while switching back to it.
 if(state.pendingSymbol&&(performance.now()-state.pendingSymbolAt>=SYMBOL_SELECTION_TIMEOUT||
    (state.pendingSymbol===next.symbol&&!window.PaperRemote?.isSubscribingSymbol?.(next.symbol))))clearPendingSymbol();
 const closeChanged=next.form.closePosition!==state.backendCloseId;
 if(closeChanged){state.backendCloseId=next.form.closePosition;if(next.form.closePosition&&next.positions.some(p=>p.id===next.form.closePosition)&&next.form.closePosition!==state.closeId){state.closeId=next.form.closePosition;state.closeInvalidated=false;state.closeSizing='percent';state.ratio=100;}}
 const positionsChanged=contextChanged||previous.positions!==next.positions||previous.positionsKnown!==next.positionsKnown;
 if(positionsChanged&&next.positionsKnown!==false&&state.closeId&&
    !display.positions.some(p=>p.id===state.closeId&&p.qty>0&&['crossed','isolated'].includes(p.mode))){
  state.closeId=null;state.closeInvalidated=true;
 }
 const root=document.documentElement,connectionChanged=root.dataset.connected!==String(connected);
 setProperty(root.dataset,'connected',String(connected));
 const changed=(...keys)=>contextChanged||keys.some(key=>previous[key]!==next[key]);
 const tickerChanged=changed('ticker','market_source'),formatChanged=changed('instrument_specs');
 const accountChanged=changed('account','account_name','environment','route','accountGeneration','fundingAccount','manualTransfers');
 const formChanged=contextChanged||!sameValue(previous.form,next.form);
 if(tickerChanged||formatChanged)homeDirty.add('market');
 if(tickerChanged||formatChanged||changed('asks','bids','market_source')){
  bookDirty=true;
  if(state.expanded||chartOnly)homeDirty.add('book');
 }
 if(changed('symbols')||formatChanged||(!Array.isArray(next.symbols)&&(tickerChanged||changed('mini'))))homeDirty.add('symbols');
 if(tickerChanged&&(!previousDisplay||previousDisplay.ticker?.last!==display.ticker?.last)&&q('[data-type].active')?.dataset.type==='market')homeDirty.add('ticket');
 if(accountChanged||connectionChanged)homeDirty.add('account');
 if(formChanged)homeDirty.add('inputs');
 if(formChanged||positionsChanged||accountChanged||closeChanged||formatChanged||connectionChanged)homeDirty.add('ticket');
 if(positionsChanged||formatChanged||changed('orders','ordersKnown','route')||previous.account?.marginEnabled!==next.account?.marginEnabled||
    (state.tab==='fills'&&changed('fills','fillsKnown'))||(state.tab==='logs'&&changed('logs')))homeDirty.add('tables');
 if(changed('strategies','route'))homeDirty.add('strategies');
 if(symbolChanged||pendingSymbol!==state.pendingSymbol)homeDirty.add('activeSymbol');
 if(periodChanged||!previous)homeDirty.add('period');
 if(state.expanded&&(barsChanged||formatChanged||changed('marks')||tickerChanged||pendingSymbol!==state.pendingSymbol))homeDirty.add('chart');
 if(overviewVisible()&&changed('mini')){homeDirty.add('mini');homeDirty.add('chart');}
 if((state.expanded||display.ticker.next_funding_time)&&Math.floor(previous?.generated_at??0)!==Math.floor(next.generated_at??0))homeDirty.add('clock');
 if(changed('theme'))homeDirty.add('theme');
 if(connectionChanged)homeDirty.add('lock');
 scheduleHome();
}
function renderMini(){
 if(!overviewVisible())return;
 const svg=$('miniChart'),w=svg.clientWidth,h=svg.clientHeight,values=model?.mini||[];svg.setAttribute('viewBox','0 0 '+w+' '+h);if(values.length<2){svg.innerHTML='';return;}
 const lo=Math.min(...values),hi=Math.max(...values),x=i=>6+i/(values.length-1)*(w-12),y=v=>8+(hi-v)/(hi-lo||1)*(h-38),points=values.map((v,i)=>x(i)+','+y(v)).join(' ');
 const color=values.at(-1)>=values[0]?'var(--kstep-candle-up)':'var(--kstep-candle-down)';
 svg.innerHTML='<defs><linearGradient id="miniFade" x1="0" y1="0" x2="0" y2="1"><stop stop-color="'+color+'" stop-opacity=".12"/><stop offset="1" stop-color="'+color+'" stop-opacity="0"/></linearGradient></defs><path d="M'+x(0)+','+(h-21)+' L '+points.replaceAll(' ',' L ')+' L '+x(values.length-1)+','+(h-21)+' Z" fill="url(#miniFade)"/><path d="M0 '+(h-22)+'H'+w+'" stroke="var(--chart-grid)"/><polyline points="'+points+'" fill="none" stroke="'+color+'" stroke-width="1.7"/><circle cx="'+x(values.length-1)+'" cy="'+y(values.at(-1))+'" r="2.5" fill="'+color+'"/>';
}
let candlePlot=null,candleMarksRef,candleMarksSymbol,candleMarksFilter,candleMarks;
function computeChartIndicators(start,end,seconds,showMa,showEma,showBoll,showVol){
 const visible=end-start,ma=[],ema=[],mavol=[];
 let boll=null,min=Infinity,max=-Infinity,maxVol=0;
 const track=v=>{if(v>max)max=v;if(v<min)min=v;};
 if(showMa){
  indicatorConfig.ma.forEach((cfg,idx)=>{
   if(!cfg.enabled)return;
   const length=cfg.period,arr=new Array(visible).fill(null);
   let sum=0,run=0;
   for(let i=Math.max(0,start-length+1);i<end;i++){
    if(i>0&&bars[i].time-bars[i-1].time!==seconds){sum=0;run=0;}
    sum+=bars[i].close;
    if(++run>length)sum-=bars[i-length].close;
    if(i>=start&&run>=length){const v=sum/length;arr[i-start]=v;track(v);}
   }
   ma.push({period:length,width:cfg.width,stroke:indicatorStroke(cfg.color,MA_DEFAULT_COLORS[idx]||MA_DEFAULT_COLORS[0]),values:arr});
  });
 }
 if(showEma){
  indicatorConfig.ema.forEach((cfg,idx)=>{
   if(!cfg.enabled)return;
   const length=cfg.period,arr=new Array(visible).fill(null),alpha=2/(length+1);
   const scanStart=Math.max(0,start-Math.max(length*3,EMA_WARMUP));
   let sum=0,run=0,value=null;
   for(let i=scanStart;i<end;i++){
    if(i>scanStart&&bars[i].time-bars[i-1].time!==seconds){sum=0;run=0;value=null;}
    const c=bars[i].close;
    run++;
    if(run<length)sum+=c;
    else if(run===length){sum+=c;value=sum/length;}
    else value=alpha*c+(1-alpha)*value;
    if(i>=start&&value!=null){arr[i-start]=value;track(value);}
   }
   ema.push({period:length,width:cfg.width,stroke:indicatorStroke(cfg.color,EMA_DEFAULT_COLORS[idx]||EMA_DEFAULT_COLORS[0]),values:arr});
  });
 }
 if(showBoll){
  const bc=indicatorConfig.boll,length=bc.period,mult=bc.mult;
  const up=new Array(visible).fill(null),mb=new Array(visible).fill(null),dn=new Array(visible).fill(null);
  let sum=0,run=0;
  for(let i=Math.max(0,start-length+1);i<end;i++){
   if(i>0&&bars[i].time-bars[i-1].time!==seconds){sum=0;run=0;}
   sum+=bars[i].close;
   if(++run>length)sum-=bars[i-length].close;
   if(i>=start&&run>=length){
    const mean=sum/length;
    let sq=0;
    for(let j=i-length+1;j<=i;j++){const d=bars[j].close-mean;sq+=d*d;}
    const sd=Math.sqrt(sq/length),u=mean+mult*sd,l=mean-mult*sd,k=i-start;
    mb[k]=mean;up[k]=u;dn[k]=l;
    if(bc.up.enabled||bc.fill)track(u);
    if(bc.dn.enabled||bc.fill)track(l);
    if(bc.mb.enabled)track(mean);
   }
  }
  boll={
   period:length,mult,fill:bc.fill,
   up:{enabled:bc.up.enabled,width:bc.up.width,stroke:indicatorStroke(bc.up.color,BOLL_DEFAULT_COLORS.up),values:up},
   mb:{enabled:bc.mb.enabled,width:bc.mb.width,stroke:indicatorStroke(bc.mb.color,BOLL_DEFAULT_COLORS.mb),values:mb},
   dn:{enabled:bc.dn.enabled,width:bc.dn.width,stroke:indicatorStroke(bc.dn.color,BOLL_DEFAULT_COLORS.dn),values:dn},
  };
 }
 if(showVol){
  indicatorConfig.vol.lines.forEach((cfg,idx)=>{
   if(!cfg.enabled)return;
   const length=cfg.period,arr=new Array(visible).fill(null);
   let sum=0,run=0;
   for(let i=Math.max(0,start-length+1);i<end;i++){
    if(i>0&&bars[i].time-bars[i-1].time!==seconds){sum=0;run=0;}
    sum+=bars[i].volume||0;
    if(++run>length)sum-=bars[i-length].volume||0;
    if(i>=start&&run>=length){const v=sum/length;arr[i-start]=v;if(v>maxVol)maxVol=v;}
   }
   mavol.push({id:cfg.id,period:length,width:cfg.width,stroke:indicatorStroke(cfg.color,MAVOL_DEFAULT_COLORS[idx]||MAVOL_DEFAULT_COLORS[0]),values:arr});
  });
 }
 return {ma,ema,boll,mavol,min,max,maxVol};
}
function seriesPath(values,candles,seconds,x,y,pixel){
 let path='',drawing=false;
 for(let i=0;i<values.length;i++){
  const v=values[i];
  if(v==null||(i>0&&candles[i].time-candles[i-1].time!==seconds)){drawing=false;if(v==null)continue;}
  path+=(drawing?'L':'M')+pixel(x(i))+' '+pixel(y(v));
  drawing=true;
 }
 return path;
}
function bandFillPath(up,dn,candles,seconds,x,y,pixel){
 let path='',segStart=-1;
 const flush=segEnd=>{
  if(segEnd-segStart<2)return;
  path+='M'+pixel(x(segStart))+' '+pixel(y(up[segStart]));
  for(let i=segStart+1;i<segEnd;i++)path+='L'+pixel(x(i))+' '+pixel(y(up[i]));
  for(let i=segEnd-1;i>=segStart;i--)path+='L'+pixel(x(i))+' '+pixel(y(dn[i]));
  path+='Z';
 };
 for(let i=0;i<up.length;i++){
  const valid=up[i]!=null&&dn[i]!=null;
  const gap=i>0&&candles[i].time-candles[i-1].time!==seconds;
  if(!valid||gap){if(segStart>=0){flush(i);segStart=-1;}if(valid)segStart=i;}
  else if(segStart<0)segStart=i;
 }
 if(segStart>=0)flush(up.length);
 return path;
}
function renderCandlePlot(w,h,start,end,period,marks,averages,ema,boll,volume,follow,sym,indVer,last){
 const candles=bars.slice(start,end),activeSym=sym||model?.symbol||'BTCUSDT';
 if(!candles.length)return {candles,markup:'<text x="'+w/2+'" y="'+h/2+'" text-anchor="middle" fill="var(--muted)" font-size="12">等待 K 线数据</text>'};
 const seconds=({'1m':60,'5m':300,'15m':900,'30m':1800,'1h':3600,'4h':14400,'1d':86400})[period]||900;
 const indicators=computeChartIndicators(start,end,seconds,averages,ema,boll,volume);
 const legendRows=(averages&&indicators.ma.length?1:0)+(ema&&indicators.ema.length?1:0)+(boll&&indicators.boll?1:0);
 const axis=65,left=11,right=w-axis,top=12+legendRows*13,volH=volume?Math.max(58,h*.23):0,bottom=h-22-volH,priceH=Math.max(24,bottom-top);
 let hi=follow&&last>0?last:-Infinity,lo=follow&&last>0?last:Infinity,maxVolume=Math.max(1,indicators.maxVol||0);
 for(const candle of candles){hi=Math.max(hi,candle.high);lo=Math.min(lo,candle.low);maxVolume=Math.max(maxVolume,candle.volume);}
 if(Number.isFinite(indicators.max))hi=Math.max(hi,indicators.max);
 if(Number.isFinite(indicators.min))lo=Math.min(lo,indicators.min);
 const pad=(hi-lo||Math.abs(hi)*.001||1)*.08;hi+=pad;lo-=pad;
 const barW=(right-left)/candles.length,x=i=>left+(i+.5)*barW,y=p=>top+(hi-p)/(hi-lo)*priceH;
 const volTop=bottom+30,volRange=Math.max(12,(h-23)-volTop),yv=v=>h-23-v/maxVolume*volRange;
 let out='';
 for(let i=0;i<5;i++){const v=hi-(hi-lo)*i/4;out+='<path d="M'+left+' '+y(v)+'H'+right+'" stroke="var(--chart-grid)" stroke-width=".7"/><text x="'+(right+8)+'" y="'+(y(v)+3)+'" font-size="10" fill="var(--axis-text)">'+fmtPrice(v,activeSym)+'</text>';}
 for(const tick of calendarTicks(candles,period,right-left)){const xx=x(tick.index);out+='<path d="M'+xx+' '+top+'V'+(h-22)+'" stroke="var(--chart-grid)" stroke-width=".7"/><text data-axis-label="'+tick.kind+'" x="'+Math.max(40,Math.min(right-35,xx))+'" y="'+(h-7)+'" text-anchor="middle" font-size="9" fill="var(--axis-text)">'+tick.label+'</text>';}
 out+='<path d="M'+right+' 0V'+h+'" stroke="var(--chart-grid)"/>';
 if(volume)out+='<path d="M'+left+' '+(bottom+12)+'H'+right+'" stroke="var(--chart-grid)"/>';
 const pixel=value=>Math.round(value*10)/10;
 if(boll&&indicators.boll?.fill){
  const fill=bandFillPath(indicators.boll.up.values,indicators.boll.dn.values,candles,seconds,x,y,pixel);
  if(fill)out+='<path data-indicator="boll-fill" d="'+fill+'" fill="var(--kstep-boll-fill)" stroke="none"/>';
 }
 const colors=['var(--kstep-candle-down)','var(--kstep-candle-up)'],wicks=['',''],bodies=['',''],volumes=['',''];
 const rectPath=(px,py,width,height)=>'M'+pixel(px)+' '+pixel(py)+'h'+width+'v'+pixel(height)+'h-'+width+'Z';
 const bodyWidth=pixel(Math.max(.8,barW*.64)),volumeWidth=pixel(Math.max(.7,barW*.64));
 for(let i=0;i<candles.length;i++){
  const c=candles[i],color=Number(c.close>=c.open),px=x(i),bodyX=px-barW*.32,open=y(c.open),close=y(c.close);
  wicks[color]+='M'+pixel(px)+' '+pixel(y(c.high))+'V'+pixel(y(c.low));
  bodies[color]+=rectPath(bodyX,Math.min(open,close),bodyWidth,Math.max(1,Math.abs(open-close)));
  if(volume&&c.volume>0){const height=Math.max(1,c.volume/maxVolume*volRange);volumes[color]+=rectPath(bodyX,h-23-height,volumeWidth,height);}
 }
 const volStyles=[indicatorConfig.vol.shortStyle,indicatorConfig.vol.longStyle];
 for(let i=0;i<colors.length;i++){
  out+='<path d="'+wicks[i]+'" stroke="'+colors[i]+'" stroke-width=".8"/><path d="'+bodies[i]+'" fill="'+colors[i]+'"/>';
  if(volume){
   if(volStyles[i]==='hollow')out+='<path data-vol-bar="'+(i?'long':'short')+'" data-vol-style="hollow" d="'+volumes[i]+'" fill="none" stroke="'+colors[i]+'" stroke-width="1" opacity=".85"/>';
   else out+='<path data-vol-bar="'+(i?'long':'short')+'" data-vol-style="solid" d="'+volumes[i]+'" fill="'+colors[i]+'" opacity=".35"/>';
  }
 }
 if(volume&&indicators.mavol.length){
  indicators.mavol.forEach((line,idx)=>{
   const path=seriesPath(line.values,candles,seconds,x,yv,pixel);
   if(path)out+='<path data-indicator="mavol-'+idx+'" d="'+path+'" fill="none" stroke="'+line.stroke+'" stroke-width="'+line.width+'" opacity=".9"/>';
  });
 }
 if(boll&&indicators.boll){
  for(const band of ['up','mb','dn']){
   const b=indicators.boll[band];
   if(!b.enabled)continue;
   const path=seriesPath(b.values,candles,seconds,x,y,pixel);
   if(path)out+='<path data-indicator="boll-'+band+'" d="'+path+'" fill="none" stroke="'+b.stroke+'" stroke-width="'+b.width+'" opacity=".9"/>';
  }
 }
 if(averages)for(const line of indicators.ma){
  const path=seriesPath(line.values,candles,seconds,x,y,pixel);
  if(path)out+='<path data-indicator="ma-'+line.period+'" d="'+path+'" fill="none" stroke="'+line.stroke+'" stroke-width="'+line.width+'" opacity=".88"/>';
 }
 if(ema)for(const line of indicators.ema){
  const path=seriesPath(line.values,candles,seconds,x,y,pixel);
  if(path)out+='<path data-indicator="ema-'+line.period+'" d="'+path+'" fill="none" stroke="'+line.stroke+'" stroke-width="'+line.width+'" opacity=".9"/>';
 }
 for(const mark of marks){
  if(mark.time<candles[0].time||mark.time>=candles.at(-1).time+seconds)continue;
  let lo=0,hi=candles.length;
  while(lo<hi){const mid=(lo+hi)>>>1;if(candles[mid].time<=mark.time)lo=mid+1;else hi=mid;}
  const i=lo-1,c=candles[i];if(!c||mark.time>=c.time+seconds)continue;
  const yy=mark.buy?y(c.low)+11:y(c.high)-11;out+='<path d="M'+(x(i)-3)+' '+(yy+(mark.buy?3:-3))+'L'+(x(i)+3)+' '+(yy+(mark.buy?3:-3))+'L'+x(i)+' '+(yy+(mark.buy?-3:3))+'Z" fill="'+(mark.buy?'var(--kstep-up)':'var(--kstep-down)')+'"><title>'+esc(mark.strategy+' · '+mark.route+' · '+fmtPrice(mark.price,activeSym))+'</title></path>';
 }
 return {candles,indicators,markup:out,axis,left,right,top,bottom,priceH,hi,lo,barW,x,y};
}
function renderCandle(candleChange){
 if(!state.expanded||homeCovered())return;
 const svg=$('candleChart'),w=svg.clientWidth,h=svg.clientHeight;if(!w||h<70)return;
 const end=state.end??bars.length,start=Math.max(0,end-state.count),period=model?.period||'15m',sym=model?.symbol||'BTCUSDT';
 const marks=displayed()?.marks,last=model?.ticker.last,follow=state.end==null;
 if(marks!==candleMarksRef||sym!==candleMarksSymbol||state.markFilter!==candleMarksFilter){
  candleMarks=filterMarks(marks,sym,state.markFilter);candleMarksRef=marks;candleMarksSymbol=sym;candleMarksFilter=state.markFilter;
 }
 const inputs=[w,h,start,end,period,candleMarks,state.ma,state.ema,state.boll,state.volume,follow,sym,indicatorVersion];
 if(candlePlot?.svg!==svg){
  const group=()=>document.createElementNS('http://www.w3.org/2000/svg','g');
  const plot=group(),cursor=group(),livePrice=group();
  svg.replaceChildren(plot,cursor,livePrice);
  cursor.setAttribute('pointer-events','none');candlePlot={svg,plot,cursor,livePrice};
 }
 const previous=candlePlot.geometry;
 const rebuild=!previous||candlePlot.bars!==bars||inputs.some((value,i)=>value!==candlePlot.inputs[i])||
  (follow&&last>0&&(last<previous.lo||last>previous.hi));
 if(rebuild){
  const geometry=renderCandlePlot(...inputs,last);
  svg.setAttribute('viewBox','0 0 '+w+' '+h);setMarkup(candlePlot.plot,geometry.markup);
  if(Number.isFinite(geometry.bottom))q('.chart-canvas')?.style?.setProperty('--kline-bottom',(state.volume?geometry.bottom+8:geometry.bottom-4)+'px');
  Object.assign(candlePlot,{bars,inputs,geometry});
 }
 const {candles,indicators,axis,left,right,top,bottom,priceH,hi,lo,barW,x,y}=candlePlot.geometry;
 const awayFromLatest=state.end!=null&&state.end<bars.length;
 const latest=last??bars.at(-1)?.close,cy=y?.(latest);
 if(rebuild||latest!==candlePlot.latest||awayFromLatest!==candlePlot.awayFromLatest){
  let lp='';
  if(Number.isFinite(cy)){
   const inRange=cy>=top&&cy<=bottom;
   if(inRange)lp+='<path pointer-events="none" d="M'+left+' '+cy+'H'+right+'" stroke="var(--kstep-primary)" stroke-width=".7" stroke-dasharray="1.5 2"/>';
   if(inRange||awayFromLatest){
    const py=inRange?cy:Math.max(top+10,Math.min(bottom-10,cy));
    if(awayFromLatest){
     const pw=axis+14,px=right-14;
     lp+='<g data-latest-jump="true" role="button" aria-label="回到最新 K 线"><title>回到最新 K 线</title>'
      +'<rect x="'+px+'" y="'+(py-10)+'" width="'+pw+'" height="20" rx="2" fill="var(--kstep-primary)"/>'
      +'<text x="'+(px+(pw-12)/2)+'" y="'+(py+3.5)+'" text-anchor="middle" font-size="10" fill="var(--kstep-primary-ink)">'+fmtPrice(latest,sym)+'</text>'
      +'<path d="M'+(px+pw-10)+' '+(py-3)+'l3.2 3-3.2 3" fill="none" stroke="var(--kstep-primary-ink)" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></g>';
    }else{
     lp+='<g pointer-events="none"><rect x="'+right+'" y="'+(py-10)+'" width="'+axis+'" height="20" rx="2" fill="var(--kstep-primary)"/>'
      +'<text x="'+(right+axis/2)+'" y="'+(py+3.5)+'" text-anchor="middle" font-size="10" fill="var(--kstep-primary-ink)">'+fmtPrice(latest,sym)+'</text></g>';
    }
   }
  }
  setMarkup(candlePlot.livePrice,lp);
  candlePlot.latest=latest;candlePlot.awayFromLatest=awayFromLatest;
 }
 const row=q('.ohlc');
 if(!candles.length){
  setMarkup(candlePlot.cursor,'');
  setMarkup(row,esc(sym)+' 永续 · <span id="periodText">'+esc(period)+'</span>　—');
  syncChartViewSkeleton();
  return;
 }
 let out='';
 const hover=state.hover==null||state.hover.x<left||state.hover.x>right?null:Math.min(candles.length-1,Math.max(0,Math.floor((state.hover.x-left)/barW)));
 if(hover!=null){
  out+='<path d="M'+x(hover)+' '+top+'V'+(h-22)+'" stroke="var(--muted)" stroke-dasharray="3 3"/>';
  const hy=state.hover.y;
  if(hy>=top&&hy<=bottom){
   const value=hi-(hy-top)/priceH*(hi-lo);let badge=hy;
   if(Math.abs(badge-cy)<24)badge=badge-24>=top?badge-24:badge+24;
   out+='<path data-cursor-line="price" d="M'+left+' '+hy+'H'+right+'" stroke="var(--muted)" stroke-dasharray="3 3"/><rect x="'+right+'" y="'+(badge-10)+'" width="'+axis+'" height="20" rx="2" fill="var(--cursor-bg)"/><text data-cursor-price="'+value+'" x="'+(right+axis/2)+'" y="'+(badge+3.5)+'" text-anchor="middle" font-size="10" fill="var(--cursor-ink)">'+fmtPrice(value,sym)+'</text>';
  }
  const bw=Math.min(190,w-8),bx=Math.max(4,Math.min(w-bw-4,x(hover)-bw/2)),stamp='周'+'日一二三四五六'[dateParts(candles[hover].time).weekday]+' '+formatStamp(candles[hover].time);
  out+='<rect x="'+bx+'" y="'+(h-22)+'" width="'+bw+'" height="22" rx="2" fill="var(--cursor-bg)"/><text data-cursor-time="'+candles[hover].time+'" x="'+(bx+bw/2)+'" y="'+(h-7)+'" text-anchor="middle" font-size="10" fill="var(--cursor-ink)">'+stamp+'</text>';
 }
 const activeIndex=hover??candles.length-1,c=candles[activeIndex];
 if(indicators){
  let legendY=13;
  const fmtInd=v=>v==null?'—':fmtPrice(v,sym);
  if(state.ma&&indicators.ma.length){
   out+='<text data-indicator-legend="ma" x="'+(left+4)+'" y="'+legendY+'" font-size="9.5" font-family="var(--kstep-numeric-font)">'
    +indicators.ma.map((line,idx)=>'<tspan'+(idx?' dx="10"':'')+' fill="'+line.stroke+'">MA'+line.period+':'+fmtInd(line.values[activeIndex])+'</tspan>').join('')+'</text>';
   legendY+=13;
  }
  if(state.ema&&indicators.ema.length){
   out+='<text data-indicator-legend="ema" x="'+(left+4)+'" y="'+legendY+'" font-size="9.5" font-family="var(--kstep-numeric-font)">'
    +indicators.ema.map((line,idx)=>'<tspan'+(idx?' dx="10"':'')+' fill="'+line.stroke+'">EMA'+line.period+':'+fmtInd(line.values[activeIndex])+'</tspan>').join('')+'</text>';
   legendY+=13;
  }
  if(state.boll&&indicators.boll){
   const b=indicators.boll;
   out+='<text data-indicator-legend="boll" x="'+(left+4)+'" y="'+legendY+'" font-size="9.5" font-family="var(--kstep-numeric-font)">'
    +'<tspan fill="'+b.mb.stroke+'">BOLL('+b.period+','+b.mult+')</tspan>'
    +(b.mb.enabled?'<tspan dx="8" fill="'+b.mb.stroke+'">MB:'+fmtInd(b.mb.values[activeIndex])+'</tspan>':'')
    +(b.up.enabled?'<tspan dx="10" fill="'+b.up.stroke+'">UP:'+fmtInd(b.up.values[activeIndex])+'</tspan>':'')
    +(b.dn.enabled?'<tspan dx="10" fill="'+b.dn.stroke+'">DN:'+fmtInd(b.dn.values[activeIndex])+'</tspan>':'')+'</text>';
  }
 }
 if(state.volume){
  const mavolSpans=(indicators?.mavol||[]).map(line=>'<tspan dx="10" fill="'+line.stroke+'">MAVOL('+line.period+'):'+(line.values[activeIndex]==null?'—':fmtQty(line.values[activeIndex],sym))+'</tspan>').join('');
  out+='<text x="'+(left+2)+'" y="'+(bottom+25)+'" font-size="9.5" font-family="var(--kstep-numeric-font)">'
   +'<tspan fill="var(--axis-text)">VOL('+esc(baseCoin(sym))+')</tspan>'
   +'<tspan dx="8" data-chart-volume="'+c.volume+'" fill="'+(c.close>=c.open?'var(--kstep-up)':'var(--kstep-down)')+'">'+fmtQty(c.volume,sym)+'</tspan>'
   +mavolSpans+'</text>';
 }
 const change=candleChange?.(c),sign=change?.difference>0?'+':'';
 const changeMarkup=change?'<span data-candle-change="'+c.time+'" data-difference="'+change.difference+'" data-percent="'+change.percent+'" class="'+(change.difference>=0?'up':'down')+'" title="相对本根K线开盘价">　'+sign+fmtPrice(change.difference,sym)+' ('+sign+n(change.percent,2)+'%)</span>':'';
 setMarkup(row,'<b>'+esc(sym)+' 永续 · <span id="periodText">'+esc(period)+'</span></b>'+localTime(c.time)+'　开 '+fmtPrice(c.open,sym)+'　高 '+fmtPrice(c.high,sym)+'　低 '+fmtPrice(c.low,sym)+'　收 <span class="'+(c.close>=c.open?'up':'down')+'">'+fmtPrice(c.close,sym)+'</span>'+changeMarkup);
 setMarkup(candlePlot.cursor,out);
 renderChartClock();
 syncChartViewSkeleton();
}
function renderChartClock(){
 const clockEl=$('chartClock')||q('.chart-footer>span:last-child');
 if(clockEl)setText(clockEl,marketClock.format()+' UTC+8');
}
function finishChartDrag(event){
 if(!drag||event?.pointerId!=null&&event.pointerId!==drag.pointerId)return;
 const pointerId=drag.pointerId;drag=null;canvas.classList.remove('dragging');
 if(canvas.hasPointerCapture?.(pointerId))canvas.releasePointerCapture(pointerId);
 if(event?.type!=='pointerup')state.hover=null;
 scheduleCharts(false);
}
function closeScopePopovers(restoreFocus=false){
 const active=document.activeElement;
 if(restoreFocus&&active?.closest('#modeMenu'))$('marginModeButton').focus({preventScroll:true});
 else if(restoreFocus&&active?.closest('#leverageEditor'))$('leverageBtn').focus({preventScroll:true});
 $('modeMenu').hidden=true;$('leverageEditor').hidden=true;$('marginModeButton').setAttribute('aria-expanded','false');
}
$('orderForm').addEventListener('submit',e=>e.preventDefault());
sizeScale.addEventListener('pointerenter',()=>{sizeHovered=true;paintSizeSlider();});
sizeScale.addEventListener('pointerleave',()=>{sizeHovered=false;paintSizeSlider();});
sizeRange.addEventListener('focus',()=>pulseSizeSlider(600));
new ResizeObserver(([entry])=>{sizeWidth=entry.contentRect.width;paintSizeSlider();}).observe(sizeScale);
new IntersectionObserver(([entry])=>{sizeVisible=entry.isIntersecting;paintSizeSlider();}).observe(sizeScale);
window.addEventListener('resize',()=>{symbolRowHeightMeasured=false;});
window.addEventListener('remote-desktop-ready',()=>{if(favoriteSymbols.size)saveFavSymbols(favoriteSymbols);});
let pressedButton=null,pressedPointer=null;
function releaseButton(event){if(event?.pointerId!=null&&event.pointerId!==pressedPointer)return;pressedButton?.removeAttribute('data-pointer-press');pressedButton=null;pressedPointer=null;}
document.addEventListener('pointerdown',event=>{
 if(event.button!==0||event.isPrimary===false)return;
 document.documentElement.dataset.input='pointer';releaseButton();
 const button=event.target.closest('button');
 if(button&&!button.disabled&&button.getAttribute('aria-disabled')!=='true'){pressedButton=button;pressedPointer=event.pointerId;button.setAttribute('data-pointer-press','');}
},true);
document.addEventListener('pointerup',releaseButton,true);document.addEventListener('pointercancel',releaseButton,true);
document.addEventListener('keydown',event=>{releaseButton();if(['Tab','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(event.key))document.documentElement.dataset.input='keyboard';},true);
document.addEventListener('keydown',event=>{
 if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
 const tab=event.target.closest('button[role=tab]'),list=tab?.closest('[role=tablist]');if(!list)return;
 const tabs=[...list.querySelectorAll('button[role=tab]')].filter(button=>!button.disabled&&!button.hidden);
 if(!tabs.length)return;
 event.preventDefault();const index=tabs.indexOf(tab);
 const target=event.key==='Home'?tabs[0]:event.key==='End'?tabs.at(-1):tabs[(index+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length];
 target.focus({preventScroll:true});target.click();
});
window.addEventListener('blur',()=>{releaseButton();finishChartDrag();cancelSizeSlider(true);$('sizeScale').classList.remove('dragging');document.documentElement.dataset.input='pointer';if(document.activeElement?.matches?.('button,a,summary'))document.activeElement.blur();});
$('toast').addEventListener('pointerenter',()=>{toastHovered=true;pauseToast();});
$('toast').addEventListener('pointerleave',()=>{toastHovered=false;resumeToast();});
$('toast').addEventListener('focusin',pauseToast);$('toast').addEventListener('focusout',()=>queueMicrotask(resumeToast));
document.addEventListener('visibilitychange',()=>{if(document.hidden){pauseToast();releaseButton();finishChartDrag();cancelSizeSlider(true);}else resumeToast();paintSizeSlider();});
document.addEventListener('workbench:page-opened',pauseSidebarSlider);
document.addEventListener('close',event=>{
 if(!['workbenchDialog','remoteManager'].includes(event.target.id)||homeCovered()||!model)return;
 forceSymbolRefresh=true;
 markHome('lock');
 if(state.expanded||overviewVisible())markHome('chart');
 if(symbolRefreshTimer!=null)markHome('symbols');
 paintSizeSlider();
},true);
$('viewToggle').addEventListener('click',toggleView);
$('themeToggle').addEventListener('click',()=>send('theme',{theme:state.theme==='dark'?'light':'dark'}));
$('marginMode').addEventListener('change',()=>{$('leverageEditor').hidden=true;state.adjustId=null;changed();});
$('marginModeButton').addEventListener('click',()=>{const open=$('modeMenu').hidden;$('modeMenu').hidden=!open;$('marginModeButton').setAttribute('aria-expanded',String(open));$('leverageEditor').hidden=true;if(open)q('#modeMenu [aria-checked=true]')?.focus();});
qa('[data-mode]').forEach(b=>b.addEventListener('click',()=>{$('marginMode').value=b.dataset.mode;$('modeMenu').hidden=true;$('marginModeButton').setAttribute('aria-expanded','false');$('marginMode').dispatchEvent(new Event('change',{bubbles:true}));$('marginModeButton').focus();}));
qa('[data-operation]').forEach(b=>b.addEventListener('click',()=>{cancelSizeSlider();qa('[data-operation]').forEach(x=>x.classList.toggle('active',x===b));state.ratio=b.dataset.operation==='close'?100:null;state.closeSizing='percent';if(b.dataset.operation==='close'){const p=selectedClose();if(p&&model?.symbol&&p.symbol!==model.symbol){state.closeId=null;state.closeInvalidated=false;}}else state.closeInvalidated=false;$('leverageEditor').hidden=true;changed();}));
qa('[data-type]').forEach(b=>b.addEventListener('click',()=>{const previous=ticket().type;if(previous==='limit')state.limitPrice=$('priceInput').value;qa('[data-type]').forEach(x=>x.classList.toggle('active',x===b));if(b.dataset.type==='limit')$('priceInput').value=state.limitPrice??'';changed();}));
$('priceInput').addEventListener('input',()=>{state.limitPrice=$('priceInput').value;changed();});
$('quantityInput').addEventListener('input',()=>{state.ratio=null;changed();});
for(const [id,side]of [['longAction','long'],['shortAction','short']])$(id).addEventListener('click',()=>{clearTimeout(inputTimer);lastLocalInput=0;send('order',{...ticket(),side,sizing:state.ratio==null?'quantity':'percent',percentage:state.ratio});});
$('closePosition').addEventListener('change',()=>{cancelSizeSlider();state.closeId=$('closePosition').value||null;state.closeInvalidated=!state.closeId;state.ratio=100;state.closeSizing='percent';clearTimeout(inputTimer);lastLocalInput=0;renderTicket();if(state.closeId)send('close_position',{id:state.closeId});});
qa('[data-sizing]').forEach(b=>b.addEventListener('click',()=>{cancelSizeSlider();state.closeSizing=b.dataset.sizing;state.ratio=state.closeSizing==='percent'?100:null;changed();}));
qa('[data-size-side]').forEach(b=>b.addEventListener('click',()=>{state.sizeSide=b.dataset.sizeSide;renderTicket();if(state.ratio!=null)commitFraction();}));
$('closePercent').addEventListener('input',()=>{const value=Number($('closePercent').value);if(!Number.isFinite(value)||value<0||value>100)return;state.ratio=value;lastLocalInput=performance.now();renderTicket();clearTimeout(inputTimer);inputTimer=setTimeout(commitFraction,160);});
sizeRange.addEventListener('pointerdown',event=>{
 if(event.button!==0||!event.isPrimary||sizeRange.disabled||sizeScale.hidden||!model)return;
 sizeScale.classList.add('dragging');
 event.preventDefault();
 clearTimeout(inputTimer);
 sizeRange.focus({preventScroll:true});
 sizeDrag={pointerId:event.pointerId,prior:state.ratio,quantity:$('quantityInput').value,position:sizePortion/100};
 sizeRange.setPointerCapture(event.pointerId);
 moveSizeSlider(event);
});
sizeRange.addEventListener('pointermove',event=>{
 if(sizeDrag?.pointerId===event.pointerId)moveSizeSlider(event);
});
$('sizeRange').addEventListener('input',()=>{state.ratio=Number($('sizeRange').value);lastLocalInput=performance.now();pulseSizeSlider(600);renderTicket();});
$('sizeRange').addEventListener('change',()=>{$('sizeScale').classList.remove('dragging');commitFraction();});
sizeRange.addEventListener('pointerup',event=>{
 if(sizeDrag?.pointerId===event.pointerId){
  moveSizeSlider(event,true);
  cancelSizeSlider();
  renderTicket();
  commitFraction();
 }
 sizeScale.classList.remove('dragging');
});
for(const type of ['pointercancel','lostpointercapture'])sizeRange.addEventListener(type,event=>{
 if(sizeDrag?.pointerId===event.pointerId)cancelSizeSlider(true);
 sizeScale.classList.remove('dragging');
});
$('bboBtn').title='填入卖一价格（Shift点击填入买一）';$('bboBtn').addEventListener('click',e=>{lastLocalInput=0;send('bbo',{side:e.shiftKey?'bid':'ask'});});
function openEditor(position=null,scope=null){
 state.adjustId=position?.id||null;state.side=position?.side||state.side;
 const mode=position?.mode||scope?.mode||$('marginMode').value;
 state.editorMode=mode;state.editorSymbol=position?.native||scope?.symbol||model.symbol;
 $('editorTarget').hidden=mode==='crossed';$('editorSide').value=state.side;
 $('editorScope').textContent=state.editorSymbol.replace('BITGET_USDT-FUTURES_','')+' / '+modeName(mode)+(mode==='crossed'?' / 多空共享':' / '+(state.side==='long'?'多仓':'空仓'));
 $('leverageInput').value=position?.leverage??(state.editorSymbol.replace('BITGET_USDT-FUTURES_','')===model.symbol&&mode===model.form.mode?(state.side==='long'?model.form.leverageLong:model.form.leverageShort):null)??'';
 qa('[data-editor-side]').forEach(b=>b.classList.toggle('active',b.dataset.editorSide===state.side));$('modeMenu').hidden=true;$('marginModeButton').setAttribute('aria-expanded','false');$('applyLeverage').textContent='预览变更';$('leverageEditor').hidden=false;
 q('.side-panel').scrollTo({top:0,behavior:'instant'});
}
$('leverageBtn').addEventListener('click',()=>{if(window.RemoteDesktop||model.form.pending){send('adjust',{mode:$('marginMode').value,side:state.side});return;}if(!$('leverageEditor').hidden){$('leverageEditor').hidden=true;return;}openEditor();});
$('cancelLeverage').addEventListener('click',()=>closeScopePopovers(true));
$('editorClose').addEventListener('click',()=>{$('leverageEditor').hidden=true;$('leverageBtn').focus();});
qa('[data-editor-side]').forEach(b=>b.addEventListener('click',()=>{$('editorSide').value=b.dataset.editorSide;$('editorSide').dispatchEvent(new Event('change'));}));
for(const [id,delta]of [['leverageMinus',-1],['leveragePlus',1]])$(id).addEventListener('click',()=>{$('leverageInput').value=Math.max(1,Math.min(125,Number($('leverageInput').value||1)+delta));});
document.addEventListener('pointerdown',e=>{if(!e.target.closest('#openScope')){$('modeMenu').hidden=true;$('marginModeButton').setAttribute('aria-expanded','false');$('leverageEditor').hidden=true;}});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeScopePopovers(true);if(e.target.closest('#modeMenu')&&['ArrowDown','ArrowUp'].includes(e.key)){e.preventDefault();const buttons=qa('#modeMenu button'),index=buttons.indexOf(document.activeElement);buttons[(index+(e.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length].focus();}});
$('marketsView')?.addEventListener('click',e=>{
 const tab=e.target.closest('[data-symbol-tab]');
 if(tab){
  const nextTab=tab.dataset.symbolTab==='fav'?'fav':'all';
  if(symbolPickerState.tab!==nextTab){
   symbolPickerState.tab=nextTab;
   lastSymbolMenuRender=performance.now();
   qa('[data-symbol-tab]').forEach(btn=>{
    const active=btn.dataset.symbolTab===nextTab;
    btn.classList.toggle('active',active);
    btn.setAttribute('aria-selected',String(active));
   });
   if(symbolSortedRows.length===0)renderSymbolMenu(true);
   else applySymbolFilter(true);
  }
  return;
 }
 const sortBtn=e.target.closest('[data-sort-btn]');
 if(sortBtn){
  const key=sortBtn.dataset.sortBtn;
  if(symbolPickerState.sortKey===key)symbolPickerState.sortDir=symbolPickerState.sortDir==='desc'?'asc':'desc';
  else{symbolPickerState.sortKey=key;symbolPickerState.sortDir='desc';}
  renderSymbolMenu(true);return;
 }
});
function setSymbolSearchOpen(open,focusInput=false){
 const wrap=$('symbolSearchWrap'),trigger=$('symbolSearchTrigger'),input=$('symbolSearch');
 if(!wrap||!input)return;
 wrap.dataset.open=open?'true':'false';
 trigger?.setAttribute('aria-expanded',String(open));
 input.tabIndex=open?0:-1;
 if(open&&focusInput)input.focus({preventScroll:true});
}
$('symbolSearchTrigger')?.addEventListener('click',()=>{
 const wrap=$('symbolSearchWrap'),input=$('symbolSearch');
 if(!wrap||!input)return;
 const isOpen=wrap.dataset.open==='true';
 if(!isOpen)setSymbolSearchOpen(true,true);
 else if(!input.value.trim())setSymbolSearchOpen(false);
 else input.focus({preventScroll:true});
});
$('symbolSearch')?.addEventListener('input',()=>{
 const input=$('symbolSearch');
 if(input?.value.trim())setSymbolSearchOpen(true);
 if(symbolSortedRows.length===0)renderSymbolMenu(true);
 else applySymbolFilter(true);
});
$('symbolSearch')?.addEventListener('blur',()=>{
 const input=$('symbolSearch'),trigger=$('symbolSearchTrigger');
 requestAnimationFrame(()=>{
  if(!input||document.activeElement===input||document.activeElement===trigger)return;
  if(!input.value.trim())setSymbolSearchOpen(false);
 });
});
$('symbolSearch')?.addEventListener('keydown',e=>{
 if(e.key!=='Escape')return;
 const input=$('symbolSearch'),trigger=$('symbolSearchTrigger');
 if(input&&input.value){input.value='';if(symbolRowCache.size===0)renderSymbolMenu(true);else applySymbolFilter();}
 input?.blur();
 setSymbolSearchOpen(false);
 trigger?.focus({preventScroll:true});
});
$('symbolList')?.addEventListener('click',e=>{
 const favBtn=e.target.closest('[data-fav-symbol]');
 if(favBtn){e.stopPropagation();toggleFavoriteSymbol(favBtn.dataset.favSymbol);return;}
 const klineBtn=e.target.closest('[data-symbol-kline]');
 if(klineBtn){
  selectMarketSymbol(klineBtn.dataset.symbolKline);
  if(!state.expanded)toggleView();
  return;
 }
 selectMarketSymbol(e.target.closest('tr.symbol-row')?.dataset.symbol);
});
$('editorSide').addEventListener('change',()=>{state.side=$('editorSide').value;const scope={symbol:state.editorSymbol,mode:state.editorMode};openEditor(model.positions.find(x=>x.native===scope.symbol&&x.mode===scope.mode&&x.side===state.side)||null,scope);});
$('applyLeverage').addEventListener('click',()=>{const target=Number($('leverageInput').value);if(!Number.isFinite(target)||target<1||target>125){toast('请输入1至125之间的目标杠杆，实际范围以交易所预览为准');return;}send('adjust',{id:state.adjustId,symbol:state.editorSymbol,mode:state.editorMode,side:state.side,target});$('leverageEditor').hidden=true;});
$('paperSettings').addEventListener('click',()=>send('paper_settings'));$('accountAnalysis').addEventListener('click',()=>send('account_analysis'));$('accountRoute').addEventListener('click',()=>send('account_route'));$('workbenchSettingsBtn')?.addEventListener('click',()=>send('settings'));$('appMenu')?.addEventListener('click',()=>send('menu'));
$('accountTransfer').addEventListener('click',()=>send('account_transfer'));
qa('[data-account-pocket]').forEach(button=>button.addEventListener('click',()=>{window.accountPocket=button.dataset.accountPocket;renderAccount();}));
qa('[data-sidebar]').forEach(b=>b.addEventListener('click',()=>selectSidebar(b.dataset.sidebar)));
$('openScope').addEventListener('focusout',e=>{if(!$('openScope').contains(e.relatedTarget))closeScopePopovers();});
$('runningStrategy').addEventListener('change',e=>{state.strategy=e.target.value;renderStrategies();});
qa('[data-nav]').forEach(b=>b.addEventListener('click',()=>send('nav',{page:b.dataset.nav})));
q('.orders-panel .link-btn').removeAttribute('data-demo');q('.orders-panel .link-btn').addEventListener('click',()=>send('cancel_all',$('symbolFilter')?.checked&&model?.symbol?{symbol:model.symbol}:{}));
document.addEventListener('click',e=>{const cancel=e.target.closest('[data-cancel]'),adjust=e.target.closest('[data-adjust]'),close=e.target.closest('[data-close]');if(cancel)send('cancel',{id:cancel.dataset.cancel});if(adjust){const p=model.positions.find(p=>p.id===adjust.dataset.adjust);if(p){if(window.TerminalRemote)send('adjust',{id:p.id,symbol:p.native||p.symbol,mode:p.mode,side:p.side});else openEditor(p);}}if(close){selectSidebar('trade');lastLocalInput=0;send('close_position',{id:close.dataset.close});}});
function selectBottomTab(tab){
 if(!['positions','orders','fills','history','logs'].includes(tab))return;
 state.tab=tab;$('bottomPanels').dataset.tab=tab;
 qa('.bottom-tabs button[data-tab]').forEach(b=>{const active=b.dataset.tab===tab;b.classList.toggle('active',active);b.setAttribute('aria-selected',String(active));b.tabIndex=active?0:-1;});
 qa('#bottomPanels>[data-panel]').forEach(panel=>{panel.hidden=panel.dataset.panel!==tab;panel.setAttribute('aria-hidden',String(panel.hidden));});
 q('.bottom-tabs .filter').hidden=tab==='logs';renderTables();
}
qa('.bottom-tabs button[data-tab]').forEach(b=>b.addEventListener('click',()=>selectBottomTab(b.dataset.tab)));
selectBottomTab('positions');
$('symbolFilter').addEventListener('change',renderTables);
qa('[data-period]').forEach(b=>b.addEventListener('click',()=>{state.end=null;send('period',{period:Number(b.dataset.period)});}));
$('maToggle').addEventListener('click',()=>{state.ma=!state.ma;$('maToggle').setAttribute('aria-pressed',state.ma);renderCandle();});
$('emaToggle')?.addEventListener('click',()=>{state.ema=!state.ema;$('emaToggle').setAttribute('aria-pressed',state.ema);renderCandle();});
$('bollToggle')?.addEventListener('click',()=>{state.boll=!state.boll;$('bollToggle').setAttribute('aria-pressed',state.boll);renderCandle();});
$('volumeToggle').addEventListener('click',()=>{state.volume=!state.volume;$('volumeToggle').setAttribute('aria-pressed',state.volume);renderCandle();});
$('chartFullscreen').addEventListener('click',()=>send('new_chart'));
(function initChartScopeMenu(){
 const wrap=$('chartScopeWrap'),btn=$('chartScopeBtn'),menu=$('chartScopeMenu'),label=$('chartScopeLabel');
 if(!wrap||!btn||!menu)return;
 btn.removeAttribute('data-demo');
 function closeMenu(restoreFocus=false){
  if(menu.hidden)return;
  menu.hidden=true;btn.setAttribute('aria-expanded','false');
  if(restoreFocus)btn.focus({preventScroll:true});
 }
 function strategyOptions(){
  const names=new Map();
  for(const s of model?.strategies||[])if(s?.name)names.set(String(s.name),shortStrategySymbol(s.symbol));
  for(const m of model?.marks||[])if(m?.strategy&&!names.get(String(m.strategy)))names.set(String(m.strategy),shortStrategySymbol(m.symbol));
  if(state.markFilter&&!names.has(state.markFilter))names.set(state.markFilter,'');
  return [['','全部策略'],...[...names].map(([name,sym])=>[name,sym?`${name} (${sym})`:name])];
 }
 function renderMenu(){
  menu.innerHTML=strategyOptions().map(([val,text])=>{
   const active=val===state.markFilter;
   return '<button type="button" role="menuitemradio" data-chart-scope="'+esc(val)+'" aria-checked="'+active+'"><span>'+esc(text)+'</span><span class="menu-check">✓</span></button>';
  }).join('');
 }
 function selectScope(value){
  state.markFilter=value;
  if(label)label.textContent=value||'全部策略';
  closeMenu(true);
  send('chart_filter',{value});
  renderCandle();
 }
 btn.addEventListener('click',()=>{
  const willOpen=menu.hidden;
  if(willOpen){
   renderMenu();menu.hidden=false;btn.setAttribute('aria-expanded','true');
   menu.querySelector('[aria-checked=true]')?.focus({preventScroll:true});
  }else closeMenu();
 });
 menu.addEventListener('click',e=>{
  const item=e.target.closest('[data-chart-scope]');
  if(item)selectScope(item.dataset.chartScope||'');
 });
 menu.addEventListener('keydown',e=>{
  if(e.key==='Escape'){e.stopPropagation();closeMenu(true);return;}
  if(!['ArrowDown','ArrowUp'].includes(e.key))return;
  e.preventDefault();
  const items=[...menu.querySelectorAll('button')];
  const idx=items.indexOf(document.activeElement);
  items[(idx+(e.key==='ArrowDown'?1:-1)+items.length)%items.length]?.focus({preventScroll:true});
 });
 document.addEventListener('pointerdown',e=>{if(!e.target.closest('#chartScopeWrap'))closeMenu();});
 window.addEventListener('chart-scope-reset',()=>{state.markFilter='';if(label)label.textContent='全部策略';closeMenu();});
})();
(function initIndicatorSettingsDialog(){
 const dlg=$('indicatorSettingsDialog'),trigger=$('chartIndicatorSettings'),body=$('indicatorDialogBody');
 if(!dlg||!trigger||!body)return;
 let activeTab='ma',draft=null;
 const chevronSvg='<svg class="ind-chevron" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="m3 4.5 3 3 3-3" stroke="currentColor" stroke-width="1.2"/></svg>';
 const resolveHex=(customColor,fallback)=>{
  if(customColor)return customColor;
  if(fallback?.startsWith('#'))return fallback;
  const varName=fallback?.match(/var\((--[^)]+)\)/)?.[1];
  if(varName&&typeof getComputedStyle==='function'){
   const val=getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
   if(/^#[0-9a-fA-F]{6}$/.test(val))return val;
   if(/^#[0-9a-fA-F]{3}$/.test(val))return '#'+val[1]+val[1]+val[2]+val[2]+val[3]+val[3];
  }
  return '#8175b2';
 };
 const waveSvg=(hex,width,cls='ind-wave')=>'<svg class="'+cls+'" viewBox="0 0 18 14" fill="none" aria-hidden="true"><path d="M1.5 10.5L6.5 5.5L10.5 8.5L16.5 2.5" stroke="'+hex+'" stroke-width="'+Math.min(3,Math.max(1,width))+'" stroke-linecap="round" stroke-linejoin="round"/></svg>';
 function closeDialogMenus(except=null){
  body.querySelectorAll('.ind-select-wrap').forEach(w=>{
   if(w===except)return;
   const m=w.querySelector('.scope-menu'),b=w.querySelector('.scope-trigger');
   if(m)m.hidden=true;if(b)b.setAttribute('aria-expanded','false');
  });
 }
 const widthMenuMarkup=(selected,hex,label)=>{
  const list=LINE_WIDTH_OPTIONS.includes(selected)?LINE_WIDTH_OPTIONS:[...LINE_WIDTH_OPTIONS,selected].sort((a,b)=>a-b);
  const items=list.map(w=>'<button type="button" role="menuitemradio" data-ind-opt="width" data-ind-val="'+w+'" aria-checked="'+(w===selected)+'"><span class="ind-width-opt">'+waveSvg(hex,w,'')+w+'px</span><span class="menu-check">✓</span></button>').join('');
  return '<div class="scope-wrap ind-select-wrap ind-select-wrap--width">'
   +'<button type="button" class="scope-trigger ind-select-trigger ind-select-trigger--width" data-ind-menu="width" aria-haspopup="menu" aria-expanded="false" aria-label="'+esc(label)+' 线宽">'
   +waveSvg(hex,selected)+'<span data-ind-width-text>'+selected+'px</span>'+chevronSvg+'</button>'
   +'<div class="scope-menu scope-menu--right" role="menu" hidden>'+items+'</div></div>';
 };
 const volStyleMenuMarkup=(key,current,label)=>{
  const text=current==='hollow'?'空心':'实心';
  const items=[['solid','实心'],['hollow','空心']].map(([val,t])=>'<button type="button" role="menuitemradio" data-vol-opt="'+key+'" data-ind-val="'+val+'" aria-checked="'+(val===current)+'"><span>'+t+'</span><span class="menu-check">✓</span></button>').join('');
  return '<div class="scope-wrap ind-select-wrap">'
   +'<button type="button" class="scope-trigger ind-select-trigger" data-vol-menu="'+key+'" aria-haspopup="menu" aria-expanded="false" aria-label="'+esc(label)+'柱体样式">'
   +'<span data-vol-style-text>'+text+'</span>'+chevronSvg+'</button>'
   +'<div class="scope-menu scope-menu--right" role="menu" hidden>'+items+'</div></div>';
 };
 const lineRowMarkup=(group,index,label,item,fallback,showPeriod=true)=>{
  const hex=resolveHex(item.color,fallback);
  return '<div class="ind-grid-row" data-ind-row="'+group+':'+index+'">'
   +'<label class="ind-line-label"><input type="checkbox" data-ind-field="enabled"'+(item.enabled?' checked':'')+'><span>'+esc(label)+'</span></label>'
   +(showPeriod?'<input class="ind-param-input" type="number" min="1" max="'+(group==='vol'?200:500)+'" step="1" data-ind-field="period" value="'+item.period+'" aria-label="'+esc(label)+' 参数值">':'')
   +widthMenuMarkup(item.width,hex,label)
   +'<div class="ind-color-wrap" title="选择颜色"><span class="ind-color-swatch" style="background:'+hex+'"></span><input type="color" data-ind-field="color" value="'+hex+'" aria-label="'+esc(label)+' 颜色"></div>'
   +'</div>';
 };
 function renderTab(){
  dlg.querySelectorAll('[data-ind-tab]').forEach(btn=>btn.classList.toggle('active',btn.dataset.indTab===activeTab));
  if(activeTab==='ma'||activeTab==='ema'){
   const isMa=activeTab==='ma',defaults=isMa?MA_DEFAULT_COLORS:EMA_DEFAULT_COLORS,title=isMa?'MA - 移动平均线':'EMA - 指数移动平均线';
   const rows=draft[activeTab].map((item,i)=>lineRowMarkup(activeTab,i,(isMa?'MA':'EMA')+(i+1),item,defaults[i]||defaults[0],true)).join('');
   body.innerHTML='<div class="ind-panel-head"><h3>'+title+'</h3><p class="ind-panel-desc">勾选需要显示的均线并自定义周期参数、线宽与颜色。</p></div>'
    +'<div class="ind-grid"><div class="ind-grid-head"><span>指标线</span><span>参数值</span><span>线宽</span><span>颜色</span></div>'+rows+'</div>';
  }else if(activeTab==='boll'){
   const b=draft.boll;
   const rows=[['up','UP 上轨',b.up,BOLL_DEFAULT_COLORS.up],['mb','MB 中轨',b.mb,BOLL_DEFAULT_COLORS.mb],['dn','DN 下轨',b.dn,BOLL_DEFAULT_COLORS.dn]]
    .map(([key,label,item,fb])=>lineRowMarkup('boll',key,label,item,fb,false)).join('');
   body.innerHTML='<div class="ind-panel-head"><h3>BOLL - 布林线</h3><p class="ind-panel-desc">以 N 周期简单移动平均为中轨，上下轨为中轨加减 K 倍标准差。</p></div>'
    +'<div class="ind-kv-list">'
    +'<div class="ind-kv-row"><span>周期 (N)</span><input type="number" min="2" max="200" step="1" data-boll-meta="period" value="'+b.period+'"></div>'
    +'<div class="ind-kv-row"><span>带宽倍数 (K)</span><input type="number" min="0.5" max="5" step="0.1" data-boll-meta="mult" value="'+b.mult+'"></div>'
    +'<div class="ind-kv-row"><label class="ind-check-inline"><input type="checkbox" data-boll-meta="fill"'+(b.fill?' checked':'')+'><span>显示上下轨通道填充</span></label></div>'
    +'</div>'
    +'<div class="ind-grid ind-grid--boll"><div class="ind-grid-head"><span>指标线</span><span>线宽</span><span>颜色</span></div>'+rows+'</div>';
  }else{
   const v=draft.vol;
   const rows=v.lines.map((item,i)=>lineRowMarkup('vol',i,item.id,item,MAVOL_DEFAULT_COLORS[i]||MAVOL_DEFAULT_COLORS[0],true)).join('');
   body.innerHTML='<div class="ind-panel-head"><h3>VOL - 成交量</h3><p class="ind-panel-desc">MAVOL 是将某周期内的成交量相加并取平均值，在成交量直方图中形成更平滑的曲线，即成交量平均线。</p></div>'
    +'<div class="ind-kv-list">'
    +'<div class="ind-kv-row"><span>做多</span>'+volStyleMenuMarkup('longStyle',v.longStyle,'做多')+'</div>'
    +'<div class="ind-kv-row"><span>做空</span>'+volStyleMenuMarkup('shortStyle',v.shortStyle,'做空')+'</div>'
    +'</div>'
    +'<div class="ind-grid"><div class="ind-grid-head"><span>指标线</span><span>参数值</span><span>线宽</span><span>颜色</span></div>'+rows+'</div>';
  }
 }
 body.addEventListener('click',e=>{
  if(!draft)return;
  const menuBtn=e.target.closest('.ind-select-trigger');
  if(menuBtn){
   const wrap=menuBtn.closest('.ind-select-wrap'),menu=wrap?.querySelector('.scope-menu');
   if(!menu)return;
   const willOpen=menu.hidden;
   closeDialogMenus(wrap);
   menu.hidden=!willOpen;
   menuBtn.setAttribute('aria-expanded',String(willOpen));
   if(willOpen){
    menu.classList.remove('scope-menu--up');
    const br=body.getBoundingClientRect(),mr=menu.getBoundingClientRect();
    if(mr.bottom>br.bottom-4)menu.classList.add('scope-menu--up');
    menu.querySelector('[aria-checked=true]')?.focus({preventScroll:true});
   }
   return;
  }
  const volOpt=e.target.closest('[data-vol-opt]');
  if(volOpt){
   const key=volOpt.dataset.volOpt,val=volOpt.dataset.indVal==='hollow'?'hollow':'solid';
   draft.vol[key]=val;
   const wrap=volOpt.closest('.ind-select-wrap');
   const textEl=wrap?.querySelector('[data-vol-style-text]');
   if(textEl)textEl.textContent=val==='hollow'?'空心':'实心';
   wrap?.querySelectorAll('[data-vol-opt]').forEach(b=>b.setAttribute('aria-checked',String(b.dataset.indVal===val)));
   closeDialogMenus();
   wrap?.querySelector('.ind-select-trigger')?.focus({preventScroll:true});
   return;
  }
  const wOpt=e.target.closest('[data-ind-opt="width"]');
  if(wOpt){
   const row=wOpt.closest('[data-ind-row]'),wrap=wOpt.closest('.ind-select-wrap');
   if(!row)return;
   const [group,idx]=row.dataset.indRow.split(':');
   const item=group==='boll'?draft.boll[idx]:group==='vol'?draft.vol.lines[Number(idx)]:draft[group][Number(idx)];
   if(!item)return;
   item.width=clampWidth(wOpt.dataset.indVal,item.width);
   const textEl=wrap?.querySelector('[data-ind-width-text]');
   if(textEl)textEl.textContent=item.width+'px';
   const trigPath=wrap?.querySelector('.ind-select-trigger .ind-wave path');
   if(trigPath)trigPath.setAttribute('stroke-width',String(Math.min(3,Math.max(1,item.width))));
   wrap?.querySelectorAll('[data-ind-opt="width"]').forEach(b=>b.setAttribute('aria-checked',String(Number(b.dataset.indVal)===item.width)));
   closeDialogMenus();
   wrap?.querySelector('.ind-select-trigger')?.focus({preventScroll:true});
   return;
  }
  if(!e.target.closest('.ind-select-wrap'))closeDialogMenus();
 });
 body.addEventListener('keydown',e=>{
  const openMenu=e.target.closest?.('.scope-menu');
  if(!openMenu)return;
  if(e.key==='Escape'){
   e.preventDefault();e.stopPropagation();
   const trig=openMenu.closest('.ind-select-wrap')?.querySelector('.ind-select-trigger');
   closeDialogMenus();trig?.focus({preventScroll:true});return;
  }
  if(!['ArrowDown','ArrowUp'].includes(e.key))return;
  e.preventDefault();
  const items=[...openMenu.querySelectorAll('button')];
  const idx=items.indexOf(document.activeElement);
  items[(idx+(e.key==='ArrowDown'?1:-1)+items.length)%items.length]?.focus({preventScroll:true});
 });
 body.addEventListener('input',e=>{
  if(!draft)return;
  const t=e.target;
  if(t.dataset.bollMeta){
   if(t.dataset.bollMeta==='fill')draft.boll.fill=t.checked;
   else if(t.dataset.bollMeta==='period')draft.boll.period=clampPeriod(t.value,draft.boll.period,2,200);
   else if(t.dataset.bollMeta==='mult'){const v=Number(t.value);if(Number.isFinite(v)&&v>=0.5&&v<=5)draft.boll.mult=Math.round(v*10)/10;}
   return;
  }
  const row=t.closest('[data-ind-row]');if(!row)return;
  const [group,idx]=row.dataset.indRow.split(':');
  const item=group==='boll'?draft.boll[idx]:group==='vol'?draft.vol.lines[Number(idx)]:draft[group][Number(idx)];
  if(!item)return;
  const field=t.dataset.indField;
  if(field==='enabled')item.enabled=t.checked;
  else if(field==='period')item.period=clampPeriod(t.value,item.period,1,group==='vol'?200:500);
  else if(field==='color'){
   item.color=sanitizeColor(t.value);
   const swatch=row.querySelector('.ind-color-swatch');
   if(swatch)swatch.style.background=t.value;
   row.querySelectorAll('.ind-select-wrap svg:not(.ind-chevron) path').forEach(p=>p.setAttribute('stroke',t.value));
  }
 });
 dlg.querySelectorAll('[data-ind-tab]').forEach(btn=>btn.addEventListener('click',()=>{activeTab=btn.dataset.indTab;renderTab();}));
 trigger.addEventListener('click',()=>{
  draft=JSON.parse(JSON.stringify(indicatorConfig));
  renderTab();
  if(!dlg.open)dlg.showModal();
 });
 $('indicatorDialogClose')?.addEventListener('click',()=>dlg.close());
 dlg.addEventListener('click',e=>{if(e.target===dlg)dlg.close();else if(!e.target.closest('.ind-select-wrap'))closeDialogMenus();});
 $('indicatorDialogReset')?.addEventListener('click',()=>{
  if(!draft)return;
  draft[activeTab]=defaultIndicatorConfig()[activeTab];
  renderTab();
 });
 $('indicatorDialogConfirm')?.addEventListener('click',()=>{
  if(!draft)return;
  indicatorConfig=normalizeIndicatorConfig(draft);
  indicatorVersion++;
  saveIndicatorConfig(indicatorConfig);
  dlg.close();
  renderCandle();
 });
})();
const canvas=q('.chart-canvas');
canvas.addEventListener('click',e=>{
 if(e.target.closest('[data-latest-jump]')){state.end=null;state.hover=null;renderCandle();}
});
canvas.addEventListener('wheel',e=>{
 e.preventDefault();
 const floor=chartWarmupFloor();
 const maxCount=Math.min(CHART_MAX_COUNT,Math.max(20,bars.length-floor));
 state.count=Math.max(20,Math.min(maxCount,Math.round(state.count*(e.deltaY>0?1.15:.87))));
 if(state.end!=null){const minEnd=Math.min(bars.length,state.count+floor);if(state.end<minEnd)state.end=minEnd;}
 scheduleCharts(false);
},{passive:false});
canvas.addEventListener('pointerdown',e=>{
 if(drag||e.button!==0||e.isPrimary===false||e.target.closest('button,[data-latest-jump]'))return;
 drag={pointerId:e.pointerId,x:e.clientX,end:state.end??bars.length,rect:canvas.getBoundingClientRect()};
 canvas.setPointerCapture(e.pointerId);canvas.classList.add('dragging');
});
canvas.addEventListener('pointermove',e=>{
 if(drag&&e.pointerId!==drag.pointerId)return;
 if(e.isPrimary===false&&!drag)return;
 const rect=drag?.rect??canvas.getBoundingClientRect();
 if(drag){
  const floor=chartWarmupFloor(),minEnd=Math.min(bars.length,state.count+floor);
  const delta=Math.round((e.clientX-drag.x)/Math.max(1,rect.width-76)*state.count);
  state.end=Math.max(minEnd,Math.min(bars.length,drag.end-delta));
 }
 state.hover={x:e.clientX-rect.left,y:e.clientY-rect.top};scheduleCharts(false);
});
for(const event of ['pointerup','pointercancel','lostpointercapture'])canvas.addEventListener(event,finishChartDrag);
canvas.addEventListener('pointerleave',()=>{if(!drag){state.hover=null;scheduleCharts(false);}});
new ResizeObserver(()=>scheduleCharts()).observe(q('.market-upper'));
if(chartOnly){document.documentElement.dataset.view='chart';}else document.documentElement.dataset.view='overview';
initWorkspaceLayout();
// Before the channel is ready, all account and market values are unknown.
qa('.trade-actions button,#leverageBtn,#marginMode,#bboBtn').forEach(e=>e.disabled=true);
qa('[data-demo]').forEach(e=>{e.removeAttribute('data-demo');e.disabled=true;});
if(window.TerminalRemote){bridge=window.PaperRemote.start();}
else{const channelScript=document.createElement('script');channelScript.src='qrc:///qtwebchannel/qwebchannel.js';channelScript.onload=()=>new QWebChannel(qt.webChannelTransport,channel=>{bridge=channel.objects.terminal;bridge.updated.connect(receive);bridge.notice.connect(toast);send('ready');});document.head.append(channelScript);}
