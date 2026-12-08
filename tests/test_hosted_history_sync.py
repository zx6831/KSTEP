"""Check the real worker/callback contract, including cooperative cancellation."""
import threading
from functools import partial
from types import SimpleNamespace

from ai_quant_factors.bitget.cache_sync import ArchiveSyncService,SyncCancelled
from ai_quant_factors.bitget.server.history_sync import sync_public_history


def test_hosted_history_worker_accepts_cancellation_and_updates_native_database(tmp_path,monkeypatch):
    from ai_quant_factors.bitget import cache_sync,database_sync
    calls=[];finished=threading.Event()
    report=SimpleNamespace(inserted=3)
    def archive(**kwargs):
        calls.append(('archive',kwargs));return report
    def database(path,**kwargs):calls.append(('database',dict(path=path,**kwargs)));return 3
    monkeypatch.setattr(cache_sync,'sync_closed_candles',archive)
    monkeypatch.setattr(database_sync,'sync_archive_database',database)
    notices=[]
    def notice(status):
        notices.append(status)
        if status.state in {'success','error'}:finished.set()
    worker=ArchiveSyncService(sync=partial(sync_public_history,tmp_path),interval=60,notify=notice)
    worker.start()
    try:
        assert finished.wait(5)
        assert notices[-1].state=='success',notices[-1].message
        assert notices[-1].report is report
        assert notices[-1].report.database_bars==3
        assert [c[0] for c in calls]==['archive','database']
        assert calls[0][1]['stop_event'] is calls[1][1]['stop_event']
        assert calls[0][1]['archive_path']==calls[1][1]['path']==tmp_path/'archive/public_candles.sqlite'
    finally:worker.stop(timeout=5)
    stopped=threading.Event();stopped.set()
    def cancelled(**kwargs):
        assert kwargs['stop_event'].is_set()
        raise SyncCancelled()
    monkeypatch.setattr(cache_sync,'sync_closed_candles',cancelled)
    import pytest
    with pytest.raises(SyncCancelled):sync_public_history(tmp_path,stop_event=stopped)
    assert len(calls)==2


def test_multi_symbol_sync_reports_success_and_failure(monkeypatch, tmp_path):
    from ai_quant_factors.bitget.cache_sync import SyncReport
    from ai_quant_factors.bitget.server import history_sync

    def sync(root, *, stop_event, symbol):
        if symbol == 'BTCUSDT':
            raise OSError('temporary error')
        return SyncReport(0, 60_000, 1, 1, database_bars=2)

    monkeypatch.setattr(history_sync, 'sync_public_history', sync)
    report = history_sync.sync_public_histories(
        tmp_path, lambda: ['BTCUSDT', 'ethusdt', 'ETHUSDT'], stop_event=threading.Event(),
    )
    assert report.database_bars == 2
    assert report.by_symbol['BTCUSDT']['error'] == 'temporary error'
    assert report.by_symbol['ETHUSDT'] == dict(
        status='ok', inserted=1, database_bars=2, gap_ranges=1, end_ms=60_000, error=None,
    )
