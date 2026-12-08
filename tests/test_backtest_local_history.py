import json
from types import SimpleNamespace

import pytest

from ai_quant_factors.bitget.local_research import LocalBacktester


def archive(root, job, finished, *, kind='backtest', state='succeeded', symbol=None, result_symbol=None):
    folder = root / 'jobs' / job
    folder.mkdir(parents=True)
    spec = {'kind': kind, 'class_name': f'Strategy {job}', 'interval': '1m',
            'start': '2024-01-01T00:00:00', 'end': '2024-02-01T00:00:00'}
    if symbol:
        spec['vt_symbol'] = f'BITGET_USDT-FUTURES_{symbol}.GLOBAL'
    result_spec = dict(spec, symbol=result_symbol) if result_symbol else spec
    for name, value in {
        'state.json': {'state': state, 'finished_at': finished},
        'request.json': {'spec': spec},
        'result.json': {'research_manifest': {'job_id': job, 'parameters': result_spec}, 'trades': [job]},
    }.items():
        (folder / name).write_text(json.dumps(value), encoding='utf-8')


def test_history_survives_recreation_and_loads_only_latest_five(tmp_path):
    for number in range(7):
        archive(tmp_path, f'job{number}', number)
    archive(tmp_path, 'optimization', 20, kind='optimization')
    archive(tmp_path, 'failed', 21, state='failed')
    archive(tmp_path, 'cancelled', 22)
    (tmp_path / 'jobs' / 'cancelled' / 'view-state.json').write_text('{"state":"cancelled"}', encoding='utf-8')
    (tmp_path / 'jobs' / 'broken').mkdir()
    engine = LocalBacktester.__new__(LocalBacktester)
    engine.root, engine.thread = tmp_path, None
    history = engine.backtest_history()
    assert [item['job_id'] for item in history] == ['job6', 'job5', 'job4', 'job3', 'job2']
    assert history[0]['start'] == '2024-01-01'
    reopened = LocalBacktester.__new__(LocalBacktester)
    reopened.root, reopened.thread = tmp_path, None
    assert reopened.backtest_history() == history
    reopened.restore('job3')
    assert reopened.job_id == 'job3' and reopened.result['trades'] == ['job3']
    with pytest.raises(ValueError):
        reopened.restore('job1')
    assert reopened.job_id == 'job3'
    reopened.thread = SimpleNamespace(is_alive=lambda: True)
    with pytest.raises(RuntimeError):
        reopened.restore('job6')


def test_history_and_latest_reject_cancelled_and_foreign_results(tmp_path):
    archive(tmp_path, "valid", 1)
    archive(tmp_path, "cancelled", 3)
    (tmp_path / "jobs/cancelled/view-state.json").write_text('{"state":"cancelled"}', encoding="utf-8")
    archive(tmp_path, "foreign", 4)
    foreign = tmp_path / "jobs/foreign/result.json"
    value = json.loads(foreign.read_text(encoding="utf-8"))
    value["research_manifest"]["job_id"] = "valid"
    foreign.write_text(json.dumps(value), encoding="utf-8")
    pointer = tmp_path / "latest.json"
    engine = LocalBacktester.__new__(LocalBacktester)
    engine.root, engine.thread = tmp_path, None

    assert [item["job_id"] for item in engine.backtest_history()] == ["valid"]
    for stale in ("cancelled", "foreign"):
        pointer.write_text(json.dumps({"job_id": stale}), encoding="utf-8")
        engine.restore()
        assert engine.job_id == "valid"
        assert engine.result["trades"] == ["valid"]


def test_invalid_result_does_not_replace_current_result(tmp_path):
    archive(tmp_path, 'job', 1)
    (tmp_path / 'jobs' / 'job' / 'result.json').write_text('{}', encoding='utf-8')
    engine = LocalBacktester.__new__(LocalBacktester)
    engine.root, engine.thread, engine.job_id, engine.result = tmp_path, None, 'old', {'old': True}
    with pytest.raises(ValueError):
        engine.restore('job')
    assert engine.job_id == 'old' and engine.result == {'old': True}


def test_catalog_cache_revalidates_changed_results_and_never_changes_restore(tmp_path,monkeypatch):
    from ai_quant_factors.bitget.backtest_archive import BacktestArchive
    archive(tmp_path,'one',1);archive(tmp_path,'two',2)
    catalog=BacktestArchive(tmp_path);original=catalog._result;reads=[]
    def counted(job):reads.append(job);return original(job)
    monkeypatch.setattr(catalog,'_result',counted)
    first=catalog.cached_history();assert [r['job_id'] for r in first]==['two','one']
    assert reads==['two','one']
    assert catalog.cached_history()==first and reads==['two','one']
    (tmp_path/'jobs/two/result.json').write_text('{}',encoding='utf-8')
    assert [r['job_id'] for r in catalog.cached_history()]==['one']
    with pytest.raises(ValueError):catalog.restore('two')
    (tmp_path/'jobs/one/view-state.json').write_text('{"state":"cancelled"}',encoding='utf-8')
    assert catalog.cached_history()==[]


def test_legacy_catalog_is_refreshed_with_contract_identity(tmp_path):
    from ai_quant_factors.bitget.backtest_archive import BacktestArchive

    archive(tmp_path, "legacy", 1)
    archive(tmp_path, "manifest-only", 2, result_symbol="ETHUSDT")
    archive(tmp_path, "request", 3, symbol="SOLUSDT")
    catalog = BacktestArchive(tmp_path)
    items = catalog.history()
    path = tmp_path / ".history-catalog.json"
    path.write_text(json.dumps({"schema": 1, "signature": catalog._catalog_signature(),
                               "items": [{k: v for k, v in row.items() if k != "symbol"} for row in items]}),
                    encoding="utf-8")
    assert catalog.read_cached_history() is None
    assert [row["symbol"] for row in catalog.cached_history()] == ["SOLUSDT", "ETHUSDT", "BTCUSDT"]
    assert catalog.read_cached_history() == items
