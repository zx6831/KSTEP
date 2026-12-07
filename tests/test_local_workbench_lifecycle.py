"""Exercise local PAPER process cleanup after an abrupt launcher exit."""
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil
import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop launcher")
def test_terminating_local_launcher_releases_paper_workers(tmp_path):
    command = (
        "import sys, time; from pathlib import Path; "
        "from run_local_workbench import running_workbench; "
        "workspace = Path(sys.argv[1]);\n"
        "with running_workbench(workspace):\n"
        "    (workspace / 'ready').touch()\n"
        "    time.sleep(120)\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT / "scripts")}
    workers = []
    with (tmp_path / "launcher.log").open("wb") as log:
        launcher = subprocess.Popen(
            [sys.executable, "-c", command, str(tmp_path)], cwd=ROOT,
            env=env, stdout=log, stderr=log,
        )
        try:
            process = psutil.Process(launcher.pid)
            deadline = time.monotonic() + 60
            while not (tmp_path / "ready").exists():
                assert launcher.poll() is None, (tmp_path / "launcher.log").read_text(encoding="utf-8")
                assert time.monotonic() < deadline, "Local PAPER snapshot did not become ready"
                time.sleep(.1)
            workers = [p for p in process.children(recursive=True) if p.name() == "python.exe"]
            assert workers, "Local PAPER backend did not start"

            launcher.kill()
            launcher.wait(timeout=5)
            _, remaining = psutil.wait_procs(workers, timeout=5)
            assert not remaining, f"Local PAPER workers survived: {[p.pid for p in remaining]}"
        finally:
            if launcher.poll() is None:
                workers = process.children(recursive=True)
                launcher.kill()
                launcher.wait(timeout=5)
            for worker in workers:
                try:
                    worker.kill()
                except psutil.NoSuchProcess:
                    pass
            psutil.wait_procs(workers, timeout=5)
