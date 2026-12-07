import json
from types import SimpleNamespace

import google_crc32c
import pytest
from fastapi import HTTPException

from ai_quant_factors.bitget.server.secret_credentials import load_secret_credentials
from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge


def config(tmp_path,version='1'):
    path=tmp_path/'secret_manager_readonly.json'
    path.write_text(json.dumps(dict(project_id='project-test',secret_id='readonly-test',version=version)))
    return path


def test_secret_schema_crc_version_and_no_error_payload_leak(tmp_path):
    path=config(tmp_path)
    data=json.dumps(dict(api_key='dummy-key',api_secret='dummy-secret',passphrase='dummy-pass')).encode()
    requests=[];closed=[]
    class Client:
        def access_secret_version(self,request,timeout):
            requests.append(request)
            return SimpleNamespace(payload=SimpleNamespace(data=data,data_crc32c=google_crc32c.value(data)))
        def close(self):closed.append(True)
    assert load_secret_credentials(path,client_factory=Client)==('dummy-key','dummy-secret','dummy-pass')
    assert requests==[dict(name='projects/project-test/secrets/readonly-test/versions/1')] and closed
    class BadClient(Client):
        def access_secret_version(self,**kwargs):raise RuntimeError('dummy-secret must not be exposed')
    with pytest.raises(RuntimeError) as error:load_secret_credentials(path,client_factory=BadClient)
    assert 'dummy-secret' not in str(error.value)
    config(tmp_path,'latest')
    with pytest.raises(RuntimeError,match='固定数字版本'):load_secret_credentials(path,client_factory=Client)


@pytest.mark.parametrize('payload,crc',[({'api_key':'dummy'},None),({'api_key':'dummy','api_secret':'dummy','passphrase':'dummy'},123)])
def test_bad_secret_payload_or_crc_is_rejected(tmp_path,payload,crc):
    data=json.dumps(payload).encode()
    class Client:
        def access_secret_version(self,**kwargs):return SimpleNamespace(payload=SimpleNamespace(data=data,data_crc32c=google_crc32c.value(data) if crc is None else crc))
    with pytest.raises(RuntimeError,match='读取失败'):load_secret_credentials(config(tmp_path),client_factory=Client)


def test_cloud_reader_stays_in_api_and_cannot_bypass_core_command_guards(tmp_path):
    config(tmp_path);calls=[];connected=[]
    def upstream(method,path,body=None):
        calls.append((method,path,body))
        if path=='/v1/snapshot':return dict(server_id='s',engine_epoch='e',real_account=dict(status='DISCONNECTED'))
        raise HTTPException(403,'Original PAPER-only guard')
    class Reader:
        def __init__(self,*args):pass
        def connect(self,source):connected.append(source);return 'readonly'
        def snapshot(self):return dict(account_id='REAL_fake',status='READY',read_only=True,credential_sources=dict(secret_manager=True))
        def close(self):pass
    bridge=ReadOnlyBridge(upstream,tmp_path,tmp_path,Reader)
    assert connected==['secret_manager']
    assert bridge('GET','/v1/snapshot')['real_account']['read_only']
    body=dict(server_id='s',engine_epoch='e',environment='REAL',account_id='REAL_fake',view='REAL',request_id='r',action='real.status')
    result=bridge('POST','/v1/query',body)
    assert result['context']['request_id']=='r' and result['read_only']
    with pytest.raises(HTTPException):bridge('POST','/v1/query',dict(body,engine_epoch='old'))
    with pytest.raises(HTTPException) as error:bridge('POST','/v1/commands',dict(action='live.enable'))
    assert error.value.status_code==403
    bridge.close()


def test_cloud_sync_errors_never_return_underlying_exception_secrets(tmp_path,monkeypatch):
    import time
    from ai_quant_factors.bitget.server import real_account
    class BadClient:
        def __init__(self,*args):pass
        def get_account_assets(self):raise RuntimeError('dummy-secret-from-server-response')
        def close(self):pass
    monkeypatch.setattr(real_account,'ReadOnlyClient',BadClient)
    monkeypatch.setattr(real_account.RealAccountReader,'_credentials',lambda *a:('dummy','dummy','dummy'))
    reader=real_account.RealAccountReader(tmp_path,tmp_path)
    try:
        reader.connect('secret_manager');deadline=time.monotonic()+3
        while reader.snapshot()['status']!='ERROR' and time.monotonic()<deadline:time.sleep(.01)
        result=reader.snapshot()
        assert result['status']=='ERROR' and result['account'] is None
        assert 'dummy-secret' not in result['error']
    finally:reader.close()
