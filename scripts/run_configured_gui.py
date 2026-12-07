"""Honor the explicit, verified quant connection without altering local accounts."""
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
profile=ROOT/'.remote-quant/connection.json'
try:settings=json.loads(profile.read_text(encoding='utf-8'))
except (OSError,ValueError):settings={}
if settings.get('backend')=='quant':
    command=[sys.executable,str(ROOT/'scripts/run_workbench_gui.py'),'--ssh-alias',settings['ssh_alias'],
        '--port',str(settings['local_port']),*sys.argv[1:]]
else:command=[sys.executable,str(ROOT/'scripts/run_workbench_gui.py'),*sys.argv[1:]]
raise SystemExit(subprocess.run(command,cwd=ROOT).returncode)
