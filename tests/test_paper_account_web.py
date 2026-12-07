"""Exercise account creation, selection and book isolation in the actual board."""
import json
import os
import subprocess
import sys

from test_paper_server import ROOT, RunningServer


def test_web_account_creation_selection_and_settings_isolation(tmp_path):
    host = RunningServer(tmp_path)
    report = tmp_path / 'account-web-ui.json'
    env = dict(os.environ)
    env.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu --disable-gpu-compositing '
                   '--disable-background-timer-throttling --disable-renderer-backgrounding '
                   '--disable-backgrounding-occluded-windows')
    env.setdefault('QT_OPENGL', 'software')
    env.setdefault('QT_QUICK_BACKEND', 'software')
    try:
        child = subprocess.run([sys.executable, str(ROOT / 'tests/paper_remote_ui_probe.py'),
            host.url, str(tmp_path), str(report), '--accounts-only'], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=100,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        data = json.loads(report.read_text(encoding='utf-8')) if report.exists() else {}
        assert child.returncode == 0, (data, child.stderr[-2000:])
        assert data['passed'] and data['independent_settings'] and data['switched_accounts']
        assert data['created_initial_balance'] == 100 and data['second_equity'] == 77
    finally:
        host.stop()
