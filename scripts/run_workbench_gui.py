"""One workbench: remote hosting when reachable; local research always available."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--ssh-alias',default='quant');parser.add_argument('--port',type=int,default=18765)
    parser.add_argument('--research-offline',action='store_true')
    args,gui_args=parser.parse_known_args()
    if any(a.split('=',1)[0] in {'--url','--data-root','--client-root'} for a in gui_args):parser.error('工作台连接由保存的配置和SSH身份核对决定')
    from run_quant_gui import connect,STATE,ensure_supervisor
    profile={}
    try:profile=json.loads((STATE/'connection.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):pass
    if not args.research_offline:
        try:profile=connect(args.ssh_alias,args.port)
        except Exception as exc:print('远程托管暂不可连接，本地研究仍可打开：'+str(exc),file=sys.stderr)
        if profile.get('backend')=='quant':ensure_supervisor()
    command=[sys.executable,str(ROOT/'scripts/run_paper_remote_gui.py'),'--url',profile.get('url',f'http://127.0.0.1:{args.port}'),
        '--data-root',str(STATE),'--client-root',str(STATE/'client'),'--no-start-server',*gui_args]
    env=dict(os.environ)
    if args.research_offline:env['LOCAL_RESEARCH_OFFLINE']='1'
    return subprocess.run(command,cwd=ROOT,env=env).returncode


if __name__=='__main__':raise SystemExit(main())
