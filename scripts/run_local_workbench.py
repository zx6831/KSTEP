"""Open the current desktop and backend sources in an isolated local PAPER workbench."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / 'outputs' / 'local-workbench'
sys.path.insert(0, str(ROOT / 'src'))


def loopback_ports():
    with socket.socket() as api, socket.socket() as core:
        api.bind(('127.0.0.1', 0))
        core.bind(('127.0.0.1', 0))
        return api.getsockname()[1], core.getsockname()[1]


def wait_for_snapshot(url, server_root, backend):
    import httpx

    token_file = server_root / 'api_token'
    deadline = time.monotonic() + 55
    with httpx.Client(timeout=1, trust_env=False) as client:
        while backend.poll() is None and time.monotonic() < deadline:
            if token_file.is_file():
                token = token_file.read_text(encoding='utf-8').strip()
                try:
                    response = client.get(url + '/v1/snapshot',
                                          headers={'Authorization': 'Bearer ' + token})
                    if response.is_success:
                        snapshot = response.json()
                        source = snapshot.get('market_source')
                        if source and source != 'SYNTHETIC_OFFLINE':
                            raise RuntimeError('本地测试后台未使用合成行情')
                        if source == 'SYNTHETIC_OFFLINE' and snapshot.get('market_fresh'):
                            return
                except (httpx.RequestError, ValueError):
                    pass
            time.sleep(.2)
    raise RuntimeError(f'本地后台启动超时或已经退出。请查看 {server_root / "supervisor.log"}')


def stop_backend(backend, server_root):
    if backend.poll() is not None:
        return
    request = server_root / 'supervisor_stop.request'
    pending = request.with_suffix('.tmp')
    pending.write_text(str(backend.pid), encoding='utf-8')
    pending.replace(request)
    try:
        backend.wait(timeout=50)
    except subprocess.TimeoutExpired:
        import psutil

        with backend:
            try:
                parent = psutil.Process(backend.pid)
                children = parent.children(recursive=True)
                parent.kill()
            except psutil.NoSuchProcess:
                return
            for child in reversed(children):
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    continue
            psutil.wait_procs(children, timeout=5)


@contextmanager
def launch_backend(command, server_root, env, log):
    options = dict(cwd=ROOT, env=env, stdout=log, stderr=log)
    if sys.platform != 'win32':
        backend = subprocess.Popen(command, stdin=subprocess.DEVNULL, **options)
        try:
            yield backend
        finally:
            stop_backend(backend, server_root)
        return

    import win32api
    import win32con
    import win32job

    job = win32job.CreateJobObject(None, '')
    try:
        info_class = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(job, info_class)
        limits['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, info_class, limits)
        command = [*command[:2], '--wait-for-launcher', *command[2:]]
        backend = subprocess.Popen(command, stdin=subprocess.PIPE, **options,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            # Keep the supervisor from spawning any workers before job assignment.
            with backend.stdin:
                access = win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE
                process = win32api.OpenProcess(access, False, backend.pid)
                try:
                    win32job.AssignProcessToJobObject(job, process)
                finally:
                    process.Close()
                backend.stdin.write(b'1')
        except BaseException:
            backend.kill()
            backend.wait()
            raise
        try:
            yield backend
        finally:
            stop_backend(backend, server_root)
    finally:
        job.Close()


@contextmanager
def frontend_gateway(store, upstream_port, workspace, env):
    if store is None:
        yield f'http://127.0.0.1:{upstream_port}'
        return
    log_path = workspace / 'frontend-gateway.log'
    command = ['node', str(ROOT / 'frontend/workbench-release/gateway.mjs'), str(store), '0', str(upstream_port)]
    with log_path.open('wb') as log:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=log,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and process.poll() is None:
                first, newline, _ = log_path.read_bytes().partition(b'\n')
                address = first.rstrip(b'\r')
                if newline and re.fullmatch(rb'http://127\.0\.0\.1:[0-9]{1,5}', address):
                    yield address.decode('ascii')
                    return
                time.sleep(.05)
            raise RuntimeError(f'本地前端入口启动失败。请查看 {log_path}')
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=8)


@contextmanager
def running_workbench(workspace, frontend_store=None):
    from ai_quant_factors.bitget.server.processes import private_free_env

    server_root = workspace / 'server'
    server_root.mkdir(parents=True, exist_ok=True)
    if (server_root / 'secret_manager_readonly.json').exists():
        raise RuntimeError(f'本地测试目录存在实盘凭据配置，请移出该文件后重试。目录：{server_root}')
    (server_root / 'supervisor_stop.request').unlink(missing_ok=True)

    port, core_port = loopback_ports()
    upstream_url = f'http://127.0.0.1:{port}'
    env = private_free_env()
    server = [sys.executable, str(ROOT / 'scripts/run_paper_server.py'), '--offline',
              '--data-root', str(server_root), '--port', str(port), '--core-port', str(core_port)]
    with (server_root / 'supervisor.log').open('a', encoding='utf-8') as log:
        with launch_backend(server, server_root, env, log) as backend:
            wait_for_snapshot(upstream_url, server_root, backend)
            with frontend_gateway(frontend_store, port, workspace, env) as url:
                if frontend_store is not None:
                    wait_for_snapshot(url, server_root, backend)
                yield url, server_root, env


def local_viewer_env(env):
    if sys.platform != 'win32':
        return env
    env = env.copy()
    env.setdefault('QSG_RHI_BACKEND', 'd3d11')
    flags = env.get('QTWEBENGINE_CHROMIUM_FLAGS', '')
    flags = re.sub(r'(?<!\S)--single-process(?=\s|$)', '', flags)
    if flags.strip():
        env['QTWEBENGINE_CHROMIUM_FLAGS'] = flags.strip()
    else:
        env.pop('QTWEBENGINE_CHROMIUM_FLAGS', None)
    from ai_quant_factors.bitget.qt_env import ensure_overlay_scrollbars_flag
    ensure_overlay_scrollbars_flag(env)
    return env


def run(workspace, smoke_report, frontend_store=None):
    with running_workbench(workspace, frontend_store) as (url, server_root, env):
        env = local_viewer_env(env)
        gui = [sys.executable, str(ROOT / 'scripts/run_paper_remote_gui.py'), '--local-test',
               '--url', url, '--no-start-server', '--data-root', str(server_root),
               '--client-root', str(workspace / 'client')]
        if smoke_report is not None:
            gui.extend(('--smoke-report', str(smoke_report)))
        print(f'本地测试工作台 {url}\n测试数据 {workspace}', flush=True)
        return subprocess.run(gui, cwd=ROOT, env=env).returncode


def main():
    from ai_quant_factors.bitget.file_lock import exclusive_file_lock

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--smoke-report', type=Path, help='用全新测试目录检查启动，输出 JSON 后退出')
    parser.add_argument('--frontend-store', type=Path, help='从独立的本地前端版本目录打开工作台')
    args = parser.parse_args()
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    report = args.smoke_report.resolve() if args.smoke_report else None
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix='smoke-', dir=WORKSPACE)) if report else WORKSPACE
    try:
        with exclusive_file_lock(workspace / 'launcher.lock'):
            return run(workspace, report, args.frontend_store.resolve() if args.frontend_store else None)
    except RuntimeError as exc:
        if str(exc) == '另一进程正在更新 K 线归档或缓存':
            print('本地测试工作台已经打开。', file=sys.stderr)
        else:
            print(exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
