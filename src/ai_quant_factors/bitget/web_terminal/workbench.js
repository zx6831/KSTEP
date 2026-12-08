/* Retained terminal actions, backed by the same headless workbench protocol. */
window.RemoteWorkbench={start(ctx){
  const $=id=>document.getElementById(id), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let view='PAPER',input={mode:'crossed',type:'limit',operation:'open',quantity:'',price:''},quote=null,queryTimer,requestNo=0,filter='';
  let management=null,analysis=null,currentJob=null,viewGeneration=0;
  let settingsSignature='',settingsPending=false,previewPending=false;
  let realFills=null,realMarks=null,realMarksSymbol=null;
  const emptyRows=[],emptyRealAccount={currency:'USD'},jobsByList=new WeakMap(),coverageByHint=new WeakMap();
  let realSummary={};
  const serverNow=()=>ctx.serverNow ? ctx.serverNow() : Date.now()/1000;
  function readReal(snapshot,now=serverNow()){
    const real=snapshot?.real_account||{},received=real.received_at;
    // Older servers lack the expiry field. Apply the same private age limit
    // while they are still in use, and never extend the advertised expiry.
    const expiry=Object.hasOwn(real,'positions_valid_until')?real.positions_valid_until:received+15;
    const envelope=snapshot?.generated_at;
    const ready=Boolean(snapshot?.server_id&&real.account_id&&real.account_id!=='BITGET_REAL'&&
      ['READY','SYNCING'].includes(real.status)&&Number.isFinite(received)&&received>0&&
      Number.isFinite(expiry)&&received<=now+5&&now<Math.min(expiry,received+15)&&
      Number.isFinite(envelope)&&envelope>0&&envelope<=now+5&&now-envelope<25);
    const positions=ready&&Array.isArray(real.positions)&&real.positions.every(row=>row&&typeof row==='object'&&!Array.isArray(row))
      ?real.positions:null;
    return {real,ready,positions};
  }
  function invalidateSettings(){quote=null;settingsPending=true;requestPreview();ctx.render();}
  window.addEventListener('margin-settings-changed',e=>{
    const d=e.detail,s=raw();
    if(d.status==='confirmed'&&d.view===view&&d.server_id===s?.server_id&&d.engine_epoch===s?.engine_epoch&&
       d.account_id===(view==='REAL'?s.real_account?.account_id:s.account_id||'SIM'))invalidateSettings();
  });
  window.addEventListener('paper-command-result',e=>{if($('workbenchDialog').open)$('workbenchMessage').textContent=e.detail.result?.message||e.detail.state;});
  const raw=()=>ctx.snapshot();
  const activeSymbol=()=>raw()?.symbol||'BTCUSDT';
  const shortSymbol=sym=>String(sym??'').replace(/^BITGET_USDT-FUTURES_/,'').replace(/\.GLOBAL$/,'');
  const baseCoin=sym=>String(sym||'BTCUSDT').replace(/USDT$/i,'')||'BTC';
  const currentTicketSymbol=()=>((input.operation==='close'&&((view==='REAL'?readReal(raw()).positions:raw()?.positions)||[]).find(p=>p.id===input.positionId)?.symbol)||activeSymbol());
  function confirmOperation(text){
    return new Promise(resolve=>{
      const opener=document.activeElement;
      const box=document.createElement('dialog');box.className='workbench-dialog operation-confirm';
      const titleId='confirm-'+crypto.randomUUID();box.setAttribute('aria-labelledby',titleId);box.setAttribute('aria-describedby',titleId+'-terms');
      box.innerHTML=`<header><h2 id="${titleId}">确认操作</h2></header><p id="${titleId}-terms" class="operation-terms"></p><div class="workbench-actions"><button type="button" data-confirm-no>取消</button><button type="button" data-confirm-yes>确认</button></div>`;
      box.querySelector('.operation-terms').textContent=text;document.body.appendChild(box);
      let done=false;const finish=value=>{if(done)return;done=true;box.close();box.remove();if(opener?.isConnected&&!opener.disabled)opener.focus({preventScroll:true});resolve(value);};
      box.querySelector('[data-confirm-no]').onclick=()=>finish(false);box.querySelector('[data-confirm-yes]').onclick=()=>finish(true);
      box.oncancel=e=>{e.preventDefault();finish(false);};box.onclose=()=>finish(false);box.showModal();box.querySelector('[data-confirm-no]').focus({preventScroll:true});
    });
  }
  function message(text){$('workbenchMessage').textContent=text;toast(text);}
  async function query(action,extra={}){
    const s=raw();if(!s)throw Error('后台尚未连接');
    const requestedView=view,epoch=s.engine_epoch,requestId=crypto.randomUUID(),generation=viewGeneration,accountId=requestedView==='REAL'?s.real_account.account_id:s.account_id||'SIM';
    const result=await ctx.api('/v1/query','POST',{action,server_id:s.server_id,engine_epoch:epoch,
      environment:requestedView,account_id:accountId,view:requestedView,request_id:requestId,
      ...(requestedView==='PAPER'?{paper_epoch:s.paper_epoch}:{}),...extra});
    if(view!==requestedView||viewGeneration!==generation||raw()?.engine_epoch!==epoch||raw()?.server_id!==s.server_id||(requestedView==='REAL'&&raw()?.real_account?.account_id!==accountId)||(requestedView==='PAPER'&&((raw()?.account_id||'SIM')!==accountId||raw()?.paper_epoch!==s.paper_epoch))||result.context?.request_id!==requestId)
      throw Error('查询上下文已变化，旧响应已丢弃');
    return result;
  }
  function requestPreview(){
    clearTimeout(queryTimer);const n=++requestNo,s=raw();
    previewPending=true;
    if($('tradeSidebar')?.inert)return;
    const closePos=input.operation==='close'?((view==='REAL'?readReal(s).positions:s?.positions)||[]).find(p=>p.id===input.positionId):null;
    const copy={...input,symbol:closePos?.symbol||activeSymbol()};
    queryTimer=setTimeout(async()=>{try{const data=await query(view==='REAL'?'real.order.form':'ticket.preview',{ticket:copy});if(n===requestNo){previewPending=false;quote=view==='REAL'?data:data.form;settingsPending=false;ctx.render();}}catch(error){if(n!==requestNo)return;previewPending=false;quote=null;settingsPending=false;message(error.message);ctx.render();}},160);
  }
  document.body.insertAdjacentHTML('beforeend',`<dialog id="workbenchDialog" class="workbench-dialog" aria-labelledby="workbenchTitle"><header><h2 id="workbenchTitle"></h2><button id="workbenchDismiss" type="button" aria-label="关闭弹窗">关闭</button></header><p id="workbenchMessage" role="status" aria-live="polite"></p><div id="workbenchBody"></div></dialog>`);
  let dialogOpener=null;
  $('workbenchDialog').addEventListener('close',()=>{if(dialogOpener?.isConnected&&!dialogOpener.disabled)dialogOpener.focus({preventScroll:true});dialogOpener=null;});
  $('workbenchDismiss').onclick=()=>$('workbenchDialog').close();
  document.querySelector('#remoteManager .remote-actions').insertAdjacentHTML('beforeend','<button id="editRemoteStrategy" type="button">编辑参数</button>');
  $('editRemoteStrategy').onclick=()=>{
    const s=raw().strategies.find(s=>s.name===ctx.selected());if(!s){toast('请先选择策略');return;}
    if(s.variables.trading){toast('请先安全停止策略再编辑');return;}
    dialog('编辑 '+s.name,`<p>仅停止且空仓的实例可修改。保存后重建实例，需要重新初始化。</p><form id="editStrategyForm"><textarea id="editStrategyParameters" rows="12">${esc(JSON.stringify(s.parameters,null,2))}</textarea><button type="submit">保存参数</button></form>`);
    $('editStrategyForm').onsubmit=e=>{e.preventDefault();try{ctx.issue('strategy.edit',{strategy_id:s.name,parameters:JSON.parse($('editStrategyParameters').value)});}catch(error){message(error.message);}};
  };
  function dialog(title,body,{compact=false}={}){
    const box=$('workbenchDialog');
    box.dataset.compact=String(compact);
    if(!box.open)dialogOpener=document.activeElement;
    $('workbenchTitle').textContent=title;
    $('workbenchBody').innerHTML=body;
    $('workbenchMessage').textContent='';
    if(!box.open){
      box.showModal();
      document.dispatchEvent(new Event('workbench:page-opened'));
    }
    const input=[...box.querySelectorAll('input:not([type=hidden]):not([type=radio]):not([type=checkbox]),select,textarea')]
      .find(node=>!node.disabled&&node.getClientRects().length);
    (input||$('workbenchDismiss')).focus({preventScroll:true});
  }
  function waitIn(region, layout) {
    const marker=layout ? document.createElement('div') : document.createComment('pending');
    if(layout){
      marker.className='shimmer-skeleton shimmer-skeleton--'+layout;
      marker.setAttribute('role','status');
      marker.setAttribute('aria-label','正在读取数据');
    }
    region.appendChild(marker);
    return {active:()=>marker.isConnected&&$('workbenchDialog').open,
      finish:()=>marker.remove()};
  }
  const label=(text,element)=>`<label>${text}${element}</label>`;
  const field=(id,value,type='number',extra='')=>`<input id="${id}" type="${type}" value="${esc(value)}" ${extra}>`;
  function table(rows,columns){return `<div class="workbench-scroll"><table><thead><tr>${columns.map(([,t])=>`<th>${esc(t)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${columns.map(([k,,render])=>`<td>${render?render(row[k]):esc(row[k])}</td>`).join('')}</tr>`).join('')||`<tr><td colspan="${columns.length}">暂无数据</td></tr>`}</tbody></table></div>`;}
  function download(name,rows){
    if(!rows.length){message('没有可导出的数据');return;}
    const keys=Object.keys(rows[0]),cell=v=>'"'+String(v??'').replaceAll('"','""')+'"';
    const csv='\ufeff'+[keys.map(cell).join(','),...rows.map(r=>keys.map(k=>cell(r[k])).join(','))].join('\r\n');
    const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'})),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),500);
  }
  async function account(){
    dialog('PAPER 账户分析','');
    const loading=waitIn($('workbenchBody'),'chart');
    try{
      const response=await query('account.analysis');if(!loading.active())return;
      analysis=response;const s=analysis.summary,dailyMap=analysis.ledger.daily||{};
      const fmtNum=(v,d=4)=>v==null||!Number.isFinite(Number(v))?'—':(Math.round(Number(v)*10**d)/10**d).toLocaleString('en-US',{minimumFractionDigits:0,maximumFractionDigits:d});
      const fmtSigned=(v,d=4)=>{if(v==null||!Number.isFinite(Number(v)))return '—';const r=Math.round(Number(v)*10**d)/10**d;return `${r>0?'+':''}${fmtNum(r,d)} USDT`;};
      const days=Object.entries(dailyMap).sort(([a],[b])=>a.localeCompare(b)).map(([date,v])=>{
        const prevDate=new Date(Date.parse(date+'T00:00:00Z')-86400000).toISOString().slice(0,10);
        const prev=dailyMap[prevDate];
        const dailyPnl=(prev&&prev.sample_time&&v.sample_time&&Number.isFinite(prev.profit)&&Number.isFinite(v.profit))?v.profit-prev.profit:null;
        const netRealized=(v.realized!=null&&v.fees!=null)?v.realized-v.fees+(v.funding_fee??0):null;
        return {date,...v,funding_fee:v.funding_fee??0,net_realized:netRealized,daily_pnl:dailyPnl};
      });
      const tableRows=days.map(d=>({...d,
        daily_pnl_text:fmtSigned(d.daily_pnl),
        net_realized_text:fmtSigned(d.net_realized),
        equity_text:fmtNum(d.equity),
        profit_text:fmtSigned(d.profit),
        fees_text:fmtNum(d.fees),
        funding_fee_text:fmtNum(d.funding_fee,6),
      }));
      dialog('PAPER 账户分析',`<div class="workbench-summary">${[['equity','当前权益'],['pnl','总盈亏'],['realized','已实现盈亏'],['fees','手续费'],['funding_fee','累计资金费'],['return_percent','收益率%']].map(([k,t])=>`<span>${t}<b>${s[k]==null?'—':Number(s[k]).toFixed(k==='funding_fee'?6:4)}</b></span>`).join('')}</div><div class="equity-curve-wrap"><svg id="equityCurve" viewBox="0 0 700 140" aria-label="账户权益曲线"></svg><div id="equityCurveTip" class="equity-curve-tip"></div></div><h3>盈亏日历 / 逐日记录</h3>${table(tableRows,[['date','日期'],['daily_pnl_text','当日净盈亏'],['net_realized_text','当日净已实现盈亏'],['equity_text','权益'],['profit_text','累计净盈亏'],['fees_text','手续费'],['funding_fee_text','资金费'],['trades','成交数']])}<button id="exportDaily">导出逐日CSV</button><button id="exportFills">导出成交CSV</button>`);
      const plotted=days.filter(d=>d.equity!=null&&Number.isFinite(Number(d.equity)));
      if(plotted.length){
        const values=plotted.map(d=>Number(d.equity)),lo=Math.min(...values),hi=Math.max(...values);
        const px=i=>10+i/Math.max(1,plotted.length-1)*680,py=v=>125-(v-lo)/(hi-lo||1)*110;
        const pts=plotted.map((d,i)=>`${px(i).toFixed(2)},${py(Number(d.equity)).toFixed(2)}`).join(' ');
        const svg=$('equityCurve'),tip=$('equityCurveTip');
        svg.innerHTML=`<polyline points="${pts}" fill="none" stroke="#00ad85" stroke-width="2"/><line id="eqCross" y1="8" y2="132" stroke="var(--muted,#8895a6)" stroke-width="1" stroke-dasharray="3 3" opacity="0"/><circle id="eqDot" r="4" fill="#00ad85" stroke="var(--bg,#fff)" stroke-width="1.5" opacity="0"/><rect id="eqHit" x="0" y="0" width="700" height="140" fill="transparent" style="cursor:crosshair"/>`;
        const cross=$('eqCross'),dot=$('eqDot'),hit=$('eqHit'),wrap=svg.parentElement;
        hit.addEventListener('pointermove',ev=>{
          const rect=svg.getBoundingClientRect();
          const mx=(ev.clientX-rect.left)*700/(rect.width||1);
          const ix=plotted.length===1?0:Math.max(0,Math.min(plotted.length-1,Math.round((mx-10)/680*(plotted.length-1))));
          const d=plotted[ix],cx=px(ix),cy=py(Number(d.equity));
          cross.setAttribute('x1',cx);cross.setAttribute('x2',cx);cross.setAttribute('opacity','1');
          dot.setAttribute('cx',cx);dot.setAttribute('cy',cy);dot.setAttribute('opacity','1');
          const cls=v=>v==null||!Number.isFinite(Number(v))?'':Number(v)>=0?'up':'down';
          tip.innerHTML=`<strong>${esc(d.date)}</strong><div class="tip-row"><span>账户权益</span><b>${fmtNum(d.equity)} USDT</b></div><div class="tip-row"><span>当日净盈亏</span><b class="${cls(d.daily_pnl)}">${fmtSigned(d.daily_pnl)}</b></div><div class="tip-row"><span>累计净盈亏</span><b class="${cls(d.profit)}">${fmtSigned(d.profit)}</b></div><div class="tip-row"><span>净已实现盈亏</span><b class="${cls(d.net_realized)}">${fmtSigned(d.net_realized)}</b></div>`;
          tip.style.display='block';
          const anchor=cx*rect.width/700,maxL=Math.max(8,wrap.clientWidth-tip.offsetWidth-8);
          tip.style.left=Math.max(8,Math.min(maxL,anchor+14<=maxL?anchor+14:anchor-tip.offsetWidth-14))+'px';
          tip.style.top=Math.max(4,Math.min(wrap.clientHeight-tip.offsetHeight-4,(ev.clientY-rect.top)-32))+'px';
        });
        hit.addEventListener('pointerleave',()=>{cross.setAttribute('opacity','0');dot.setAttribute('opacity','0');tip.style.display='none';});
      }
      $('exportDaily').onclick=()=>download('paper-daily.csv',days);$('exportFills').onclick=()=>download('paper-fills.csv',analysis.ledger.fills);
    }catch(error){if(loading.active())message(error.message);}
    finally{loading.finish();}
  }
  async function settings(){
    dialog('模拟账户设置','');
    const loading=waitIn($('workbenchBody'),'rows');
    try{
      const response=await query('account.analysis');if(!loading.active())return;
      analysis=response;const l=analysis.ledger;
      dialog('模拟账户设置',`<p>停止策略、清空仓位及委托后才能修改；重置会归档旧账本。</p><form id="accountSettings">${label('目标账户余额 USDT',field('settingBalance',l.summary?.equity||analysis.risk.cash))}${label('手续费率',field('settingFee',l.fee_rate,'number','step="0.0001"'))}${label('撮合滑点跳数',field('settingSlippage',l.matching_settings.trade_slippage||0))}${label('账户刷新秒数',field('settingInterval',l.matching_settings.timer_interval||1))}<button type="submit">保存设置</button><button type="button" id="resetPaper">重置并归档历史</button></form>`);
      const submit=reset=>ctx.issue('account.configure',{values:{balance:Number($('settingBalance').value),fee_rate:Number($('settingFee').value),slippage:Number($('settingSlippage').value),interval:Number($('settingInterval').value),reset},confirmed:reset});
      $('accountSettings').onsubmit=e=>{e.preventDefault();submit(false);};
      $('resetPaper').onclick=()=>{if(confirm('确认重置后台PAPER账户并归档历史？'))submit(true);};
    }catch(error){if(loading.active())message(error.message);}
    finally{loading.finish();}
  }
  function adjustmentPosition(snapshot, id, live){
    if(!id)return null;
    const rows=live?readReal(snapshot).positions:snapshot?.positions;
    if(live&&rows===null)throw Error('实盘仓位暂不可用，请等待同步');
    const position=Array.isArray(rows)?rows.find(row=>row.id===id):null;
    if(!position)throw Error('该仓位已变化或不存在，请刷新后重试');
    if(live&&position.category!=='USDT-FUTURES')throw Error('当前配置界面仅支持USDT本位合约');
    return position;
  }
  function adjust(data){
    const live=view==='REAL',opening=raw(),openingView=view;
    let p;
    try{p=adjustmentPosition(opening,data.id,live);}
    catch(error){message(error.message);return;}
    // Use the clicked row for its instrument and scope. The standalone
    // leverage control has no row, so it uses the terminal's instrument.
    const symbol=p?.symbol||opening?.symbol;
    const mode=p?.mode||data.mode||input.mode;
    const selectedIdentity=row=>JSON.stringify([row.id,row.symbol,row.category,row.mode,row.side,row.created_ms]);
    function checkScope(){
      const latest=raw();
      if(view!==openingView||latest?.server_id!==opening?.server_id||latest?.engine_epoch!==opening?.engine_epoch||
         latest?.real_account?.account_id!==opening?.real_account?.account_id||
         latest?.real_account?.generation!==opening?.real_account?.generation)
        throw Error('账户上下文已变化，请重新选择仓位');
      if(!readReal(latest).ready)throw Error('实盘账户暂不可用，请等待同步');
      const current=adjustmentPosition(latest,data.id,true);
      if(p&&selectedIdentity(current)!==selectedIdentity(p))throw Error('该仓位已变化，请重新选择');
      if(!symbol||(!p&&latest?.symbol!==symbol))throw Error('当前合约已变化，请重新选择');
    }
    dialog((live?'实盘 '+(symbol||''):'PAPER')+' 杠杆与保证金',`<form id="marginForm">${label('范围',`<select id="managementMode"><option value="crossed" ${mode==='crossed'?'selected':''}>全仓 · 合约多空共享</option><option value="isolated" ${mode==='isolated'?'selected':''}>逐仓</option></select>`)}${label('方向',`<select id="managementSide"><option value="long" ${(p?.side||data.side)==='long'?'selected':''}>多仓</option><option value="short" ${(p?.side||data.side)==='short'?'selected':''}>空仓</option></select>`)}${label('操作',`<select id="managementOperation"><option value="leverage">调整杠杆</option><option value="add">增加逐仓保证金</option><option value="remove">减少逐仓保证金</option></select>`)}${label('目标倍数 / 保证金金额',field('managementValue',data.target||p?.leverage||5,'number','step="any"'))}<button type="submit">预览变更</button><button type="button" id="confirmManagement" disabled>确认并保存</button><pre id="managementPreview"></pre></form>`);
    management=null;
    if(live&&p){
      $('managementMode').disabled=true;
      $('managementSide').disabled=true;
    }
    const form=$('marginForm');
    let previewNo=0;
    form.oninput=()=>{previewNo++;management=null;$('confirmManagement').disabled=true;};
    form.onsubmit=async e=>{
      e.preventDefault();
      const confirmButton=$('confirmManagement'),attempt=++previewNo;
      management=null;
      confirmButton.disabled=true;
      try{
        if(live)checkScope();
        const mode=(live&&p)?p.mode:$('managementMode').value;
        const side=mode==='crossed'?'both':(live&&p)?p.side:$('managementSide').value;
        const operation=$('managementOperation').value,value=$('managementValue').value;
        const preview=await query(live?'real.margin.preview':'margin.preview',
          live?{ticket:{scope:{symbol,margin_mode:mode,pos_side:side},operation,value}}:{symbol,mode,side,operation,value:Number(value)});
        if(attempt!==previewNo||!form.isConnected||!$('workbenchDialog').open)return;
        if(live)checkScope();
        management=preview;
        $('managementPreview').textContent='变更前：'+preview.before+' → 变更后：'+preview.expected+' '+preview.currency+'\n'+preview.message;
        confirmButton.disabled=false;
      }catch(error){if(attempt===previewNo&&form.isConnected&&$('workbenchDialog').open)message(error.message);}
    };
    $('confirmManagement').onclick=async()=>{
      if(!management)return;
      const saved=management;
      management=null;
      $('confirmManagement').disabled=true;
      if(live){
        try{checkScope();}
        catch(error){message(error.message);return;}
        await realWrite('real.margin.commit',{quote_id:saved.quote_id,confirmation_token:saved.confirmation_token},
          '确认实盘 '+symbol+' 配置：'+saved.before+' → '+saved.expected+' '+saved.currency+'？',checkScope);
      }else ctx.issue('margin.commit',{token:saved.token,confirmed:true});
    };
  }
  function accounts(){
    const {real,ready}=readReal(raw());
    const owners=raw()?.paper_accounts||[];
    const activePaperId=raw()?.account_id||'SIM';
    const recoveryHtml=view==='PAPER'&&raw()?.recovery_blocked
      ? `<div class="account-recovery-banner"><div><strong>PAPER 重启恢复保护</strong><p>核对手动仓位后保留仓位并恢复操作；存在未知归属、活动委托或账本异常时仍会拒绝。</p></div><button id="ackPaperRecovery" type="button" class="account-danger-btn">保留仓位并恢复</button></div>`
      : '';
    const paperHtml=owners.length
      ? `<section class="account-section">
          <div class="account-section-head">
            <div><h3>独立模拟账户</h3><p class="account-section-note">切换只改变当前显示，各账户策略继续并行运行</p></div>
            <button id="viewPaper" type="button" hidden>模拟账户</button>
          </div>
          <div class="account-list">${owners.map(a=>{
            const isCurrent=view==='PAPER'&&a.id===activePaperId;
            const running=a.strategies.filter(s=>s.trading).map(s=>s.name).join('、')||'暂无运行策略';
            const equity=a.equity==null?'—':(Math.round(Number(a.equity)*1e4)/1e4).toLocaleString('en-US',{minimumFractionDigits:0,maximumFractionDigits:4});
            const isReady=a.status==='ready';
            return `<div class="account-item ${isCurrent?'is-active':''}">
              <div class="account-item-main">
                <div class="account-item-title"><span class="account-dot" data-ready="${isReady}"></span><strong>${esc(a.name)}</strong>${isCurrent?'<span class="account-badge">当前</span>':''}</div>
                <div class="account-item-meta">${esc(isReady?'在线':'启动中 / 暂不可达')} · ${esc(running)}</div>
              </div>
              <div class="account-item-side">
                <div class="account-item-equity num">${esc(equity)} <small>USDT</small></div>
                <button type="button" class="account-switch-btn ${isCurrent?'is-current':''}" data-paper-owner="${esc(a.id)}">${isCurrent?'当前账户':'切换'}</button>
              </div>
            </div>`;
          }).join('')}</div>
          <div id="createPaperDrawer" class="account-create-drawer">
            <button id="toggleCreatePaper" type="button" class="account-create-toggle" aria-expanded="false" aria-controls="createPaperBody">
              <span class="account-create-head">新建独立模拟账户</span>
              <svg class="account-create-chevron" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
                <path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
              </svg>
            </button>
            <div id="createPaperBody" class="account-create-body" aria-hidden="true" inert>
              <div class="account-create-body-inner">
                <form id="createPaperOwner" class="account-create-form">
                  <div class="account-create-grid">
                    <label class="account-field"><span>账户名称</span>${field('paperOwnerName','模拟账户'+(owners.length+1),'text','maxlength="40"')}</label>
                    <label class="account-field"><span>初始余额 (USDT)</span>${field('paperOwnerBalance',100,'number','min="0.01" max="1000000000" step="0.01"')}</label>
                    <button type="submit" class="account-create-btn">创建独立模拟账户</button>
                  </div>
                </form>
              </div>
            </div>
          </div>
        </section>`
      : `<section class="account-section">
          <div class="account-section-head">
            <div><h3>模拟账户</h3><p class="account-section-note">独立沙盒资金与策略运行环境</p></div>
            <button id="viewPaper" type="button" class="account-switch-btn ${view==='PAPER'?'is-current':''}">${view==='PAPER'?'当前使用':'切换到模拟'}</button>
          </div>
        </section>`;
    const realStatus=real?.status||'DISCONNECTED';
    const realHtml=`<section class="account-section account-real-card ${view==='REAL'?'is-active':''}">
        <div class="account-section-head">
          <div class="account-real-title">
            <h3>Bitget 实盘账户</h3>
            <span id="realStatus" class="account-status-pill" data-status="${esc(realStatus)}">${esc(realStatus)}</span>
          </div>
          <div class="account-real-actions">
            <button id="connectReal" type="button" class="account-ghost-btn">刷新</button>
            <button id="viewReal" type="button" class="account-switch-btn ${view==='REAL'?'is-current':''}">${view==='REAL'?'当前使用':'切换到实盘'}</button>
          </div>
        </div>
        <p id="realError" class="account-error">${esc(real?.error||'')}</p>
        <div id="realAccountSummary" class="account-real-metrics"></div>
      </section>`;
    dialog('账户切换',`<div class="account-switcher">${recoveryHtml}${paperHtml}${realHtml}</div>`);
    if(owners.length){
      document.querySelectorAll('[data-paper-owner]').forEach(button=>button.onclick=async()=>{
        try{await ctx.selectAccount(button.dataset.paperOwner);view='PAPER';accountChanged();$('workbenchDialog').close();ctx.render();}
        catch(error){message(error.message);}
      });
      const drawer=$('createPaperDrawer'),toggle=$('toggleCreatePaper'),drawerBody=$('createPaperBody');
      if(drawer&&toggle&&drawerBody){
        toggle.onclick=()=>{
          const open=drawer.classList.toggle('is-open');
          toggle.setAttribute('aria-expanded',String(open));
          drawerBody.setAttribute('aria-hidden',String(!open));
          drawerBody.inert=!open;
        };
      }
      $('createPaperOwner').onsubmit=async e=>{
        e.preventDefault();const button=e.currentTarget.querySelector('button[type="submit"]');button.disabled=true;
        try{
          const created=await ctx.createAccount($('paperOwnerName').value,Number($('paperOwnerBalance').value));
          const deadline=Date.now()+10000;
          while(!raw()?.paper_accounts?.some(a=>a.id===created.id)&&Date.now()<deadline)await new Promise(resolve=>setTimeout(resolve,100));
          accounts();message(created.name+'已创建，独立核心正在启动');
        }
        catch(error){message(error.message);}
        finally{button.disabled=false;}
      };
    }
    updateRealSummary(real,ready);
    if($('ackPaperRecovery')){
      $('ackPaperRecovery').onclick=()=>{if(confirm('确认已核对当前手动PAPER仓位，保留仓位并解除本次重启恢复保护？'))ctx.issue('recovery.ack',{confirmed:true});};
    }
    $('viewPaper').onclick=()=>{view='PAPER';viewGeneration++;requestNo++;input={mode:'crossed',type:'limit',operation:'open',quantity:'',price:''};quote=null;ctx.render();$('workbenchDialog').close();requestPreview();};
    $('viewReal').onclick=()=>{view='REAL';viewGeneration++;requestNo++;quote=null;input={mode:'crossed',type:'limit',operation:'open',quantity:'',price:''};ctx.render();$('workbenchDialog').close();requestPreview();};
    $('connectReal').onclick=async()=>{try{const result=await query('real.connect',{source:'secret_manager'});message(result.message);}catch(error){message(error.message);}};
  }
  function updateRealSummary(real,ready){
    const snapshot=raw();
    const key=JSON.stringify([snapshot?.server_id,snapshot?.engine_epoch,real?.account_id,real?.generation]);
    if(realSummary.key!==key)realSummary={key};
    if(ready){
      realSummary.account=mergePollFields(realSummary.account,real.account);
      realSummary.positions=mergePollFields(realSummary.positions,real.positions_by_category);
    }
    if(real?.funding_account?.status==='READY')realSummary.funding=mergePollFields(realSummary.funding,real.funding_account);
    if(!$('realAccountSummary'))return;
    const a=realSummary.account||{},f=realSummary.funding||{},identity=real?.account_identity||{};
    const owner=identity.is_subaccount===true?'子账户':identity.is_subaccount===false?'主账户':'账户归属待核对';
    const rows=[['账户',owner],['统一交易账户权益 USDT',a.display_equity??'—'],
      ['统一交易账户 USDT 可用',a.available??'—'],['资金账户 USDT 可用',f.status==='READY'?(f.usdt_available??'—'):'未就绪'],
      ['合约仓位 · USDT / USDC / 币本位',['USDT-FUTURES','USDC-FUTURES','COIN-FUTURES'].map(k=>realSummary.positions?.[k]??'—').join(' / ')]];
    $('realAccountSummary').innerHTML=rows.map(([label,value])=>`<span>${esc(label)}<b>${esc(value)}</b></span>`).join('');
  }
  async function transferWindow(){
    if(view!=='REAL'){message('请先切换到实盘账户');return;}
    dialog('账户划转',`<p>当前API账户内的USDT划转</p><form id="transferForm">${label('划转方向','<select id="transferDirection"><option value="spot">资金账户 → 统一交易账户</option><option value="uta">统一交易账户 → 资金账户</option></select>')}${label('币种','<input value="USDT" readonly>')}${label('金额 USDT','<input id="transferAmount" type="number" min="0.00000001" step="0.00000001" inputmode="decimal" placeholder="输入划转金额">')}<p class="transfer-note">仅在当前账户内部划转，不借款。请预览后核对方向、金额并确认。</p><div class="workbench-actions"><button id="previewTransfer" type="button">预览划转</button><button id="commitTransfer" type="button" disabled>确认划转</button><button id="refreshTransfer" type="button">刷新余额</button></div><pre id="transferPreview" class="transfer-preview">尚未提交划转</pre></form>`);
    let quote=null,busy=false,unresolved=false;
    const output=()=> $('transferPreview');
    const caption=q=>q.payload.fromType==='spot'?'资金账户 → 统一交易账户':'统一交易账户 → 资金账户';
    const show=q=>{if(output())output().textContent=`${caption(q)}\n金额：${q.payload.amount} USDT\n${q.message||'预览有效期30秒，尚未提交'}${q.transfer_id?'\n划转编号：'+q.transfer_id:''}\nclientOid：${q.payload.clientOid}`;};
    function invalidate(){quote=null;if($('commitTransfer'))$('commitTransfer').disabled=true;}
    $('transferForm').onsubmit=e=>e.preventDefault();
    $('transferDirection').onchange=invalidate;$('transferAmount').oninput=invalidate;
    $('refreshTransfer').onclick=async()=>{
      const button=$('refreshTransfer'),loading=waitIn($('transferForm'));
      button.disabled=true;
      try{const r=await query('real.refresh');if(loading.active())message(r.message);}
      catch(e){if(loading.active())message(e.message);}
      finally{loading.finish();button.disabled=false;}
    };
    $('previewTransfer').onclick=async()=>{
      if(busy||unresolved)return;busy=true;invalidate();$('previewTransfer').disabled=true;
      try{
        const source=$('transferDirection').value;
        quote=await query('real.transfer.preview',{ticket:{fromType:source,toType:source==='spot'?'uta':'spot',amount:$('transferAmount').value}});
        show(quote);if($('commitTransfer'))$('commitTransfer').disabled=false;
        const id=quote.quote_id;setTimeout(()=>{if(quote?.quote_id===id)invalidate();},Math.max(0,(quote.expires_at-serverNow())*1000));
      }catch(e){if(output())output().textContent=e.message;}
      finally{busy=false;if($('previewTransfer'))$('previewTransfer').disabled=false;}
    };
    $('commitTransfer').onclick=async()=>{
      if(!quote||busy||unresolved)return;
      const saved=quote;
      if(!(await confirmOperation(`${caption(saved)}\n金额 ${saved.payload.amount} USDT`)))return;
      if(quote?.quote_id!==saved.quote_id||serverNow()>saved.expires_at){invalidate();if(output())output().textContent='预览已过期，请重新预览。';return;}
      busy=true;invalidate();$('previewTransfer').disabled=true;
      try{
        const s=raw(),r=await ctx.api('/v1/commands','POST',{action:'real.transfer.commit',server_id:s.server_id,engine_epoch:s.engine_epoch,
          environment:'REAL',account_id:s.real_account.account_id,view:'REAL',quote_id:saved.quote_id,confirmation_token:saved.confirmation_token,
          confirmed:true,expires_at:serverNow()+30,request_id:crypto.randomUUID()});
        show(r);unresolved=['unknown','submitting'].includes(r.phase);
      }catch(e){
        unresolved=true;
        try{
          const receipt=await query('real.transfer.status',{quote_id:saved.quote_id});
          if(receipt.phase==='prepared'){unresolved=false;if(output())output().textContent='后台确认本笔尚未提交，请重新预览。';}
          else{show(receipt);unresolved=['unknown','submitting'].includes(receipt.phase);}
        }catch(reconcileError){if(output())output().textContent=`结果尚未确认，请核对原划转。\nclientOid：${saved.payload.clientOid}\n${e.message}`;}
      }
      finally{busy=false;if($('previewTransfer'))$('previewTransfer').disabled=unresolved;}
    };
    const transferHistoryLoading=waitIn($('transferForm'));
    try{
      const r=await query('real.transfer.list'),pending=r.tickets.find(t=>['unknown','submitting'].includes(t.phase));
      if(transferHistoryLoading.active()&&pending){unresolved=true;show(pending);if($('previewTransfer'))$('previewTransfer').disabled=true;}
    }catch(e){if(transferHistoryLoading.active()&&output())output().textContent=e.message;}
    finally{transferHistoryLoading.finish();}
  }
  function jobForm(kind){
    const s=raw(),now=new Date(),start=new Date(now-86400000*3);
    const stamp=d=>new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
    const templates=s?.templates||[];
    const templateOptions=templates.map(t=>`<option value="${esc(t.class_name)}">${esc(t.title)}</option>`).join('');
    const curSym=activeSymbol();
    const syms=new Set([...(s?.symbols||[]).map(item=>item.symbol).filter(Boolean),curSym]);
    const tickFor=sym=>{
      const latest=raw(),item=latest?.symbols?.find(row=>row.symbol===sym);
      return Number(item?.price_step||latest?.instrument_specs?.[sym]?.priceMultiplier)||0.1;
    };
    const symOpts=[...syms].map(sym=>`<option value="${esc(sym)}"${sym===curSym?' selected':''}>${esc(sym)}</option>`).join('');
    const backtestFields=label('策略模板',`<select id="jobClass">${templateOptions}</select>`)+
      label('初始资金',field('jobCapital',100000))+
      label('手续费率',field('jobFee',.0006,'number','step="any"'))+
      label('滑点',field('jobSlippage',0,'number','step="any" min="0"'))+
      label('滑点比例 %',field('jobSlippageRate',0,'number','step="any" min="0"'))+
      label('合约乘数',field('jobSize',1,'number','step="any" min="0" required'))+
      label('最小价格变动',field('jobTick',tickFor(curSym),'number','step="any" min="0"'))+
      label('策略参数 JSON','<textarea id="jobParameters" rows="5"></textarea>');
    const dataActions=`<div class="workbench-actions">
      <button type="button" data-data-job="data.query">查看历史</button><button type="button" data-data-job="data.download">下载真实历史</button>
      <button type="button" data-data-job="data.sync">归档同步到后台数据库</button><button type="button" data-data-job="data.delete">删除后台所选周期</button>
      <button type="button" id="syncBatch">批量同步全部自选/已有币种</button><button type="button" id="importCsv">导入CSV</button>
      <button type="button" id="dataOverview">刷新数据库总览</button></div><input id="csvFile" type="file" accept=".csv" hidden><div id="databaseOverview"></div>`;
    dialog(kind==='backtest'?'CTA 回测':'历史数据管理',`<p>任务在后台独立进程运行，关闭GUI仍继续；支持取消。</p><form id="jobForm">
      ${label('交易合约',`<select id="jobSymbol"${kind==='backtest'?' aria-describedby="jobCoverage"':''}>${symOpts}</select>`)}
      ${kind==='backtest'?'<small id="jobCoverage" role="status"></small>':''}
      ${label('周期','<select id="jobInterval"><option value="1m">1分钟</option><option value="1h">1小时</option></select>')}
      ${label('开始时间（本机时间）',field('jobStart',stamp(start),'datetime-local'))}${label('结束时间（本机时间）',field('jobEnd',stamp(now),'datetime-local'))}
      ${kind==='backtest'?backtestFields+`<button type="submit"${templates.length?'':' disabled'}>开始回测</button>`:dataActions}
      </form><div id="jobList"></div><section id="jobResult"></section>`);
    const symbolSelect=$('jobSymbol');
    const base=()=>({kind,symbol:symbolSelect.value||activeSymbol(),interval:$('jobInterval').value,
      start:new Date($('jobStart').value).toISOString(),end:new Date($('jobEnd').value).toISOString()});
    if(kind==='backtest'){
      const jobClass=$('jobClass'),jobTick=$('jobTick');
      const defaults=()=>{
        const tpl=templates.find(t=>t.class_name===jobClass.value);
        $('jobParameters').value=JSON.stringify(tpl?.defaults||{},null,2);
      };
      defaults();jobClass.onchange=defaults;
      jobTick.oninput=()=>{jobTick.dataset.manual='1';};
      symbolSelect.onchange=()=>{
        jobTick.dataset.manual='';
        jobTick.value=String(tickFor(symbolSelect.value));
        updateJobCoverage();
      };
      updateJobCoverage();
      $('jobForm').onsubmit=e=>{
        e.preventDefault();
        try{
          if(!jobClass.value)throw Error('请选择策略模板');
          const size=Number($('jobSize').value),slippage=Number($('jobSlippage').value);
          const slippageRate=Number($('jobSlippageRate').value)/100;
          if(size<=0)throw Error('合约乘数必须大于0');
          if(slippage&&slippageRate)throw Error('滑点与滑点比例只能填写一项');
          ctx.issue('job.start',{job:{...base(),class_name:jobClass.value,capital:Number($('jobCapital').value),
            rate:Number($('jobFee').value),slippage,size,...(slippage?{}:{slippage_rate:slippageRate}),
            pricetick:Number(jobTick.value||tickFor(symbolSelect.value)),parameters:JSON.parse($('jobParameters').value)}});
        }catch(error){message(error.message);}
      };
    }else{
      document.querySelectorAll('[data-data-job]').forEach(b=>b.onclick=()=>{const action=b.dataset.dataJob,targetSym=$('jobSymbol')?.value||activeSymbol();if(action==='data.delete'&&!confirm(`确认删除后台数据库 ${targetSym} 所选周期全部记录？公共归档将保留。`))return;ctx.issue('job.start',{job:{...base(),kind:action,confirmed:action==='data.delete'}});});
      const output=$('databaseOverview'),button=$('dataOverview');
      let overview=s?.data_overview;
      output.onclick=e=>{
        const target=e.target.closest('[data-overview-symbol]');
        if(!target)return;
        const sym=target.dataset.overviewSymbol;
        if(!syms.has(sym)){symbolSelect.add(new Option(sym,sym));syms.add(sym);}
        symbolSelect.value=sym;
      };
      $('syncBatch').onclick=()=>{
        const favorites=typeof favoriteSymbols==='undefined'?[]:[...favoriteSymbols];
        const latest=raw()?.data_overview;
        const available=(latest?.updated_at??0)>(overview?.updated_at??0)?latest:overview;
        const symbols=[...new Set([...favorites,...overviewRows(available).map(row=>row.symbol)].filter(Boolean))];
        if(symbols.length)ctx.issue('job.start',{job:{kind:'data.sync_batch',symbols}});
        else message('暂无自选或已有历史数据的合约');
      };
      if(overview?.status==='ready'||overviewRows(overview).length)renderOverview(output,overview);
      button.onclick=async()=>{
        const loading=waitIn(output.parentElement,output.textContent.trim()?null:'rows');
        button.disabled=true;
        try{
          const result=await query('data.overview');
          if(loading.active()){overview=result;renderOverview(output,overview);}
        }
        catch(error){if(loading.active())message(error.message);}
        finally{loading.finish();button.disabled=false;}
      };
      $('importCsv').onclick=()=>$('csvFile').click();$('csvFile').onchange=async()=>{const file=$('csvFile').files[0];if(file){const targetSpec={...base(),kind:'data.import'};try{const response=await fetch('/v1/imports?paper_account='+encodeURIComponent(raw().account_id||'SIM'),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'text/csv','X-Paper-Client':'terminal-v1'},body:file});const result=await response.json();if(!response.ok)throw Error(result.detail);ctx.issue('job.start',{job:{...targetSpec,upload_id:result.upload_id}});}catch(error){message(error.message);}}};
      button.click();
    }
    updateJobs();
  }
  function updateJobCoverage(){
    const hint=$('jobCoverage');
    if(!hint)return;
    const sym=$('jobSymbol').value,rows=raw()?.data_overview?.database||emptyRows;
    const previous=coverageByHint.get(hint);
    if(previous?.rows===rows&&previous.sym===sym)return;
    coverageByHint.set(hint,{rows,sym});
    const coverage=rows.find(row=>shortSymbol(row.symbol)===sym&&row.interval==='1m'&&row.start&&row.end);
    const text=coverage?`可用区间：${coverage.start} 至 ${coverage.end}`:'暂无本地 1m 数据';
    if(hint.textContent!==text)hint.textContent=text;
  }
  function overviewRows(overview){
    const database=(overview?.database||[]).map(row=>({...row,symbol:shortSymbol(row.symbol)}));
    const archiveMap={...(overview?.archive?.exists?{BTCUSDT:overview.archive}:{}),...overview?.archives};
    const archives=Object.entries(archiveMap).filter(([,row])=>row.exists!==false)
      .map(([sym,row])=>({interval:'—',count:'—',start:'—',end:'—',...row,symbol:shortSymbol(sym),archive:true}));
    return [...database,...archives];
  }
  function renderOverview(output,overview){
    const rows=overviewRows(overview);
    const columns=[['symbol','合约',sym=>`<button type="button" data-overview-symbol="${esc(sym)}">${esc(sym)}</button>`],
      ['interval','周期'],['count','K线数'],['start','开始'],['end','结束']];
    output.innerHTML=`<h3>后台数据库</h3>${table(rows.filter(row=>!row.archive),columns)}
      <h3>公共归档</h3>${table(rows.filter(row=>row.archive),columns)}`;
  }
  function updateJobs(){
    const list=$('jobList');
    if(!list||!$('workbenchDialog').open)return;
    const jobs=raw()?.jobs||emptyRows,previous=jobsByList.get(list);
    if(previous?.jobs===jobs)return;
    const markup=jobs.map(j=>{
      const progress=j.progress?.total?`${j.progress.done??0}/${j.progress.total}`:'';
      const caption=[shortSymbol(j.symbol||j.vt_symbol),j.kind,j.class_name,j.interval,j.state,progress,j.progress?.current].filter(Boolean).join(' · ');
      return `<button type="button" data-job="${esc(j.id)}">${esc(caption)}</button>${j.state==='running'?`<button type="button" data-job-cancel="${esc(j.id)}">取消任务</button>`:''}`;
    }).join('');
    if(!previous){
      list.onclick=e=>{
        const cancel=e.target.closest('[data-job-cancel]'),job=e.target.closest('[data-job]');
        if(cancel)ctx.issue('job.cancel',{job_id:cancel.dataset.jobCancel});
        if(job){currentJob=job.dataset.job;showResult();}
      };
    }
    if(previous?.markup!==markup)list.innerHTML=markup;
    jobsByList.set(list,{jobs,markup});
    if(currentJob)showResult();
  }
  async function showResult(){
    let job=raw()?.jobs?.find(j=>j.id===currentJob);if(!job)return;
    const key=JSON.stringify([job.id,job.state,job.has_result,job.error]);
    if($('jobResult').dataset.key===key)return;$('jobResult').dataset.key=key;
    if(job.has_result){
      const output=$('jobResult');
      const loading=waitIn(output,output.textContent.trim()?null:'rows');
      try{job=await ctx.api('/v1/jobs/'+job.id);if(currentJob!==job.id||!loading.active())return;}
      catch(error){if(loading.active()&&output.dataset.key===key){output.textContent=error.message;output.dataset.key='';}return;}
      finally{loading.finish();}
    }
    const r=job.result;
    if(!r){
      const output=$('jobResult');
      output.textContent=job.error||job.state;
      return;
    }
    if(r.statistics){
      const sym=shortSymbol(r.symbol||job.symbol||job.vt_symbol);
      const dateRange=job.start&&job.end?`${new Date(job.start).toLocaleString('zh-CN',{hour12:false})} 至 ${new Date(job.end).toLocaleString('zh-CN',{hour12:false})}`:'';
      const heading=['回测结果',sym,job.class_name,dateRange].filter(Boolean).join(' · ');
      const trades=r.trades.map(row=>({...row,symbol:row.symbol||sym}));
      $('jobResult').innerHTML=`<h3>${esc(heading)}</h3><p>原生 CTA 历史引擎；不包含普通PAPER保证金/强平模型。</p><div class="workbench-summary">${Object.entries(r.statistics).map(([k,v])=>`<span>${esc(k)}<b>${esc(v)}</b></span>`).join('')}</div><h3>逐日收益</h3>${table(r.daily,[['date','日期'],['net_pnl','净盈亏'],['balance','权益'],['drawdown','回撤']])}<h3>成交</h3>${table(trades,[['symbol','合约'],['time','时间'],['direction','方向'],['offset','开平'],['price','价格'],['volume','数量']])}<button id="exportBacktest">导出逐日CSV</button><button id="exportBacktestTrades">导出成交CSV</button><details><summary>回测日志</summary><pre>${esc(r.logs.join('\n'))}</pre></details>`;
      const csvPrefix=sym?`backtest-${sym}`:'backtest';
      $('exportBacktest').onclick=()=>download(`${csvPrefix}-daily.csv`,r.daily);
      $('exportBacktestTrades').onclick=()=>download(`${csvPrefix}-trades.csv`,trades);
    }else if(r.bars){
      const sym=r.symbol||activeSymbol();
      $('jobResult').innerHTML=`<h3>历史K线 ${r.count} 根 · ${esc(sym)} · ${esc(r.source)}</h3>${table(r.bars,[['time','UTC秒'],['open','开'],['high','高'],['low','低'],['close','收'],['volume','量']])}<button id="exportBars">导出CSV</button><button id="useHistoryChart">在当前图表查看</button>`;
      $('exportBars').onclick=()=>download(`${sym.toLowerCase()}-bars.csv`,r.bars.map(b=>({symbol:sym,...b})));$('useHistoryChart').onclick=async()=>{try{window.__remoteHistoryBars={symbol:sym,bars:r.bars,period:r.interval};if(sym&&sym!==raw()?.symbol&&typeof ctx.selectSymbol==='function')await ctx.selectSymbol(sym);document.documentElement.dataset.view='chart';state.expanded=true;bars=r.bars;ctx.render();$('workbenchDialog').close();}catch(error){message(error.message);}};
    }else $('jobResult').textContent=JSON.stringify(r,null,2);
  }
  function project(s){
    const signature=JSON.stringify([view,s.server_id,s.engine_epoch,s.symbol,view==='REAL'?s.real_account?.account_id:s.account_id||'SIM',s.paper_epoch,input.mode,
      view==='REAL'?s.real_account?.settings:s.paper_management?.settings]);
    if(settingsSignature&&signature!==settingsSignature){quote=null;settingsPending=true;requestPreview();}
    settingsSignature=signature;
    const {real,ready,positions}=readReal(s);
    if(view==='REAL'){
      const positionsKnown=positions!==null,ordersKnown=ready&&Array.isArray(real.orders),
        fillsKnown=ready&&Array.isArray(real.fills);
      const fills=fillsKnown?real.fills:null;
      if(fills!==realFills||s.symbol!==realMarksSymbol){
        realFills=fills;realMarksSymbol=s.symbol;
        realMarks=fills?.filter(f=>f.time).map(f=>({symbol:f.symbol||s.symbol,time:Date.parse(f.time)/1000,price:f.price,buy:f.buy,strategy:'REAL',route:'BITGET'}))??null;
      }
      return {...s,environment:'REAL',account_id:real.account_id,accountGeneration:real.generation,route:'BITGET',guard:['REAL',s.engine_epoch,real.account_id],account:ready&&real.account||emptyRealAccount,
        positions:positions??emptyRows,positionsKnown,orders:ordersKnown?real.orders:emptyRows,ordersKnown,fills:fills??emptyRows,fillsKnown,
        marks:realMarks,
        logs:real.logs||[],paper_management:null,recovery_blocked:false,recovery_reason:'',templates:[],paper_readiness:null,
        fundingAccount:real.funding_account,manualTransfers:real.manual_transfers,strategies:real.strategies||[],form:{...input,...(quote?.form||{}),leverage:quote?.form?.leverage||'—',quantityStep:quote?.form?.quantityStep||s.instrument_specs?.[s.symbol]?.quantityMultiplier||'0.0001',pending:settingsPending,enabled:!settingsPending&&!!real.manual_trading?.enabled&&ready&&!!quote?.form?.enabled},read_only:false};
    }
    const closePos=input.operation==='close'?(s.positions||[]).find(p=>p.id===input.positionId):null;
    const sameSym=!closePos?.symbol||closePos.symbol===s.symbol;
    const qPrice=quote?.price!=null&&quote.price!==''?String(quote.price):'';
    return {...s,...(window.__remoteHistoryBars&&window.__remoteHistoryBars.symbol===s.symbol?{bars:window.__remoteHistoryBars.bars,period:window.__remoteHistoryBars.period}:{}),marks:filter?s.marks.filter(m=>m.strategy===filter):s.marks,
      form:{...s.form,...(quote||{}),...input,price:input.price||qPrice||(sameSym?s.form.price:''),closePosition:input.positionId||null,
            pending:settingsPending,enabled:!ctx.locked()&&!settingsPending&&s.form.enabled&&(!s.recovery_blocked||input.operation==='close')}};
  }
  function refreshDialog(){
    if(!$('workbenchDialog').open)return;
    updateJobCoverage();
    updateJobs();
    if($('realStatus')){
      const {real,ready}=readReal(raw());
      const status=real.status||'DISCONNECTED',error=real.error||'';
      if($('realStatus').textContent!==status)$('realStatus').textContent=status;
      if($('realError').textContent!==error)$('realError').textContent=error;
      updateRealSummary(real,ready);
    }
  }
  function lock(){
    const readonly=false,connected=document.documentElement.dataset.connected==='true';
    if(connected&&($('workbenchDialog').open||$('remoteManager')?.open))return;
    const {real,ready,positions}=readReal(raw());
    const sidebarOpen=!$('tradeSidebar')?.inert;
    const actions='#bottomPanels:not([inert]) :is([data-adjust],[data-close],[data-cancel]),.orders-panel :is([data-cancel],.link-btn)';
    if(sidebarOpen)document.querySelectorAll('#orderForm input,#orderForm select,#orderForm button').forEach(e=>{if(!['longAction','shortAction','sizeRange'].includes(e.id))e.disabled=readonly||!connected;});
    document.querySelectorAll(actions).forEach(e=>e.disabled=readonly||!connected||
      (view==='REAL'&&(e.hasAttribute('data-cancel')?(!ready||!Array.isArray(real.orders)):positions===null)));
    if(sidebarOpen&&(readonly||!connected||ctx.locked()))document.querySelectorAll('#longAction,#shortAction').forEach(e=>e.disabled=true);
    $('accountRoute').disabled=false;$('accountRoute').title='切换本窗口账户视图';
    document.documentElement.dataset.accountView=view;
    if(view==='REAL'){
      const disabled=!connected||!raw()?.real_account?.manual_trading?.enabled;
      if(sidebarOpen){
        $('closePosition').disabled=!connected||positions===null;
        $('leverageBtn').disabled=disabled;document.querySelector('[data-operation=close]').disabled=disabled;document.querySelector('[data-type=market]').disabled=disabled;
      }
      document.querySelectorAll('#bottomPanels:not([inert]) [data-close]').forEach(e=>{e.disabled=e.disabled||disabled;e.title=e.disabled?'请先连接并启用实盘账户':'选择此仓位平仓';});
    }
    if(sidebarOpen){$('remoteManage').hidden=view==='REAL';$('runningStrategy').disabled=view==='REAL';}
  }
  document.addEventListener('workbench:panel-visibility',event=>{
    if(event.target===$('tradeSidebar')&&previewPending){
      if(event.target.inert){clearTimeout(queryTimer);requestNo++;}
      else if(raw())requestPreview();
    }
    lock();
  });
  let realBusy=false,realPending=null;
  async function realWrite(action,extra,description,checkBeforeSend){
    if(realBusy){message('上一项操作正在处理');return;}
    if(realPending?.unresolved&&action==='real.order.place'){message('上一笔委托结果未知，请先核对原单');return;}
    const original=raw(),identity=[view,original?.server_id,original?.engine_epoch,original?.real_account?.account_id].join('|');
    realBusy=true;ctx.render();
    try{
      if(!(await confirmOperation(description)))return;
      checkBeforeSend?.();
      const s=raw();
      if(identity!==[view,s?.server_id,s?.engine_epoch,s?.real_account?.account_id].join('|'))throw Error('账户或运行上下文已变化，请重新预览');
      if(extra.quote_id)realPending={id:extra.quote_id,action:action==='real.margin.commit'?'real.margin.status':'real.order.status',unresolved:true};
      const result=await ctx.api('/v1/commands','POST',{action,server_id:s.server_id,engine_epoch:s.engine_epoch,
        environment:'REAL',account_id:s.real_account.account_id,view:'REAL',expires_at:serverNow()+30,confirmed:true,request_id:crypto.randomUUID(),...extra});
      if(['filled','cancelled','rejected','expired','confirmed','failed'].includes(result.phase||result.status))realPending=null;
      else if(realPending)realPending.unresolved=['unknown','submitting','confirming'].includes(result.phase||result.status);
      message(result.error||result.message||({live:'委托已受理',cancelled:'已撤单',rejected:'委托被拒绝',filled:'已成交',unknown:'委托结果待核对'}[result.phase]||result.phase));
      query('real.refresh').catch(()=>{});quote=null;requestPreview();
    }catch(e){message(e.message);}finally{realBusy=false;ctx.render();}
  }
  setInterval(async()=>{
    if(view!=='REAL'||realBusy||!realPending)return;
    const pending=realPending;
    try{const r=await query(pending.action,{quote_id:pending.id});if(realPending===pending&&['filled','cancelled','rejected','expired','confirmed','failed'].includes(r.phase||r.status)){realPending=null;message(r.error||r.message||r.phase);requestPreview();}}
    catch(e){}
  },3000);
  function realCommand(data){
    if(data.action==='adjust'){adjust(data);return true;}
    if(data.action==='close_position'){
      const p=readReal(raw()).positions?.find(p=>p.id===data.id);
      if(!p){message('仓位已变化，请重新选择');return true;}
      input={...input,mode:p.mode,positionId:p.id,side:p.side,operation:'close',quantity:String(p.available),percentage:null,...(p.symbol&&p.symbol!==currentTicketSymbol()?{price:''}:{})};
      quote=null;ctx.render();requestPreview();return true;
    }
    if(data.action==='cancel_all'){message('请逐笔核对并撤销实盘委托');return true;}
    if(['inputs','bbo','fraction'].includes(data.action)){
      if(data.action==='inputs'){
        const previous=input.operation;
        input={...input,...data,percentage:null};
        if(input.operation==='close'){
          const p=readReal(raw()).positions?.find(p=>p.id===input.positionId);
          if(p)input={...input,mode:p.mode,side:p.side,...(previous!=='close'?{quantity:String(p.available),percentage:100}:{})};
        }
      }
      if(data.action==='bbo')input.price=String((data.side==='bid'?raw().bids:raw().asks)[0]?.price||'');
      if(data.action==='fraction')input={...input,...ticket(),quantity:'',percentage:Number(data.value),sizeSide:data.side};
      quote=null;ctx.render();requestPreview();return true;
    }
    if(data.action==='order'){
      const q=quote?.quotes?.[data.side];
      if(!q){message(quote?.errors?.[data.side]||'请等待订单预览');return true;}
      if(data.type!==q.payload.orderType||data.mode!==q.payload.marginMode||Number(data.quantity)!==Number(q.payload.qty)||
         (data.type==='limit'&&Number(data.price)!==Number(q.payload.price))||data.operation!==q.ticket.operation||
         (data.operation==='close'&&data.positionId!==q.ticket.positionId)){
        quote=null;message('输入已变化，正在重新预览，请核对后提交');realCommand({...data,action:'inputs'});return true;
      }
      const close=q.ticket?.operation==='close',label=close?(data.side==='long'?'卖出平多':'买入平空'):(data.side==='long'?'买入开多':'卖出开空');
      const qSym=q.payload?.symbol||q.ticket?.symbol||activeSymbol();
      realWrite('real.order.place',{quote_id:q.quote_id,confirmation_token:q.confirmation_token},`确认实盘${label}？\n${qSym} · ${q.payload.qty} ${baseCoin(qSym)} · ${q.payload.orderType==='market'?'市价':q.payload.price+' USDT'}`);return true;
    }
    if(data.action==='cancel'){
      const {real,ready}=readReal(raw());
      const ord=(ready&&Array.isArray(real.orders)?real.orders:[]).find(o=>o.id===data.id);
      const sym=ord?.symbol||'';
      const sideLabel=ord?(ord.buy?'买入':'卖出'):'';
      const qtyPart=ord&&ord.qty!=null?`${ord.qty} ${baseCoin(sym)}`:'';
      const pricePart=ord&&ord.price!=null?`@ ${ord.price} USDT`:'';
      const details=[sym,sideLabel,qtyPart,pricePart,data.id?`ID:${data.id}`:''].filter(Boolean).join(' · ');
      realWrite('real.order.cancel',{order_id:data.id},`确认撤销该笔实盘委托？\n${details}`);
      return true;
    }
    return true;
  }
  function command(data){
    if(data.action==='settings'){
      if(window.RemoteDesktop){
        window.RemoteDesktop.open(JSON.stringify({action:'settings'}));
        return true;
      }
      dialog('工作台设置',`<p>标签页打开方式（同一标签页 / 独立窗口）及远程服务器 IP、SSH 密钥文件等连接参数仅在 KSTEP 桌面客户端中配置和生效。</p><p>当前正通过浏览器访问远程服务。</p>`,{compact:true});
      return true;
    }
    if(data.action==='account_transfer'){transferWindow();return true;}
    if(view==='REAL'&&data.action==='nav'&&data.page==='cta'&&!window.RemoteDesktop){message('请在桌面终端管理实盘测试策略');return true;}
    if(view==='REAL'&&data.action==='paper_settings')return true;
    if(window.RemoteDesktop&&(['adjust','paper_settings','account_analysis'].includes(data.action)||data.action==='nav')){
      const request={...data,view,...(data.action==='nav'?{symbol:activeSymbol()}:{})};
      if(view==='REAL'&&data.action==='adjust'){
        const snapshot=raw(),real=snapshot?.real_account;
        request.position_context=[snapshot?.server_id,snapshot?.engine_epoch,real?.account_id,real?.generation??null];
      }
      window.RemoteDesktop.open(JSON.stringify(request));return true;
    }
    if(data.action==='period'){window.__remoteHistoryBars=null;return false;}
    if(data.action==='account_route'){accounts();return true;}
    if(data.action==='menu'){
      dialog('工作台菜单',`<div class="workbench-actions"><button id="menuAccount">账户切换</button><button id="menuReconnect">重连公共行情</button></div>`,{compact:true});
      $('menuAccount').onclick=accounts;$('menuReconnect').onclick=()=>ctx.issue('market.reconnect',{});return true;
    }
    if(data.action==='chart_filter'){
      filter=typeof data.value==='string'?data.value:'';
      const lbl=$('chartScopeLabel');if(lbl)lbl.textContent=filter||'全部策略';
      ctx.render();return true;
    }
    if(data.action==='nav'&&data.page!=='cta'){jobForm(data.page==='backtest'?'backtest':'data');return true;}
    if(['inputs','bbo','fraction','order','close_position','cancel','cancel_all','adjust','paper_settings','account_analysis'].includes(data.action)){
      if(view==='REAL')return realCommand(data);
      if(data.action==='paper_settings')settings();
      else if(data.action==='account_analysis')account();
      else if(data.action==='adjust')adjust(data);
      else if(data.action==='cancel')ctx.issue('manual.cancel',{order_id:data.id});
      else if(data.action==='cancel_all')ctx.issue('manual.cancel_all',{symbol:data.symbol||activeSymbol()});
      else if(data.action==='order'){const tData={...data,symbol:data.symbol||activeSymbol()};input={...input,...tData};quote=null;ctx.issue('manual.order',{ticket:tData});}
      else if(data.action==='close_position'){
        const p=raw().positions.find(p=>p.id===data.id);if(p){input={...input,mode:p.mode,positionId:p.id,operation:'close',quantity:String(p.available),...(p.symbol&&p.symbol!==currentTicketSymbol()?{price:''}:{})};quote=null;ctx.render();requestPreview();}
      }else{
        if(data.action==='inputs')input={...input,...data};
        if(data.action==='bbo'){input.price=String((data.side==='bid'?raw().bids:raw().asks)[0]?.price||'');state.limitPrice=input.price;}
        if(data.action==='fraction'){
          const t=ticket(),p=raw().positions.find(p=>p.id===t.positionId),capacity=t.operation==='close'?p?.available:data.side==='short'?model.form.maxSell:model.form.maxBuy;
          const step=(t.operation==='close'&&p?.symbol&&raw()?.instrument_specs?.[p.symbol]?.quantityMultiplier)||model.form.quantityStep;
          input={...input,...t,quantity:sizedQuantity(capacity,Number(data.value),step,t.operation==='close')};
        }
        quote=null;ctx.render();requestPreview();
      }
      return true;
    }
    return false;
  }
  function symbolChanged(nextSym){
    requestNo++;clearTimeout(queryTimer);
    quote=null;settingsPending=false;window.__remoteHistoryBars=null;
    input={mode:input.mode,type:input.type,operation:'open',quantity:'',price:''};
    requestPreview();
  }
  function accountChanged(){
    view='PAPER';viewGeneration++;requestNo++;clearTimeout(queryTimer);
    quote=null;management=null;analysis=null;currentJob=null;filter='';settingsSignature='';settingsPending=false;
    window.dispatchEvent(new Event('chart-scope-reset'));
    input={mode:'crossed',type:'limit',operation:'open',quantity:'',price:''};
    window.__remoteHistoryBars=null;
    if($('workbenchDialog').open)$('workbenchDialog').close();
    requestPreview();
  }
  return {project,refreshDialog,lock,command,view:()=>view,accountChanged,symbolChanged};
}};
