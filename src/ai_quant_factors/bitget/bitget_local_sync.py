"""Public Bitget → local research only. No keys, SSH or hosted commands."""
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from contextlib import closing

from .file_lock import exclusive_file_lock
from .gateway import api_symbol
from .local_history import MINUTE,checked_stop,pack_rows,read_archive
from .market_storage import local_sync_archive


class BitgetHistorySource:
    batch_minutes=100
    verify_seed=False
    verification_label='bitget_verified'
    refresh_overlap=False
    def __init__(self,market_factory=None,symbol='BTCUSDT'):
        self.market_factory=market_factory;self.symbol=api_symbol(symbol);self._now=0;self._checked=0
    def market(self):
        from .history import PublicMarket
        return (self.market_factory or PublicMarket)()
    def closed_end(self,stop=None):
        checked_stop(stop)
        market=self.market()
        try:
            data=market.get('/api/v3/market/time')
            self._now=int(data['serverTime'] if isinstance(data,dict) else data)
            if self._now<MINUTE:raise ValueError('Bitget服务器时间无效')
            self._checked=time.monotonic();return self._now//MINUTE*MINUTE
        finally:market.close()
    def first_trade_minute(self, stop=None):
        from .history import CATEGORY

        checked_stop(stop)
        market = self.market()
        try:
            rows = market.get('/api/v3/market/instruments', {'category': CATEGORY, 'symbol': self.symbol})
        finally:
            market.close()
        checked_stop(stop)
        for row in rows:
            if isinstance(row, dict) and row.get('symbol') == self.symbol:
                launched = int(row.get('launchTime') or 0)
                return launched // MINUTE * MINUTE if launched > 0 else None
        return None
    def fetch(self,start,end,stop=None):
        from .history import fetch_history
        checked_stop(stop)
        if end>self._now//MINUTE*MINUTE or time.monotonic()-self._checked>20:self.closed_end(stop)
        market=self.market()
        def get(path,params=None):
            for attempt in range(3):
                checked_stop(stop)
                try:
                    value=market.get(path,params);checked_stop(stop);return value
                except Exception as exc:
                    status=getattr(getattr(exc,'response',None),'status_code',None)
                    if attempt==2 or not (status==429 or status is not None and status>=500):raise
                    pause(.5*(2**attempt))
        def pause(seconds):
            if stop is not None:
                stop.wait(seconds);checked_stop(stop)
            else:time.sleep(seconds)
        try:
            rows=fetch_history(get,self.symbol,'1m',start,end,now_ms=self._now,pause=pause)
            return pack_rows(rows,start,end,f'bitget-public:{self.symbol}.USDT-FUTURES',symbol=self.symbol)
        finally:market.close()


def bootstrap_local(cache,*,stop=None,output=lambda text:None):
    """Merge existing local archives into research without overwriting any cached row."""
    inserted=0
    sym=getattr(cache,'symbol','BTCUSDT')
    if cache.seed_suppressed():
        return inserted
    for seed in dict.fromkeys(Path(path).resolve() for path in (*cache.seed_paths, local_sync_archive(sym))):
        seed=Path(seed).resolve()
        if not seed.is_file() or seed==cache.path:continue
        read_archive(seed,0,MINUTE,symbol=sym)  # Check archive identity and schema.
        checked_stop(stop)
        with exclusive_file_lock(cache.path.with_suffix('.sync.lock')):
            if cache.seed_suppressed():
                return inserted
            with closing(sqlite3.connect(cache.path.as_uri(),uri=True,timeout=15)) as db:
                db.execute('ATTACH DATABASE ? AS archive',(seed.as_uri()+'?mode=ro',))
                db.set_progress_handler(lambda:1 if stop is not None and stop.is_set() else 0,10000)
                try:
                    db.execute('BEGIN')
                    missing=db.execute('SELECT 1 FROM archive.candles s WHERE NOT EXISTS (SELECT 1 FROM main.candles c WHERE c.timestamp_ms=s.timestamp_ms) LIMIT 1').fetchone()
                    if not missing:
                        db.rollback();continue
                    output('正在合并本机已有行情归档：'+seed.name+'（不联网，保留已有记录）')
                    first,last,count=db.execute('SELECT min(timestamp_ms),max(timestamp_ms),count(*) FROM archive.candles').fetchone()
                    cursor=db.execute('INSERT OR IGNORE INTO main.candles SELECT * FROM archive.candles')
                    added=cursor.rowcount
                    # This digest describes the import receipt, NOT API-verified candle contents.
                    stat=seed.stat()
                    receipt=json.dumps(dict(path=str(seed),size=stat.st_size,mtime_ns=stat.st_mtime_ns,
                        first=first,last=last,count=count,inserted=added),sort_keys=True)
                    db.execute('INSERT INTO receipts(start_ms,end_ms,source,sha256,count,fetched_at) VALUES(?,?,?,?,?,?)',
                        (first,last+MINUTE,'legacy-public:'+str(seed)+'#sqlite-import-receipt',hashlib.sha256(receipt.encode()).hexdigest(),added,time.time()))
                    checked_stop(stop);db.commit();inserted+=added
                    output(f'已补入 {added:,} 根本地分钟线；没有连接网络')
                except sqlite3.OperationalError:
                    db.rollback();checked_stop(stop);raise
                finally:db.set_progress_handler(None,0)
    if not cache.overview()[2]:output('本机尚无公共行情。点击“同步最新K线”获取最近7天数据，或导入个人CSV。')
    return inserted

def sync_latest(cache, *, source=None, stop=None, output=lambda text:None, progress=lambda value:None,
                lookback_days: int | None = None, start_ms: int | None = None):
    """Repair all missing minutes in the local span and its overdue tail, in durable pages."""
    if lookback_days is not None and (type(lookback_days) is not int or lookback_days <= 0):
        raise ValueError('历史回补天数必须为正整数')
    if start_ms is not None and (type(start_ms) is not int or start_ms < 0 or start_ms % MINUTE):
        raise ValueError('历史起点必须按分钟对齐')
    sym = cache.symbol
    source = source or BitgetHistorySource(symbol=sym)
    bootstrap_local(cache, stop=stop, output=output)
    end=source.closed_end(stop)
    inserted=0
    with exclusive_file_lock(cache.path.with_suffix('.sync.lock')):
        first, _, count = cache.overview()
        requested = start_ms
        if requested is None and (lookback_days is not None or not count):
            requested = max(0, end - (lookback_days or 7) * 1440 * MINUTE)
            launch = getattr(source, 'first_trade_minute', None)
            if launch and (not count or requested < first):
                listed = launch(stop)
                if listed is not None and listed > requested:
                    output('所选窗口早于合约上线时间，从上线分钟开始回补。')
                    requested = listed
        if (requested is not None and requested >= end) or (count and first >= end):
            raise ValueError('本地历史起点晚于Bitget已收盘时间，请检查数据集')
        start = first if requested is None else min(first, requested) if count else requested
        gaps=cache.missing(start,end);total=sum((b-a)//MINUTE for a,b in gaps)
        output(f'检查完成：缺少 {total:,} 根已收盘分钟线，共 {len(gaps)} 段')
        for a,b in gaps:
            while a<b:
                checked_stop(stop);right=min(b,a+100*MINUTE)
                packet=source.fetch(a,right,stop)
                cache._commit(packet,a,right);inserted+=(right-a)//MINUTE
                progress(dict(symbol=sym,done=inserted,total=total,percent=round(inserted/total*100)))
                output(f'已补齐 {inserted:,} / {total:,} 根K线')
                a=right
                if stop is not None:stop.wait(.08);checked_stop(stop)
                else:time.sleep(.08)
        remaining=cache.missing(start,end)
        if remaining:raise ValueError('同步后仍存在缺口；已完成批次已保存，请重试')
    progress(dict(symbol=sym,done=inserted,total=total,percent=100))
    return dict(symbol=sym,inserted=inserted,remaining_gaps=len(remaining),end_ms=end,
                count=cache.overview()[2],source='Bitget公共行情')
