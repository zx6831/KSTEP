"""Original-widget adapters for local research; never send a trading/job command."""
import csv
import hashlib
import importlib.metadata
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import closing
from copy import copy, deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from .backtest_archive import DATASET_FILE, BacktestArchive
from .gateway import api_symbol, native_symbol
from .local_history import MINUTE, PROJECT, Cancelled, HistoryCache, checked_stop, pack_rows, stamp
from .market_storage import _clean_symbols, _research_symbols
from .remote_client import RemoteBacktester, bar_objects, native_wait


class OfflineSource:
    def fetch(self,*args):raise OSError('当前研究数据集使用离线缓存')


def worker_env(source):
    # Do not forward API keys, auth tokens, private trading config or dotenv.
    allowed={'PATH','SYSTEMROOT','WINDIR','COMSPEC','TEMP','TMP','PATHEXT','SYSTEMDRIVE'}
    env={k:v for k,v in os.environ.items() if k.upper() in allowed}
    env.update(PYTHONUTF8='1',PYTHONUNBUFFERED='1',PYTHONDONTWRITEBYTECODE='1',
               PYTHONPATH=str(source)+os.pathsep+str(PROJECT/'src')+os.pathsep+str(PROJECT),
               OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
    return env


def freeze_source(project,folder):
    target=folder/'source';hashes={}
    for path in (Path(project)/'strategies').rglob('*'):
        relative=path.relative_to(project)
        if not path.is_file() or any(p.startswith('.') or p=='__pycache__' for p in relative.parts):continue
        if path.suffix not in {'.py','.json','.yaml','.yml','.toml'}:continue
        dest=target/relative;dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,dest);hashes[relative.as_posix()]=hashlib.sha256(dest.read_bytes()).hexdigest()
    # Installed example strategies are also part of the reproducibility receipt.
    import vnpy_ctastrategy.strategies
    for path in Path(vnpy_ctastrategy.strategies.__file__).parent.glob('*.py'):
        dest=target/'vendor-strategies'/path.name;dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,dest)
        hashes['vnpy_ctastrategy.strategies/'+path.name]=hashlib.sha256(dest.read_bytes()).hexdigest()
    return target,hashes


def kill_worker(child):
    if child is None or child.poll() is not None:return
    import psutil
    try:
        parent=psutil.Process(child.pid);parent.suspend();children=parent.children(recursive=True)
        child.kill()
        for process in reversed(children):
            try:process.kill()
            except psutil.NoSuchProcess:pass
        child.wait(timeout=5);psutil.wait_procs(children,timeout=5)
    except psutil.NoSuchProcess:pass


class LocalBacktester(RemoteBacktester):
    local_research=True
    def __init__(self,events,root,source=None,project=PROJECT,*,load_catalog=True):
        # Base result converters contain no execution logic; use only a local event sink.
        super().__init__(SimpleNamespace(events=events))
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        self.project=Path(project)
        if source is None and os.environ.get('LOCAL_RESEARCH_OFFLINE')=='1':source=OfflineSource()
        self._base_source=source
        self._symbol='BTCUSDT'
        self._server_caches={}
        self._personal_caches={}
        self.server_cache=self.get_cache('BTCUSDT',personal=False)
        self.personal_cache=self.get_cache('BTCUSDT',personal=True)
        self.cache=self.server_cache
        self.stop_event=threading.Event();self.child=None;self._guard=threading.Lock()
        self.catalog={};self._catalog_loaded=False;self.progress_callbacks=[];self.latest_progress={};self.state='idle';self.event_records=[]
        if load_catalog:
            self.reload_strategy_class()

    def _source_for(self, sym: str):
        base = self._base_source
        if base is None:
            from .bitget_local_sync import BitgetHistorySource
            return BitgetHistorySource(symbol=sym)
        if getattr(base, 'symbol', None) in (None, sym):
            return base
        source = copy(base)
        source.symbol = sym
        return source

    def get_cache(self, symbol='BTCUSDT', *, personal=False):
        raw = str(symbol or 'BTCUSDT')
        if '.' in raw and not raw.endswith('.GLOBAL'):
            raise ValueError('不支持的合约代码：' + raw)
        sym = api_symbol(raw.removesuffix('.GLOBAL'))
        store = self._personal_caches if personal else self._server_caches
        cached = store.get(sym)
        if cached is not None:
            return cached
        if sym == 'BTCUSDT':
            path = self.root / ('manual-history.sqlite' if personal else 'history.sqlite')
        else:
            path = self.root / 'symbols' / sym / ('manual-history.sqlite' if personal else 'history.sqlite')
            path.parent.mkdir(parents=True, exist_ok=True)
        cache = HistoryCache(
            path,
            source=OfflineSource() if personal else self._source_for(sym),
            seed_paths=[] if personal else None,
            symbol=sym,
        )
        store[sym] = cache
        return cache

    def select_symbol(self, symbol='BTCUSDT'):
        if self.thread and self.thread.is_alive():
            raise RuntimeError('运行中的研究已冻结数据，请完成或取消后切换合约')
        raw = str(symbol or 'BTCUSDT')
        if '.' in raw and not raw.endswith('.GLOBAL'):
            raise ValueError('不支持的合约代码：' + raw)
        sym = api_symbol(raw.removesuffix('.GLOBAL'))
        is_personal = self.cache is self.personal_cache
        self._symbol = sym
        self.server_cache = self.get_cache(sym, personal=False)
        self.personal_cache = self.get_cache(sym, personal=True)
        self.cache = self.personal_cache if is_personal else self.server_cache
        return sym

    def _folder(self):
        identity=uuid.uuid4().hex;folder=self.root/'jobs'/identity;folder.mkdir(parents=True)
        return folder

    def _spawn(self,folder,request):
        (folder/'request.json').write_text(json.dumps(request,ensure_ascii=False,default=str),encoding='utf-8')
        log=(folder/'worker.log').open('w',encoding='utf-8')
        try:
            return subprocess.Popen([sys.executable,'-m','ai_quant_factors.bitget.local_research_worker',str(folder)],
                cwd=folder,env=worker_env(request['source_root']),stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        finally:log.close()

    @native_wait(progress=False)
    def reload_strategy_class(self):
        if self.thread and self.thread.is_alive():raise RuntimeError('请先等待或取消当前本地研究任务，再重载策略')
        folder=self._folder()
        # Discovery in an isolated process: strategy module imports do not enter the GUI.
        child=self._spawn(folder,dict(catalog=True,source_root=str(self.project)))
        try:code=child.wait(timeout=60)
        except subprocess.TimeoutExpired:kill_worker(child);raise RuntimeError('本地策略发现超时')
        if code:
            state=json.loads((folder/'state.json').read_text(encoding='utf-8')) if (folder/'state.json').exists() else {}
            raise RuntimeError('本地策略加载失败：'+state.get('error',(folder/'worker.log').read_text(encoding='utf-8')[-1000:]))
        result=json.loads((folder/'result.json').read_text(encoding='utf-8'))
        self.catalog={r['class_name']:r for r in result['templates']}
        self._catalog_loaded=True
        self.write_log('本地策略类已重新加载；不会更新服务器运行中的策略')

    def _ensure_catalog(self):
        if not self._catalog_loaded:
            self.reload_strategy_class()

    def init_engine(self):pass
    def select_dataset(self,personal=False):
        if self.thread and self.thread.is_alive():raise RuntimeError('运行中的研究已冻结数据，请完成或取消后切换数据集')
        self.cache=self.personal_cache if personal else self.server_cache
    def get_strategy_class_names(self):self._ensure_catalog();return list(self.catalog)
    def get_default_setting(self,name):self._ensure_catalog();return deepcopy(self.catalog[name]['defaults'])
    def get_strategy_class_file(self,name):self._ensure_catalog();return self.catalog[name]['file']

    def _progress(self,message,phase='sync',progress=None):
        item=dict(job_id=self.job_id,seq=len(self.event_records)+1,time=time.time(),phase=phase,message=message,progress=progress)
        self._deliver(item)

    def _deliver(self,item):
        self.latest_progress=item;self.event_records.append(item);self.write_log(item['message'])
        if self.job_id:
            with (self.root/'jobs'/self.job_id/'view-events.jsonl').open('a',encoding='utf-8') as stream:
                stream.write(json.dumps(item,ensure_ascii=False)+'\n')
        for callback in list(self.progress_callbacks):callback(item)

    def _start(self,spec,finished_event=None):
        with self._guard:
            if self.thread and self.thread.is_alive():self.write_log('已有本地研究任务运行');return False
            spec = deepcopy(spec)
            target_sym = api_symbol(str(spec.get('vt_symbol') or spec.get('symbol') or self._symbol).removesuffix('.GLOBAL'))
            if 'data_source' in spec:
                if spec['data_source'] not in ('local', 'personal'):
                    raise ValueError('研究数据源必须是 local 或 personal')
                is_personal = spec['data_source'] == 'personal'
                target_cache = self.get_cache(target_sym, personal=is_personal)
            elif 'use_personal' in spec:
                is_personal = spec['use_personal']
                if type(is_personal) is not bool:
                    raise ValueError('use_personal 必须是布尔值')
                target_cache = self.get_cache(target_sym, personal=is_personal)
            else:
                is_personal = self.cache is self.personal_cache
                target_cache = self.cache if target_sym == self._symbol else self.get_cache(target_sym, personal=is_personal)
            self.result={};self.state='syncing';self.stop_event.clear();self.event_records=[]
            folder=self._folder();self.job_id=folder.name
            def work():
                try:
                    a,b=stamp(spec['start']),stamp(spec['end'])
                    source,hashes=freeze_source(self.project,folder)
                    warmup=[];history_start=a
                    if spec['kind']!='data.download':
                        preparation=folder/'initialization';preparation.mkdir()
                        self._progress('检查策略初始化所需的预热历史','initialization',0)
                        self.child=self._spawn(preparation,dict(plan_initialization=True,spec=spec,source_root=str(source)))
                        while self.child.poll() is None:
                            checked_stop(self.stop_event);self.stop_event.wait(.05)
                        if self.child.returncode:
                            failure=json.loads((preparation/'state.json').read_text(encoding='utf-8'))
                            raise RuntimeError('策略初始化检查失败：'+failure.get('error','未知错误'))
                        warmup=json.loads((preparation/'warmup-plan.json').read_text(encoding='utf-8'))
                        history_start=min([a]+[a-r['days']*1440*MINUTE for r in warmup])
                        if history_start<a:self._progress(f"预热历史需额外{(a-history_start)//(1440*MINUTE)}天；预热期间不交易、不计收益",'initialization',0)
                    self._progress('本地研究：检查历史缓存并自动增量同步','sync',0)
                    receipt=target_cache.ensure(history_start,b,stop=self.stop_event,output=self._progress)
                    receipt['dataset_id']='personal-csv' if is_personal else 'public-local-history'
                    if is_personal:receipt['verification_status']='personal_local'
                    if spec['kind']=='data.download':
                        self.result=dict(downloaded=receipt['count'],data=receipt);self.state='succeeded'
                        self._progress('公共历史增量同步到本机完成','completed',100)
                        return
                    checked_stop(self.stop_event)
                    target_cache.snapshot(history_start,b,folder/DATASET_FILE)
                    from .research_parquet import prepare_cached_snapshot
                    columnar=None
                    if os.getenv('LOCAL_RESEARCH_DATA_FORMAT','parquet')!='sqlite':
                        self._progress('生成并核验本地Parquet研究快照','loading',0)
                        columnar=prepare_cached_snapshot(folder/DATASET_FILE,folder/'dataset.parquet',receipt['sha256'],
                            self.root/'parquet-cache',self.stop_event,symbol=target_sym)
                    manifest=dict(location='LOCAL',job_id=self.job_id,data=receipt,source_hashes=hashes,
                        initialization=warmup,evaluation_range=dict(start_ms=a,end_ms=b),
                        parameters=spec,engine_versions={n:importlib.metadata.version(n) for n in ('vnpy','vnpy_ctastrategy')})
                    request=dict(spec=spec,start_ms=a,end_ms=b,source_root=str(source),manifest=manifest,
                                 data_format='parquet' if columnar else 'sqlite',frozen_parquet=columnar)
                    self._progress('历史已冻结，启动本机独立研究进程','loading',0)
                    self.child=self._spawn(folder,request);self.state='running'
                    offset=0
                    while True:
                        checked_stop(self.stop_event)
                        path=folder/'events.jsonl'
                        if path.exists():
                            with path.open(encoding='utf-8') as stream:
                                stream.seek(offset)
                                while True:
                                    line=stream.readline()
                                    if not line or not line.endswith('\n'):break
                                    offset=stream.tell();item=json.loads(line)
                                    item['seq']=len(self.event_records)+1;self._deliver(item)
                        code=self.child.poll()
                        if code is not None:
                            # Read all flushed events once more after observing process exit.
                            if path.exists() and path.stat().st_size>offset:continue
                            break
                        self.stop_event.wait(.05)
                    state=json.loads((folder/'state.json').read_text(encoding='utf-8')) if (folder/'state.json').exists() else {}
                    if code or state.get('state')!='succeeded':raise RuntimeError(state.get('error') or (folder/'worker.log').read_text(encoding='utf-8')[-2000:])
                    self.result=json.loads((folder/'result.json').read_text(encoding='utf-8'));self.state='succeeded'
                    latest='latest.json' if spec['kind']=='backtest' else 'latest-optimization.json'
                    (self.root/latest).write_text(json.dumps(dict(job_id=self.job_id,folder=str(folder))),encoding='utf-8')
                    if finished_event:
                        from vnpy.event import Event
                        self.session.events.put(Event(finished_event,dict(job_id=self.job_id)))
                except Cancelled:
                    kill_worker(self.child);self.state='cancelled';self._progress('本地研究已取消；服务器策略未改变','cancelled')
                except Exception as exc:
                    kill_worker(self.child);self.state='failed';self._progress('本地研究失败：'+str(exc),'failed')
                finally:
                    self.child=None
                    (folder/'view-state.json').write_text(json.dumps(dict(state=self.state,job_id=folder.name,last_progress=self.latest_progress),ensure_ascii=False),encoding='utf-8')
            self.thread=threading.Thread(target=work,name='local-research-supervisor',daemon=True);self.thread.start()
        return True

    def spec(self,kind,vt_symbol,interval,start,end,**values):
        return RemoteBacktester.spec(kind,vt_symbol,interval,start,end,**values)

    def start_backtesting(
        self, cls, symbol, interval, start, end, rate, slippage, size, pricetick, capital, setting, *,
        slippage_rate=None, data_source=None, use_personal=None, contract_spec=None
    ):
        from vnpy_ctabacktester.engine import EVENT_BACKTESTER_BACKTESTING_FINISHED

        if slippage_rate is not None:
            if slippage != 0:
                raise ValueError('百分比滑点不能与固定价差滑点同时使用')
            if not all(math.isfinite(value) and value >= 0 for value in (rate, slippage_rate)):
                raise ValueError('手续费率和预计滑点率必须为有限的非负数')
            setting = dict(setting)
            if 'one_side_cost' in setting:
                setting['one_side_cost'] = float(Decimal(str(rate)) + Decimal(str(slippage_rate)))
        options = {key: value for key, value in dict(slippage_rate=slippage_rate, data_source=data_source,
                   use_personal=use_personal, contract_spec=contract_spec).items() if value is not None}
        spec = self.spec(
            'backtest', symbol, interval, start, end, class_name=cls, rate=rate, slippage=slippage,
            size=size, pricetick=pricetick, capital=capital, parameters=setting, **options,
        )
        return self._start(spec, EVENT_BACKTESTER_BACKTESTING_FINISHED)

    def start_optimization(self,cls,symbol,interval,start,end,rate,slippage,size,pricetick,capital,setting,use_ga,max_workers,
                           *,data_source=None,use_personal=None,contract_spec=None):
        from vnpy_ctabacktester.engine import EVENT_BACKTESTER_OPTIMIZATION_FINISHED
        options = {key: value for key, value in dict(data_source=data_source, use_personal=use_personal,
                   contract_spec=contract_spec).items() if value is not None}
        spec=self.spec('optimization',symbol,interval,start,end,class_name=cls,rate=rate,slippage=slippage,
            size=size,pricetick=pricetick,capital=capital,parameters=self.get_default_setting(cls),
            optimization=dict(parameters=setting.params,target=setting.target_name),use_ga=use_ga,
            random_seed=0,
            ga_config=dict(pop_size=100,ngen=30),
            max_workers=max(1,min(int(max_workers or 1),max(1,(os.cpu_count() or 2)-1),4)),**options)
        return self._start(spec,EVENT_BACKTESTER_OPTIMIZATION_FINISHED)

    def cancel(self):
        if not self.thread or not self.thread.is_alive():return None
        self.stop_event.set()
        return dict(result=dict(message='已请求取消本地研究；不发送服务器命令'))

    def backtest_history(self):
        return BacktestArchive(self.root).history()

    def restore(self, job_id=None):
        if self.thread and self.thread.is_alive():
            raise RuntimeError("本地研究仍在运行")
        self.job_id, self.result = BacktestArchive(self.root).restore(job_id)

    def get_history_data(self):
        bars=super().get_history_data()
        for bar in bars:bar.datetime=bar.datetime.astimezone(timezone(timedelta(hours=8)))
        return bars

    def close(self):
        self.stop_event.set();kill_worker(self.child)
        if self.thread and self.thread.is_alive():self.thread.join(timeout=5)


class LocalData:
    local_research=True
    def __init__(self,backtester):self.backtester=backtester;self.view_cache=None
    @property
    def cache(self):return self.view_cache or self.backtester.cache
    @staticmethod
    def _contract(symbol,exchange,interval):
        if exchange.value!='GLOBAL' or interval.value not in {'1m','1h'}:
            raise ValueError('本地研究数据仅支持 USDT-FUTURES (.GLOBAL) 1m/1h')
        raw=str(symbol or '')
        if '.' in raw and not raw.endswith('.GLOBAL'):
            raise ValueError('不支持的合约代码：'+raw)
        try:
            sym=api_symbol(raw.removesuffix('.GLOBAL'))
        except ValueError as exc:
            raise ValueError('不支持的合约代码：'+str(symbol)) from exc
        return sym,native_symbol(sym)
    def _cache_for(self,api_sym,*,personal=None):
        view = self.cache
        if personal is None:
            if view.symbol == api_sym:
                return view
            personal = self.backtester.cache is self.backtester.personal_cache
        return self.backtester.get_cache(api_sym,personal=bool(personal))
    def has_personal_for(self, symbol) -> bool:
        sym = api_symbol(str(symbol).removesuffix('.GLOBAL'))
        root = self.backtester.root
        directory = root if sym == 'BTCUSDT' else root / 'symbols' / sym
        path = directory / 'manual-history.sqlite'
        if not path.is_file():
            return False
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            return db.execute('SELECT 1 FROM candles LIMIT 1').fetchone() is not None
    def all_local_symbols(self) -> list[str]:
        root = self.backtester.root
        symbols = list(_research_symbols(root))
        if any((root / name).is_file() for name in ('history.sqlite', 'manual-history.sqlite')):
            symbols.append('BTCUSDT')
        return _clean_symbols(symbols)
    def get_bar_overview(self,cache=None):
        from vnpy.trader.database import BarOverview
        from vnpy.trader.constant import Exchange,Interval
        cache=cache or self.cache
        sym_native=native_symbol(getattr(cache,'symbol','BTCUSDT'))
        version=cache.version();key=(str(cache.path),version)
        saved=getattr(self,'_overview_cache',{}).get(key)
        if saved is not None:return list(saved)
        first,last,count=cache.overview()
        if not count:return []
        tz=timezone(timedelta(hours=8))
        result=[BarOverview(symbol=sym_native,exchange=Exchange.GLOBAL,interval=Interval.MINUTE,
            count=count,start=datetime.fromtimestamp(first/1000,tz),end=datetime.fromtimestamp(last/1000,tz))]
        with cache.db() as db:
            hours=db.execute('SELECT h FROM (SELECT (timestamp_ms/3600000)*3600000 h,count(*) n FROM candles GROUP BY h) WHERE n=60 ORDER BY h').fetchall()
        if hours:result.append(BarOverview(symbol=sym_native,exchange=Exchange.GLOBAL,interval=Interval.HOUR,
            count=len(hours),start=datetime.fromtimestamp(hours[0][0]/1000,tz),end=datetime.fromtimestamp(hours[-1][0]/1000,tz)))
        if version==cache.version():
            # At most the two local datasets; do not retain an entry per historical commit.
            saved=getattr(self,'_overview_cache',{})
            self._overview_cache={k:v for k,v in saved.items() if k[0]!=str(cache.path)}
            self._overview_cache[key]=list(result)
        return result
    @native_wait
    def load_bar_data(self,symbol,exchange,interval,start,end):
        api_sym,sym_native=self._contract(symbol,exchange,interval)
        cache=self._cache_for(api_sym)
        if cache.missing(stamp(start),stamp(end)):
            raise ValueError('本地所选区间有缺口，请先点击“同步最新K线”或调整日期')
        bars=bar_objects(cache.bars(stamp(start),stamp(end),interval.value),interval,symbol=sym_native)
        for bar in bars:bar.datetime=bar.datetime.astimezone(timezone(timedelta(hours=8)))
        return bars
    def delete_bar_data(self,symbol,exchange,interval):
        api_sym,_=self._contract(symbol,exchange,interval)
        return self._cache_for(api_sym).delete(interval.value)
    @native_wait
    def output_data_to_csv(self,file_path,symbol,exchange,interval,start,end):
        bars=self.load_bar_data(symbol,exchange,interval,start,end)
        with open(file_path,'w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=['datetime','open','high','low','close','volume','turnover'])
            writer.writeheader()
            for bar in bars:writer.writerow(dict(datetime=bar.datetime.isoformat(),open=bar.open_price,high=bar.high_price,
                low=bar.low_price,close=bar.close_price,volume=bar.volume,turnover=bar.turnover))
        return True
    @native_wait
    def import_data_from_csv(self,file_path,symbol,exchange,interval,tz_name,datetime_head,open_head,high_head,
                             low_head,close_head,volume_head,turnover_head,open_interest_head,datetime_format):
        api_sym,sym_native=self._contract(symbol,exchange,interval)
        if self.backtester.thread and self.backtester.thread.is_alive():raise RuntimeError('请先等待或取消运行中的研究任务，再导入数据')
        if interval.value!='1m':raise ValueError('个人CSV请导入1m原始K线；1h只能由完整60分钟合成')
        from zoneinfo import ZoneInfo
        rows=[]
        with open(file_path,encoding='utf-8-sig') as stream:
            for row in csv.DictReader(stream):
                if row.get('symbol') and row['symbol'] not in {api_sym,sym_native}:raise ValueError('CSV合约不匹配')
                value = row[datetime_head]
                dt = datetime.strptime(value, datetime_format) if datetime_format else datetime.fromisoformat(value.replace('Z', '+00:00'))
                if dt.tzinfo is None:dt=dt.replace(tzinfo=ZoneInfo(tz_name))
                rows.append([stamp(dt),*[float(row[k]) for k in (open_head,high_head,low_head,close_head,volume_head)],float(row.get(turnover_head) or 0)])
        if not rows:raise ValueError('CSV没有数据')
        start,end=rows[0][0],rows[-1][0]+MINUTE
        if end>int(time.time()*1000)//MINUTE*MINUTE:raise ValueError('CSV包含未收盘K线')
        from .file_lock import exclusive_file_lock
        cache=self.backtester.get_cache(api_sym,personal=True)
        with exclusive_file_lock(cache.path.with_suffix('.sync.lock')):
            cache._commit(pack_rows(rows,start,end,'personal-csv:'+str(Path(file_path).resolve()),symbol=api_sym),start,end,complete=True)
        self.view_cache=cache
        self.backtester.write_log(f'已导入 {api_sym} 个人CSV独立数据集')
        tz=timezone(timedelta(hours=8))
        return datetime.fromtimestamp(start/1000,tz),datetime.fromtimestamp((end-MINUTE)/1000,tz),len(rows)
    @native_wait
    def download_bar_data(self,symbol,exchange,interval,start,output,end=None):
        from vnpy.trader.constant import Interval
        interval=Interval(interval) if isinstance(interval,str) else interval
        api_sym,_=self._contract(symbol,exchange,interval)
        a=stamp(start);step=60*MINUTE if interval.value=='1h' else MINUTE
        b=stamp(end) if end else int(time.time()*1000)//step*step
        return self._cache_for(api_sym,personal=False).ensure(a,b,output=output)['count']
    def download_tick_data(self,*args):raise RuntimeError('本地研究提供完整K线，不支持历史逐笔下载')


def install_local_research(main,root,source=None,*,load_catalog=True):
    engine=LocalBacktester(main.event_engine,root,source,load_catalog=load_catalog)
    main.backtester=engine;main.data=LocalData(engine)
    return engine
