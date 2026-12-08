/* Same-origin HTTP transport. The original renderer remains shared with Qt. */
window.TerminalRemote = /^https?:$/.test(location.protocol);
window.PaperRemote = (() => {
  if(!window.TerminalRemote)return null;
  let snapshot, timer, stopped=false, busy=false, selected='', period='15m';
  const initialSymbol=new URLSearchParams(location.search).get('symbol')||null;
  let symbolRequestSeq=0,pendingSymbolTarget=null;
  let workbench,stream,reconciling=false;
  let dialogFrame=null;
  let managerSymbols=null,managerFallbackSymbol=null;
  let wholeSnapshot,paperAccount='SIM',pendingCreate;
  const SHARED_MARKET_FIELDS=['charts','bars','mini','ticker','tickers','asks','bids','symbols',
    'instrument_specs','templates','data_overview','archive_sync','market_connections'];
  function serverNow(){return stream?.serverNow ? stream.serverNow() : Date.now()/1000;}
  function accountProjection(next){
    if(!next.paper_snapshots)return next;
    const chosen=next.paper_snapshots[paperAccount];
    if(!chosen)throw Error('模拟账户不存在，请重新选择');
    const projected={...chosen,account_id:paperAccount,server_id:next.server_id,engine_epoch:next.engine_epoch,
      engine_generation:next.engine_generation,snapshot_seq:next.snapshot_seq,protocol_version:next.protocol_version,
      paper_accounts:next.paper_accounts,paper_accounts_version:next.paper_accounts_version,real_account:next.real_account};
    for(const key of [...SHARED_MARKET_FIELDS,'active_symbol']){
      if(next[key]!==undefined&&(chosen[key]===undefined||
        (key==='symbols'&&(!Array.isArray(chosen.symbols)||!chosen.symbols.length))))projected[key]=next[key];
    }
    return projected;
  }
  async function selectPaperAccount(id,notifyDesktop=true){
    if(busy||pending)throw Error('当前操作尚未结束，请先等待结果');
    if(wholeSnapshot?.paper_snapshots&&!wholeSnapshot.paper_snapshots[id])throw Error('模拟账户不存在');
    if(notifyDesktop&&window.RemoteDesktop?.choose_paper_account){
      const accepted=await new Promise(resolve=>window.RemoteDesktop.choose_paper_account(id,resolve));
      if(!accepted)throw Error('原生窗口暂不能切换账户，请先等待操作结束');
    }
    const changed=paperAccount!==id;
    paperAccount=id;selected='';
    if(wholeSnapshot){snapshot=accountProjection(wholeSnapshot);if(changed)workbench?.accountChanged?.();render();}
  }
  async function createPaperAccount(name,balance){
    const s=snapshot;if(!s)throw Error('后台尚未连接');
    if(pendingCreate&&(pendingCreate.name!==name||pendingCreate.balance!==balance))throw Error('上一个账户创建结果仍待核对，请先刷新列表');
    const request={action:'paper.account.create',name,balance,request_id:pendingCreate?.request_id||crypto.randomUUID(),
      environment:'PAPER',view:'PAPER',account_id:s.account_id||'SIM',paper_epoch:s.paper_epoch,
      server_id:s.server_id,engine_epoch:s.engine_epoch,expires_at:serverNow()+90};
    pendingCreate=request;
    const result=(await api('/v1/commands','POST',request)).account;pendingCreate=null;return result;
  }
  let theme=localStorage.getItem('kstep-theme') || localStorage.getItem('paperTheme') || 'light';
  let pending=null;
  try{pending=JSON.parse(sessionStorage.getItem('paperPending') || 'null');}catch{sessionStorage.removeItem('paperPending');}
  const el=id=>document.getElementById(id);
  const renderedMarkup=new WeakMap();
  function writeMarkup(id,markup){
    const element=el(id);
    if(renderedMarkup.get(element)===markup)return;
    element.innerHTML=markup;renderedMarkup.set(element,markup);
  }
  function writeText(id,text){const element=el(id);if(element.textContent!==text)element.textContent=text;}
  function writeStatus(text,stale){
    writeText('remoteStatus',text);
    const status=el('remoteStatus'),value=String(stale);
    if(status.dataset.stale!==value)status.dataset.stale=value;
  }
  const safe=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const shortSymbol=value=>String(value??'').replace(/^BITGET_USDT-FUTURES_/,'').replace(/\.GLOBAL$/,'');
  const announce=message=>{el('remoteMessage').textContent=message;};
  async function api(path,method='GET',body){
    if(path.startsWith('/v1/jobs/')&&!path.includes('?'))path+='?paper_account='+encodeURIComponent(snapshot?.account_id||'SIM');
    if(path==='/v1/snapshot'){
      if(!snapshot)throw Error('WebSocket状态尚未同步');return snapshot;
    }
    if((path==='/v1/query'&&body?.action!=='account.analysis')||path==='/v1/commands'||path.startsWith('/v1/commands/'))return stream.request(method,path,body);
    const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),6500);
    try {
      const response=await fetch(path,{method,credentials:'same-origin',signal:controller.signal,
        headers:{'Content-Type':'application/json','X-Paper-Client':'terminal-v1'},
        body:body===undefined?undefined:JSON.stringify(body)});
      const data=await response.json();
      if(!response.ok){const error=new Error(data.detail||`HTTP ${response.status}`);error.status=response.status;throw error;}
      return data;
    } finally {clearTimeout(timeout);}
  }
  function stale(message){
    document.documentElement.dataset.connected='false';
    writeStatus(message,true);
    if(el('remoteManager')?.open)renderManager(false);
    workbench?.lock();
  }
  function lockNative(){
    if(workbench)return;
    document.querySelectorAll('#tradeSidebar:not([inert]) :is(#orderForm button,#orderForm input,#orderForm select,#paperSettings,#accountAnalysis),#bottomPanels:not([inert]) :is([data-cancel],[data-adjust],[data-close]),#accountRoute,.orders-panel :is([data-cancel],.link-btn),[data-nav="backtest"],[data-nav="data"]').forEach(b=>{b.disabled=true;b.title='远程 PAPER 阶段仅开放策略托管控制';});
  }
  function render(){
    if(!snapshot)return;
    const age=serverNow()-snapshot.generated_at;
    const transportReady=!!stream?.connected;
    const healthy=transportReady&&age<25&&snapshot.market_fresh;
    const lostReadiness=!healthy&&document.documentElement.dataset.connected==='true';
    const display={...snapshot,theme,period,bars:snapshot.charts?.[period]||[]};
    if(typeof receive==='function'){
      const projected=workbench?workbench.project(display):display;
      receive(window.DesktopChart&&!window.DesktopChart.chartUpdates?JSON.stringify(projected):projected,healthy);
    }
    writeStatus(transportReady?(snapshot.market_fresh?'已连接':'等待行情'):'WebSocket连接中断 · 正在重新连接',!healthy);
    if(!healthy)document.documentElement.dataset.connected='false';
    if(lostReadiness)lockControls();
    if(dialogFrame==null&&(el('remoteManager')?.open||el('workbenchDialog')?.open)){
      dialogFrame=requestAnimationFrame(()=>{
        dialogFrame=null;
        if(el('remoteManager')?.open)renderManager(document.documentElement.dataset.connected==='true');
        workbench?.refreshDialog();
      });
    }
  }
  function lockControls(){lockNative();workbench?.lock();}
  function renderManager(healthy){
    if(!snapshot||!el('remoteManager')?.open)return;
    const symbolSelect=el('remoteSymbol');
    let symbolOptionsChanged=false;
    const catalog=Array.isArray(snapshot.symbols)&&snapshot.symbols.length?snapshot.symbols:null;
    const fallbackSymbol=catalog?null:snapshot.symbol||'BTCUSDT';
    if(symbolSelect&&(managerSymbols!==catalog||managerFallbackSymbol!==fallbackSymbol)){
      managerSymbols=catalog;managerFallbackSymbol=fallbackSymbol;
      const syms=(catalog?catalog.map(item=>item.symbol):[fallbackSymbol]).filter(Boolean);
      const symOptions=syms.join('|');
      if(symbolSelect.dataset.options!==symOptions){
        const prior=symbolSelect.value;
        symbolSelect.innerHTML=syms.map(sym=>`<option value="${safe(sym)}">${safe(sym)}</option>`).join('');
        symbolSelect.dataset.options=symOptions;
        symbolSelect.value=syms.includes(prior)?prior:(syms.includes(snapshot.symbol)?snapshot.symbol:(syms[0]||''));
        symbolOptionsChanged=true;
      }
    }
    const templates=snapshot.templates||[],options=templates.map(t=>t.class_name).join('|');
    if(el('remoteTemplate').dataset.options!==options){
      el('remoteTemplate').innerHTML=templates.map(t=>`<option value="${safe(t.class_name)}">${safe(t.title)}</option>`).join('');
      el('remoteTemplate').dataset.options=options;parameters();
    }else if(symbolOptionsChanged)updateContractRules();
    const instances=snapshot.strategies;
    const filter=el('remoteInstanceSymbol'),priorFilter=filter.value;
    const symbols=[...new Set(instances.map(s=>shortSymbol(s.symbol)).filter(Boolean))].sort();
    writeMarkup('remoteInstanceSymbol','<option value="">全部合约</option>'+
      symbols.map(sym=>`<option value="${safe(sym)}">${safe(sym)}</option>`).join(''));
    const symbolFilter=symbols.includes(priorFilter)?priorFilter:'';
    if(filter.value!==symbolFilter)filter.value=symbolFilter;
    const rows=symbolFilter?instances.filter(s=>shortSymbol(s.symbol)===symbolFilter):instances;
    if(!rows.some(s=>s.name===selected))selected=rows[0]?.name||'';
    writeMarkup('remoteInstances',rows.map(s=>{
      const symShort=shortSymbol(s.symbol);
      return `<button type="button" data-instance="${safe(s.name)}" class="${s.name===selected?'active':''}"><b>${safe(s.name)}</b><small>${safe(symShort?`${symShort} · ${s.state}`:s.state)}</small></button>`;
    }).join('')||'<p>尚无策略实例</p>');
    const s=rows.find(s=>s.name===selected);
    writeText('remoteSelected',s?[s.name,shortSymbol(s.symbol),s.state].filter(Boolean).join(' · '):'请选择或创建策略');
    writeText('remoteError',String(s?.error||''));
    document.querySelectorAll('[data-remote-action]').forEach(b=>{
      const a=b.dataset.remoteAction;
      b.disabled=busy||!!pending||!healthy||!s||s.initializing||
        (a==='init'&&s.variables.inited)||(a==='start'&&(!s.variables.inited||s.variables.trading||s.blocked))||
        (a==='pause'&&(!s.variables.trading||s.paused))||(a==='resume'&&(!s.paused||s.blocked))||
        (a==='stop'&&!s.variables.trading)||(a==='remove'&&s.variables.trading);
    });
    el('remoteCreate').disabled=busy||!!pending||!healthy||!templates.length;
    if(el('editRemoteStrategy'))el('editRemoteStrategy').disabled=!healthy||busy||!!pending;
    writeMarkup('remoteRecovery',snapshot.recovery_blocked&&!instances.some(s=>s.variables.trading)?
      snapshot.positions.map(p=>{const coin=String(p.symbol||'BTCUSDT').replace(/USDT$/i,'')||'BTC';return `<button type="button" data-recovery="${safe(p.id)}">恢复减仓：${safe(p.symbol||'BTCUSDT')} ${safe(p.side)} ${safe(p.qty)} ${safe(coin)}</button>`;}).join(''):'');
    document.querySelectorAll('[data-recovery]').forEach(b=>b.disabled=busy||!!pending||!healthy);
  }
  function parameters(){
    const t=snapshot?.templates?.find(t=>t.class_name===el('remoteTemplate').value);
    el('remoteParameters').innerHTML=Object.entries(t?.defaults||{}).map(([k,v])=>`<label>${safe(t.labels?.[k]||k)}<input data-param="${safe(k)}" ${typeof v==='boolean'?'type="checkbox"'+(v?' checked':''):typeof v==='number'?'type="number" step="any" value="'+v+'"':'value="'+safe(v)+'"'} ${k==='allow_live'?'disabled':''}></label>`).join('');
    updateContractRules();
  }
  function updateContractRules(){
    const sym=el('remoteSymbol').value, spec=snapshot?.instrument_specs?.[sym];
    const market=snapshot?.symbols?.find(row=>row.symbol===sym);
    const step=Number(spec?.quantityMultiplier||market?.quantity_step)||0;
    const priceStep=spec?.priceMultiplier||market?.price_step;
    const last=Number(snapshot?.tickers?.[sym]?.last||market?.last)||0;
    const minQty=Number(spec?.minOrderQty)||step;
    const minNotional=Number(spec?.minOrderAmount)||0;
    const minimum=Math.max(minQty,last>0?minNotional/last:0);
    const roundUp=qty=>step>0?Number((Math.ceil(Number((qty/step).toPrecision(15)))*step).toPrecision(15)):qty;
    writeText('remoteContractRules',minimum||priceStep?`最小下单量 ${minimum?roundUp(minimum):'—'} / 价格步长 ${priceStep||'—'}`:'');
    const fixedSize=el('remoteParameters').querySelector('[data-param="fixed_size"]');
    if(fixedSize&&!fixedSize.dataset.manual){
      const initial=Number(fixedSize.defaultValue);
      fixedSize.value=String(minimum?roundUp(Math.max(initial,minimum)):initial);
    }
  }
  function savePending(value){pending=value;if(value)sessionStorage.setItem('paperPending',JSON.stringify(value));else sessionStorage.removeItem('paperPending');}
  function applySnapshot(next){
    if(next.environment!=='PAPER'||next.protocol_version!==1)throw Error('服务协议或环境不匹配');
    if(snapshot&&snapshot.server_id===next.server_id&&next.engine_generation<snapshot.engine_generation)return;
    if(snapshot&&snapshot.engine_epoch===next.engine_epoch&&snapshot.symbol===next.symbol&&next.snapshot_seq<snapshot.snapshot_seq)return;
    const prevSymbol=snapshot?.symbol;
    wholeSnapshot=next;snapshot=accountProjection(next);
    if(prevSymbol&&snapshot?.symbol&&prevSymbol!==snapshot.symbol)workbench?.symbolChanged?.(snapshot.symbol);
  }
  async function result(record){
    announce(`命令 ${record.command_id.slice(0,8)} · ${record.state} · ${record.result?.message||''}`);
    if(record.state==='unknown'){
      announce('命令结果未知；保持等待，禁止自动重发。请核对重启后的账户与策略状态。');return;
    }
    if(!['accepted','running'].includes(record.state)){
      const target=record.result?.result_version;
      let confirmed=false;
      const deadline=Date.now()+15000;
      while(Date.now()<deadline){
        const next=await api('/v1/snapshot');snapshot=next;
        if(snapshot.server_id!==record.request.server_id)throw Error('后台身份变化，请核对未知结果');
        if(!target||snapshot.engine_epoch!==record.request.engine_epoch||
           snapshot.position_version>=target.position_version&&snapshot.registry_version>=target.registry_version&&
           Object.entries(target.strategies||{}).every(([name,v])=>snapshot.strategies.some(s=>s.name===name&&s.version>=v))){confirmed=true;break;}
        await new Promise(resolve=>setTimeout(resolve,100));
      }
      if(!confirmed)throw Error('命令已结束，正在等待对应版本快照；控制保持锁定');
      savePending(null);
      toast(record.result?.message||record.state);
      window.dispatchEvent(new CustomEvent('paper-command-result',{detail:record}));
    }
  }
  async function reconcile(){
    if(!pending)return;
    try{await result(await api('/v1/commands/'+pending.command_id+(pending.account_id!=='SIM'?'?paper_account='+encodeURIComponent(pending.account_id):'')));}
    catch(error){
      if(error.status===404){
        if(pending.expires_at<serverNow()){announce('未接收的命令已过期；请核对状态后重新操作');savePending(null);}
        else if(snapshot.server_id===pending.server_id&&snapshot.engine_epoch===pending.engine_epoch)await result(await api('/v1/commands','POST',pending));
        else{announce('核心已更换，旧命令未找到；请核对状态后重新操作');savePending(null);}
      } else throw error;
    }
  }
  async function selectSymbol(nextSym){
    const clean=nextSym?String(nextSym).toUpperCase():null;
    if(busy||pending){
      window.revertPendingSymbol?.(clean);
      throw Error('当前操作尚未结束，请先等待结果');
    }
    // The subscription response can arrive before its first snapshot.
    const subscribedSymbol=stream?.symbol||snapshot?.symbol;
    if(!clean||(clean===snapshot?.symbol&&clean===subscribedSymbol&&!pendingSymbolTarget))return;
    const reqSeq=++symbolRequestSeq;
    pendingSymbolTarget=clean;
    try{
      await stream.subscribe(clean);
    }catch(error){
      if(reqSeq!==symbolRequestSeq)return;
      window.revertPendingSymbol?.(clean);
      throw error;
    }finally{
      if(reqSeq===symbolRequestSeq)pendingSymbolTarget=null;
    }
    if(reqSeq!==symbolRequestSeq)return;
    render();
  }
  async function issue(action,extra={}){
    if(!snapshot||!stream?.connected||busy||pending)return;
    const age=serverNow()-snapshot.generated_at;
    if(age>=25||!snapshot.market_fresh){stale('连接或行情陈旧，控制禁用');return;}
    const s=snapshot.strategies.find(s=>s.name===selected);
    const request={command_id:crypto.randomUUID().replaceAll('-',''),environment:'PAPER',account_id:snapshot.account_id||'SIM',paper_epoch:snapshot.paper_epoch,
      server_id:snapshot.server_id,engine_epoch:snapshot.engine_epoch,snapshot_seq:snapshot.snapshot_seq,expires_at:serverNow()+90,
      ...(snapshot.symbol?{symbol:snapshot.symbol}:{}),
      expected_version:['strategy.create','job.start','job.cancel','market.reconnect'].includes(action)?snapshot.registry_version:action.startsWith('strategy.')?s?.version:snapshot.position_version,
      action,strategy_id:selected,view:['job.start','job.cancel','market.reconnect'].includes(action)?'PAPER':workbench?.view()||'PAPER',...extra};
    busy=true;savePending(request);render();
    try{await result(await api('/v1/commands','POST',request));}
    catch(error){announce('结果待核对：'+error.message+'；将按原命令 ID 查询');if(error.status&&error.status<500&&error.status!==429)savePending(null);}
    finally{busy=false;render();}
  }
  function start(){
    document.addEventListener('workbench:panel-visibility',lockNative);
    document.addEventListener('workbench:controls-rendered',lockControls);
    document.documentElement.classList.add('remote-terminal');
    document.documentElement.dataset.theme=theme;
    document.querySelector('.topnav .spacer').insertAdjacentHTML('afterend','<span id="remoteStatus">连接 PAPER 后台…</span>');
    document.body.insertAdjacentHTML('beforeend',`<section id="remoteLogin" class="remote-overlay" hidden><form id="remoteLoginForm" class="remote-card"><h2>连接 PAPER 后台</h2><p>输入后台数据目录中 api_token 的访问口令。</p><input id="remoteToken" type="password" autocomplete="off" required aria-label="访问口令"><button type="submit">连接</button><p id="remoteLoginError"></p></form></section>
      <dialog id="remoteManager"><header><h2>PAPER 策略托管</h2><button type="button" id="remoteDismiss">关闭</button></header><p id="remoteMessage">策略运行于独立后台，关闭本机窗口不会停止托管。</p><div class="remote-grid"><aside><label>合约筛选<select id="remoteInstanceSymbol"><option value="">全部合约</option></select></label><div id="remoteInstances"></div></aside><section><h3 id="remoteSelected"></h3><div class="remote-actions">${[['init','初始化'],['start','启动'],['pause','暂停开仓'],['resume','恢复开仓'],['stop','安全停止'],['remove','移除']].map(([a,t])=>`<button type="button" data-remote-action="${a}">${t}</button>`).join('')}</div><p>暂停保留策略退出逻辑；安全停止要求仓位和委托均已清空。</p><pre id="remoteError"></pre><div id="remoteRecovery"></div><hr><h3>创建 PAPER 实例</h3><form id="remoteCreateForm"><label>策略模板<select id="remoteTemplate"></select></label><label>交易合约<select id="remoteSymbol" aria-describedby="remoteContractRules"></select></label><p id="remoteContractRules" role="status"></p><label>实例名称<input id="remoteName" pattern="[A-Za-z0-9_\\-]{1,80}" required placeholder="paper_01"></label><div id="remoteParameters"></div><button id="remoteCreate" type="submit">创建实例</button></form></section></div></dialog>`);
    el('strategyPanel').insertAdjacentHTML('afterbegin','<button type="button" id="remoteManage">管理 PAPER 策略</button>');
    const refreshManager=()=>renderManager(document.documentElement.dataset.connected==='true');
    const openManager=()=>{
      el('remoteManager').showModal();
      document.dispatchEvent(new Event('workbench:page-opened'));
      if(snapshot){refreshManager();updateContractRules();}
      else document.querySelectorAll('[data-remote-action],#remoteCreate,#editRemoteStrategy').forEach(b=>b.disabled=true);
    };
    el('remoteManage').onclick=()=>{
      const nav={action:'nav',page:'cta'};
      if(workbench?.command(nav))return;
      if(window.RemoteDesktop)window.RemoteDesktop.open(JSON.stringify({...nav,view:'PAPER',symbol:snapshot?.symbol||'BTCUSDT'}));
      else openManager();
    };
    el('remoteDismiss').onclick=()=>el('remoteManager').close();
    el('remoteTemplate').onchange=parameters;
    el('remoteSymbol').onchange=updateContractRules;
    el('remoteInstanceSymbol').onchange=refreshManager;
    el('remoteParameters').oninput=e=>{if(e.target.dataset.param==='fixed_size')e.target.dataset.manual='1';};
    el('remoteInstances').onclick=e=>{const b=e.target.closest('[data-instance]');if(b){selected=b.dataset.instance;refreshManager();}};
    document.querySelectorAll('[data-remote-action]').forEach(b=>b.onclick=()=>issue('strategy.'+b.dataset.remoteAction));
    el('remoteRecovery').onclick=e=>{const b=e.target.closest('[data-recovery]');if(b)issue('recovery.close',{position_id:b.dataset.recovery});};
    el('remoteCreateForm').onsubmit=e=>{e.preventDefault();const t=snapshot?.templates?.find(t=>t.class_name===el('remoteTemplate').value),params={};
      if(!t)return;
      document.querySelectorAll('[data-param]').forEach(input=>{const k=input.dataset.param,d=t.defaults[k];params[k]=typeof d==='boolean'?input.checked:typeof d==='number'?Number(input.value):input.value;});
      issue('strategy.create',{strategy_id:el('remoteName').value,class_name:t.class_name,symbol:el('remoteSymbol')?.value||snapshot.symbol,parameters:params});};
    el('remoteLoginForm').onsubmit=async e=>{
      e.preventDefault();
      const form=e.currentTarget,button=form.querySelector('button[type=submit]');
      if(button.disabled)return;
      button.textContent='连接中…';button.disabled=true;el('remoteLoginError').textContent='';
      try{await api('/v1/session','POST',{token:el('remoteToken').value});el('remoteToken').value='';el('remoteLogin').hidden=true;}
      catch(error){el('remoteLoginError').textContent=error.message;}
      finally{button.textContent='连接';button.disabled=false;}
    };
    window.addEventListener('pagehide',()=>{stopped=true;stream?.close();});
    workbench=window.RemoteWorkbench?.start({api,snapshot:()=>snapshot,issue,render,serverNow,selected:()=>selected,locked:()=>!stream?.connected||busy||!!pending,
      selectAccount:selectPaperAccount,createAccount:createPaperAccount,selectSymbol});
    stream=new window.PaperStream(async next=>{
      applySnapshot(next);el('remoteLogin').hidden=true;render();
      if(pending&&!busy&&!reconciling){reconciling=true;try{await reconcile();}catch(error){announce(error.message);}finally{reconciling=false;}}
    },(connected,code)=>{
      if(!connected){stale('WebSocket连接中断 · 正在重新连接');if(!snapshot||code===1008)el('remoteLogin').hidden=false;}
    },initialSymbol);
    stream.onError=message=>toast(message);
    stream.connect();
    return {command(raw){const data=JSON.parse(raw);
      if(data.action==='ready')return;
      if(workbench?.command(data))return;
      if(data.action==='theme'){setTheme(data.theme);window.RemoteDesktop?.set_theme(data.theme);}
      else if(data.action==='symbol'){selectSymbol(data.symbol).catch(e=>toast(e.message));}
      else if(data.action==='period'){
        period=({1:'1m',5:'5m',15:'15m',60:'1h',240:'4h',1440:'1d'})[data.period]||'15m';
        if(typeof switchChartPeriod!=='function'||window.DesktopChart&&!window.DesktopChart.chartUpdates)render();
        else switchChartPeriod(period,snapshot?.charts?.[period]||[]);
      }
      else if(data.action==='nav'&&data.page==='cta')openManager();
      else if(data.action==='new_chart')window.open(location.pathname+'?view=chart'+(snapshot?.symbol?'&symbol='+encodeURIComponent(snapshot.symbol):''),'_blank');
      else toast('远程 PAPER 阶段仅开放行情、账户查看和策略托管控制');
    }};
  }
  function setTheme(value){if(!['light','dark'].includes(value))return;theme=value;localStorage.setItem('paperTheme',theme);try{localStorage.setItem('kstep-theme',theme);}catch{}render();}
  return {start,setTheme,selectPaperAccount,selectSymbol,isSubscribingSymbol:sym=>pendingSymbolTarget===sym};
})();
