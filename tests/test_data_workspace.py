import time
from types import SimpleNamespace

from PySide6 import QtWidgets
import pytest

from ai_quant_factors.bitget.local_history import HistoryCache
from ai_quant_factors.bitget.local_research import LocalData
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
def workspace(tmp_path):
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path=tmp_path/'existing.sqlite';seed(path)
    public=HistoryCache(tmp_path/'cache.sqlite',seed_paths=[path])
    personal=HistoryCache(tmp_path/'personal.sqlite',seed_paths=[])
    backend=SimpleNamespace(cache=public,server_cache=public,personal_cache=personal,thread=None,write_log=lambda text:None)
    backend.select_dataset=lambda personal_mode=False:setattr(backend,'cache',personal if personal_mode else public)
    data=LocalData(backend)
    calls=[]
    def query(action):
        calls.append(action);assert action=='data.overview'
        return dict(database=[dict(symbol='BITGET_USDT-FUTURES_BTCUSDT',interval='1m',count=1234567,
                                  start='2023-11-12 02:35:00',end='2026-11-16 19:58:00')])
    from vnpy_datamanager.ui.widget import ManagerWidget
    widget=ManagerWidget(SimpleNamespace(get_engine=lambda name:data),None)
    controller=DataWorkspace(widget,SimpleNamespace(query=query));widget.show()
    wait(app,lambda:not controller.busy and public.overview()[2]>0)
    yield app,widget,controller,calls
    controller.stop.set();widget.close();app.processEvents()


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
    assert not c.sync_button.isEnabled() and not c.import_button.isEnabled()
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
