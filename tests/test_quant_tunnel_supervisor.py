import importlib.util
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def supervisor(tmp_path, monkeypatch, *, owned, local_ok=True, remote_ok=True, cloudflared=False):
    path = Path(__file__).resolve().parents[1] / 'scripts/run_quant_tunnel.py'
    spec = importlib.util.spec_from_file_location('tunnel_supervisor_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    profile = dict(backend='quant', ssh_alias='quant', local_port=18765, remote_port=8767,
                   server_id='server', url='http://127.0.0.1:18765')
    record = {}
    if cloudflared:
        record = dict(transport_mode='cloudflared', cf_host='wb-tcp.206831.xyz')
        profile.update(record)
    (tmp_path/'connection.json').write_text(json.dumps(profile), encoding='utf-8')
    (tmp_path/'tunnel.json').write_text(json.dumps(record), encoding='utf-8')
    calls = []
    connector = SimpleNamespace(STATE=tmp_path, owned_tunnel=lambda *a: owned,
                                ensure_tunnel=lambda *a: calls.append(a),
                                _ensure_tunnel=lambda *a: calls.append(a), tunnel_lock=nullcontext)
    return module.Supervisor(connector, health=lambda _: local_ok,
                             remote_health=lambda _: remote_ok), calls


def test_dead_owned_tunnel_is_recreated(tmp_path, monkeypatch):
    monitor, calls = supervisor(tmp_path, monkeypatch, owned=None)
    monitor.step()
    assert calls == [('quant', 18765, 'server', 8767)]


@pytest.mark.parametrize('remote_ok', [False, True])
def test_only_restart_stalled_owned_tunnel_when_remote_service_is_healthy(tmp_path, monkeypatch, remote_ok):
    actions = []
    process = SimpleNamespace(terminate=lambda: actions.append('terminate'),
                              wait=lambda **kw: actions.append('wait'))
    monitor, calls = supervisor(tmp_path, monkeypatch, owned=process,
                                local_ok=False, remote_ok=remote_ok)
    for _ in range(4):
        assert monitor.step() == 'waiting'
        assert not actions and not calls
    assert monitor.step() == ('recreated' if remote_ok else 'waiting')
    assert bool(calls) is remote_ok
    assert actions == (['terminate', 'wait'] if remote_ok else [])


def test_healthy_tunnel_is_kept(tmp_path, monkeypatch):
    monitor, calls = supervisor(tmp_path, monkeypatch, owned=object())
    monitor.step()
    assert not calls


@pytest.mark.parametrize('owned', [False, True])
def test_cloudflared_tunnel_is_recreated_without_ssh(tmp_path, monkeypatch, owned):
    process = Mock() if owned else None
    monitor, _ = supervisor(tmp_path, monkeypatch, owned=process, local_ok=False, cloudflared=True)
    remote_health = Mock(side_effect=AssertionError('Unexpected SSH health probe'))
    monitor.remote_health = remote_health
    monitor.connector._ensure_tunnel = Mock()

    if owned:
        for _ in range(monitor.MAX_FAILURES - 1):
            assert monitor.step() == 'waiting'
        monitor.connector._ensure_tunnel.assert_not_called()
        process.terminate.assert_not_called()
    assert monitor.step() == 'recreated'

    if owned:
        process.terminate.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=5)
    monitor.connector._ensure_tunnel.assert_called_once_with('quant', 18765, 'server', 8767,
                                                            transport='cloudflared', cf_host='wb-tcp.206831.xyz')
    remote_health.assert_not_called()
    assert monitor.failures == 0


def test_supervisor_ignores_stale_health_probe_after_transport_switch(tmp_path, monkeypatch):
    process = Mock()
    monitor, calls = supervisor(tmp_path, monkeypatch, owned=process, local_ok=False)
    monitor.failures = monitor.MAX_FAILURES - 1

    @contextmanager
    def switch_before_recovery():
        profile_path = tmp_path / 'connection.json'
        profile = json.loads(profile_path.read_text(encoding='utf-8'))
        profile.update(transport_mode='cloudflared', cf_host='wb-tcp.206831.xyz')
        profile_path.write_text(json.dumps(profile), encoding='utf-8')
        yield

    monitor.connector.tunnel_lock = switch_before_recovery

    assert monitor.step() == 'waiting'
    process.terminate.assert_not_called()
    assert not calls
    assert monitor.failures == 0
