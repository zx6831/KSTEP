"""Local-only historical computations. No gateway, trading engine or remote token."""
from datetime import datetime, timezone, timedelta
import hashlib
import importlib
import inspect
import itertools
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import traceback
from functools import lru_cache,partial

from .local_history import stamp,MINUTE
from .research_parquet import open_history


def classes(source):
    vendor=Path(source)/'vendor-strategies'
    if vendor.is_dir():
        import vnpy_ctastrategy.strategies as examples
        examples.__file__=str(vendor/'__init__.py');examples.__path__=[str(vendor)]
    from .server.jobs import load_classes
    result=load_classes(source)
    from vnpy_ctastrategy.template import CtaTemplate
    for path in (Path(source)/'strategies').glob('*.py'):
        if path.name.startswith('_'):continue
        module=importlib.import_module('strategies.'+path.stem)
        for name,cls in inspect.getmembers(module,inspect.isclass):
            if issubclass(cls,CtaTemplate) and cls is not CtaTemplate and cls.__module__==module.__name__:result[name]=cls
    return result


def isolate_execution():
    from vnpy.trader.engine import MainEngine
    from vnpy.trader.gateway import BaseGateway
    from vnpy_ctastrategy.engine import CtaEngine
    def forbidden(*args,**kwargs):raise RuntimeError('本地研究进程禁止创建交易引擎或网关')
    for cls in (MainEngine,BaseGateway,CtaEngine):cls.__init__=forbidden


def add_research_strategy(engine, strategy, settings, spec):
    engine.contract_spec = dict(spec.get('contract_spec') or {})
    engine.add_strategy(strategy, settings)
    instance = getattr(engine, 'strategy', None)
    apply_spec = getattr(instance, '_apply_contract_spec', None)
    # V13 applies the engine's rules when it creates its runtime.
    if engine.contract_spec and callable(apply_spec) and getattr(instance, 'runtime', True) is not None:
        apply_spec(engine.contract_spec)


def initialization_plan(spec,strategy):
    """Discover actual load_bar requests in an isolated, frozen-code process."""
    from vnpy_ctastrategy.backtesting import BacktestingEngine
    from vnpy.trader.constant import Interval
    requests=[]
    engine=BacktestingEngine()
    engine.set_parameters(vt_symbol=spec['vt_symbol'],interval=Interval(spec['interval']),
        start=datetime.fromisoformat(spec['start']),end=datetime.fromisoformat(spec['end']),
        rate=spec['rate'],slippage=spec['slippage'],size=spec['size'],pricetick=spec['pricetick'],capital=spec['capital'])
    def load(vt_symbol,days,interval,callback,use_database):
        if vt_symbol!=spec['vt_symbol'] or interval not in (Interval.MINUTE,Interval.HOUR):
            raise ValueError('本地研究预热只支持当前合约的1m/1h历史')
        if int(days)!=days or days<0:raise ValueError('策略预热天数必须是非负整数')
        requests.append(dict(days=int(days),interval=interval.value));return []
    engine.load_bar=load
    settings=dict(spec['parameters'])
    candidates=spec.get('optimization',{}).get('parameters',{}).get('warmup_days',[])
    if candidates:settings['warmup_days']=max(candidates)
    add_research_strategy(engine, strategy, settings, spec)
    engine.strategy.on_init()
    return requests


def backtest(spec,bars,strategy,output,history=None):
    from vnpy_ctastrategy.backtesting import BacktestingEngine
    from vnpy.trader.constant import Exchange,Interval
    from vnpy.trader.object import BarData
    tz=timezone(timedelta(hours=8))
    engine=BacktestingEngine()
    logs=[]
    def log(message):
        logs.append(str(message));output(str(message))
    engine.output=log
    engine.set_parameters(vt_symbol=spec['vt_symbol'],interval=Interval(spec['interval']),
        start=datetime.fromisoformat(spec['start']),end=datetime.fromisoformat(spec['end']),
        rate=spec['rate'],slippage=spec['slippage'],size=spec['size'],pricetick=spec['pricetick'],capital=spec['capital'])
    def native(rows,interval):
        return [BarData(gateway_name='LOCAL_RESEARCH',symbol=spec['vt_symbol'].split('.')[0],exchange=Exchange.GLOBAL,
            interval=interval,datetime=datetime.fromtimestamp(r['time'],tz),open_price=r['open'],
            high_price=r['high'],low_price=r['low'],close_price=r['close'],volume=r['volume'],turnover=r.get('turnover',0)) for r in rows]
    start,end=stamp(spec['start']),stamp(spec['end'])
    input_bars=bars
    initialization=[]
    def load(vt_symbol,days,interval,callback,use_database):
        if vt_symbol!=spec['vt_symbol'] or interval not in (Interval.MINUTE,Interval.HOUR):
            raise ValueError('本地研究预热只支持当前合约的1m/1h历史')
        if int(days)!=days or days<0:raise ValueError('策略预热天数必须是非负整数')
        first=start-int(days)*1440*MINUTE
        rows=history.bars(first,start,interval.value) if history is not None and days else [
            r for r in input_bars if first<=int(r['time']*1000)<start]
        expected=int(days)*1440//(60 if interval==Interval.HOUR else 1)
        if len(rows)!=expected:raise ValueError(f'策略预热历史不完整：需要{expected}根{interval.value}，实际{len(rows)}根；请补齐开始日期之前的历史')
        initialization.append(dict(days=int(days),interval=interval.value,count=len(rows),start_ms=first,end_ms=start))
        log(f'策略初始化预热：{days}天 / {len(rows):,}根{interval.value}，全部早于回测开始，不计入成交和收益')
        return native(rows,interval)
    engine.load_bar=load
    add_research_strategy(engine, strategy, spec['parameters'], spec)
    bars=[r for r in bars if start<=int(r['time']*1000)<end]
    conversion_started=time.perf_counter()
    engine.history_data=native(bars,Interval(spec['interval']))
    conversion_seconds=time.perf_counter()-conversion_started
    replay_started=time.perf_counter()
    engine.run_backtesting()
    replay_seconds=time.perf_counter()-replay_started
    if any('Traceback (most recent call last)' in line for line in logs):raise RuntimeError('\n'.join(logs[-4:]))
    daily_frame = engine.calculate_result()
    if daily_frame is not None and not daily_frame.empty and 'slippage_rate' in spec:
        # Apply the proportional cost to filled turnover at the matched prices.
        daily_frame['slippage'] = daily_frame['turnover'] * spec['slippage_rate']
        daily_frame['net_pnl'] = daily_frame['total_pnl'] - daily_frame['commission'] - daily_frame['slippage']
    statistics=engine.calculate_statistics(output=False)
    daily=engine.daily_df.reset_index().to_dict('records') if engine.daily_df is not None and not engine.daily_df.empty else []
    return dict(statistics=statistics,daily=daily,logs=logs,
        trades=[dict(id=t.vt_tradeid,orderid=t.vt_orderid,time=t.datetime.isoformat(),direction=t.direction.value,
                     offset=t.offset.value,price=t.price,volume=t.volume) for t in engine.trades.values()],
        orders=[dict(id=o.vt_orderid,time=o.datetime.isoformat() if o.datetime else None,status=o.status.value,
                     direction=o.direction.value,offset=o.offset.value,price=o.price,volume=o.volume) for o in engine.limit_orders.values()],
        bars=bars,history_count=len(bars),initialization=initialization,interval=spec['interval'],source='local_research_snapshot',
        margin_model='native_CTA_not_PAPER_margin',
        performance=dict(bar_objects_seconds=conversion_seconds,replay_seconds=replay_seconds))


@lru_cache(maxsize=1)
def evaluation_context(request_path):
    folder=Path(request_path).parent
    request=json.loads(Path(request_path).read_text(encoding='utf-8'))
    os.chdir(folder);sys.path.insert(0,request['source_root']);isolate_execution()
    cache=open_history(folder,request)
    bars=cache.bars(request['start_ms'],request['end_ms'],request['spec']['interval'])
    return request,bars,classes(request['source_root'])


def evaluate_candidate(request_path,setting):
    request,bars,available=evaluation_context(request_path)
    spec=request['spec'];parameters=dict(spec['parameters'],**setting)
    if parameters.get('allow_live'):raise ValueError('优化禁止实盘许可')
    result=backtest(dict(spec,parameters=parameters),bars,available[spec['class_name']],lambda message:None,
        open_history(Path(request_path).parent,request))
    stats=result['statistics']
    return str(parameters),stats.get(spec['optimization']['target'],0),stats


def target_value(result):return result[1] if result[1] is not None else -math.inf


def main():
    folder=Path(sys.argv[1]).resolve()
    request=json.loads((folder/'request.json').read_text(encoding='utf-8'))
    os.chdir(folder);(folder/'.vntrader').mkdir(exist_ok=True)
    source=Path(request['source_root']);sys.path.insert(0,str(source))
    isolate_execution()
    from .server.jobs import save
    sequence=0
    def emit(message,phase='replay',progress=None):
        nonlocal sequence
        sequence+=1
        match=re.search(r'\[(\d+)%\]',str(message))
        if match:progress=int(match[1])
        item=dict(job_id=folder.name,seq=sequence,time=time.time(),phase=phase,message=str(message),progress=progress)
        # A file channel is independent of user strategy stdout; readers never parse arbitrary prints.
        with (folder/'events.jsonl').open('a',encoding='utf-8') as stream:stream.write(json.dumps(item,ensure_ascii=False)+'\n');stream.flush()
    try:
        emit('正在本机加载策略源码快照','loading',0)
        available=classes(source)
        if request.get('plan_initialization'):
            save(folder/'warmup-plan.json',initialization_plan(request['spec'],available[request['spec']['class_name']]))
            return 0
        if request.get('catalog'):
            save(folder/'result.json',dict(templates=[dict(class_name=name,defaults={p:getattr(cls,p) for p in cls.parameters},
                file=inspect.getfile(cls)) for name,cls in sorted(available.items())]))
        else:
            spec=request['spec']
            if spec['class_name'] not in available:raise ValueError('本地策略不存在，请重新加载策略类')
            if spec.get('parameters',{}).get('allow_live'):raise ValueError('本地研究禁止实盘许可')
            validation_started=time.perf_counter()
            cache=open_history(folder,request)
            if request.get('data_format')=='sqlite' or not request.get('frozen_parquet'):
                digest=hashlib.sha256()
                with cache.db() as db:
                    for row in db.execute('SELECT * FROM candles ORDER BY timestamp_ms'):
                        digest.update(json.dumps(row,separators=(',',':')).encode())
                if digest.hexdigest()!=request['manifest']['data']['sha256']:
                    raise ValueError('冻结数据指纹与同步凭据不一致，请重试本地研究')
            validation_seconds=time.perf_counter()-validation_started
            read_started=time.perf_counter()
            bars=cache.bars(request['start_ms'],request['end_ms'],spec['interval'])
            read_seconds=time.perf_counter()-read_started
            emit(f'本地完整历史就绪：{len(bars)}根，开始回放','replay',0)
            if spec['kind']=='optimization':
                params=spec['optimization']['parameters'];keys=list(params)
                combinations=math.prod(len(v) for v in params.values())
                if not combinations or combinations>100000:raise ValueError('优化组合数量无效')
                evaluate=partial(evaluate_candidate,str(folder/'request.json'))
                if spec.get('use_ga'):
                    import random
                    random.seed(spec.get('random_seed',0))
                    from vnpy.trader.optimize import OptimizationSetting,run_ga_optimization
                    import contextlib
                    setting=OptimizationSetting();setting.params=params;setting.set_target(spec['optimization']['target'])
                    class Output:
                        buffer=''
                        def write(self,text):
                            self.buffer+=text
                            while '\n' in self.buffer:
                                line,self.buffer=self.buffer.split('\n',1)
                                if line.strip():
                                    parts=line.split();progress=None
                                    if len(parts)>1 and parts[0].isdigit() and parts[1].isdigit():
                                        progress=round(int(parts[0])/spec['ga_config']['ngen']*100)
                                    emit(line,'optimization',progress)
                        def flush(self):pass
                    with contextlib.redirect_stdout(Output()):
                        values=run_ga_optimization(evaluate,setting,target_value,max_workers=spec['max_workers'],**spec['ga_config'],
                            output=lambda text:emit(str(text),'optimization'))
                else:
                    from concurrent.futures import ProcessPoolExecutor,as_completed
                    import multiprocessing
                    values=[]
                    settings=(dict(zip(keys,setting)) for setting in itertools.product(*(params[k] for k in keys)))
                    with ProcessPoolExecutor(max_workers=spec['max_workers'],mp_context=multiprocessing.get_context('spawn')) as pool:
                        futures=[pool.submit(evaluate,setting) for setting in settings]
                        for i,future in enumerate(as_completed(futures)):
                            values.append(future.result())
                            emit(f'本地优化候选 {i+1}/{combinations}，成功{i+1}，失败0，当前最佳{max(target_value(v) for v in values)}','optimization',round((i+1)/combinations*100))
                    values.sort(key=target_value,reverse=True)
                result=dict(optimization_results=values,history_count=len(bars),logs=[],optimizer='local_ga' if spec.get('use_ga') else 'local_exhaustive')
            else:result=backtest(spec,bars,available[spec['class_name']],emit,cache)
            result.setdefault('performance',{}).update(data_format=request.get('data_format','sqlite'),validation_seconds=validation_seconds,read_seconds=read_seconds)
            result['research_manifest']=request['manifest']
            save(folder/'result.json',result)
        emit('本地研究计算完成','completed',100)
        save(folder/'state.json',dict(state='succeeded',finished_at=time.time(),worker_pid=os.getpid()))
        return 0
    except Exception as exc:
        emit(str(exc),'failed');save(folder/'state.json',dict(state='failed',error=str(exc),traceback=traceback.format_exc()))
        return 1


if __name__=='__main__':raise SystemExit(main())
