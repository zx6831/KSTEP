"""Publish versioned workbench files on a private Nginx entry; never restart a core."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / 'outputs/frontend-independent-rollout-20261205'
REMOTE = r'''
import base64,hashlib,importlib.util,json,os,socket,subprocess,time,urllib.error,urllib.request
from pathlib import Path
root=Path('/var/lib/quant-paper');install=Path('/opt/quant-paper');link=install/'stream-current'
store=Path('/opt/quant-frontend');config=Path('/etc/nginx/conf.d/quant-workbench-frontend.conf')
endpoint=root/'frontend_endpoint.json'
def digest(body):return hashlib.sha256(body).hexdigest()
def api(path='/v1/snapshot',port=8767):
 req=urllib.request.Request('http://127.0.0.1:'+str(port)+path,
  headers={'Authorization':'Bearer '+(root/'api_token').read_text().strip()})
 with urllib.request.urlopen(req,timeout=10) as reply:return json.load(reply)
def protected():
 units={u:subprocess.check_output(['systemctl','show',u,'--property=MainPID,ActiveState,ExecMainStartTimestampMonotonic'],text=True).strip()
  for u in ('quant-paper','quant-paper-pool','quant-paper-stream','quant-real-v13','quant-real-v14','quant-real-v13-notify')}
 snapshot=api()
 cores={k:{n:v[n] for n in ('server_id','engine_epoch','core_pid')} for k,v in snapshot['paper_snapshots'].items()}
 return dict(units=units,cores=cores,server_id=snapshot['server_id'],engine_epoch=snapshot['engine_epoch'])
def files():
 release=link.resolve(); assets=release/'src/ai_quant_factors/bitget/web_terminal'
 return {str(p.relative_to(assets)):digest(p.read_bytes()) for p in assets.rglob('*') if p.is_file()}
def backend():
 release=link.resolve()
 names=['src/ai_quant_factors/bitget/server/api.py','src/ai_quant_factors/bitget/server/real_v13.py',
  'src/ai_quant_factors/bitget/server/processes.py','strategies/btcusdt_v13_strict_vnpy_adapter/runtime.py']
 return {n:digest((release/n).read_bytes()) for n in names}
def controller():
 spec=importlib.util.spec_from_file_location('frontend_control',store/'control.py')
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
def get(path='/',port=8770):
 with urllib.request.urlopen('http://127.0.0.1:'+str(port)+path,timeout=8) as r:return r.read(),dict(r.headers)
def check_page(version):
 manifest=controller().verify(store,version)
 for view in ('/','/?view=chart'):
  body,headers=get(view)
  assert digest(body)==manifest['entry'],view
  assert headers.get('Cache-Control')=='no-store'
  assert headers.get('X-Workbench-Frontend-Mode')=='independent'
 for name,sha in manifest['assets'].items():
  body,headers=get('/ui-assets/'+version+'/'+name)
  assert digest(body)==sha,name
  assert 'immutable' in headers.get('Cache-Control',''),name
 assert api(port=8770)['server_id']==api()['server_id']
 return dict(version=version,assets=len(manifest['assets']),backend_identity_preserved=True)
def unchanged(expected):
 assert str(link.resolve())==expected['release'],'Backend release changed'
 assert protected()==expected['protected'],'Protected process identity changed'
 assert files()==expected['assets_sha'],'Backend static files changed'
 assert backend()==expected['backend_sha'],'Backend Python files changed'
 assert digest(Path('/etc/nginx/conf.d/quant-v13-readonly.conf').read_bytes())==expected['readonly_nginx_sha']
'''


def remote(code):
    r = subprocess.run(['ssh','-T','-F',str(Path.home()/'.ssh/config'),'-o','BatchMode=yes',
                        '-o','ConnectTimeout=8','quant','python3 -'], input=REMOTE+'\n'+code,
                       capture_output=True, encoding='utf-8', timeout=130)
    if r.returncode:
        raise RuntimeError(r.stderr[-2600:])
    return json.loads(r.stdout)


def save(folder, name, value):
    (folder/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def prepare(folder):
    captured = remote(r'''
release=link.resolve();assets=release/'src/ai_quant_factors/bitget/web_terminal'
bodies={str(p.relative_to(assets)):base64.b64encode(p.read_bytes()).decode() for p in assets.rglob('*') if p.is_file()}
assert sum(len(body) for body in bodies.values())<30_000_000
print(json.dumps(dict(release=str(release),protected=protected(),assets_sha=files(),backend_sha=backend(),
 readonly_nginx_sha=digest(Path('/etc/nginx/conf.d/quant-v13-readonly.conf').read_bytes()),bodies=bodies)))
''')
    bodies=captured.pop('bodies')
    source=folder/'source';source.mkdir(exist_ok=True)
    for name,body in bodies.items():
        path=source/name
        assert path.resolve().is_relative_to(source.resolve())
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(base64.b64decode(body))
        assert hashlib.sha256(path.read_bytes()).hexdigest()==captured['assets_sha'][name]
    save(folder,'baseline.json',captured)
    command=['node',str(ROOT/'frontend/workbench-release/release.mjs'),'build',str(folder/'store'),str(source)]
    built=subprocess.run(command,capture_output=True,encoding='utf-8',check=True,timeout=30)
    first=json.loads(built.stdout)['version']
    # A second visually identical entry proves independent rollback on live traffic.
    entry=source/'index.html';original=entry.read_bytes()
    try:
        entry.write_bytes(original+b'\n<!-- independent static release verification -->\n')
        built=subprocess.run(command,capture_output=True,encoding='utf-8',check=True,timeout=30)
        second=json.loads(built.stdout)['version']
    finally:
        entry.write_bytes(original)
    save(folder,'versions.json',dict(initial=first,probe=second))
    return dict(prepared=True,initial=first,probe=second,source_release=captured['release'])


def install(folder):
    expected=json.loads((folder/'baseline.json').read_text(encoding='utf-8'))
    versions=json.loads((folder/'versions.json').read_text(encoding='utf-8'))
    payload={}
    for version in versions.values():
        directory=folder/'store/releases'/version
        payload[version]={p.relative_to(directory).as_posix():base64.b64encode(p.read_bytes()).decode()
                          for p in directory.rglob('*') if p.is_file()}
    control=base64.b64encode((ROOT/'deploy/quant/frontend_control.py').read_bytes()).decode()
    nginx=base64.b64encode((ROOT/'deploy/quant/quant-workbench-frontend.nginx.conf').read_bytes()).decode()
    result=remote('expected='+repr(expected)+'\nversions='+repr(versions)+'\npayload='+repr(payload)+
                  '\ncontrol='+repr(control)+'\nnginx='+repr(nginx)+r'''
unchanged(expected)
assert not config.exists(),'Frontend configuration already exists; inspect instead of overwriting'
with socket.socket() as probe:assert probe.connect_ex(('127.0.0.1',8770))!=0,'Frontend port in use'
store.mkdir(mode=0o755,exist_ok=True);store.chmod(0o755)
for version,artifacts in payload.items():
 target=store/'releases'/version
 assert not target.exists(),'Existing release must be inspected'
 for name,data in artifacts.items():
  p=target/name;assert p.resolve().is_relative_to(target.resolve())
  p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(base64.b64decode(data));p.chmod(0o644)
 for p in [target,store/'releases',*filter(Path.is_dir,target.rglob('*'))]:p.chmod(0o755)
(store/'control.py').write_bytes(base64.b64decode(control));(store/'control.py').chmod(0o644)
c=controller()
for version in versions.values():c.verify(store,version)
# Real atomic activation/rollback and tamper rejection before the entry is exposed.
a=versions['initial'];b=versions['probe']
c.switch(store,a);c.switch(store,b);assert c.switch(store)['active']==a
victim=store/'releases'/b/'index.html';saved=victim.read_bytes();victim.write_bytes(saved+b'bad')
try:
 try:c.switch(store,b)
 except ValueError:pass
 else:raise AssertionError('Corrupt release accepted')
 assert c.status(store)['active']==a
finally:victim.write_bytes(saved)
old_pointer=None
try:
 config.write_bytes(base64.b64decode(nginx));config.chmod(0o644)
 checked=subprocess.run(['nginx','-t'],capture_output=True,text=True)
 assert checked.returncode==0,checked.stderr
 subprocess.run(['systemctl','reload','nginx'],check=True)
 for _ in range(20):
  try:page=check_page(a);break
  except Exception:time.sleep(.25)
 else:raise RuntimeError('Independent frontend failed preflight')
 unchanged(expected)
except Exception:
 config.unlink(missing_ok=True)
 subprocess.run(['nginx','-t'],check=True,capture_output=True)
 subprocess.run(['systemctl','reload','nginx'],check=True)
 raise
print(json.dumps(dict(installed=True,frontend=page,protected_unchanged=True,protected=protected(),
 backend_release=str(link.resolve()),client_entry_enabled=endpoint.exists(),controller_smoke=True)))
''')
    save(folder,'installed.json',result)
    return result


def operate(folder, action, version=None):
    expected=json.loads((folder/'baseline.json').read_text(encoding='utf-8'))
    if action=='status':
        return remote("print(json.dumps(dict(frontend=controller().status(store),protected=protected(),entry=endpoint.exists())))")
    code='expected='+repr(expected)+'\nversion='+repr(version)+'\n'
    if action=='stage':
        if not version or not __import__('re').fullmatch('[a-f0-9]{20}',version):
            raise ValueError('Invalid frontend version')
        directory=folder/'store/releases'/version
        payload={p.relative_to(directory).as_posix():base64.b64encode(p.read_bytes()).decode()
                 for p in directory.rglob('*') if p.is_file()}
        if not payload:raise ValueError('Local frontend artifact is missing')
        code+='payload='+repr(payload)+r'''
unchanged(expected)
assert config.exists(),'Independent frontend is not installed'
c=controller();target=store/'releases'/version
if target.exists():
 c.verify(store,version)
 for name,data in payload.items():
  assert (target/name).read_bytes()==base64.b64decode(data),'Existing version differs'
else:
 import uuid
 temporary=store/('.upload-'+uuid.uuid4().hex)
 for name,data in payload.items():
  assert c.ASSET.fullmatch(name),'Invalid artifact path'
  p=temporary/'releases'/version/name
  p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(base64.b64decode(data));p.chmod(0o644)
 c.verify(temporary,version)
 for p in filter(Path.is_dir,temporary.rglob('*')):p.chmod(0o755)
 os.rename(temporary/'releases'/version,target)
 (temporary/'releases').rmdir();temporary.rmdir()
unchanged(expected)
print(json.dumps(dict(staged=version,frontend=c.status(store),protected_unchanged=True)))
'''
    elif action=='disable':
        code+=r'''
unchanged(expected)
if endpoint.exists():
 saved=json.loads(endpoint.read_text());assert saved==dict(schema=1,frontend_port=8770,upstream_port=8767)
 endpoint.unlink()
assert api()['server_id']==expected['protected']['server_id']
unchanged(expected)
print(json.dumps(dict(enabled=False,original_port=8767,protected_unchanged=True)))
'''
    elif action=='enable':
        code+=r'''
unchanged(expected)
backend_endpoint=json.loads((root/'client_endpoint.json').read_text())
assert backend_endpoint['api_port']==8767
check_page(controller().status(store)['active'])
pending=root/'.frontend-endpoint-temp'
pending.write_text(json.dumps(dict(schema=1,frontend_port=8770,upstream_port=8767))+'\n')
pending.chmod(0o644);os.replace(pending,endpoint)
unchanged(expected)
print(json.dumps(dict(enabled=True,port=8770,protected_unchanged=True)))
'''
    else:
        code+=r'''
unchanged(expected)
old=controller().status(store)['active']
try:
 state=controller().switch(store,version)
 result=check_page(state['active'])
 unchanged(expected)
except Exception:
 controller().switch(store,old)
 raise
print(json.dumps(dict(frontend=state,verified=result,protected_unchanged=True)))
'''
    result=remote(code)
    save(folder,action+'-last.json',result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('prepare','install','activate','rollback','status','enable','disable','stage'))
    parser.add_argument('--folder',type=Path,default=DEFAULT)
    parser.add_argument('--version')
    args=parser.parse_args();folder=args.folder.resolve();folder.mkdir(parents=True,exist_ok=True)
    if args.action in ('activate','stage') and not args.version:parser.error('--version required')
    if args.action=='prepare':result=prepare(folder)
    elif args.action=='install':result=install(folder)
    else:result=operate(folder,args.action,args.version)
    print(json.dumps(result,ensure_ascii=True,indent=2))


if __name__=='__main__':
    main()