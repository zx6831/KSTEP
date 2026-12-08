from .market_storage import archive_path as storage_archive_path, data_root, default_archive
"""Bridge the durable public archive into the database actually used by CTA."""
from dataclasses import replace
from datetime import timezone
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
from vnpy.trader.constant import Exchange, Interval
from vnpy.trader.database import DB_TZ, get_database
from .file_lock import exclusive_file_lock
from .gateway import api_symbol, native_symbol
from .history import to_bars

MINUTE = 60_000
SYMBOL = 'BITGET_USDT-FUTURES_BTCUSDT'


def archive_path(symbol='BTCUSDT'):
    sym = api_symbol(symbol)
    return default_archive() if sym == 'BTCUSDT' else storage_archive_path(sym)


def sync_archive_database(source=None, *, database=None, repair_start_ms=None, stop_event=None, symbol=None):
    """Idempotent completed 1m/1h upsert; never downloads or invents bars."""
    expected_sym = api_symbol(symbol) if symbol is not None else None
    path=Path(source or (archive_path(expected_sym) if expected_sym else archive_path())).resolve()
    if not path.is_file():return 0
    written=0
    if path.is_relative_to(data_root()):
        lock_path = Path(tempfile.gettempdir()) / f"vnpy-sync-{hashlib.sha256(str(path).encode()).hexdigest()[:16]}.lock"
    else:
        lock_path = path.with_suffix(path.suffix + '.vnpy.lock')
    with exclusive_file_lock(lock_path):
        db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
        try:
            db.execute('PRAGMA query_only=ON')
            metadata=dict(db.execute('SELECT key,value FROM metadata'))
            raw_sym = metadata.get('symbol')
            try:
                sym = api_symbol(str(raw_sym or ''))
            except ValueError:
                raise ValueError('回测归档合约或类别不匹配') from None
            if (expected_sym is not None and sym != expected_sym) or metadata.get('category')!='USDT-FUTURES':
                raise ValueError('回测归档合约或类别不匹配')
            vt_symbol = native_symbol(sym)
            first,last=db.execute('SELECT min(timestamp_ms),max(timestamp_ms) FROM candles').fetchone()
            if first is None:return 0
            database=database or get_database()
            overviews={(o.symbol,o.exchange,o.interval):o for o in database.get_bar_overview()}
            for interval,api_interval,step in [(Interval.MINUTE,'1m',MINUTE),(Interval.HOUR,'1H',60*MINUTE)]:
                end=(last+MINUTE)//step*step
                start=(first+step-1)//step*step
                overview=overviews.get((vt_symbol,Exchange.GLOBAL,interval))
                if overview:
                    stamp=overview.end
                    if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=DB_TZ)
                    start=max(start,int(stamp.astimezone(timezone.utc).timestamp()*1000)+step)
                if repair_start_ms is not None:start=max((first+step-1)//step*step,min(start,repair_start_ms//step*step))
                while start<end:
                    if stop_event is not None and stop_event.is_set():
                        from .cache_sync import SyncCancelled
                        raise SyncCancelled()
                    right=min(end,start+6000*MINUTE)
                    rows=db.execute('SELECT timestamp_ms,open,high,low,close,base_volume,quote_turnover FROM candles WHERE timestamp_ms>=? AND timestamp_ms<? ORDER BY timestamp_ms',(start,right)).fetchall()
                    if len(rows)!=(right-start)//MINUTE or any(row[0]!=start+i*MINUTE for i,row in enumerate(rows)):
                        raise ValueError('归档分钟线存在缺口，拒绝生成不完整回测K线')
                    if interval==Interval.HOUR:
                        from .gateway import BitgetGateway
                        rows=BitgetGateway._aggregate_hours(rows)
                    bars=to_bars(rows,sym,api_interval)
                    # stream=True inflates vn.py overview counts on an overlap.
                    if bars and not database.save_bar_data(bars,stream=False):raise OSError('回测数据库拒绝写入')
                    written+=len(bars);start=right
        finally:db.close()
    return written


def sync_archive_and_database(*,stop_event=None,symbol=None,archive_path=None,cache_root=None):
    from .cache_sync import has_active_env_archive,resolve_sync_targets,sync_closed_candles,SyncCancelled
    from .market_storage import resolve_archive_path
    sym,target_archive,target_cache=resolve_sync_targets(
        archive_path=archive_path,cache_root=cache_root,symbol=symbol)
    pre_source=target_archive if target_archive.is_file() else (
        resolve_archive_path(sym)
        if archive_path is None and (sym != 'BTCUSDT' or not has_active_env_archive()) else target_archive)
    # Make already archived data readable even when public REST is offline.
    before=0
    try:before=sync_archive_database(source=pre_source,stop_event=stop_event,symbol=sym)
    except SyncCancelled:raise
    except Exception:pass  # Public gap repair runs before the authoritative retry.
    report=sync_closed_candles(archive_path=target_archive,cache_root=target_cache,stop_event=stop_event,symbol=sym)
    after=sync_archive_database(source=target_archive,repair_start_ms=report.repaired_start_ms,stop_event=stop_event,symbol=sym)
    return replace(report,database_bars=before+after,symbol=sym)


def sync_archives_and_database(symbols, *, stop_event=None, archive_paths=None, cache_roots=None):
    """Sync each distinct symbol and report individual failures alongside successful results."""
    from .cache_sync import SyncCancelled, SyncReport

    names = list(dict.fromkeys(api_symbol(symbol) for symbol in symbols))
    if not names:
        raise ValueError('没有要同步的合约')
    reports = []
    by_symbol = {}
    first_error = None
    for symbol in names:
        if stop_event is not None and stop_event.is_set():
            raise SyncCancelled()
        try:
            report = sync_archive_and_database(
                symbol=symbol, stop_event=stop_event,
                archive_path=(archive_paths or {}).get(symbol), cache_root=(cache_roots or {}).get(symbol),
            )
        except SyncCancelled:
            raise
        except Exception as exc:
            first_error = first_error or exc
            by_symbol[symbol] = dict(status='error', error=str(exc))
        else:
            reports.append(report)
            by_symbol[symbol] = dict(status='ok', inserted=report.inserted, database_bars=report.database_bars,
                                     gap_ranges=report.gap_ranges, end_ms=report.end_ms, error=None)
    if not reports:
        raise first_error
    return SyncReport(
        min(report.checked_start_ms for report in reports), max(report.end_ms for report in reports),
        sum(report.inserted for report in reports), sum(report.gap_ranges for report in reports),
        sum(report.database_bars for report in reports),
        repaired_start_ms=min((r.repaired_start_ms for r in reports if r.repaired_start_ms is not None), default=None),
        symbol=names[0], by_symbol=by_symbol,
    )
