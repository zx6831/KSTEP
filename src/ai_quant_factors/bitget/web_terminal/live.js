/* Persistent authenticated same-origin state and command transport. */
if(new URLSearchParams(location.search).get('view')==='chart')document.documentElement.dataset.page='chart-only';
function applyPaperDelta(previous,changes){
  const copies=new WeakSet();
  const setValue=(target,key,value)=>Object.defineProperty(target,key,{value,enumerable:true,writable:true,configurable:true});
  const copy=value=>{
    if(!value||typeof value!=='object')throw Error('Invalid delta target');
    const next=Array.isArray(value)?value.slice():{...value};
    copies.add(next);
    return next;
  };
  const next=copy(previous);
  for(const change of changes){
    const {op,path}=change;
    if(!Array.isArray(path)||(!path.length&&op!=='splice'))throw Error('Invalid delta path');
    let target=next;
    const depth=path.length-(op==='splice'?0:1);
    for(let index=0;index<depth;index++){
      const key=path[index];
      if(!Object.prototype.hasOwnProperty.call(target,key))throw Error('Invalid delta path');
      const child=target[key];
      if(!copies.has(child))setValue(target,key,copy(child));
      target=target[key];
    }
    const key=path.at(-1);
    if(op==='delete')delete target[key];
    else if(op==='set')setValue(target,key,change.value);
    else if(op==='splice'&&Array.isArray(target))target.splice(change.index,change.delete,...change.items);
    else throw Error('Invalid delta operation');
  }
  return next;
}
window.PaperStream=class {
  constructor(state,status,initialSymbol=null){
    this.state=state;this.status=status;this.pending=new Map();this.snapshot=null;this.stopped=false;this.connected=false;this.symbol=initialSymbol||null;this.onError=null;
    this.clockOffset=0;this._clockCalibrated=false;
  }
  serverNow(){return Date.now()/1000-this.clockOffset;}
  connect(){
    if(this.stopped)return;
    const qs=this.symbol?'?symbol='+encodeURIComponent(this.symbol):'';
    const socket=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/v1/stream'+qs);this.socket=socket;
    this._clockCalibrated=false;
    this.openedAt=this.lastReceived=performance.now();
    socket.onopen=()=>{this.openedAt=this.lastReceived=performance.now();};
    socket.onmessage=event=>{
      try{
        const message=JSON.parse(event.data);
        this.lastReceived=performance.now();
        if(typeof message.server_time==='number'&&Number.isFinite(message.server_time)){
          const sampleOffset=Date.now()/1000-message.server_time;
          if(!this._clockCalibrated){
            this.clockOffset=sampleOffset;this._clockCalibrated=true;
          }else if(message.type==='ping'||sampleOffset<this.clockOffset){
            this.clockOffset=this.clockOffset*0.8+sampleOffset*0.2;
          }
        }
        if(message.type==='ping')return;
        if(message.type==='error'){if(typeof this.onError==='function')this.onError(message.detail||'行情订阅异常');return;}
        if(message.type==='response'){
          const pending=this.pending.get(message.id);if(!pending)return;
          this.pending.delete(message.id);clearTimeout(pending.timer);
          if(message.status>=400){const error=new Error(message.data.detail||'后台请求失败');error.status=message.status;pending.reject(error);}else pending.resolve(message.data);
          return;
        }
        let next;
        if(message.type==='snapshot')next=message.snapshot;
        else if(message.type==='delta'){
          const previous=this.snapshot;
          if(!previous||['server_id','engine_epoch','engine_generation'].some(k=>previous[k]!==message[k])||previous.snapshot_seq!==message.base_seq)throw Error('WebSocket基线不一致');
          next=applyPaperDelta(previous,message.changes);
          if(next.snapshot_seq!==message.snapshot_seq)throw Error('WebSocket序号无效');
        }else throw Error('未知WebSocket消息');
        if(next.environment!=='PAPER'||next.protocol_version!==1)throw Error('WebSocket状态无效或陈旧');
        // A legacy snapshot may have been queued, so its generation time cannot calibrate the clock.
        const serverNow=this.serverNow();
        const age=serverNow-next.generated_at;
        if(age>30){
          if(age<=90&&(!this._catchupStarted||(this.lastReceived-this._catchupStarted<=12000&&next.generated_at>this._catchupGen))){
            if(!this._catchupStarted)this._catchupStarted=this.lastReceived;
            this._catchupGen=next.generated_at;
            this.snapshot=next;
            if(this.connected){this.connected=false;this.status(false);}
            return;
          }
          throw Error('WebSocket状态无效或陈旧');
        }
        this._catchupStarted=0;this._catchupGen=0;
        this.snapshot=next;
        this.connected=true;this.status(true);
        Promise.resolve(this.state(this.snapshot)).catch(()=>socket.close());
      }catch(error){socket.close();}
    };
    socket.onclose=event=>{
      if(this.socket!==socket)return;
      this.connected=false;this._catchupStarted=0;this._catchupGen=0;this.status(false,event.code);
      for(const pending of this.pending.values()){clearTimeout(pending.timer);pending.reject(Error('WebSocket中断；将按原命令ID核对'));}
      this.pending.clear();this.snapshot=null;
      if(!this.stopped)this.retry=setTimeout(()=>this.connect(),700);
    };
    socket.onerror=()=>socket.close();
    if(!this.watch)this.watch=setInterval(()=>{
      if(this.socket?.readyState!==WebSocket.OPEN)return;
      const now=performance.now();
      if(now-this.lastReceived>30000||
        (!this.snapshot&&now-this.openedAt>30000)||
        (this._catchupStarted&&now-this._catchupStarted>12000)||
        (this.connected&&this.serverNow()-this.snapshot.generated_at>30))this.socket.close();
    },1000);
  }
  request(method,path,body){
    if(!this.connected||this.socket.readyState!==WebSocket.OPEN)return Promise.reject(Error('WebSocket未连接，控制已暂停'));
    const id=crypto.randomUUID().replaceAll('-','');
    return new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{this.pending.delete(id);reject(Error('WebSocket响应未确认；按原命令ID核对'));},15000);
      this.pending.set(id,{resolve,reject,timer});
      this.socket.send(JSON.stringify({type:'request',id,method,path,body}));
    });
  }
  subscribe(symbol){
    if(!this.connected||this.socket?.readyState!==WebSocket.OPEN)return Promise.reject(Error('WebSocket未连接，暂无法切换合约'));
    const next=symbol?String(symbol).toUpperCase():null;
    const id=crypto.randomUUID().replaceAll('-','');
    return new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{this.pending.delete(id);reject(Error('切换合约超时，请重试'));},10000);
      this.pending.set(id,{resolve:data=>{this.symbol=data?.symbol??next;resolve(data);},reject,timer});
      this.socket.send(JSON.stringify({type:'subscribe',id,symbol:next}));
    });
  }
  close(){this.stopped=true;clearTimeout(this.retry);clearInterval(this.watch);this.socket?.close();}
};
