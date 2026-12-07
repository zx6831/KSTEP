"""Cancellable research/data subprocesses; never run work on the trading thread."""
from datetime import datetime,timezone,timedelta
import csv
import importlib
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import threading
from functools import partial


def clean(value):
    if isinstance(value,dict):return {str(k):clean(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [clean(v) for v in value]
    if hasattr(value,'item'):return clean(value.item())
    if isinstance(value,float) and not math.isfinite(value):return None
    if isinstance(value,(str,int,float,bool)) or value is None:return value
    return str(value)


def save(path,value):
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(clean(value),ensure_ascii=False,allow_nan=False),encoding='utf-8')
    temporary.replace(path)


class JobController:
    def __init__(self,root,source_root,archive,offline):
        self.root,self.source_root=Path(root),Path(source_root)
        self.folder=self.root/'jobs';self.folder.mkdir(exist_ok=True)
        self.archive=Path(archive).resolve()
        self.offline=offline
        self.child=None
        self.current=None
        self.stream=None
        self.stop=threading.Event()
        self.overview_data=dict(database=[],archive=dict(path=str(self.archive),exists=self.archive.is_file()),status='loading')
        for path in self.folder.glob('*/state.json'):
            data=json.loads(path.read_text(encoding='utf-8'))
            if data.get('state') in {'running','finishing'}:
                data.update(state='interrupted',error='核心重启；旧任务不自动重放')
                save(path,data)
        threading.Thread(target=self._refresh_overview,name='history-overview-reader',daemon=True).start()

    def start(self,spec):
        from .research_limits import validate_research_job
        validate_research_job(spec)
        if not isinstance(spec,dict) or spec.get('kind') not in {'backtest','optimization','data.query','data.download','data.import','data.delete','data.sync'}:
            raise ValueError('后台任务类型无效')
        if spec.get('symbol') or spec.get('vt_symbol'):
            from ..gateway import api_symbol
            raw_sym = str(spec.get('symbol') or spec.get('vt_symbol'))
            if '.' in raw_sym and not raw_sym.endswith('.GLOBAL'):
                raise ValueError('不支持的合约代码')
            try:
                api_symbol(raw_sym.removesuffix('.GLOBAL'))
            except ValueError as exc:
                raise ValueError('不支持的合约代码') from exc
        if self.child and self.child.poll() is None:raise RuntimeError('已有回测/数据任务运行，请先等待或取消')
        self.snapshot()  # Finalize and reap the previous job before replacing its handle.
        if self.stream:self.stream.close()
        identity=uuid.uuid4().hex
        folder=self.folder/identity;folder.mkdir()
        save(folder/'request.json',dict(spec=spec,archive=str(self.archive),offline=self.offline,
                                        root=str(self.root),source_root=str(self.source_root)))
        save(folder/'state.json',dict(id=identity,state='running',kind=spec['kind'],started_at=time.time()))
        from .processes import private_free_env
        self.stream=(folder/'worker.log').open('w',encoding='utf-8')
        self.child=subprocess.Popen([sys.executable,'-m','ai_quant_factors.bitget.server.jobs',str(folder)],
            cwd=self.root,env=private_free_env(),stdin=subprocess.DEVNULL,stdout=self.stream,stderr=self.stream,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.current=identity
        return identity

    def cancel(self,identity):
        if identity!=self.current or not self.child or self.child.poll() is not None:
            raise RuntimeError('该任务已结束')
        # Native optimization uses a process pool. Reap the whole job tree,
        # never the independent execution core or another account's processes.
        import psutil
        parent=psutil.Process(self.child.pid)
        parent.suspend()
        descendants=parent.children(recursive=True)
        self.child.kill()
        for child in reversed(descendants):
            try:child.kill()
            except psutil.NoSuchProcess:pass
        self.child.wait(timeout=5)
        psutil.wait_procs(descendants,timeout=5)
        path=self.folder/identity/'state.json'
        data=json.loads(path.read_text(encoding='utf-8'));data.update(state='cancelled',finished_at=time.time())
        save(path,data)
        return '后台任务已取消，交易核心继续运行'

    def snapshot(self):
        rows=[]
        for path in sorted(self.folder.glob('*/state.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:20]:
            try:
                value=json.loads(path.read_text(encoding='utf-8'))
                if value['id']==self.current and value['state'] in {'running','finishing'} and self.child:
                    code=self.child.poll()
                    if code is not None:
                        self.child.wait(timeout=0)
                        if code==0 and value.get('outcome')=='succeeded':
                            try:
                                parsed=json.loads((path.parent/'result.json').read_text(encoding='utf-8'))
                                if not isinstance(parsed,dict):raise ValueError('结果不是对象')
                                value['state']='succeeded'
                            except (OSError,ValueError) as exc:
                                value.update(state='failed',error='任务结果无效：'+str(exc))
                        else:value.update(state='failed',error=value.get('error') or f'worker退出异常：{code}')
                        value.update(worker_pid=self.child.pid,exit_code=code)
                        save(path,value)
                        if self.stream:self.stream.close();self.stream=None
                rows.append(value)
            except (OSError,ValueError):continue
        return dict(jobs=rows)

    def overview(self):
        return dict(self.overview_data,**self.snapshot())

    def _refresh_overview(self):
        from vnpy.trader.database import get_database
        while not self.stop.is_set():
            try:
                rows=get_database().get_bar_overview()
                self.overview_data=dict(database=[dict(symbol=o.symbol,exchange=o.exchange.value,interval=o.interval.value,
                    count=o.count,start=str(o.start),end=str(o.end)) for o in rows],updated_at=time.time(),status='ready',
                    archive=dict(path=str(self.archive),exists=self.archive.is_file()))
            except Exception as exc:
                self.overview_data=dict(self.overview_data,status='error',error=str(exc))
            self.stop.wait(1)

    def close(self):
        self.stop.set()
        if self.child and self.child.poll() is None:self.cancel(self.current)
        if self.stream:self.stream.close()


def load_classes(source_root):
    from vnpy_ctastrategy.template import CtaTemplate
    import inspect
    import vnpy_ctastrategy.strategies as examples
    classes={}
    for file in Path(examples.__file__).parent.glob('*.py'):
        if file.name.startswith('_'):continue
        module=importlib.import_module('vnpy_ctastrategy.strategies.'+file.stem)
        for name,cls in inspect.getmembers(module,inspect.isclass):
            if issubclass(cls,CtaTemplate) and cls is not CtaTemplate:classes[name]=cls
    from ai_quant_factors.strategy_packages import inspect_strategy_packages
    for info in inspect_strategy_packages(Path(source_root)/'strategies'):
        if info['errors']:continue
        module=importlib.import_module(info['module'])
        for name,cls in inspect.getmembers(module,inspect.isclass):
            if issubclass(cls,CtaTemplate) and cls is not CtaTemplate and cls.__module__==module.__name__:
                classes[name]=cls
    return classes


def evaluate_candidate(folder,setting):
    result=run(Path(folder),dict(kind='backtest',parameters=setting))
    request=json.loads((Path(folder)/'request.json').read_text(encoding='utf-8'))
    target=request['spec']['optimization']['target']
    stats=result['statistics']
    return str(setting),stats.get(target,0),stats


def run(folder,overrides=None):
    request=json.loads((folder/'request.json').read_text(encoding='utf-8'))
    root=Path(request['root']);os.chdir(root)
    (root/'.vntrader').mkdir(exist_ok=True)
    from vnpy.trader.constant import Exchange,Interval
    from vnpy.trader.database import get_database,DB_TZ
    from vnpy.trader.object import BarData
    from ..history import PublicMarket,fetch_history,to_bars
    from ..gateway import BitgetGateway,api_symbol,native_symbol
    from ..market_storage import archive_path as storage_archive_path
    from ..file_lock import exclusive_file_lock
    spec=dict(request['spec'],**(overrides or {}));kind=spec['kind']
    raw_sym=str(spec.get('symbol') or spec.get('vt_symbol') or 'BTCUSDT')
    api_sym=api_symbol(raw_sym.removesuffix('.GLOBAL'))
    symbol=native_symbol(api_sym)
    req_archive=Path(request['archive'])
    archive_file=req_archive if (api_sym=='BTCUSDT' and req_archive.is_file()) else storage_archive_path(api_sym,Path(request['source_root'])/'data'/'bitget')
    interval=Interval.HOUR if spec.get('interval')=='1h' else Interval.MINUTE
    api_interval='1H' if interval==Interval.HOUR else '1m'
    def date(value):
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return parsed.replace(tzinfo=timezone(timedelta(hours=8))) if parsed.tzinfo is None else parsed
    start=date(spec.get('start',datetime.now(timezone.utc)-timedelta(days=2)))
    end=date(spec.get('end',datetime.now(timezone.utc)))
    if start>=end:raise ValueError('开始时间必须早于结束时间')
    database=get_database()
    if kind=='data.sync':
        from ..database_sync import sync_archive_database
        count=sync_archive_database(str(archive_file),database=database,symbol=api_sym)
        return dict(symbol=api_sym,written=count,message=f'已同步 {api_sym} 完整收盘K线至后台原生数据库')
    if kind=='data.delete':
        if spec.get('confirmed') is not True:raise ValueError('删除历史必须明确确认')
        with exclusive_file_lock(root/'history-write.lock'):
            count=database.delete_bar_data(symbol,Exchange.GLOBAL,interval)
        return dict(symbol=api_sym,deleted=count,message='只删除后台原生数据库的所选合约/周期，公共归档保留')
    if kind=='data.import':
        source_csv=spec.get('csv','')
        if spec.get('upload_id'):
            from .store import ID
            if not ID.fullmatch(str(spec['upload_id'])):raise ValueError('导入编号无效')
            source_csv=(root/'imports'/(spec['upload_id']+'.csv')).read_text(encoding='utf-8-sig')
        rows=list(csv.DictReader(io.StringIO(source_csv)))
        if not rows:raise ValueError('CSV没有数据')
        bars=[]
        for row in rows:
            raw_sym=(row.get('symbol') or '').strip()
            if raw_sym and raw_sym not in {api_sym,symbol,f'{symbol}.GLOBAL'}:raise ValueError('CSV合约与当前所选合约不匹配')
            stamp=row.get('datetime') or row.get('time')
            dt=datetime.fromtimestamp(float(stamp),timezone.utc) if str(stamp).replace('.','',1).isdigit() else date(stamp)
            values=[float(row[k]) for k in ('open','high','low','close','volume')]
            if not all(math.isfinite(v) for v in values) or min(values[:4])<=0 or values[4]<0:raise ValueError('CSV数值无效')
            bars.append(BarData(gateway_name='CSV',symbol=symbol,exchange=Exchange.GLOBAL,interval=interval,
                datetime=dt,open_price=values[0],high_price=values[1],low_price=values[2],close_price=values[3],volume=values[4]))
        with exclusive_file_lock(root/'history-write.lock'):database.save_bar_data(bars,stream=False)
        return dict(symbol=api_sym,imported=len(bars))
    if kind=='data.download':
        if request['offline']:raise ValueError('离线测试禁止网络下载')
        client=PublicMarket()
        try:
            rows=fetch_history(client.get,api_sym,api_interval,int(start.timestamp()*1000),int(end.timestamp()*1000),now_ms=int(time.time()*1000))
            bars=to_bars(rows,api_sym,api_interval)
        finally:client.close()
        if bars:
            with exclusive_file_lock(root/'history-write.lock'):database.save_bar_data(bars,stream=False)
        return dict(symbol=api_sym,downloaded=len(bars),message='仅导入实际返回的完整收盘K线')
    # SQLite stores local DB_TZ naive datetimes. Aware SQL strings exclude the
    # first exact-boundary record lexicographically (00:00:00 vs +08:00 suffix).
    db_start=start.astimezone(DB_TZ).replace(tzinfo=None)
    db_end=end.astimezone(DB_TZ).replace(tzinfo=None)
    bars=database.load_bar_data(symbol,Exchange.GLOBAL,interval,db_start,db_end)
    bars=[b for b in bars if start<=b.datetime<end]
    source='native_database'
    step=3600 if interval==Interval.HOUR else 60
    expected=max(0,int((end-start).total_seconds())//step)
    complete=len(bars)==expected and all(b.datetime.timestamp()==start.timestamp()+i*step for i,b in enumerate(bars))
    if not complete and (archive_file.is_file() or (Path(request['source_root'])/'data'/'bitget').is_dir()):
        gateway=BitgetGateway.__new__(BitgetGateway)
        gateway.archive_path=archive_file
        gateway.data_root=Path(request['source_root'])/'data'/'bitget'
        gateway.archive_root=gateway.data_root
        gateway.gateway_name='BITGET'
        archived=gateway._query_local(api_sym,api_interval,int(start.timestamp()*1000),int(end.timestamp()*1000))
        if archived:bars=archived;source='public_archive'
    if not bars:raise ValueError('该时段没有完整历史数据；请先下载/同步或调整时间')
    if kind in {'backtest','optimization'} and (len(bars)!=expected or any(b.datetime.timestamp()!=start.timestamp()+i*step for i,b in enumerate(bars))):
        raise ValueError('回测区间历史存在缺口；请先下载/同步完整数据，拒绝静默缩短回测')
    def bar(row):return dict(time=row.datetime.timestamp(),open=row.open_price,high=row.high_price,low=row.low_price,close=row.close_price,volume=row.volume)
    if kind=='data.query':return dict(symbol=api_sym,count=len(bars),source=source,interval=spec.get('interval','1m'),bars=[bar(b) for b in bars])
    from vnpy_ctastrategy.backtesting import BacktestingEngine
    classes=load_classes(request['source_root'])
    if spec.get('class_name') not in classes:raise ValueError('策略模板不存在')
    if kind=='optimization':
        from vnpy.trader.optimize import OptimizationSetting,run_bf_optimization,run_ga_optimization
        opt=spec.get('optimization',{})
        parameters=opt.get('parameters',{})
        if not parameters or not opt.get('target'):raise ValueError('优化参数和目标不能为空')
        if parameters.get('allow_live') and any(parameters['allow_live']):raise ValueError('回测禁止实盘许可')
        if any(not isinstance(v,list) or not v for v in parameters.values()):raise ValueError('优化范围无效')
        count=math.prod(len(v) for v in parameters.values())
        if count>100000:raise ValueError('单次优化组合超过100000，请缩小参数范围')
        setting=OptimizationSetting();setting.params=parameters;setting.set_target(opt['target'])
        optimize=run_ga_optimization if spec.get('use_ga') else run_bf_optimization
        logs=[]
        results=optimize(partial(evaluate_candidate,str(folder)),setting,lambda r:r[1],
            max_workers=max(1,min(int(spec.get('max_workers') or 1),32)),output=lambda msg:logs.append(str(msg)))
        return dict(symbol=api_sym,optimization_results=results,logs=logs,history_count=len(bars),source=source,
                    margin_model='native_CTA_not_PAPER_margin')
    setting=spec.get('parameters',{})
    if setting.get('allow_live'):raise ValueError('回测禁止实盘许可')
    engine=BacktestingEngine()
    pricetick=float(spec.get('pricetick',.1))
    if not math.isfinite(pricetick) or pricetick<=0:raise ValueError('最小价格变动必须大于0')
    engine.set_parameters(vt_symbol=symbol+'.GLOBAL',interval=interval,start=start,end=end,
        rate=float(spec.get('rate',.0006)),slippage=float(spec.get('slippage',0)),size=float(spec.get('size',1)),
        pricetick=pricetick,capital=float(spec.get('capital',100000)))
    logs=[]
    engine.output=lambda message:logs.append(str(message))
    engine.add_strategy(classes[spec['class_name']],setting)
    engine.history_data=bars
    engine.run_backtesting()
    if any('Traceback (most recent call last)' in line for line in logs):
        raise RuntimeError('原生回测策略回调异常：'+next(line for line in reversed(logs) if 'Traceback (most recent call last)' in line))
    engine.calculate_result()
    statistics=engine.calculate_statistics(output=False)
    daily=engine.daily_df.reset_index().to_dict('records') if engine.daily_df is not None and not engine.daily_df.empty else []
    trades=[dict(id=t.vt_tradeid,orderid=t.vt_orderid,time=t.datetime.isoformat(),direction=t.direction.value,offset=t.offset.value,
                 price=t.price,volume=t.volume) for t in engine.trades.values()]
    orders=[dict(id=o.vt_orderid,time=o.datetime.isoformat() if o.datetime else None,status=o.status.value,
                 direction=o.direction.value,offset=o.offset.value,price=o.price,volume=o.volume) for o in engine.limit_orders.values()]
    return dict(symbol=api_sym,statistics=statistics,daily=daily,trades=trades,orders=orders,logs=logs[-300:],
                bars=[bar(b) for b in bars],interval=interval.value,history_count=len(bars),source=source,
                margin_model='native_CTA_not_PAPER_margin')


if __name__=='__main__':
    from .research_limits import apply_worker_limits
    apply_worker_limits()
    folder=Path(sys.argv[1]).resolve()
    state=json.loads((folder/'state.json').read_text(encoding='utf-8'))
    try:
        result=run(folder)
        save(folder/'result.json',result)
        state.update(state='finishing',outcome='succeeded',has_result=True,finished_at=time.time())
    except Exception as exc:
        state.update(state='finishing',outcome='failed',error=str(exc),finished_at=time.time())
    save(folder/'state.json',state)
