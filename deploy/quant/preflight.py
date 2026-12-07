"""Run as the service user on Linux; all orders use a new offline PAPER book."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

import requests

root=Path(sys.argv[1]).resolve();source=Path(sys.argv[2]).resolve()
assert not root.exists(),'Use a new preflight root'
root.mkdir(parents=True)
env=dict(os.environ,PYTHONPATH=str(source/'src')+os.pathsep+str(source),PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
env.pop('DISPLAY',None)
stream=(root/'supervisor.log').open('w',encoding='utf-8')
args=[sys.executable,'-m','ai_quant_factors.bitget.server.processes','--data-root',str(root/'state'),
    '--port','8875','--core-port','8876','--offline']
process=subprocess.Popen(args,cwd=source,env=env,stdout=stream,stderr=stream)
http=requests.Session();http.trust_env=False
url='http://127.0.0.1:8875';headers={}


def until(function,timeout=30):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:
            result=function()
            if result:return result
        except (requests.RequestException,KeyError,ValueError,OSError):pass
        if process.poll() is not None:raise RuntimeError((root/'supervisor.log').read_text(encoding='utf-8')+(root/'state/core.log').read_text(encoding='utf-8'))
        time.sleep(.1)
    raise RuntimeError('Preflight timed out')


def snapshot():
    response=http.get(url+'/v1/snapshot',headers=headers,timeout=3);response.raise_for_status();return response.json()


def command(action,**values):
    s=snapshot();name=values.pop('strategy_id','linux_probe')
    version=s['registry_version'] if action=='strategy.create' else next(row['version'] for row in s['strategies'] if row['name']==name)
    identity=uuid.uuid4().hex
    body=dict(command_id=identity,server_id=s['server_id'],engine_epoch=s['engine_epoch'],environment='PAPER',account_id='SIM',
        expected_version=version,expires_at=time.time()+40,action=action,strategy_id=name,**values)
    result=http.post(url+'/v1/commands',headers=headers,json=body,timeout=8);result.raise_for_status()
    def terminal():
        r=http.get(url+'/v1/commands/'+identity,headers=headers,timeout=3);r.raise_for_status();r=r.json()
        return r if r['state'] not in {'accepted','running'} else None
    done=until(terminal);assert done['state']=='succeeded',done
    return done


try:
    token=until(lambda:(root/'state/api_token').read_text().strip())
    headers['Authorization']='Bearer '+token
    snap=until(lambda:snapshot() if snapshot()['market_fresh'] else None)
    assert not snap['gui_modules'] and not snap['gui_created'] and snap['environment']=='PAPER'
    duplicate=subprocess.run([*args,'--role','core'],cwd=source,env=env,capture_output=True,text=True,timeout=15)
    assert duplicate.returncode!=0 and ('持锁' in duplicate.stderr+duplicate.stdout or '另一' in duplicate.stderr+duplicate.stdout),duplicate.stderr+duplicate.stdout
    command('strategy.create',class_name='PaperHeartbeatStrategy',parameters=dict(hold_seconds=1,flat_seconds=1,max_round_trips=2))
    command('strategy.init');command('strategy.start')
    final=until(lambda:snapshot() if len(snapshot()['fills'])==4 and not snapshot()['positions'] else None,25)
    command('strategy.stop')
    report=dict(passed=True,uid=os.getuid(),python=sys.version,gui_modules=snap['gui_modules'],duplicate_writer_rejected=True,
        paper_fills=len(final['fills']),round_trips=final['strategies'][0]['variables']['round_trips'],live=False)
    (root/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
finally:
    if process.poll() is None:
        process.terminate()
        try:process.wait(timeout=25)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
    stream.close()
