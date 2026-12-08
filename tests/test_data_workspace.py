import time
import threading
from types import SimpleNamespace

from PySide6 import QtWidgets
import pytest

from ai_quant_factors.bitget.local_history import MINUTE, checked_stop, pack_rows
from ai_quant_factors.bitget.local_research import LocalBacktester, LocalData
from ai_quant_factors.bitget.market_storage import archive_path, record_dataset
from ai_quant_factors.bitget.data_workspace import DataWorkspace
from test_bitget_local_sync import seed,Market
from ai_quant_factors.bitget.bitget_local_sync import BitgetHistorySource,sync_latest


def wait(app,predicate):
    end=time.monotonic()+15
    while time.monotonic()<end:
        app.processEvents()
        if predicate():return
        time.sleep(.01)
    raise AssertionError('Data UI timed out')


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv('BITGET_DATA_ROOT', str(tmp_path / 'market'))
    monkeypatch.setenv('BITGET_LOCAL_SYNC_ROOT', str(tmp_path / 'sync'))
    monkeypatch.delenv('BITGET_ARCHIVE', raising=False)
    monkeypatch.setattr(LocalBacktester, 'reload_strategy_class', lambda self: None)
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path=tmp_path/'existing.sqlite';seed(path)
    backend = LocalBacktester(SimpleNamespace(put=lambda event: None), tmp_path / 'research')
    public = backend.server_cache
    public.seed_paths = [path]
    data=LocalData(backend)
    calls=[]
    def query(action):
        calls.append(action);assert action=='data.overview'
        return dict(database=[
            dict(symbol='BITGET_USDT-FUTURES_BTCUSDT',interval='1m',count=1234567,
                 start='2023-11-12 02:35:00',end='2026-11-16 19:58:00'),
            dict(symbol='ETHUSDT',interval='1m',count=321,
                 start='2026-11-16T16:00:00Z',end='2026-11-16T21:20:00Z'),
        ])
    from vnpy_datamanager.ui.widget import ManagerWidget
    widget=ManagerWidget(SimpleNamespace(get_engine=lambda name:data),None)
    controller=DataWorkspace(widget,SimpleNamespace(query=query, snapshot={
        'symbols': [{'symbol': 'XRPUSDT'}], 'data_overview': {'database': [{'symbol': 'LINKUSDT'}]},
    }));widget.show()
    wait(app,lambda:not controller.busy and public.overview()[2]>0)
    yield app,widget,controller,calls
    controller.shutdown();widget.close();app.processEvents()


def test_refresh_feedback_local_default_and_metadata_only_server(workspace):
    app,widget,c,calls=workspace
    assert c.mode==0 and not calls
    assert c.source.count()==2 and c.source.findData(1)<0
    assert c.count.text()=='199 根' and widget.tree.topLevelItemCount()==2
    assert widget.table.rowCount()==199
    c.periods.setCurrentRow(1)
    assert '1h' in c.preview_label.text()
    assert widget.table.rowCount() == c.rows[1].count
    assert float(widget.table.item(0, 2).text()) >= float(widget.table.item(0, 3).text())
    c.periods.setCurrentRow(0)
    assert widget.table.rowCount() == 199
    c.refresh_button.click();assert c.busy
    wait(app,lambda:not c.busy)
    assert '本地数据已刷新' in c.status.text() and not calls
    before=c.backend.cache.overview()
    c.source.setCurrentIndex(c.source.findData(2));wait(app,lambda:not c.busy)
    assert calls==['data.overview']
    assert c.count.text()=='1,234,567 根' and c.latest.text()=='2026-11-17 03:58'
    assert not c.sync_button.isEnabled() and not hasattr(c, 'import_button')
    assert widget.table.rowCount()==0 and c.backend.cache.overview()==before
    widget.delete_data('ignored','ignored','ignored')
    assert '只读' in c.status.text()
    assert c.backend.cache.overview()==before
    c.source.setCurrentIndex(c.source.findData(0));wait(app,lambda:not c.busy)
    assert c.backend.cache is c.backend.server_cache  # Looking at CSV does not switch a backtest.


def test_sync_latest_button_progress_refreshes_and_preserves_csv(workspace,monkeypatch):
    app,widget,c,calls=workspace
    market=Market();source=BitgetHistorySource(market_factory=lambda:market)
    monkeypatch.setattr('ai_quant_factors.bitget.data_workspace.sync_latest',
                        lambda cache,**kwargs:sync_latest(cache,source=source,**kwargs))
    personal_before=c.backend.personal_cache.overview()
    c.sync_button.click();assert c.busy and c.cancel_button.isEnabled()
    wait(app,lambda:not c.busy)
    assert '同步完成：新增 101 根' in c.status.text()
    assert c.count.text()=='300 根' and widget.table.rowCount()==240
    assert c.progress.value()==100 and not calls
    assert c.backend.personal_cache.overview()==personal_before


def test_server_failure_does_not_mislabel_local_counts(workspace):
    app,widget,c,calls=workspace
    def failed(action):raise OSError('服务器暂不可用')
    c.session=SimpleNamespace(query=failed)
    c.source.setCurrentIndex(c.source.findData(2));wait(app,lambda:not c.busy)
    assert '操作失败' in c.status.text() and c.count.text()=='—'
    assert widget.tree.topLevelItemCount()==0 and widget.table.rowCount()==0
    assert not c.sync_button.isEnabled()


def test_delayed_server_response_does_not_replace_local_view(workspace):
    import threading
    app,widget,c,calls=workspace
    entered=threading.Event();release=threading.Event();query=c.session.query
    def delayed(action):entered.set();release.wait(5);return query(action)
    c.session=SimpleNamespace(query=delayed)
    c.source.setCurrentIndex(c.source.findData(2));wait(app,entered.is_set)
    assert not c.source.isEnabled()
    # Simulate a queued external view change while the summary is in flight.
    c.source.setCurrentIndex(0);release.set()
    wait(app,lambda:not c.busy and c.count.text()=='199 根')
    assert c.mode==0 and widget.table.rowCount()==199


def test_empty_refresh_has_explicit_feedback(workspace):
    app,widget,c,calls=workspace
    cache=c.backend.server_cache;cache.delete('1m');cache.seed_paths=[]
    c.refresh_button.click();wait(app,lambda:not c.busy)
    assert c.count.text()=='0 根' and '本地暂无数据' in c.status.text()
    assert c.sync_button.isEnabled() and not calls


def test_source_roundtrip_reuses_loaded_version_until_explicit_refresh(workspace, monkeypatch):
    app, widget, c, calls = workspace
    local = c._local; scans = []
    def counted(cache):
        scans.append(str(cache.path)); return local(cache)
    monkeypatch.setattr(c, '_local', counted)
    c.source.setCurrentIndex(c.source.findData(2)); wait(app, lambda:not c.busy)
    c.source.setCurrentIndex(c.source.findData(0))
    assert not c.busy, 'Returning to already loaded local data starts a new full scan'
    assert c.count.text()=='199 根' and not scans
    c.source.setCurrentIndex(c.source.findData(2))
    assert not c.busy and calls==['data.overview']
    c.source.setCurrentIndex(c.source.findData(0))
    c.refresh_button.click(); wait(app, lambda:not c.busy)
    assert len(scans)==1


def test_local_view_cache_detects_external_database_commit(workspace):
    app,widget,c,calls=workspace
    cache=c.backend.server_cache
    c.source.setCurrentIndex(c.source.findData(2));wait(app,lambda:not c.busy)
    with cache.db() as db:
        db.execute('INSERT INTO candles SELECT timestamp_ms+60000,open,high,low,close,base_volume,quote_turnover FROM candles ORDER BY timestamp_ms DESC LIMIT 1')
    c.source.setCurrentIndex(c.source.findData(0));wait(app,lambda:not c.busy)
    assert c.count.text()=='200 根'


def add_rows(cache, size):
    end = size * MINUTE
    rows = [[ts, 100, 102, 99, 101, 1, 101] for ts in range(0, end, MINUTE)]
    cache._commit(pack_rows(rows, 0, end, 'fixture', symbol=cache.symbol), 0, end)


def test_symbol_switch_updates_backend_and_keeps_each_source_snapshot(workspace):
    app, _, c, calls = workspace
    add_rows(c.backend.get_cache('ETHUSDT'), 3)
    expected_counts = {0: (199, 3), 2: (1234567, 321)}
    for mode, (btc, eth) in expected_counts.items():
        c.select_source(mode)
        wait(app, lambda: not c.busy and c.last_result.get('count') == btc)
        c.select_symbol('bitget_usdt-futures_ethusdt.global')
        wait(app, lambda: not c.busy and c.last_result.get('count') == eth)
        assert c.backend.server_cache.symbol == c.symbol == 'ETHUSDT'
        assert c._source_cache[(mode, 'BTCUSDT')]['value']['count'] == btc
        assert c._source_cache[(mode, 'ETHUSDT')]['value']['count'] == eth
        c.select_symbol('BTCUSDT')
        assert not c.busy
        assert c.backend.server_cache.symbol == c.symbol == 'BTCUSDT'
        assert c.last_result['count'] == btc
    assert calls == ['data.overview', 'data.overview']


def test_inventory_includes_partial_archives_and_favorites(workspace):
    _, _, c, _ = workspace
    path = archive_path('SOLUSDT')
    path.parent.mkdir(parents=True)
    seed(path, 'SOLUSDT')
    record_dataset(path, 'SOLUSDT')
    c.set_favorite_symbols(['DOGEUSDT', {'symbol': 'XRPUSDT'}])

    by_symbol = {row['symbol']: row for row in c.datasets_overview()}
    assert set(by_symbol) == {'BTCUSDT', 'SOLUSDT', 'DOGEUSDT', 'XRPUSDT'}
    assert by_symbol['SOLUSDT']['count_1m'] == 199
    assert by_symbol['SOLUSDT']['gap_count'] == 1
    assert by_symbol['SOLUSDT']['size_bytes'] == path.stat().st_size
    assert by_symbol['DOGEUSDT']['status'] == 'empty'
    assert {'XRPUSDT', 'LINKUSDT'} <= set(c.available_symbols())
    assert {'symbol': 'DOGEUSDT', 'favorite': True} in c.catalog_symbols()
    assert {'symbol': 'LINKUSDT', 'favorite': False} in c.catalog_symbols()


def test_delete_symbol_preserves_other_datasets(workspace):
    app, _, c, _ = workspace
    eth_public = c.backend.get_cache('ETHUSDT')
    add_rows(eth_public, 2)
    assert c.delete_symbol('ETHUSDT', 'personal') == 0
    assert eth_public.overview()[2] == 2
    c.select_source(0)
    c.select_symbol('BTCUSDT')
    wait(app, lambda: not c.busy)
    assert c.delete_symbol('BTCUSDT') == 199
    wait(app, lambda: not c.busy)
    assert c.last_result['count'] == 0 and eth_public.overview()[2] == 2


def test_batch_progress_cancel_and_view_have_independent_symbols(workspace, monkeypatch):
    app, _, c, _ = workspace
    started = threading.Event()
    release = threading.Event()
    progress = []
    targets = []
    c.progressed.connect(progress.append)
    eth_public = c.backend.get_cache('ETHUSDT')
    add_rows(eth_public, 4)

    def sync(cache, *, stop, progress, lookback_days, **_):
        targets.append((cache.symbol, lookback_days))
        if cache.symbol == 'SOLUSDT':
            started.set()
            release.wait(5)
            checked_stop(stop)
        progress(dict(symbol=cache.symbol, done=4, total=4, percent=100))
        return dict(inserted=4)

    monkeypatch.setattr('ai_quant_factors.bitget.data_workspace.sync_latest', sync)
    try:
        assert c.sync_batch(['BTCUSDT', 'SOLUSDT', 'XRPUSDT'], lookback_days=90)
        wait(app, started.is_set)
        c.select_symbol('ETHUSDT')
        wait(app, lambda: c.last_result.get('count') == 4 and c.sync_progress['symbol'] == 'SOLUSDT')
        assert c.source.isEnabled() and c.syncing and c.symbol == 'ETHUSDT'
        assert any(item['index'] == 2 and item['total'] == 3
                   and item['results']['BTCUSDT']['status'] == 'ok' for item in progress)
        c.cancel()
    finally:
        release.set()
    wait(app, lambda: not c.busy)
    assert targets == [('BTCUSDT', 90), ('SOLUSDT', 90)]
    assert c.last_result['count'] == 4
    assert c._sync_results['SOLUSDT']['status'] == 'cancelled'
