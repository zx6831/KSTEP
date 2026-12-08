"""Keep the verified local quant tunnel alive independently of the GUI."""
import json
import os
from pathlib import Path
import shlex
import sys
import time

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]


def _tunnel_record(path):
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


class Supervisor:
    MAX_FAILURES = 5

    def __init__(self, connector, *, health=None, remote_health=None):
        self.connector = connector
        self.health = health or self.local_health
        self.remote_health = remote_health or self.server_health
        self.failures = 0

    def local_health(self, profile):
        started = time.monotonic()
        try:
            with httpx.Client(trust_env=False, timeout=10) as client:
                response = client.get(profile['url'] + '/health/live')
                ok = response.status_code == 200
                if not ok:
                    self.last_reason = f'http_{response.status_code}'
                return ok
        except httpx.HTTPError as exc:
            self.last_reason = f'{type(exc).__name__}({(time.monotonic()-started)*1000:.0f}ms)'
            return False

    def server_health(self, profile):
        # A short unauthenticated probe distinguishes a dead remote API from
        # a stalled local forward. No credential is read or sent by this helper.
        port = profile['remote_port']
        code = ("import urllib.request;"
                "opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));"
                f"r=opener.open('http://127.0.0.1:{port}/health/live',timeout=6);"
                "assert r.status==200")
        target_args = (self.connector.ssh_target_args(profile['ssh_alias'], **self.connector.ssh_options_from_profile(profile))
                       if hasattr(self.connector, 'ssh_target_args') else [profile['ssh_alias']])
        result = self.connector.ssh([*target_args, 'python3 -c ' + shlex.quote(code)])
        return result.returncode == 0

    def step(self):
        state = self.connector.STATE
        profile_path = state / 'connection.json'
        profile_text = profile_path.read_text(encoding='utf-8')
        profile = json.loads(profile_text)
        port, remote = profile['local_port'], profile['remote_port']
        if (profile.get('backend') != 'quant' or type(port) is not int or type(remote) is not int
                or not 1024 <= port <= 65535 or not 1024 <= remote <= 65535
                or profile.get('url') != f'http://127.0.0.1:{port}'):
            raise ValueError('Unverified tunnel profile')
        alias, identity = profile['ssh_alias'], profile['server_id']
        transport = profile.get('transport_mode', 'ssh')
        cf_host = profile.get('cf_host')
        if transport not in {'ssh', 'cloudflared'} or (transport == 'cloudflared' and not cf_host):
            raise ValueError('Unverified tunnel transport')
        ssh_opts = (self.connector.ssh_options_from_profile(profile)
                    if hasattr(self.connector, 'ssh_options_from_profile') else {})
        transport_options = {'transport': transport, 'cf_host': cf_host} if cf_host else {}
        if ssh_opts:
            transport_options['ssh_options'] = ssh_opts

        record_path = state / 'tunnel.json'
        record = _tunnel_record(record_path)
        process = self.connector.owned_tunnel(record, alias, port, remote)
        record_ssh_opts = (self.connector.ssh_options_from_profile(record)
                           if hasattr(self.connector, 'ssh_options_from_profile') else {})
        matching = (process is not None and record.get('transport_mode', 'ssh') == transport
                    and record.get('cf_host') == cf_host and record.get('server_id', identity) == identity
                    and record.get('remote_port', remote) == remote and record_ssh_opts == ssh_opts)
        if matching:
            if self.health(profile):
                self.failures = 0
                return 'connected'
            self.failures += 1
            if self.failures < self.MAX_FAILURES or (transport == 'ssh' and not self.remote_health(profile)):
                return 'waiting'

        # A launcher may have switched transports while the health probe was running.
        with self.connector.tunnel_lock():
            if (profile_path.read_text(encoding='utf-8') != profile_text
                    or _tunnel_record(record_path) != record):
                self.failures = 0
                return 'waiting'
            if matching:
                current = self.connector.owned_tunnel(record, alias, port, remote)
                if current is not None:
                    current.terminate()
                    current.wait(timeout=5)
            self.connector._ensure_tunnel(alias, port, identity, remote, **transport_options)
        self.failures = 0
        return 'recreated'


def main():
    import run_quant_gui as connector
    sys.path.insert(0, str(ROOT / 'src'))
    from ai_quant_factors.bitget.file_lock import exclusive_file_lock

    state = connector.STATE
    with exclusive_file_lock(state / 'tunnel-supervisor.lock'):
        process = psutil.Process(os.getpid())
        path = state / 'tunnel-supervisor.json'
        path.write_text(json.dumps({'pid': process.pid, 'created_at': process.create_time()}), encoding='utf-8')
        monitor = Supervisor(connector)
        previous = None
        while True:
            monitor.last_reason = ''
            try:
                status = monitor.step()
            except Exception as exc:
                status = 'waiting:' + type(exc).__name__
            if status != previous or (status == 'waiting' and monitor.failures):
                detail = f' failures={monitor.failures}' if status == 'waiting' else ''
                reason = f' reason={monitor.last_reason}' if getattr(monitor, 'last_reason', '') and status != 'connected' else ''
                print(time.strftime('%Y-%m-%d %H:%M:%S') + ' tunnel ' + status + detail + reason, flush=True)
            previous = status
            time.sleep(8)


if __name__ == '__main__':
    try:
        main()
    except RuntimeError:
        # Another launcher may have started the same supervisor concurrently.
        pass
