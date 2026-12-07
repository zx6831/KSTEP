"""Guard the quant launcher's credential destination before any HTTP request."""
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('quant_connector_test',ROOT/'scripts/run_quant_gui.py')
connector=importlib.util.module_from_spec(spec);spec.loader.exec_module(connector)
CF_HOST = 'wb-tcp.206831.xyz'
CF_BIN = r'C:\Program Files (x86)\cloudflared\cloudflared.exe'


@pytest.fixture(autouse=True)
def clean_cf_environment(monkeypatch):
    monkeypatch.delenv('QUANT_CF_HOST', raising=False)


def test_unknown_local_listener_receives_no_authorization(tmp_path,monkeypatch):
    monkeypatch.setattr(connector,'STATE',tmp_path)
    monkeypatch.setattr(connector,'secure_directory',lambda path:None)
    monkeypatch.setattr(connector,'remote_identity',lambda alias:dict(token='SECRET_TEST_TOKEN',server_id='server'))
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));listener.listen();listener.settimeout(2)
        port=listener.getsockname()[1]
        with pytest.raises(RuntimeError,match='其他程序占用'):connector.connect(port=port)
        connection,_=listener.accept()
        with connection:
            connection.settimeout(2)
            assert connection.recv(512)==b''
    assert not (tmp_path/'api_token').exists()


@pytest.fixture
def saved_tunnel(tmp_path, monkeypatch):
    profile = dict(backend='quant', ssh_alias='quant', local_port=18765, remote_port=8770,
                   url='http://127.0.0.1:18765', server_id='server', data_root=str(tmp_path),
                   transport='websocket')
    record = dict(pid=1234, created_at=100.0, alias='quant', port=18765, remote_port=8770,
                  server_id='server')
    (tmp_path / 'connection.json').write_text(json.dumps(profile), encoding='utf-8')
    (tmp_path / 'tunnel.json').write_text(json.dumps(record), encoding='utf-8')
    (tmp_path / 'api_token').write_text('SAVED_TEST_TOKEN', encoding='utf-8')

    process = Mock(pid=record['pid'])
    process.name.return_value = 'ssh.exe'
    process.create_time.return_value = record['created_at']
    process.cmdline.return_value = ['ssh', '-N', '-L', '127.0.0.1:18765:127.0.0.1:8770', 'quant']
    listener = SimpleNamespace(status='LISTEN', pid=process.pid,
                               laddr=SimpleNamespace(ip='127.0.0.1', port=18765))
    monkeypatch.setattr(connector, 'STATE', tmp_path)
    monkeypatch.setattr(connector, 'secure_directory', Mock())
    monkeypatch.setattr(connector, 'tunnel_lock', nullcontext)
    monkeypatch.setattr(connector, 'listening', Mock(return_value=True))
    monkeypatch.setattr(connector.psutil, 'Process', Mock(return_value=process))
    monkeypatch.setattr(connector.psutil, 'net_connections', Mock(return_value=[listener]))
    monkeypatch.setattr(connector, 'ensure_supervisor', Mock())
    return profile


@pytest.fixture
def quant_http(monkeypatch):
    handler = Mock(side_effect=AssertionError('Unexpected HTTP request'))
    transport = httpx.MockTransport(handler)
    client = httpx.Client
    monkeypatch.setattr(connector.httpx, 'Client', lambda **kwargs: client(transport=transport, **kwargs))
    return handler


@pytest.fixture
def tunnel_launch(tmp_path, monkeypatch):
    child = Mock(pid=1234)
    child.poll.return_value = None
    popen = Mock(return_value=child)
    process = Mock()
    process.create_time.return_value = 100.0
    monkeypatch.setattr(connector, 'STATE', tmp_path)
    monkeypatch.setattr(connector, 'tunnel_lock', nullcontext)
    monkeypatch.setattr(connector, 'listening', Mock(side_effect=[False, True]))
    monkeypatch.setattr(connector, '_listener_owned_by', Mock(return_value=True))
    monkeypatch.setattr(connector.subprocess, 'Popen', popen)
    monkeypatch.setattr(connector.psutil, 'Process', Mock(return_value=process))
    monkeypatch.setattr(connector, 'resolve_cloudflared_bin', Mock(return_value=CF_BIN))
    return child, popen


def test_new_tunnel_uses_keepalives_without_compression(tmp_path, tunnel_launch):
    child, popen = tunnel_launch
    assert connector.ensure_tunnel('quant', 18765, 'server', 8770) == child.pid

    command = popen.call_args.args[0]
    options = dict(command[index + 1].split('=', 1) for index, arg in enumerate(command) if arg == '-o')
    assert options['Compression'] == 'no'
    assert options['TCPKeepAlive'] == 'yes'
    assert options['ServerAliveInterval'] == '10'
    assert options['ServerAliveCountMax'] == '6'
    assert json.loads((tmp_path / 'tunnel.json').read_text(encoding='utf-8'))['transport_mode'] == 'ssh'


@pytest.mark.parametrize('name', ['cloudflared', 'CLOUDFLARED.EXE'])
def test_owned_cloudflared_tunnel_checks_process_identity(saved_tunnel, name):
    process = connector.psutil.Process.return_value
    record = dict(pid=process.pid, created_at=100.0, transport_mode='cloudflared', cf_host=CF_HOST)
    args = [CF_BIN, 'access', 'tcp', '--hostname', CF_HOST, '--url', '127.0.0.1:18765']
    process.name.return_value = name
    process.cmdline.return_value = args

    assert connector.owned_tunnel(record, 'quant', 18765) is process
    assert connector.owned_tunnel(dict(record, created_at=100.2), 'quant', 18765) is None
    assert connector.owned_tunnel(dict(record, cf_host='other.test'), 'quant', 18765) is None
    assert connector.owned_tunnel(record, 'quant', 18766) is None
    process.cmdline.return_value = [arg for arg in args if arg != 'access']
    assert connector.owned_tunnel(record, 'quant', 18765) is None
    process.cmdline.return_value = args
    process.name.return_value = 'ssh.exe'
    assert connector.owned_tunnel(record, 'quant', 18765) is None


def test_new_cloudflared_tunnel_writes_command_and_record(tmp_path, tunnel_launch):
    child, popen = tunnel_launch

    assert connector._ensure_tunnel('quant', 18765, 'server', 8770,
                                    transport='cloudflared', cf_host=CF_HOST) == child.pid

    assert popen.call_args.args[0] == [CF_BIN, 'access', 'tcp', '--hostname', CF_HOST,
                                      '--url', '127.0.0.1:18765']
    assert popen.call_args.kwargs['stdout'].name == str(tmp_path / 'tunnel.log')
    assert popen.call_args.kwargs['stderr'] is popen.call_args.kwargs['stdout']
    connector._listener_owned_by.assert_called_once_with(18765, child.pid)
    assert json.loads((tmp_path / 'tunnel.json').read_text(encoding='utf-8')) == dict(
        pid=child.pid, created_at=100.0, alias='quant', port=18765, remote_port=8770,
        server_id='server', transport_mode='cloudflared', cf_host=CF_HOST)


def test_cloudflared_launch_rejects_an_unrelated_new_listener(tunnel_launch):
    connector._listener_owned_by.return_value = False

    with pytest.raises(RuntimeError, match='监听进程与已记录cloudflared隧道不一致'):
        connector._ensure_tunnel('quant', 18765, 'server', 8770,
                                 transport='cloudflared', cf_host=CF_HOST)


def test_connect_reuses_healthy_owned_tunnel(saved_tunnel, quant_http, monkeypatch, capsys):
    quant_http.side_effect = None
    quant_http.return_value = httpx.Response(200)
    remote_identity = Mock(side_effect=AssertionError('Unexpected SSH identity check'))
    monkeypatch.setattr(connector, 'remote_identity', remote_identity)

    assert connector.connect() == dict(saved_tunnel, transport_mode='ssh')
    assert json.loads((connector.STATE / 'connection.json').read_text(encoding='utf-8')) == dict(
        saved_tunnel, transport_mode='ssh')

    remote_identity.assert_not_called()
    connector.ensure_supervisor.assert_called_once_with()
    quant_http.assert_called_once()
    request = quant_http.call_args.args[0]
    assert request.method == 'GET'
    assert str(request.url) == saved_tunnel['url'] + '/health/live'
    assert 'Authorization' not in request.headers
    assert request.extensions['timeout']['read'] == 8
    assert 'quant已连接（复用隧道）：本机18765 → 服务器8770，隧道PID1234' in capsys.readouterr().out


@pytest.mark.parametrize('health_failure', ['http_503', 'read_timeout'])
def test_connect_falls_back_when_tunnel_health_fails(saved_tunnel, quant_http, monkeypatch, health_failure):
    identity = dict(server_id=saved_tunnel['server_id'], remote_port=8770, token='FRESH_TEST_TOKEN')
    remote_identity = Mock(return_value=identity)
    monkeypatch.setattr(connector, 'remote_identity', remote_identity)
    health = httpx.Response(503) if health_failure == 'http_503' else httpx.ReadTimeout('health probe timed out')
    snapshot = httpx.Response(200, json=dict(server_id=identity['server_id'], runtime_state='READY'))
    quant_http.side_effect = [health, snapshot]

    assert connector.connect() == dict(saved_tunnel, transport_mode='ssh')

    remote_identity.assert_called_once_with('quant')
    health_request, snapshot_request = [call.args[0] for call in quant_http.call_args_list]
    assert health_request.url.path == '/health/live'
    assert 'Authorization' not in health_request.headers
    assert snapshot_request.url.path == '/v1/snapshot'
    assert snapshot_request.headers['Authorization'] == 'Bearer FRESH_TEST_TOKEN'
    assert snapshot_request.extensions['timeout']['read'] == 20
    assert (connector.STATE / 'api_token').read_text(encoding='utf-8') == identity['token']


@pytest.mark.parametrize('listeners', ['wrong_pid', 'mixed_pids', 'wildcard', 'missing'])
def test_connect_rejects_unverified_listener_with_saved_state(saved_tunnel, quant_http, monkeypatch, listeners):
    identity = dict(server_id=saved_tunnel['server_id'], remote_port=8770, token='FRESH_TEST_TOKEN')
    remote_identity = Mock(return_value=identity)
    monkeypatch.setattr(connector, 'remote_identity', remote_identity)
    owned_listener = connector.psutil.net_connections.return_value[0]
    unknown_listener = SimpleNamespace(status='LISTEN', pid=9999, laddr=owned_listener.laddr)
    wildcard_listener = SimpleNamespace(status='LISTEN', pid=owned_listener.pid,
                                        laddr=SimpleNamespace(ip='0.0.0.0', port=18765))
    connector.psutil.net_connections.return_value = {
        'wrong_pid': [unknown_listener],
        'mixed_pids': [owned_listener, unknown_listener],
        'wildcard': [wildcard_listener],
        'missing': [],
    }[listeners]

    with pytest.raises(RuntimeError, match='监听进程与已记录SSH隧道不一致'):
        connector.connect()

    remote_identity.assert_called_once_with('quant')
    quant_http.assert_not_called()
    connector.ensure_supervisor.assert_not_called()
    assert (connector.STATE / 'api_token').read_text(encoding='utf-8') == 'SAVED_TEST_TOKEN'


def test_connect_cloudflared_bootstraps_identity_and_verifies_snapshot(tmp_path, tunnel_launch, quant_http,
                                                                     monkeypatch):
    identity = dict(token='FRESH_TEST_TOKEN', server_id='server', remote_port=8770)
    monkeypatch.setattr(connector, 'remote_identity', Mock(return_value=identity))
    monkeypatch.setattr(connector, 'secure_directory', Mock())
    monkeypatch.setattr(connector, 'ensure_supervisor', Mock())
    quant_http.side_effect = None
    quant_http.return_value = httpx.Response(200, json=dict(server_id='server', runtime_state='READY'))

    profile = connector.connect(transport='cloudflared', cf_host=CF_HOST)

    connector.remote_identity.assert_called_once_with('quant')
    assert profile['transport_mode'] == 'cloudflared'
    assert profile['cf_host'] == CF_HOST
    assert profile['transport'] == 'websocket'
    assert (tmp_path / 'api_token').read_text(encoding='utf-8') == identity['token']
    assert json.loads((tmp_path / 'connection.json').read_text(encoding='utf-8')) == profile
    quant_http.assert_called_once()
    request = quant_http.call_args.args[0]
    assert str(request.url) == profile['url'] + '/v1/snapshot'
    assert request.headers['Authorization'] == 'Bearer FRESH_TEST_TOKEN'
    connector.ensure_supervisor.assert_called_once_with()


@pytest.mark.parametrize('matching_server', [True, False])
def test_connect_cloudflared_reuse_verifies_saved_identity(saved_tunnel, quant_http, monkeypatch,
                                                          matching_server):
    profile = dict(saved_tunnel, transport_mode='cloudflared', cf_host=CF_HOST)
    (connector.STATE / 'connection.json').write_text(json.dumps(profile), encoding='utf-8')
    path = connector.STATE / 'tunnel.json'
    record = json.loads(path.read_text(encoding='utf-8'))
    path.write_text(json.dumps(dict(record, transport_mode='cloudflared', cf_host=CF_HOST)), encoding='utf-8')
    process = connector.psutil.Process.return_value
    process.name.return_value = 'cloudflared.exe'
    process.cmdline.return_value = [CF_BIN, 'access', 'tcp', '--hostname', CF_HOST, '--url', '127.0.0.1:18765']
    monkeypatch.setattr(connector, 'resolve_cloudflared_bin', Mock(return_value=CF_BIN))
    monkeypatch.setattr(connector, 'remote_identity', Mock(side_effect=AssertionError('Unexpected SSH')))
    monkeypatch.setattr(connector, '_ensure_tunnel', Mock(side_effect=AssertionError('Unexpected tunnel launch')))
    quant_http.side_effect = None
    quant_http.return_value = httpx.Response(200, json=dict(server_id='server' if matching_server else 'other'))

    if matching_server:
        assert connector.connect() == profile
        connector.ensure_supervisor.assert_called_once_with()
    else:
        with pytest.raises(RuntimeError, match='服务器身份不一致'):
            connector.connect()
        connector.ensure_supervisor.assert_not_called()
    quant_http.assert_called_once()
    request = quant_http.call_args.args[0]
    assert request.url.path == '/v1/snapshot'
    assert request.headers['Authorization'] == 'Bearer SAVED_TEST_TOKEN'


@pytest.mark.parametrize(('previous_mode', 'transport', 'explicit_host', 'env_host', 'binary',
                          'expected_mode', 'expected_host'), [
    ('cloudflared', 'cloudflared', 'cli.test', 'env.test', CF_BIN, 'cloudflared', 'cli.test'),
    ('ssh', 'auto', None, 'env.test', CF_BIN, 'cloudflared', 'env.test'),
    ('ssh', 'auto', None, None, CF_BIN, 'cloudflared', CF_HOST),
    ('cloudflared', 'auto', None, None, None, 'ssh', CF_HOST),
    ('cloudflared', 'ssh', None, None, CF_BIN, 'ssh', CF_HOST),
])
def test_connect_replaces_mismatched_transport_and_resolves_host(saved_tunnel, quant_http, monkeypatch,
                                                                previous_mode, transport, explicit_host, env_host,
                                                                binary, expected_mode, expected_host):
    profile = dict(saved_tunnel, transport_mode=previous_mode, cf_host=CF_HOST)
    (connector.STATE / 'connection.json').write_text(json.dumps(profile), encoding='utf-8')
    previous = connector.psutil.Process.return_value
    if previous_mode == 'cloudflared':
        path = connector.STATE / 'tunnel.json'
        record = json.loads(path.read_text(encoding='utf-8'))
        path.write_text(json.dumps(dict(record, transport_mode=previous_mode, cf_host=CF_HOST)), encoding='utf-8')
        previous.name.return_value = 'cloudflared.exe'
        previous.cmdline.return_value = [CF_BIN, 'access', 'tcp', '--hostname', CF_HOST,
                                         '--url', '127.0.0.1:18765']
    if env_host:
        monkeypatch.setenv('QUANT_CF_HOST', env_host)
    monkeypatch.setattr(connector, 'resolve_cloudflared_bin', Mock(return_value=binary))
    remote_identity = Mock(return_value=dict(server_id='server', remote_port=8770, token='FRESH_TEST_TOKEN'))
    monkeypatch.setattr(connector, 'remote_identity', remote_identity)
    monkeypatch.setattr(connector, 'listening', Mock(side_effect=[False, True]))
    child = Mock(pid=4321)
    child.poll.return_value = None
    monkeypatch.setattr(connector.subprocess, 'Popen', Mock(return_value=child))
    monkeypatch.setattr(connector, '_listener_owned_by', Mock(return_value=True))
    quant_http.side_effect = None
    quant_http.return_value = httpx.Response(200, json=dict(server_id='server', runtime_state='READY'))

    assert connector.connect(transport=transport, cf_host=explicit_host) == dict(
        profile, transport_mode=expected_mode, cf_host=expected_host)

    previous.terminate.assert_called_once_with()
    record = json.loads((connector.STATE / 'tunnel.json').read_text(encoding='utf-8'))
    assert record['transport_mode'] == expected_mode
    assert record['cf_host'] == expected_host
    quant_http.assert_called_once()
    request = quant_http.call_args.args[0]
    assert request.url.path == '/v1/snapshot'
    if expected_mode == 'cloudflared':
        remote_identity.assert_not_called()
        assert request.headers['Authorization'] == 'Bearer SAVED_TEST_TOKEN'
    else:
        remote_identity.assert_called_once_with('quant')
        assert request.headers['Authorization'] == 'Bearer FRESH_TEST_TOKEN'


@pytest.mark.parametrize(('cf_host', 'error'), [(None, '--cf-host'), (CF_HOST, '找不到cloudflared')])
def test_explicit_cloudflared_requires_host_and_binary(saved_tunnel, quant_http, monkeypatch, cf_host, error):
    monkeypatch.setattr(connector, 'resolve_cloudflared_bin', Mock(return_value=None))
    monkeypatch.setattr(connector, 'remote_identity', Mock(side_effect=AssertionError('Unexpected SSH')))

    with pytest.raises(RuntimeError, match=error):
        connector.connect(transport='cloudflared', cf_host=cf_host)
    quant_http.assert_not_called()


def test_quant_entry_passes_cloudflared_options(monkeypatch):
    connect = Mock()
    monkeypatch.setattr(connector, 'connect', connect)
    monkeypatch.setattr(sys, 'argv', ['run_quant_gui.py', '--connect-only', '--transport', 'cloudflared',
                                     '--cf-host', CF_HOST])

    assert connector.main() == 0
    connect.assert_called_once_with('quant', 18765, transport='cloudflared', cf_host=CF_HOST)


@pytest.mark.parametrize('argument',['--url=http://other.test','--data-root=elsewhere','--client-root=elsewhere'])
def test_quant_entry_rejects_backend_overrides_before_connect(argument,monkeypatch):
    def forbidden(*args,**kwargs):raise AssertionError('Connected before validating overrides')
    monkeypatch.setattr(connector,'connect',forbidden)
    monkeypatch.setattr(sys,'argv',['run_quant_gui.py',argument])
    with pytest.raises(SystemExit) as error:connector.main()
    assert error.value.code==2
