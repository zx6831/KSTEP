"""Public history synchronization callback for the independent hosted runtime."""
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..cache_sync import SyncReport
from ..market_storage import runtime_archive_write_path


@dataclass(frozen=True)
class HostedSyncReport(SyncReport):
    by_symbol: dict = field(default_factory=dict)


def sync_public_history(root, *, stop_event, symbol='BTCUSDT'):
    from ..cache_sync import sync_closed_candles
    from ..database_sync import sync_archive_database
    from ..file_lock import exclusive_file_lock
    from ..gateway import api_symbol
    sym = api_symbol(symbol)
    root = Path(root)
    path = runtime_archive_write_path(root, sym)
    report=sync_closed_candles(archive_path=path,cache_root=root/('archive/bars' if sym == 'BTCUSDT' else f'archive/{sym}_bars'),
        lookback_minutes=200,stop_event=stop_event,symbol=sym)
    with exclusive_file_lock(root/'history-write.lock'):
        database_bars = sync_archive_database(path,stop_event=stop_event,symbol=sym)
    if isinstance(report, SyncReport):
        return replace(report, database_bars=database_bars)
    report.database_bars = database_bars
    return report


def sync_public_histories(root, symbols_provider, *, stop_event, log=None):
    from ..cache_sync import SyncCancelled
    from ..gateway import api_symbol
    symbols = list(dict.fromkeys(api_symbol(sym) for sym in (symbols_provider() or ['BTCUSDT'])))
    reports = []
    errors = []
    by_symbol = {}
    for sym in symbols:
        if stop_event.is_set():
            raise SyncCancelled()
        try:
            report = sync_public_history(root, stop_event=stop_event, symbol=sym)
            reports.append(report)
            by_symbol[sym] = dict(status='ok', inserted=report.inserted, database_bars=report.database_bars,
                                  gap_ranges=report.gap_ranges, end_ms=report.end_ms, error=None)
        except SyncCancelled:
            raise
        except Exception as exc:
            errors.append((sym, exc))
            by_symbol[sym] = dict(status='error', inserted=None, database_bars=None,
                                  gap_ranges=None, end_ms=None, error=str(exc))
            if log is not None:
                log(f'{sym} 公共归档同步失败（不阻塞其余币种）：{exc}')
    if not reports:
        if errors:
            raise errors[0][1]
        raise RuntimeError('无可同步的公共历史币种')
    return HostedSyncReport(
        checked_start_ms=min(r.checked_start_ms for r in reports),
        end_ms=max(r.end_ms for r in reports),
        inserted=sum(r.inserted for r in reports),
        gap_ranges=sum(r.gap_ranges for r in reports),
        database_bars=sum(r.database_bars for r in reports),
        repaired_start_ms=min((r.repaired_start_ms for r in reports if r.repaired_start_ms is not None), default=None),
        by_symbol=by_symbol,
    )
