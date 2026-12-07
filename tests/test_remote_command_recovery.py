"""Reconcile a delayed POST without losing its ID or duplicating execution."""
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from ai_quant_factors.bitget.remote_client import RemoteSession


@pytest.fixture(autouse=True)
def expected_error_dialogs_do_not_block_negative_tests(monkeypatch):
    # Other GUI tests may have created QApplication in the same pytest process.
    # These tests inspect the raised errors themselves, never require a human OK.
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox,'warning',lambda *a,**k:QMessageBox.StandardButton.Ok)


@pytest.mark.parametrize('accepted_before_timeout',[False,True])
def test_command_timeout_reconciles_identical_id(accepted_before_timeout):
    snapshot=dict(server_id='server',engine_epoch='epoch',engine_generation=1,snapshot_seq=1,
        registry_version=4,position_version=99,strategies=[])
    posts=[];records={};executed=[]
    def accept(body):
        identity=body['command_id']
        if identity not in records:
            executed.append(identity)
            records[identity]=dict(command_id=identity,state='succeeded',result=dict(message='done',result_version={}))
        return records[identity]
    def handle(request):
        if request.url.path=='/v1/snapshot':return httpx.Response(200,json=snapshot)
        if request.method=='POST':
            body=json.loads(request.content);posts.append(body)
            if len(posts)==1:
                if accepted_before_timeout:accept(body)
                raise httpx.ReadTimeout('injected delayed POST',request=request)
            return httpx.Response(200,json=accept(body))
        identity=request.url.path.rsplit('/',1)[-1]
        return httpx.Response(200,json=records[identity]) if identity in records else httpx.Response(404,json=dict(detail='Command not found'))
    session=RemoteSession.__new__(RemoteSession)
    session.http=httpx.Client(base_url='http://127.0.0.1:18765',transport=httpx.MockTransport(handle))
    session.snapshot={};session.lock=threading.RLock();session.command_lock=threading.RLock()
    try:
        result=session.command('job.start',job=dict(kind='data.query'))
        assert result['state']=='succeeded' and len(executed)==1
        assert len(posts)==(1 if accepted_before_timeout else 2)
        assert all(body==posts[0] for body in posts)
        assert posts[0]['expected_version']==4
    finally:session.http.close()


def test_nontrading_control_versions_ignore_account_fills_but_manual_orders_do_not():
    from ai_quant_factors.bitget.server.runtime import PaperRuntime
    from ai_quant_factors.bitget.server.store import ProtocolError
    runtime=PaperRuntime.__new__(PaperRuntime)
    runtime.store=SimpleNamespace(registry_version=4)
    runtime.margin=SimpleNamespace(book=SimpleNamespace(state=dict(revision=99)))
    base=dict(expires_at=time.time()+30,expected_version=4)
    for action in ('job.start','job.cancel','market.reconnect'):
        runtime._validate_version(dict(base,action=action))
        with pytest.raises(ProtocolError):runtime._validate_version(dict(base,action=action,expected_version=3))
    with pytest.raises(ProtocolError):runtime._validate_version(dict(base,action='manual.order'))
    runtime._validate_version(dict(base,action='manual.order',expected_version=99))


def test_missing_timed_out_command_is_not_resent_across_epoch():
    state=dict(server_id='server',engine_epoch='old',engine_generation=1,snapshot_seq=1,
        registry_version=4,position_version=99,strategies=[])
    posts=[]
    def handle(request):
        if request.url.path=='/v1/snapshot':return httpx.Response(200,json=dict(state))
        if request.method=='POST':
            posts.append(json.loads(request.content));state.update(engine_epoch='new',engine_generation=2)
            raise httpx.ReadTimeout('injected core restart',request=request)
        return httpx.Response(404,json=dict(detail='Command not found'))
    session=RemoteSession.__new__(RemoteSession)
    session.http=httpx.Client(base_url='http://127.0.0.1:18765',transport=httpx.MockTransport(handle))
    session.snapshot={};session.lock=threading.RLock();session.command_lock=threading.RLock()
    try:
        with pytest.raises(RuntimeError,match='上下文已变化/过期'):session.command('job.start',job=dict(kind='data.query'))
        assert len(posts)==1
    finally:session.http.close()


def test_simultaneous_identical_requests_reserve_only_one_execution(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from ai_quant_factors.bitget.server.store import RuntimeStore,ProtocolError
    store=RuntimeStore(tmp_path/'control.sqlite')
    body=dict(command_id='same_command',environment='PAPER',account_id='SIM',view='PAPER',
        server_id=store.server_id,engine_epoch='epoch',expires_at=time.time()+30,
        expected_version=1,action='strategy.create',strategy_id='one')
    barrier=threading.Barrier(8)
    def submit(_):
        barrier.wait(timeout=5)
        record,new=store.receive(dict(body),'epoch')
        return record['command_id'],new
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(submit,range(8)))
        assert sum(new for _,new in results)==1
        assert {identity for identity,_ in results}=={'same_command'}
        with pytest.raises(ProtocolError):store.receive(dict(body,strategy_id='different'),'epoch')
    finally:store.close()
