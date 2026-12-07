"""Public history synchronization callback for the independent hosted runtime."""


def sync_public_history(root, *, stop_event, symbol='BTCUSDT'):
    from ..cache_sync import sync_closed_candles
    from ..database_sync import sync_archive_database
    from ..file_lock import exclusive_file_lock
    from ..gateway import api_symbol
    sym = api_symbol(symbol)
    path = root / ('archive/public_candles.sqlite' if sym == 'BTCUSDT' else f'archive/{sym}_candles.sqlite')
    report=sync_closed_candles(archive_path=path,cache_root=root/('archive/bars' if sym == 'BTCUSDT' else f'archive/{sym}_bars'),
        lookback_minutes=200,stop_event=stop_event,symbol=sym)
    with exclusive_file_lock(root/'history-write.lock'):
        sync_archive_database(path,stop_event=stop_event,symbol=sym)
    return report


def sync_public_histories(root, symbols_provider, *, stop_event, log=None):
    from ..cache_sync import SyncCancelled, SyncReport
    symbols = list(dict.fromkeys(symbols_provider() or ['BTCUSDT']))
    reports = []
    errors = []
    for sym in symbols:
        if stop_event.is_set():
            raise SyncCancelled()
        try:
            reports.append(sync_public_history(root, stop_event=stop_event, symbol=sym))
        except SyncCancelled:
            raise
        except Exception as exc:
            errors.append((sym, exc))
            if log is not None:
                log(f'{sym} 公共归档同步失败（不阻塞其余币种）：{exc}')
    if not reports:
        if errors:
            raise errors[0][1]
        raise RuntimeError('无可同步的公共历史币种')
    if len(reports) == 1:
        return reports[0]
    return SyncReport(
        checked_start_ms=min(r.checked_start_ms for r in reports),
        end_ms=max(r.end_ms for r in reports),
        inserted=sum(r.inserted for r in reports),
        gap_ranges=sum(r.gap_ranges for r in reports),
        database_bars=sum(r.database_bars for r in reports),
        repaired_start_ms=min((r.repaired_start_ms for r in reports if r.repaired_start_ms is not None), default=None),
    )
