"""Protect immutable frontend switching and explicit desktop endpoint discovery."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[1]

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

control=load('frontend_release_test','deploy/quant/frontend_control.py')
connector=load('frontend_connector_test','scripts/run_quant_gui.py')


def artifact(store,version):
    folder=store/'releases'/version
    folder.mkdir(parents=True)
    body=b'<html>same live interface</html>'
    (folder/'index.html').write_bytes(body)
    (folder/'main.js').write_bytes(b'void 0;')
    manifest=dict(version=version,entry=hashlib.sha256(body).hexdigest(),
                  assets={'main.js':hashlib.sha256(b'void 0;').hexdigest()})
    (folder/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    return folder


def test_corruption_is_rejected_and_version_paths_are_confined(tmp_path):
    version='a'*20
    folder=artifact(tmp_path,version)
    control.verify(tmp_path,version)
    (folder/'main.js').write_bytes(b'changed')
    with pytest.raises(ValueError,match='hash mismatch'):
        control.verify(tmp_path,version)
    with pytest.raises(ValueError,match='Invalid frontend'):
        control.verify(tmp_path,'../outside')


@pytest.mark.skipif(os.name == 'nt', reason='Atomic directory symlink replacement is Linux-only; production smoke verifies this operation')
def test_activate_and_rollback_keep_old_artifacts(tmp_path):
    first,second='a'*20,'b'*20
    artifact(tmp_path,first);artifact(tmp_path,second)
    try:
        (tmp_path/'permission-probe').symlink_to(tmp_path/'releases'/first,target_is_directory=True)
    except OSError:
        pytest.skip('Windows symlink privilege unavailable; Linux production controller smoke covers switching')
    (tmp_path/'permission-probe').unlink()
    assert control.switch(tmp_path,first)['active']==first
    assert control.switch(tmp_path,second)==dict(active=second,previous=first)
    (tmp_path/'releases'/first/'main.js').write_bytes(b'bad')
    with pytest.raises(ValueError):control.switch(tmp_path)
    assert control.status(tmp_path)['active']==second
    (tmp_path/'releases'/first/'main.js').write_bytes(b'void 0;')
    assert control.switch(tmp_path)==dict(active=first,previous=second)
    assert (tmp_path/'releases'/second/'main.js').read_bytes()==b'void 0;'


def test_desktop_keeps_original_endpoint_until_frontend_enabled(tmp_path):
    assert connector.client_entry_port(tmp_path)==8765
    (tmp_path/'client_endpoint.json').write_text('{"api_port":8767}')
    assert connector.client_entry_port(tmp_path)==8767
    (tmp_path/'frontend_endpoint.json').write_text('{"schema":1,"frontend_port":8770,"upstream_port":8767}')
    assert connector.client_entry_port(tmp_path)==8770


@pytest.mark.parametrize('change',[{'upstream_port':8766},{'frontend_port':True},{'frontend_port':0},{'schema':2}])
def test_desktop_rejects_unverified_frontend_marker(tmp_path,change):
    (tmp_path/'client_endpoint.json').write_text('{"api_port":8767}')
    entry=dict(schema=1,frontend_port=8770,upstream_port=8767)
    entry.update(change)
    (tmp_path/'frontend_endpoint.json').write_text(json.dumps(entry))
    with pytest.raises(AssertionError):connector.client_entry_port(tmp_path)
