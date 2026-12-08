"""Local research candles, with bounded read-only exports over the existing SSH host."""
from datetime import datetime, timezone, timedelta
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import shlex
import sqlite3
import subprocess
import time

from .file_lock import exclusive_file_lock
from .gateway import api_symbol
from .market_storage import resolve_archive_path, resolve_runtime_archive, local_sync_archive

MINUTE = 60_000
PROJECT = Path(__file__).resolve().parents[3]
SCHEMA = '''CREATE TABLE IF NOT EXISTS candles (
timestamp_ms INTEGER PRIMARY KEY, open REAL, high REAL, low REAL, close REAL,
base_volume REAL, quote_turnover REAL);
CREATE TABLE IF NOT EXISTS receipts (id INTEGER PRIMARY KEY, start_ms INTEGER,
end_ms INTEGER, source TEXT, sha256 TEXT, count INTEGER, fetched_at REAL);
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT);'''


class Cancelled(Exception):
    pass


def checked_stop(stop):
    if stop is not None and stop.is_set(): raise Cancelled('本地研究已取消')


def stamp(value):
    if isinstance(value, str): value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None: value = value.replace(tzinfo=timezone(timedelta(hours=8)))
    return round(value.timestamp()*1000)


def pack_rows(rows, start, end, source, symbol='BTCUSDT'):
    sym = api_symbol(symbol)
    payload=json.dumps(rows, separators=(',', ':'), allow_nan=False)
    return dict(start=start,end=end,source=source,symbol=sym,category='USDT-FUTURES',
                payload=payload,count=len(rows),sha256=hashlib.sha256(payload.encode()).hexdigest())


def read_archive(path, start, end, symbol='BTCUSDT'):
    """Short SQLite read transaction; never copies an open DB or writes its files."""
    sym = api_symbol(symbol)
    path=Path(path).resolve()
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        db.execute('PRAGMA query_only=ON')
        meta=dict(db.execute('SELECT key,value FROM metadata'))
        if meta.get('symbol')!=sym or meta.get('category')!='USDT-FUTURES':
            raise ValueError('公共归档合约不匹配')
        return db.execute('SELECT timestamp_ms,open,high,low,close,base_volume,quote_turnover '
                          'FROM candles WHERE timestamp_ms>=? AND timestamp_ms<? ORDER BY timestamp_ms',
                          (start,end)).fetchall()


# This program runs via stdin; it imports only stdlib and opens one public DB read-only.
EXPORT = '''import sqlite3,json,hashlib,re,time,socket,sys
start,end=map(int,sys.argv[1:3])
symbol=(sys.argv[3] if len(sys.argv)>3 else 'BTCUSDT').upper()
if not re.fullmatch(r'[A-Z0-9]+USDT',symbol):raise ValueError('symbol')
if start%60000 or end%60000 or not 0<end-start<=6000*60000:raise ValueError('range')
if end>int(time.time()*1000)//60000*60000:raise ValueError('unclosed')
path='/var/lib/quant-paper/archive/public_candles.sqlite' if symbol=='BTCUSDT' else f'/var/lib/quant-paper/archive/{symbol}_candles.sqlite'
db=sqlite3.connect(f'file:{path}?mode=ro',uri=True,timeout=2)
db.execute('PRAGMA query_only=ON')
meta=dict(db.execute('SELECT key,value FROM metadata'))
if meta.get('symbol')!=symbol or meta.get('category')!='USDT-FUTURES':raise ValueError('identity')
rows=db.execute('SELECT timestamp_ms,open,high,low,close,base_volume,quote_turnover FROM candles WHERE timestamp_ms>=? AND timestamp_ms<? ORDER BY timestamp_ms',(start,end)).fetchall()
db.close()
payload=json.dumps(rows,separators=(',',':'),allow_nan=False)
print(json.dumps(dict(start=start,end=end,source='ssh:'+socket.gethostname(),symbol=symbol,category='USDT-FUTURES',payload=payload,count=len(rows),sha256=hashlib.sha256(payload.encode()).hexdigest())))
'''


class SshHistorySource:
    def __init__(self, alias='quant', symbol='BTCUSDT'):
        if not alias or alias.startswith('-') or not all(c.isalnum() or c in '_.-' for c in alias):
            raise ValueError('SSH主机别名无效')
        self.alias=alias
        self.symbol=api_symbol(symbol)

    def fetch(self,start,end,stop=None):
        command=shlex.join(['python3','-',str(start),str(end),self.symbol])
        child=subprocess.Popen(['ssh','-C','-T','-o','BatchMode=yes','-o','ConnectTimeout=10',self.alias,command],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            deadline=time.monotonic()+40;first=True
            while True:
                checked_stop(stop)
                try:
                    output,error=child.communicate(input=EXPORT if first else None,timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    first=False
                    if time.monotonic()>deadline:raise TimeoutError('服务器历史同步超时')
            if child.returncode: raise OSError('服务器只读历史查询失败：'+error[-500:])
            return json.loads(output)
        finally:
            if child.poll() is None:child.kill();child.communicate()


class HistoryCache:
    def __init__(self,path,source=None,seed_paths=None,symbol='BTCUSDT', *, runtime_root=None):
        self.symbol = api_symbol(symbol)
        self.path=Path(path).resolve();self.path.parent.mkdir(parents=True,exist_ok=True)
        self.source=source or SshHistorySource(symbol=self.symbol)
        if getattr(self.source, 'symbol', self.symbol) != self.symbol:
            raise ValueError('历史行情源合约与本地缓存合约不一致')
        self.seed_paths = list(seed_paths) if seed_paths is not None else self.public_seed_paths(runtime_root)
        deadline = time.monotonic() + 5.0
        while True:
            try:
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        db.execute('''CREATE TABLE IF NOT EXISTS candles (
                            timestamp_ms INTEGER PRIMARY KEY, open REAL, high REAL, low REAL, close REAL,
                            base_volume REAL, quote_turnover REAL)''')
                        db.execute('''CREATE TABLE IF NOT EXISTS receipts (
                            id INTEGER PRIMARY KEY, start_ms INTEGER,
                            end_ms INTEGER, source TEXT, sha256 TEXT, count INTEGER, fetched_at REAL)''')
                        db.execute('CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT)')
                        meta=dict(db.execute('SELECT key,value FROM metadata').fetchall())
                        if meta.get('symbol') and meta['symbol']!=self.symbol:
                            raise ValueError(f"本地研究缓存合约 {meta['symbol']} 与请求 {self.symbol} 不一致")
                        if meta.get('category') and meta['category']!='USDT-FUTURES':
                            raise ValueError(f"本地研究缓存类别 {meta['category']} 与 USDT-FUTURES 不一致")
                        if db.execute('SELECT 1 FROM candles LIMIT 1').fetchone():
                            if self.symbol!='BTCUSDT':
                                if meta.get('symbol')!=self.symbol or meta.get('category')!='USDT-FUTURES':
                                    raise ValueError('现有本地研究缓存归属未知或类别不匹配，拒绝作为其他合约写入')
                            elif meta.get('category') not in (None,'USDT-FUTURES'):
                                raise ValueError('现有本地研究缓存类别不匹配，拒绝写入')
                        db.executemany('INSERT OR IGNORE INTO metadata VALUES (?,?)',
                                       [('symbol',self.symbol),('category','USDT-FUTURES')])
                        owner=dict(db.execute("SELECT key,value FROM metadata WHERE key IN ('symbol','category')").fetchall())
                        if owner.get('symbol')!=self.symbol or owner.get('category')!='USDT-FUTURES':
                            raise ValueError(f"本地研究缓存归属 {owner} 与 ({self.symbol}, USDT-FUTURES) 不一致")
                        db.execute('COMMIT')
                    except Exception:
                        db.execute('ROLLBACK')
                        raise
                break
            except sqlite3.OperationalError as exc:
                if 'locked' not in str(exc).lower() or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

    def public_seed_paths(self, runtime_root=None):
        paths = [resolve_archive_path(self.symbol), local_sync_archive(self.symbol)]
        if runtime_root is None:
            folder = self.path.parent
            if folder.parent.name == 'symbols':
                folder = folder.parent.parent
            if folder.name == 'research':
                runtime_root = folder.parent
        if runtime_root is not None:
            paths.insert(0, resolve_runtime_archive(runtime_root, self.symbol))
        return list(dict.fromkeys(paths))

    def db(self):
        db=sqlite3.connect(self.path,timeout=15)
        db.execute('PRAGMA busy_timeout=15000')
        return db

    def missing(self,start,end):
        gaps=[];cursor=start
        with self.db() as db:
            for (value,) in db.execute('SELECT timestamp_ms FROM candles WHERE timestamp_ms>=? AND timestamp_ms<? ORDER BY timestamp_ms',(start,end)):
                if value>cursor:gaps.append((cursor,value))
                cursor=value+MINUTE
        if cursor<end:gaps.append((cursor,end))
        return gaps

    def _commit(self,packet,start,end,complete=True):
        if (packet.get('start'),packet.get('end'),packet.get('symbol'),packet.get('category'))!=(start,end,self.symbol,'USDT-FUTURES'):
            raise ValueError('历史响应范围或合约校验失败')
        payload=packet['payload']
        if hashlib.sha256(payload.encode()).hexdigest()!=packet['sha256']:raise ValueError('历史摘要校验失败')
        rows=json.loads(payload)
        if len(rows)!=packet['count']:raise ValueError('历史行数校验失败')
        last=None
        for row in rows:
            if len(row)!=7 or not isinstance(row[0],int) or row[0]%MINUTE or not start<=row[0]<end:
                raise ValueError('历史时间校验失败')
            if last is not None and row[0]<=last:raise ValueError('历史顺序校验失败')
            last=row[0]
            if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in row[1:]) or min(row[1:5])<=0 or min(row[5:])<0:
                raise ValueError('历史价格或成交量校验失败')
            if row[2]<max(row[1],row[4]) or row[3]>min(row[1],row[4]) or row[3]>row[2]:raise ValueError('历史高低价校验失败')
        if complete and (len(rows)!=(end-start)//MINUTE or any(r[0]!=start+i*MINUTE for i,r in enumerate(rows))):
            raise ValueError('行情数据存在缺口，拒绝不完整数据')
        with self.db() as db:
            db.executemany('INSERT OR REPLACE INTO candles VALUES (?,?,?,?,?,?,?)',rows)
            db.execute('INSERT INTO receipts(start_ms,end_ms,source,sha256,count,fetched_at) VALUES (?,?,?,?,?,?)',
                       (start,end,packet['source'],packet['sha256'],len(rows),time.time()))

    def unverified(self,start,end):
        """Legacy public files are usable offline, but not server-verified merely by seeding."""
        with self.db() as db:
            spans=db.execute("SELECT start_ms,end_ms FROM receipts WHERE source NOT LIKE 'legacy-public:%' AND source NOT LIKE 'personal-csv:%' AND start_ms<? AND end_ms>? ORDER BY start_ms",(end,start)).fetchall()
        cursor=start;gaps=[]
        for a,b in spans:
            if b<=cursor:continue
            if a>cursor:gaps.append((cursor,min(a,end)))
            cursor=max(cursor,b)
        if cursor<end:gaps.append((cursor,end))
        return gaps

    def ensure(self,start,end,*,stop=None,output=lambda m:None,now_ms=None):
        if getattr(self.source, 'symbol', self.symbol) != self.symbol:
            raise ValueError('历史行情源合约与本地缓存合约不一致')
        now_ms=int(time.time()*1000) if now_ms is None else now_ms
        if start%MINUTE or end%MINUTE or start>=end:raise ValueError('区间必须是分钟对齐的半开区间')
        if end>now_ms//MINUTE*MINUTE:raise ValueError('请求包含尚未收盘K线')
        checked_stop(stop);offline=False
        with exclusive_file_lock(self.path.with_suffix('.sync.lock')):
            # Seed only the requested absent ranges from existing public archives.
            for seed in (() if self.seed_suppressed() else self.seed_paths):
                if not Path(seed).is_file() or Path(seed).resolve()==self.path:continue
                for left,right in self.missing(start,end):
                    for a in range(left,right,6000*MINUTE):
                        checked_stop(stop);b=min(right,a+6000*MINUTE)
                        rows=read_archive(seed,a,b,symbol=self.symbol)
                        if rows:self._commit(pack_rows(rows,a,b,'legacy-public:'+str(seed),symbol=self.symbol),a,b,complete=False)
                if not self.missing(start,end):break
            missing=self.unverified(start,end) if getattr(self.source,'verify_seed',True) else self.missing(start,end)
            # A locally deleted covered interval must still be fetched again.
            holes=self.missing(start,end)
            for a,b in holes:
                if not any(left<=a and b<=right for left,right in missing):missing.append((a,b))
            missing.sort()
            # Recheck up to an hour of the pre-existing tail for public corrections.
            overlap_end=missing[0][0] if missing and missing[-1][1]==end else end
            ranges=list(missing)
            if overlap_end>start and getattr(self.source,'refresh_overlap',True):ranges.append((max(start,overlap_end-60*MINUTE),overlap_end))
            for left,right in ranges:
                batch=getattr(self.source,'batch_minutes',6000)*MINUTE
                for a in range(left,right,batch):
                    checked_stop(stop);b=min(right,a+batch)
                    tz=timezone(timedelta(hours=8))
                    left_text=datetime.fromtimestamp(a/1000,tz).strftime('%Y-%m-%d %H:%M')
                    right_text=datetime.fromtimestamp(b/1000,tz).strftime('%Y-%m-%d %H:%M')
                    output(f'增量同步服务器已收盘K线：{left_text} ～ {right_text}（北京时间）')
                    try:packet=self.source.fetch(a,b,stop)
                    except (OSError,TimeoutError) as exc:
                        if self.missing(start,end):raise ValueError('本地历史有缺口且行情源不可用：'+str(exc)) from exc
                        offline=True;output('行情源暂不可用，使用已缓存完整区间；未验证最新修订');break
                    self._commit(packet,a,b)
            if self.missing(start,end):raise ValueError('本地历史存在缺口，拒绝缩短回测区间')
        digest=hashlib.sha256()
        with self.db() as db:
            for row in db.execute('SELECT * FROM candles WHERE timestamp_ms>=? AND timestamp_ms<? ORDER BY timestamp_ms',(start,end)):
                digest.update(json.dumps(row,separators=(',',':')).encode())
            receipts=db.execute('SELECT start_ms,end_ms,source,sha256,count,fetched_at FROM receipts WHERE start_ms<? AND end_ms>? ORDER BY id',(end,start)).fetchall()
        return dict(start_ms=start,end_ms=end,count=(end-start)//MINUTE,sha256=digest.hexdigest(),offline=offline,
                    provenance=receipts,timezone='UTC',contract=f'{self.symbol}.USDT-FUTURES',path=str(self.path),
                    verification_status=getattr(self.source,'verification_label','server_verified') if not self.unverified(start,end) else 'local_unverified',
                    verified_through_ms=end if not self.unverified(start,end) else None)

    def bars(self,start,end,interval='1m'):
        if interval not in {'1m','1h'}:raise ValueError('仅支持1m/1h')
        step=MINUTE if interval=='1m' else 60*MINUTE
        if start%step or end%step:raise ValueError('周期边界未对齐')
        with self.db() as db:
            rows=db.execute('SELECT * FROM candles WHERE timestamp_ms>=? AND timestamp_ms<? ORDER BY timestamp_ms',(start,end)).fetchall()
        return rows_to_bars(rows,start,end,interval)

    def version(self):
        """Cheap cross-process invalidation, including commits in SQLite WAL mode."""
        values=[]
        for path in (self.path,Path(str(self.path)+'-wal'),Path(str(self.path)+'-journal')):
            try:
                info=path.stat();values.append((info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns))
            except FileNotFoundError:values.append(None)
        return tuple(values)

    def overview(self):
        version=self.version()
        saved=getattr(self,'_overview_entry',None)
        if saved is not None and saved[0]==version:return saved[1]
        with self.db() as db:
            value=db.execute('SELECT (SELECT timestamp_ms FROM candles ORDER BY timestamp_ms LIMIT 1),'
                             '(SELECT timestamp_ms FROM candles ORDER BY timestamp_ms DESC LIMIT 1),'
                             '(SELECT count(*) FROM candles)').fetchone()
        if version==self.version():self._overview_entry=(version,value)
        return value

    def snapshot(self,start,end,destination):
        """Freeze precisely the requested data while local sync is excluded."""
        destination=Path(destination)
        with exclusive_file_lock(self.path.with_suffix('.sync.lock')):
            with self.db() as source, sqlite3.connect(destination) as target:
                target.execute('BEGIN IMMEDIATE')
                try:
                    target.execute('''CREATE TABLE IF NOT EXISTS candles (
                        timestamp_ms INTEGER PRIMARY KEY, open REAL, high REAL, low REAL, close REAL,
                        base_volume REAL, quote_turnover REAL)''')
                    target.execute('''CREATE TABLE IF NOT EXISTS receipts (
                        id INTEGER PRIMARY KEY, start_ms INTEGER,
                        end_ms INTEGER, source TEXT, sha256 TEXT, count INTEGER, fetched_at REAL)''')
                    target.execute('CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT)')
                    meta=dict(target.execute('SELECT key,value FROM metadata').fetchall())
                    if meta.get('symbol') and meta['symbol']!=self.symbol:
                        raise ValueError(f"目标快照合约 {meta['symbol']} 与源合约 {self.symbol} 不一致")
                    if meta.get('category') and meta['category']!='USDT-FUTURES':
                        raise ValueError(f"目标快照类别 {meta['category']} 与 USDT-FUTURES 不一致")
                    if target.execute('SELECT 1 FROM candles LIMIT 1').fetchone() and (meta.get('symbol')!=self.symbol or meta.get('category')!='USDT-FUTURES'):
                        raise ValueError('目标快照已含其他或未标明归属的数据，拒绝混合写入')
                    target.executemany('INSERT OR IGNORE INTO metadata VALUES (?,?)',
                                       [('symbol',self.symbol),('category','USDT-FUTURES')])
                    query=source.execute('SELECT * FROM candles WHERE timestamp_ms>=? AND timestamp_ms<? ORDER BY timestamp_ms',(start,end))
                    while True:
                        rows=query.fetchmany(6000)
                        if not rows:break
                        target.executemany('INSERT INTO candles VALUES (?,?,?,?,?,?,?)',rows)
                    target.execute('COMMIT')
                except Exception:
                    target.execute('ROLLBACK')
                    raise
        return destination

    def seed_suppressed(self):
        with closing(self.db()) as db:
            return db.execute("SELECT 1 FROM metadata WHERE key='skip_public_seed'").fetchone() is not None

    def delete(self,interval, *, suppress_seed=False):
        if interval!='1m':return 0  # Hour bars are a derived view of minute data.
        with exclusive_file_lock(self.path.with_suffix('.sync.lock')):
            with closing(self.db()) as db, db:
                count=db.execute('SELECT count(*) FROM candles').fetchone()[0]
                db.execute('DELETE FROM candles');db.execute('DELETE FROM receipts')
                if suppress_seed:
                    db.execute("INSERT OR REPLACE INTO metadata VALUES ('skip_public_seed','1')")
        return count


def rows_to_bars(rows,start,end,interval):
    if len(rows)!=(end-start)//MINUTE or any(r[0]!=start+i*MINUTE for i,r in enumerate(rows)):raise ValueError('本地历史存在缺口')
    group=1 if interval=='1m' else 60
    return [dict(time=rows[i][0]/1000,open=rows[i][1],high=max(r[2] for r in rows[i:i+group]),
                 low=min(r[3] for r in rows[i:i+group]),close=rows[i+group-1][4],
                 volume=sum(r[5] for r in rows[i:i+group]),turnover=sum(r[6] for r in rows[i:i+group]))
            for i in range(0,len(rows),group)]
