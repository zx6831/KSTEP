(()=>{
  'use strict';
  const root=document.getElementById('pnlWidget');
  const records=new Map();
  const $=id=>root.querySelector('#'+id);
  const btn=(id,fn)=>{const el=$(id);if(el)el.addEventListener('click',fn)};
  const pad=n=>String(n).padStart(2,'0');
  const utc=(y,m,d)=>new Date(Date.UTC(y,m,d));
  const key=(y,m,d)=>y+'-'+pad(m+1)+'-'+pad(d);
  const roundTrim=(v,dp=4)=>{if(v==null||!Number.isFinite(Number(v)))return null;const f=10**dp,r=Math.round(Number(v)*f)/f;return r===0?0:r};
  const trim=(v,dp=4)=>{const r=roundTrim(v,dp);return r==null?'—':Math.abs(r).toLocaleString('en-US',{minimumFractionDigits:0,maximumFractionDigits:dp})};
  const signed=(v,dp=4)=>{const r=roundTrim(v,Math.min(4,dp));return r==null?'—':(r>0?'+':r<0?'−':'')+trim(r,Math.min(4,dp))+' USDT'};
  const signClass=v=>{const r=roundTrim(v,4);return r==null?'neutral':r>0?'profit':r<0?'loss':'neutral'};
  const short=v=>{const r=roundTrim(v,4);if(r==null)return '—';const abs=Math.abs(r),sign=r>0?'+':r<0?'−':'';return abs>=1000?sign+trim(abs/1000,2)+'k':sign+trim(abs,abs<1?4:2)};
  const state={year:0,month:0,chosenYear:0,selected:null,first:null,last:null,today:null};
  const lastData=()=>[...records.keys()].at(-1);
  const monthId=(year,month)=>year+'-'+pad(month+1);
  const inRange=(y,m)=>monthId(y,m)>=state.first&&monthId(y,m)<=state.last;
  function monthShift(d){const dt=utc(state.year,state.month+d,1);return{year:dt.getUTCFullYear(),month:dt.getUTCMonth()}}
  function emit(name,detail){root.dispatchEvent(new CustomEvent(name,{detail,bubbles:true}));}
  function renderCalendar(){
    const focusedDate=document.activeElement?.dataset.date;
    const y=state.year,m=state.month;
    const first=(utc(y,m,1).getUTCDay()+6)%7;
    const last=utc(y,m+1,0).getUTCDate();
    const count=Math.ceil((first+last)/7)*7;
    const fragment=document.createDocumentFragment();
    for(let i=0;i<count;i++){
      const n=i-first+1;
      if(n<1||n>last){const x=document.createElement('span');x.className='day-btn empty';x.setAttribute('aria-hidden','true');fragment.append(x);continue}
      const k=key(y,m,n);const row=records.get(k);
      const future=k>state.today;
      const pnl=row?.dailyAccountPnl;
      const b=document.createElement('button');b.type='button';b.className='day-btn';b.dataset.date=k;
      b.disabled=future || k<state.start || k>state.end;
      if(Number.isFinite(pnl)){b.classList.add(pnl>0?'gain':pnl<0?'lose':'rest');b.style.setProperty('--heat',Math.min(13,4+Math.abs(pnl)/200)+'%')}
      else b.classList.add(future?'future':'rest');
      if(state.selected===k)b.classList.add('selected');b.setAttribute('aria-pressed',String(state.selected===k));
      const number=document.createElement('span');number.className='day-number'+(k===state.today?' today-mark':'');number.textContent=String(n);b.append(number);
      const amt=document.createElement('span');
      amt.className=Number.isFinite(pnl)?'day-amount '+signClass(pnl):'day-label';
      amt.textContent=Number.isFinite(pnl)?short(pnl):future?'':'—';
      b.append(amt);
      if(row?.pnlBasis)b.title=row.pnlBasis;
      b.setAttribute('aria-label',k+' '+(Number.isFinite(pnl)?'当日净盈亏 '+signed(pnl):'无盈亏数据'));
      b.addEventListener('click',()=>selectDate(k));fragment.append(b);
    }
    $('days').replaceChildren(fragment);
    if(focusedDate)root.querySelector(`[data-date="${focusedDate}"]`)?.focus({preventScroll:true});
  }
  function makeValue(parent,label,value,{digits=4,currency=true,color=true}={}){
    const d=Math.min(4,digits);
    const left=document.createElement('span');left.className='details-label';left.textContent=label;
    const right=document.createElement('strong');right.className='details-value'+(color?' '+signClass(value):'');
    right.textContent=currency?signed(value,d):value==null?'—':String(value);
    if(currency&&!color&&value!=null)right.textContent=trim(value,d)+' USDT';
    parent.append(left,right);
  }
  function renderDetails(){
    $('detailsTitle').textContent=state.selected||'当日';
    const row=records.get(state.selected)||null;
    $('realizedPnlLabel').textContent=row?.pnlBasis?'已结算权益变动':'净已实现盈亏';
    $('dayNetPnlLabel').title=row?.pnlBasis||'';
    $('sampleEquity').textContent=row?.equity==null?'—':trim(row.equity,4)+' USDT';
    const realized=$('realizedPnl'),unrealized=$('unrealizedPnl'),net=$('dayNetPnl');
    net.title=row?.pnlBasis||'';
    for(const [el,value] of [[realized,row?.dailySettledPnl],[unrealized,row?.unrealizedChange],[net,row?.dailyAccountPnl]]){
      el.textContent=signed(value);el.className=signClass(value);
    }
    const realizedGrid=$('realizedGrid'),unrealizedGrid=$('unrealizedGrid');
    realizedGrid.replaceChildren();unrealizedGrid.replaceChildren();
    if(!row){$('realizedDrawer').open=false;$('unrealizedDrawer').open=false;return}
    makeValue(realizedGrid,'平仓价差盈亏',row.grossClosedPnl);
    makeValue(realizedGrid,'手续费',row.feeExpense,{color:false});
    makeValue(realizedGrid,'资金费',row.fundingNet,{digits:6});
    makeValue(realizedGrid,'成交笔数',row.tradeCount,{currency:false,color:false});
    makeValue(realizedGrid,'成交额',row.turnover,{digits:2,color:false});
    makeValue(unrealizedGrid,row.pnlBasis?'基准未实现盈亏':'日初未实现盈亏',row.unrealizedStart);
    makeValue(unrealizedGrid,'当日未实现盈亏',row.unrealizedEnd);
    makeValue(unrealizedGrid,'未实现盈亏变动',row.unrealizedChange);
  }
  function renderMonthMenu(){
    $('pickerYear').textContent=String(state.chosenYear);
    $('yearPrev').disabled=!inRange(state.chosenYear-1,11);
    $('yearNext').disabled=!inRange(state.chosenYear+1,0);
    const frag=document.createDocumentFragment();
    for(let i=0;i<12;i++){
      const b=document.createElement('button');b.type='button';b.className='month-option';b.dataset.month=String(i);
      b.textContent=(i+1)+'月';b.disabled=!inRange(state.chosenYear,i);
      if(state.chosenYear===state.year&&i===state.month)b.classList.add('current');
      b.addEventListener('click',()=>changeMonth(state.chosenYear,i));frag.append(b);
    }
    $('monthOptions').replaceChildren(frag);
  }
  function render(){
    $('monthText').textContent=state.year+' 年 '+(state.month+1)+' 月';
    $('prevMonth').disabled=!inRange(...Object.values(monthShift(-1)));
    $('nextMonth').disabled=!inRange(...Object.values(monthShift(1)));
    renderCalendar();renderDetails();renderMonthMenu();
  }
  function closeMenu(){$('monthMenu').classList.remove('open');$('monthPicker').setAttribute('aria-expanded','false')}
  function selectDate(k){
    state.selected=k;
    const [y,m]=k.slice(0,7).split('-').map(Number);
    if(y!==state.year||m-1!==state.month){state.year=y;state.month=m-1}
    render();emit('terminal-motion:date',{date:k});emit('datechange',{date:k,record:records.get(k)||null});
  }
  function changeMonth(y,m){
    if(!inRange(y,m))return;
    const direction=Math.sign((y-state.year)*12+m-state.month);
    const restoreFocus=$('monthMenu').classList.contains('open');
    if(direction)emit('terminal-motion:month-exit',{direction});
    state.year=y;state.month=m;
    const prefix=monthId(y,m)+'-';
    const keys=[...records.keys()].filter(k=>k.startsWith(prefix)).sort();
    state.selected=keys.at(-1)||key(y,m,1);
    closeMenu();render();
    if(restoreFocus)$('monthPicker').focus({preventScroll:true});
    if(direction)emit('terminal-motion:month',{direction});
    emit('monthchange',{month:monthId(y,m)});
  }
  btn('prevMonth',()=>{const p=monthShift(-1);changeMonth(p.year,p.month)});
  btn('nextMonth',()=>{const p=monthShift(1);changeMonth(p.year,p.month)});
  btn('monthPicker',e=>{
    e.stopPropagation();
    const open=$('monthMenu').classList.toggle('open');
    $('monthPicker').setAttribute('aria-expanded',String(open));
    state.chosenYear=state.year;renderMonthMenu();
    if(open){
      const options=$('monthOptions');
      (options.querySelector('.current:not(:disabled)')||options.querySelector('button:not(:disabled)'))?.focus({preventScroll:true});
    }
  });
  btn('yearPrev',()=>{state.chosenYear--;renderMonthMenu()});
  btn('yearNext',()=>{state.chosenYear++;renderMonthMenu()});
  document.addEventListener('click',e=>{if(!$('monthMenu').contains(e.target)&&!$('monthPicker').contains(e.target))closeMenu()});
  document.addEventListener('keydown',e=>{
    if(!$('monthMenu').classList.contains('open'))return;
    if(e.key==='Escape'){closeMenu();$('monthPicker').focus({preventScroll:true});return}
    if(!e.target.matches?.('.month-option'))return;
    const step={ArrowLeft:-1,ArrowRight:1,ArrowUp:-4,ArrowDown:4}[e.key];
    if(!step)return;
    e.preventDefault();
    const options=[...$('monthOptions').querySelectorAll('button')];
    for(let i=Number(e.target.dataset.month)+step;i>=0&&i<options.length;i+=step){
      if(!options[i].disabled){options[i].focus({preventScroll:true});break}
    }
  });
  window.renderAccountCalendar = (rows, {today, start, end, theme}) => {
    const prevTheme=document.documentElement.dataset.theme;
    if(prevTheme&&prevTheme!==theme){
      document.documentElement.dataset.themeFading='true';
      clearTimeout(window.__kstepThemeFade);
      window.__kstepThemeFade=setTimeout(()=>delete document.documentElement.dataset.themeFading,260);
    }
    root.dataset.theme=theme;
    document.documentElement.dataset.theme=theme;
    const reset=state.today===null || state.range!==start+'/'+end;
    state.today=today;
    state.start=start;
    state.end=end;
    state.range=start+'/'+end;
    state.first=(start<=end?start:today).slice(0,7);
    state.last=(start<=end?end:today).slice(0,7);
    records.clear();
    for(const row of rows) records.set(row.date,row);
    if(reset){
      const target=lastData() || (start<=end && end<today?end:today);
      state.selected=target;
      [state.year,state.month]=target.slice(0,7).split('-').map(Number);
      state.month--;
      state.chosenYear=state.year;
      closeMenu();
    }
    root.hidden=false;
    document.getElementById("calendarLoading").hidden=true;
    render();
  };
})();
