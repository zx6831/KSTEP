from datetime import datetime,timedelta,timezone
import pytest

from ai_quant_factors.bitget.server.research_limits import validate_research_job


def job(kind='data.query',bars=20000,interval='1m',**extra):
    start=datetime(2026,1,1,tzinfo=timezone.utc)
    return dict(kind=kind,start=start.isoformat(),end=(start+timedelta(seconds=bars*(3600 if interval=='1h' else 60))).isoformat(),interval=interval,**extra)


def test_budget_rejects_large_query_before_loading_and_never_truncates():
    validate_research_job(job())
    with pytest.raises(ValueError,match='20000'):validate_research_job(job(bars=20001))
    validate_research_job(job(interval='1h'))
    with pytest.raises(ValueError,match='20000'):validate_research_job(job('backtest',bars=20001))
    with pytest.raises(ValueError,match='20000'):validate_research_job(job('data.download',bars=20001))


def test_optimization_worker_limit_and_import_rows():
    validate_research_job(job('optimization',max_workers=1))
    with pytest.raises(ValueError,match='1'):validate_research_job(job('optimization',max_workers=2))
    with pytest.raises(ValueError,match='20000'):
        validate_research_job(dict(kind='data.import',csv='time,open\n'+'x,1\n'*20001))
    validate_research_job(dict(kind='data.delete',confirmed=True))


def test_api_bridge_rejects_large_job_before_core_receives_it(tmp_path):
    from fastapi import HTTPException
    from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge
    calls=[]
    bridge=ReadOnlyBridge(lambda *args:calls.append(args) or {},tmp_path,tmp_path)
    with pytest.raises(HTTPException) as error:
        bridge('POST','/v1/commands',dict(action='job.start',job=job(bars=1000000)))
    assert error.value.status_code==400 and not calls
    bridge('POST','/v1/commands',dict(action='job.cancel',job_id='one'))
    assert len(calls)==1
