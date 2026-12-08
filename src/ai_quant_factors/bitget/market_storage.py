"""Canonical public-market paths and verified, resumable local migration."""
from contextlib import closing, ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import struct

from .file_lock import exclusive_file_lock

PROJECT = Path(__file__).resolve().parents[3]
CATEGORY = 'USDT-FUTURES'


def data_root(root=None):
    base=(PROJECT/'data/bitget').resolve()
    path=Path(root or os.getenv('BITGET_DATA_ROOT') or base).resolve()
    # Preserve existing commands that explicitly supplied the former project altcoins directory.
    return base if path==base/'altcoins' else path


def symbol_root(symbol='BTCUSDT', root=None):
    if not re.fullmatch(r'[A-Z0-9]+USDT',symbol):raise ValueError('Invalid market symbol')
    return data_root(root)/CATEGORY/symbol


def archive_path(symbol='BTCUSDT',root=None):
    return symbol_root(symbol,root)/'candles.sqlite'


def bars_path(symbol='BTCUSDT',root=None):
    return symbol_root(symbol,root)/'bars'


def default_archive():
    override=os.getenv('BITGET_ARCHIVE')
    if override:
        path=Path(override)
        if path.exists() or path.resolve().parent!=data_root() or path.name not in {'BTCUSDT_USDT-FUTURES_1m_3y.sqlite','BTCUSDT_USDT-FUTURES_1m_5y.sqlite'}:return path
    target=archive_path()
    if target.exists():return target
    for years in (5,3):
        old=data_root()/f'BTCUSDT_USDT-FUTURES_1m_{years}y.sqlite'
        if old.exists():return old
    return target


def default_bars():
    override=os.getenv('BITGET_BAR_CACHE')
    if override:
        path=Path(override)
        if path.exists() or path.resolve().parent!=data_root() or path.name not in {'BTCUSDT_USDT-FUTURES_3y','BTCUSDT_USDT-FUTURES_5y'}:return path
    target=bars_path()
    if target.exists():return target
    for years in (5,3):
        old=data_root()/f'BTCUSDT_USDT-FUTURES_{years}y'
        if old.exists():return old
    return target


def rankings_path(root=None):
    return data_root(root)/'rankings'


def local_sync_root(root=None):
    shared = data_root(root).resolve()
    override = os.getenv('BITGET_LOCAL_SYNC_ROOT')
    base = Path(override).resolve() if override else (shared.parent / 'bitget_sync').resolve()
    if base.is_relative_to(shared):
        raise ValueError('本地增量同步目录不得位于共享公共下载目录内')
    return base


def local_sync_archive(symbol='BTCUSDT', root=None):
    if not re.fullmatch(r'[A-Z0-9]+USDT', symbol):
        raise ValueError('Invalid market symbol')
    target = local_sync_root(root) / CATEGORY / symbol / 'candles.sqlite'
    if target.resolve().is_relative_to(data_root(root).resolve()):
        raise ValueError('本地增量同步路径不得指向共享公共下载目录')
    return target


def local_sync_bars(symbol='BTCUSDT', root=None):
    if not re.fullmatch(r'[A-Z0-9]+USDT', symbol):
        raise ValueError('Invalid market symbol')
    target = local_sync_root(root) / CATEGORY / symbol / 'bars'
    if target.resolve().is_relative_to(data_root(root).resolve()):
        raise ValueError('本地增量同步路径不得指向共享公共下载目录')
    return target


def file_version(path):
    values=[]
    for p in (Path(path),Path(str(path)+'-wal'),Path(str(path)+'-journal')):
        try:
            s=p.stat();values.append([s.st_size,s.st_mtime_ns,s.st_ctime_ns])
        except FileNotFoundError:values.append(None)
    return values


PRIORITY_SYMBOLS = ('BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT')
_SYMBOL_RE = re.compile(r'^[A-Z0-9]+USDT$')
_MINUTE_MS = 60_000


def _is_complete_dataset(item, root):
    if item.get('status') == 'stale':
        return False
    symbol = item.get('symbol')
    if not isinstance(symbol, str) or not _SYMBOL_RE.fullmatch(symbol):
        return False
    if item.get('category') != CATEGORY:
        return False
    count = item.get('row_count')
    first_ms = item.get('first_ms')
    last_ms = item.get('last_ms')
    if type(count) is not int or count <= 0:
        return False
    if type(first_ms) is not int or type(last_ms) is not int:
        return False
    if last_ms < first_ms or first_ms % _MINUTE_MS or last_ms % _MINUTE_MS:
        return False
    if (last_ms - first_ms) // _MINUTE_MS + 1 != count:
        return False
    rel_path = item.get('path')
    if not isinstance(rel_path, str) or not rel_path:
        return False
    target = (Path(root) / rel_path).resolve()
    if not target.is_relative_to(Path(root).resolve()) or not target.is_file():
        return False
    return True


def _symbol_sort_key(item):
    sym = item['symbol']
    try:
        idx = PRIORITY_SYMBOLS.index(sym)
    except ValueError:
        idx = len(PRIORITY_SYMBOLS)
    return (idx, sym)


def available_datasets(root=None, *, allow_fallback_scan=False):
    """Return only downloaded datasets whose [first_ms, last_ms] 1m span is complete."""
    root = data_root(root)
    catalog = root / 'catalog.sqlite'
    items = []
    if catalog.is_file():
        with closing(sqlite3.connect(catalog.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            db.execute('PRAGMA query_only=ON')
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT * FROM datasets ORDER BY symbol').fetchall()
        for row in rows:
            item = dict(row)
            if json.loads(item['revision']) != file_version(root / item['path']):
                item['status'] = 'stale'
            if _is_complete_dataset(item, root):
                items.append(item)
        items.sort(key=_symbol_sort_key)
        return items
    if not allow_fallback_scan:
        return []
    category_dir = root / CATEGORY
    if not category_dir.is_dir():
        return []
    for path in sorted(category_dir.glob('*/candles.sqlite')):
        sym = path.parent.name
        if not _SYMBOL_RE.fullmatch(sym):
            continue
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
                db.execute('PRAGMA query_only=ON')
                first_ms, last_ms, count = db.execute(
                    'SELECT min(timestamp_ms),max(timestamp_ms),count(*) FROM candles'
                ).fetchone()
        except (sqlite3.Error, OSError):
            continue
        item = dict(
            symbol=sym,
            category=CATEGORY,
            price_type='trade',
            path=path.relative_to(root).as_posix(),
            first_ms=first_ms,
            last_ms=last_ms,
            row_count=count,
            status='fallback_scanned',
            revision=None,
            updated_at=None,
        )
        if _is_complete_dataset(item, root):
            items.append(item)
    items.sort(key=_symbol_sort_key)
    return items


def available_symbols(root=None, *, allow_fallback_scan=False):
    return [item['symbol'] for item in available_datasets(root, allow_fallback_scan=allow_fallback_scan)]


def resolve_archive_path(symbol='BTCUSDT', root=None):
    if symbol == 'BTCUSDT' and root is None:
        return default_archive()
    return archive_path(symbol, root)


def record_dataset(path,symbol,root=None,summary=None):
    root=data_root(root);path=Path(path).resolve()
    if not path.is_relative_to(root):raise ValueError('Archive must stay within data root')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as source:
        if summary is None:summary=source.execute('SELECT min(timestamp_ms),max(timestamp_ms),count(*) FROM candles').fetchone()
    first,last,count=summary
    with closing(sqlite3.connect(root/'catalog.sqlite',timeout=10)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS datasets(symbol TEXT PRIMARY KEY,category TEXT,price_type TEXT,path TEXT,first_ms INTEGER,last_ms INTEGER,row_count INTEGER,status TEXT,revision TEXT,updated_at TEXT)')
        db.execute('INSERT OR REPLACE INTO datasets VALUES(?,?,?,?,?,?,?,?,?,?)',
            (symbol,CATEGORY,'trade',path.relative_to(root).as_posix(),first,last,count,'empty' if not count else 'coverage_unverified',json.dumps(file_version(path)),datetime.now(timezone.utc).isoformat()))
        db.commit()


def list_datasets(root=None):
    root=data_root(root)
    if not (root/'catalog.sqlite').exists():return []
    with closing(sqlite3.connect((root/'catalog.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        items=[dict(row) for row in db.execute('SELECT * FROM datasets ORDER BY symbol')]
    for item in items:
        if json.loads(item['revision'])!=file_version(root/item['path']):item['status']='stale'
    return items


def runtime_archive_write_path(root, symbol) -> Path:
    from .gateway import api_symbol

    sym = api_symbol(symbol)
    filename = 'public_candles.sqlite' if sym == 'BTCUSDT' else f'{sym}_candles.sqlite'
    return Path(root) / 'archive' / filename


def resolve_runtime_archive(root, symbol, *, data_root=None) -> Path:
    from .gateway import api_symbol

    sym = api_symbol(symbol)
    preferred = runtime_archive_write_path(root, sym)
    for path in (preferred, preferred.parent / f'public_candles_{sym.lower()}.sqlite',
                 archive_path(sym, data_root)):
        if path.is_file():
            return path
    synced = local_sync_archive(sym)
    return synced if synced.is_file() else preferred


def _clean_symbols(values):
    from .gateway import api_symbol

    symbols = set()
    for value in values:
        if isinstance(value, dict):
            value = value.get('symbol')
        try:
            symbol = api_symbol(str(value or '').strip().upper().removesuffix('.GLOBAL'))
        except ValueError:
            continue
        if _SYMBOL_RE.fullmatch(symbol):
            symbols.add(symbol)
    return sorted(symbols, key=lambda sym: _symbol_sort_key({'symbol': sym}))


def _research_symbols(research_root):
    return (path.name for path in (Path(research_root) / 'symbols').glob('*')
            if path.is_dir() and any((path / name).is_file()
                                     for name in ('history.sqlite', 'manual-history.sqlite')))


def discover_all_symbols(*, data_root=None, research_root=None, extra_symbols=()) -> list[str]:
    symbols = [*extra_symbols, *(row['symbol'] for row in list_datasets(data_root))]
    if research_root is not None:
        symbols.extend(_research_symbols(research_root))
    symbols.extend(path.parent.name for path in
                   (local_sync_root() / CATEGORY).glob('*/candles.sqlite') if path.is_file())
    return _clean_symbols(symbols)


def list_runtime_archives(root, *, data_root=None) -> dict[str, str]:
    symbols = []
    for path in (Path(root) / 'archive').glob('*.sqlite'):
        if not path.is_file():
            continue
        if path.name == 'public_candles.sqlite':
            symbols.append('BTCUSDT')
        elif path.stem.startswith('public_candles_'):
            symbols.append(path.stem.removeprefix('public_candles_'))
        elif path.stem.endswith('_candles'):
            symbols.append(path.stem.removesuffix('_candles'))
    entries = {row['symbol']: row['path'] for row in list_datasets(data_root)}
    archives = {}
    base = archive_path('BTCUSDT', data_root).parents[2]
    for sym in _clean_symbols([*symbols, *entries]):
        path = resolve_runtime_archive(root, sym, data_root=data_root)
        if not path.is_file() and sym in entries:
            registered = (base / entries[sym]).resolve()
            if registered.is_relative_to(base) and registered.suffix == '.sqlite' and registered.is_file():
                path = registered
        if path.is_file():
            archives[sym] = str(path)
    return archives


def unregister_dataset(symbol, root=None):
    from .gateway import api_symbol

    sym = api_symbol(symbol)
    catalog = data_root(root) / 'catalog.sqlite'
    if not catalog.is_file():
        return
    with closing(sqlite3.connect(catalog.as_uri() + '?mode=rw', uri=True, timeout=10)) as db, db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='datasets'").fetchone():
            db.execute('DELETE FROM datasets WHERE symbol = ?', (sym,))


def _digest(db):
    digest=hashlib.sha256();count=0;first=last=None
    for row in db.execute('SELECT timestamp_ms,open,high,low,close,base_volume,quote_turnover FROM candles ORDER BY timestamp_ms'):
        digest.update(struct.pack('<q6d',*row));count+=1
        if first is None:first=row[0]
        last=row[0]
    return digest.hexdigest(),(first,last,count)


def migrate(root,backup,progress=print):
    root=data_root(root);backup=Path(backup).resolve()
    if backup==root or backup.is_relative_to(root) or root.is_relative_to(backup):raise ValueError('Backup must be separate from data root')
    backup.mkdir(parents=True,exist_ok=True)
    report_path=backup/'migration.json'
    report=json.loads(report_path.read_text()) if report_path.exists() else {'verified':True,'databases':0,'items':[]}
    initial=report['databases']
    with ExitStack() as locks:
        locks.enter_context(exclusive_file_lock(root/'.migration.lock'))
        if (root/'altcoins').exists():locks.enter_context(exclusive_file_lock(root/'altcoins/.altcoin-history.lock'))
        locks.enter_context(exclusive_file_lock(root/'.altcoin-history.lock'))
        paths=sorted(root.glob('*_USDT-FUTURES_1m_*.sqlite'))+sorted((root/'altcoins').glob('*_USDT-FUTURES_1m.sqlite'))
        # Refuse ALL collisions before changing the first database.
        work=[];targets=set()
        for source in paths:
            with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as db:meta=dict(db.execute('SELECT key,value FROM metadata'))
            if meta.get('category')!=CATEGORY:raise ValueError('Unexpected archive category')
            target=archive_path(meta['symbol'],root)
            if target.exists() or target in targets:raise FileExistsError(str(target))
            work.append((source,target,meta['symbol']));targets.add(target)
        for source,target,symbol in work:
            progress('MIGRATE '+symbol,flush=True) if progress is print else progress(symbol)
            target.parent.mkdir(parents=True,exist_ok=True);temporary=target.with_suffix('.pending.sqlite')
            if temporary.exists():temporary.unlink()
            with exclusive_file_lock(source.with_suffix('.sync.lock')),exclusive_file_lock(source.with_suffix(source.suffix+'.sync.lock')):
                # Block uncooperative SQLite writers while a separate read connection backs up committed WAL data.
                with closing(sqlite3.connect(source,timeout=1)) as guard:
                    guard.execute('BEGIN IMMEDIATE')
                    try:
                        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(temporary)) as dst:
                            src.backup(dst)
                            assert dst.execute('PRAGMA quick_check').fetchone()[0]=='ok'
                            before,summary=_digest(src);after,other=_digest(dst)
                            if before!=after or summary!=other:raise ValueError('Migration candle fingerprint mismatch')
                            old_schema=src.execute("SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name").fetchall()
                            if old_schema!=dst.execute("SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name").fetchall():raise ValueError('Migration schema mismatch')
                    finally:guard.rollback()
                os.replace(temporary,target)
                saved=backup/source.relative_to(root);saved.parent.mkdir(parents=True,exist_ok=True)
                for suffix in ('','-wal','-shm'):
                    old=Path(str(source)+suffix)
                    if old.exists():
                        destination=Path(str(saved)+suffix)
                        if destination.exists():raise FileExistsError(str(destination))
                        shutil.move(str(old),str(destination))
                record_dataset(target,symbol,root,summary)
                report['items'].append(dict(symbol=symbol,old=source.relative_to(root).as_posix(),new=target.relative_to(root).as_posix(),backup=str(saved),sha256=before,rows=summary[2]))
                report['databases']+=1
                journal=report_path.with_suffix('.pending.json');journal.write_text(json.dumps(report,indent=2),encoding='utf-8');os.replace(journal,report_path)
        for source in sorted(root.glob('*_USDT-FUTURES_*y')):
            if not source.is_dir():continue
            match=re.fullmatch(r'([A-Z0-9]+USDT)_USDT-FUTURES_\d+y',source.name)
            if not match:continue
            target=bars_path(match[1],root)
            if target.exists():raise FileExistsError(str(target))
            target.parent.mkdir(parents=True,exist_ok=True);shutil.move(str(source),str(target))
        rankings_path(root).mkdir(exist_ok=True)
        for name in ('daily-ranking-cache.sqlite','daily-gainers-losers.json'):
            source=root/'altcoins'/name;target=rankings_path(root)/name
            if source.exists():
                if target.exists():raise FileExistsError(str(target))
                shutil.move(str(source),str(target))
    return dict(report,databases=report['databases']-initial)
