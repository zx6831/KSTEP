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
