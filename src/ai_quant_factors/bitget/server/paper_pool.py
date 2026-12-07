"""Supervise independent PAPER cores; API/client restarts do not own their lifetime."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Event
import time

from .paper_accounts import AccountRegistry
from .processes import prepare_root, private_free_env, secret_file


class ExistingCore:
    """An account core that survived a supervisor restart."""
    def __init__(self, process):
        self.process = process
        self.pid = process.pid

    def poll(self):
        import psutil
        try:
            return None if self.process.is_running() and self.process.status() != psutil.STATUS_ZOMBIE else 0
        except psutil.NoSuchProcess:
            return 0

    def terminate(self):
        import psutil
        try:
            self.process.terminate()
        except psutil.NoSuchProcess:
            pass

    def kill(self):
        import psutil
        try:
            self.process.kill()
        except psutil.NoSuchProcess:
            pass

    def wait(self, timeout=None):
        import psutil
        try:
            return self.process.wait(timeout=timeout)
        except psutil.TimeoutExpired:
            raise subprocess.TimeoutExpired('paper-core', timeout) from None


class PaperPool:
    def __init__(self, root, *, offline=False, start=None):
        self.root = Path(root).resolve()
        self.registry = AccountRegistry(self.root)
        self.offline = offline
        self.start = start or subprocess.Popen
        self.children = {}
        self.restart_after = {}

    def adopt(self, row):
        import psutil
        root = self.registry.account_root(row['id'])
        try:
            state = json.loads((root / 'pool_status.json').read_text(encoding='utf-8'))
            process = psutil.Process(state['pid'])
            command = process.cmdline()
            def value(key):
                return command[command.index(key) + 1]
            if (value('-m') != 'ai_quant_factors.bitget.server.processes' or value('--role') != 'core'
                    or Path(value('--data-root')).resolve() != root or int(value('--core-port')) != row['port']):
                return None
            adopted = ExistingCore(process)
            return adopted if adopted.poll() is None else None
        except (OSError, ValueError, KeyError, IndexError, psutil.Error):
            return None

    def launch(self, row):
        root = self.registry.account_root(row['id'])
        prepare_root(root)
        secret_file(root, 'core_token')
        # Only public candles are shared. Ledgers, orders, strategy state,
        # recovery/control records, fees and logs remain below the account root.
        archive = self.root / 'archive'
        link = root / 'archive'
        if archive.is_dir() and not link.exists():
            link.symlink_to(archive, target_is_directory=True)
        log = (root / 'core.log').open('a', encoding='utf-8')
        command = [sys.executable, '-m', 'ai_quant_factors.bitget.server.processes', '--role', 'core',
            '--data-root', str(root), '--core-port', str(row['port']), '--balance', str(row['initial_balance'])]
        if self.offline:
            command.append('--offline')
        elif (archive / 'public_candles.sqlite').is_file():
            command += ['--archive', str(archive / 'public_candles.sqlite')]
        try:
            child = self.start(command, cwd=root, env=private_free_env(), stdin=subprocess.DEVNULL,
                stdout=log, stderr=log, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        finally:
            log.close()
        self.children[row['id']] = child
        self.status(row['id'], 'starting', child.pid)

    def status(self, account_id, status, pid=0):
        root = self.registry.account_root(account_id)
        if not root.is_dir():
            return
        path = root / 'pool_status.json'
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(dict(status=status, pid=pid, observed_at=time.time())), encoding='utf-8')
        temp.replace(path)

    def tick(self):
        for row in self.registry.list():
            account_id = row['id']
            if account_id == 'SIM':
                continue
            child = self.children.get(account_id)
            if child is None:
                child = self.adopt(row)
                if child is not None:
                    self.children[account_id] = child
            if child and child.poll() is None:
                self.status(account_id, 'running', child.pid)
                continue
            if child:
                self.status(account_id, 'restarting')
                self.children.pop(account_id)
                self.restart_after[account_id] = time.monotonic() + 5
            if time.monotonic() < self.restart_after.get(account_id, 0):
                continue
            try:
                self.launch(row)
            except OSError:
                self.status(account_id, 'start_failed')
                self.restart_after[account_id] = time.monotonic() + 5

    def close(self):
        for account_id, child in self.children.items():
            if child.poll() is None:
                if os.name == 'nt':
                    # Ask the account's own core to sync and shut down; never
                    # send a shutdown to another account or the primary core.
                    import httpx
                    row = self.registry.get(account_id)
                    root = self.registry.account_root(account_id)
                    token = (root / 'core_token').read_text(encoding='utf-8').strip()
                    try:
                        with httpx.Client(trust_env=False, timeout=2) as client:
                            client.post(f"http://127.0.0.1:{row['port']}/internal/shutdown",
                                        headers={'Authorization': 'Bearer ' + token})
                    except httpx.HTTPError:
                        pass
                else:
                    child.terminate()
        for account_id, child in self.children.items():
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
            self.status(account_id, 'stopped')
        self.children.clear()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', type=Path, required=True)
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    stop = Event()
    for kind in (signal.SIGTERM, signal.SIGINT):
        signal.signal(kind, lambda *_: stop.set())
    pool = PaperPool(args.data_root, offline=args.offline)
    from ..file_lock import exclusive_file_lock
    with exclusive_file_lock(pool.root / 'paper_pool.lock'):
        try:
            while not stop.is_set():
                pool.tick()
                stop.wait(.5)
        finally:
            pool.close()


if __name__ == '__main__':
    main()
