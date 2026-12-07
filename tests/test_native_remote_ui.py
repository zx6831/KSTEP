"""Original Qt widget acceptance against an isolated HTTP execution host."""
import json
import subprocess
import sys

from test_paper_server import ROOT,RunningServer


def test_original_qt_pages_execute_remote_operations(tmp_path):
    host=RunningServer(tmp_path)
    report=tmp_path/'native-ui.json'
    try:
        child=subprocess.run([sys.executable,str(ROOT/'tests/native_remote_ui_probe.py'),host.url,
            str(tmp_path),str(report)],cwd=ROOT,capture_output=True,text=True,timeout=200,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        result=json.loads(report.read_text(encoding='utf-8')) if report.exists() else {}
        assert child.returncode==0,(result,child.stderr[-5000:])
        for key in ('passed','leverage_probe_started_from_original_cta','leverage_probe_flat_restart',
            'held_position_and_order_leverage_change','native_data_import_view_export_backtest_results',
            'native_optimization_results','native_optimization_cancel_reaps_pool'):
            assert result[key],result
        assert not result['local_execution_created'] and not result['console_errors']
    finally:host.stop()
