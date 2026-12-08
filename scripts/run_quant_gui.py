"""Connect the original desktop GUI to quant through an independent local tunnel."""
import argparse
import getpass
import inspect
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
import sys
import time

import httpx
import psutil

ROOT=Path(__file__).resolve().parents[1]
STATE=ROOT/'.remote-quant'


def _read_json_object(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def secure_directory(path):
    path.mkdir(parents=True,exist_ok=True)
    if os.name=='nt':
        identity=os.environ.get('USERDOMAIN','')+'\\'+getpass.getuser()
        subprocess.run(['icacls',str(path),'/inheritance:r','/grant:r',identity+':(OI)(CI)F'],
            check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    else:path.chmod(0o700)


def ssh(args,**options):
    return subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=12',*args],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=25,**options)


def client_entry_port(root):
    endpoint=root/'client_endpoint.json'
    port=json.loads(endpoint.read_text(encoding='utf-8')).get('api_port',8765) if endpoint.exists() else 8765
    assert type(port) is int and 1024<=port<=65535
    frontend=root/'frontend_endpoint.json'
    if frontend.exists():
        entry=json.loads(frontend.read_text(encoding='utf-8'))
        assert entry.get('upstream_port')==port and entry.get('schema')==1
        port=entry['frontend_port']
    assert type(port) is int and 1024<=port<=65535
    return port


def ssh_options_from_profile(profile):
    if not isinstance(profile, dict):
        return {}
    options = {}
    for key in ('server_host', 'ssh_user', 'ssh_key_path'):
        value = str(profile.get(key) or '').strip()
        if value:
            options[key] = value
    raw_port = profile.get('ssh_port')
    if raw_port is not None and str(raw_port).strip():
        try:
            port = int(raw_port)
            if 1 <= port <= 65535 and (port != 22 or 'server_host' in options):
                options['ssh_port'] = port
        except (TypeError, ValueError):
            pass
    return options


def ssh_target_args(alias, *, server_host=None, ssh_user=None, ssh_port=None, ssh_key_path=None):
    args = []
    key_path = str(ssh_key_path or '').strip()
    if key_path:
        args.extend(['-i', str(Path(key_path).expanduser()), '-o', 'IdentitiesOnly=yes'])
    host = str(server_host or '').strip()
    if host:
        if ssh_port is not None and int(ssh_port) != 22:
            args.extend(['-p', str(int(ssh_port))])
        user = str(ssh_user or '').strip()
        target = f'{user}@{host}' if user else host
    else:
        target = alias
    args.append(target)
    return args


def remote_identity(alias, *, ssh_options=None):
    # The SSH response stays in memory; no credential is a CLI argument or log.
    code="import json,pathlib,urllib.request\n"+inspect.getsource(client_entry_port)+"""
token=pathlib.Path('/var/lib/quant-paper/api_token').read_text().strip()
port=client_entry_port(pathlib.Path('/var/lib/quant-paper'))
request=urllib.request.Request('http://127.0.0.1:'+str(port)+'/v1/snapshot',headers={'Authorization':'Bearer '+token})
with urllib.request.urlopen(request,timeout=8) as response:data=json.load(response)
print(json.dumps(dict(token=token,server_id=data['server_id'],remote_port=port)))
"""
    target_args = ssh_target_args(alias, **(ssh_options or {}))
    result=ssh([*target_args,'python3 -c '+shlex.quote(code)])
    if result.returncode:raise RuntimeError('SSH连接或服务器状态读取失败：'+result.stderr.strip())
    data=json.loads(result.stdout)
    if not data.get('token') or not data.get('server_id'):raise RuntimeError('服务器身份信息不完整')
    return data


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(.3)
        return sock.connect_ex(('127.0.0.1',port))==0


def resolve_cloudflared_bin() -> str | None:
    binary = shutil.which('cloudflared')
    if binary:
        return binary
    fallback = Path(r'C:\Program Files (x86)\cloudflared\cloudflared.exe')
    return str(fallback) if fallback.exists() else None


def owned_tunnel(record,alias,port,remote_port=None):
    try:
        pid=record['pid']
        if type(pid) is not int or pid<=0:return None
        process=psutil.Process(pid)
        args=process.cmdline()
        if record.get('transport_mode', 'ssh') == 'cloudflared':
            cf_host = record.get('cf_host')
            valid = (process.name().lower() in {'cloudflared', 'cloudflared.exe'}
                     and abs(process.create_time() - record['created_at']) < .1
                     and 'access' in args and 'tcp' in args and f'127.0.0.1:{port}' in args
                     and cf_host and cf_host in args)
            return process if valid else None
        if record.get('transport_mode', 'ssh') != 'ssh':
            return None
        destination=remote_port if remote_port is not None else record.get('remote_port',8765)
        forward=f'127.0.0.1:{port}:127.0.0.1:{destination}'
        expected_target = ssh_target_args(alias, **ssh_options_from_profile(record))[-1]
        valid=(process.name().lower() in {'ssh','ssh.exe'} and abs(process.create_time()-record['created_at'])<.1
            and forward in args and args[-1]==expected_target)
        return process if valid else None
    except (psutil.Error,KeyError,TypeError,OverflowError):return None


def _listener_owned_by(port, pid):
    owners = [c for c in psutil.net_connections(kind='tcp')
              if c.status == 'LISTEN' and c.laddr.port == port]
    return bool(owners) and all(c.pid == pid and c.laddr.ip == '127.0.0.1' for c in owners)


def tunnel_lock():
    if str(ROOT/'src') not in sys.path:sys.path.insert(0,str(ROOT/'src'))
    from ai_quant_factors.bitget.file_lock import exclusive_file_lock
    return exclusive_file_lock(STATE/'tunnel-control.lock')


def ensure_tunnel(alias, port, server_id, remote_port=8765, *, transport='ssh', cf_host=None, ssh_options=None):
    with tunnel_lock():
        return _ensure_tunnel(alias, port, server_id, remote_port, transport=transport, cf_host=cf_host, ssh_options=ssh_options)


def _ensure_tunnel(alias, port, server_id, remote_port=8765, *, transport='ssh', cf_host=None, ssh_options=None):
    ssh_opts = ssh_options_from_profile(ssh_options)
    if transport == 'cloudflared':
        if not cf_host:
            raise RuntimeError('cloudflared需要--cf-host或QUANT_CF_HOST')
        cf_bin = resolve_cloudflared_bin()
        if not cf_bin:
            raise RuntimeError('找不到cloudflared，请安装后重试或选择--transport ssh')
        command = [cf_bin, 'access', 'tcp', '--hostname', cf_host, '--url', f'127.0.0.1:{port}']
    elif transport == 'ssh':
        command=['ssh','-N','-T','-o','BatchMode=yes','-o','ConnectTimeout=12',
            '-o','Compression=no','-o','ExitOnForwardFailure=yes','-o','TCPKeepAlive=yes',
            '-o','ServerAliveInterval=10','-o','ServerAliveCountMax=6',
            '-L',f'127.0.0.1:{port}:127.0.0.1:{remote_port}',*ssh_target_args(alias, **ssh_opts)]
    else:
        raise ValueError(f'未知隧道传输方式：{transport}')

    path=STATE/'tunnel.json'
    record = _read_json_object(path)
    previous=owned_tunnel(record,alias,port)
    if previous and (record.get('server_id') != server_id or record.get('remote_port', 8765) != remote_port
                     or record.get('transport_mode', 'ssh') != transport or record.get('cf_host') != cf_host
                     or ssh_options_from_profile(record) != ssh_opts):
        previous.terminate();previous.wait(timeout=5);previous=None
    name = 'SSH' if transport == 'ssh' else 'cloudflared'
    listener_error = f'转发端口的监听进程与已记录{name}隧道不一致'
    if listening(port):
        if not previous:raise RuntimeError(f'本机端口{port}已被其他程序占用；未发送口令，请检查端口或选择--port')
        if not _listener_owned_by(port,previous.pid):
            raise RuntimeError(listener_error)
        return previous.pid
    if previous:raise RuntimeError(f'已有{name}隧道尚未建立监听，请稍后重试或检查隧道日志')
    with (STATE/'tunnel.log').open('a',encoding='utf-8') as log:
        flags=(subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP) if os.name=='nt' else 0
        child=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
            creationflags=flags,start_new_session=os.name!='nt')
    record=dict(pid=child.pid,created_at=psutil.Process(child.pid).create_time(),alias=alias,port=port,
                remote_port=remote_port,server_id=server_id,transport_mode=transport)
    if cf_host:
        record['cf_host'] = cf_host
    record.update(ssh_opts)
    path.write_text(json.dumps(record,indent=2),encoding='utf-8')
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        if child.poll() is not None:raise RuntimeError(f'{name}转发启动失败，请查看.remote-quant/tunnel.log')
        if listening(port):
            if not _listener_owned_by(port, child.pid):
                raise RuntimeError(listener_error)
            return child.pid
        time.sleep(.15)
    raise RuntimeError(f'{name}端口转发建立超时，请查看.remote-quant/tunnel.log')


def ensure_supervisor():
    script=ROOT/'scripts/run_quant_tunnel.py'
    try:
        record=json.loads((STATE/'tunnel-supervisor.json').read_text(encoding='utf-8'))
        process=psutil.Process(record['pid'])
        if (process.name().lower().startswith('python') and str(script) in process.cmdline()
                and abs(process.create_time()-record['created_at'])<.1):
            return process.pid
    except (OSError,ValueError,KeyError,psutil.Error):pass
    with (STATE/'tunnel-supervisor.log').open('a',encoding='utf-8') as log:
        flags=(subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP) if os.name=='nt' else 0
        child=subprocess.Popen([sys.executable,str(script)],cwd=ROOT,stdin=subprocess.DEVNULL,
            stdout=log,stderr=log,creationflags=flags,start_new_session=os.name!='nt')
    return child.pid


def _verified_live_tunnel(alias, port, url, profile, token, *, transport, cf_host, ssh_options=None):
    if not token:
        return None

    record = _read_json_object(STATE / 'tunnel.json')
    server_id = profile.get('server_id')
    remote_port = profile.get('remote_port')
    if (profile.get('backend') != 'quant' or profile.get('ssh_alias') != alias
            or profile.get('local_port') != port or profile.get('url') != url
            or not isinstance(server_id, str) or not server_id
            or type(remote_port) is not int or not 1024 <= remote_port <= 65535
            or record.get('server_id') != server_id or record.get('remote_port', 8765) != remote_port
            or record.get('transport_mode', 'ssh') != transport or record.get('cf_host') != cf_host
            or ssh_options_from_profile(record) != ssh_options_from_profile(ssh_options)):
        return None

    process = owned_tunnel(record, alias, port, remote_port)
    if process is None:
        return None
    try:
        if not listening(port) or not _listener_owned_by(port, process.pid):
            return None
    except (OSError, psutil.Error):
        return None

    if transport == 'cloudflared':
        _verified_snapshot(url, token, server_id)
        return process
    try:
        with httpx.Client(trust_env=False, timeout=8) as client:
            response = client.get(url + '/health/live')
    except (OSError, httpx.HTTPError):
        return None
    return process if response.status_code == 200 else None


def _verified_snapshot(url, token, server_id):
    with httpx.Client(trust_env=False,timeout=20) as client:
        response = client.get(url + '/v1/snapshot', headers={'Authorization': 'Bearer ' + token})
        response.raise_for_status()
        snapshot = response.json()
    if snapshot.get('server_id') != server_id:
        raise RuntimeError('隧道端口转发后的服务器身份不一致，拒绝连接')
    return snapshot


def connect(alias='quant', port=18765, *, transport='auto', cf_host=None):
    if not 1024<=port<=65535:raise ValueError('本机转发端口需在1024到65535之间')
    if transport not in {'auto', 'ssh', 'cloudflared'}:
        raise ValueError(f'未知隧道传输方式：{transport}')
    secure_directory(STATE)
    url = f'http://127.0.0.1:{port}'
    profile_path = STATE / 'connection.json'
    token_path = STATE / 'api_token'

    # Keep the tunnel and profile in step while a transport change is verified.
    with tunnel_lock():
        saved_profile = _read_json_object(profile_path)
        ssh_opts = ssh_options_from_profile(saved_profile)
        cf_host = cf_host or os.environ.get('QUANT_CF_HOST') or saved_profile.get('cf_host') or None
        effective_transport = transport
        transport_pref = saved_profile.get('transport_preference')
        if transport == 'auto':
            if transport_pref == 'ssh':
                effective_transport = 'ssh'
            elif transport_pref == 'cloudflared':
                if not cf_host:
                    raise RuntimeError('cloudflared需要--cf-host或QUANT_CF_HOST')
                if not resolve_cloudflared_bin():
                    raise RuntimeError('找不到cloudflared，请安装后重试或选择--transport ssh')
                effective_transport = 'cloudflared'
            else:
                effective_transport = 'cloudflared' if cf_host and resolve_cloudflared_bin() else 'ssh'
        elif transport == 'cloudflared':
            if not cf_host:
                raise RuntimeError('cloudflared需要--cf-host或QUANT_CF_HOST')
            if not resolve_cloudflared_bin():
                raise RuntimeError('找不到cloudflared，请安装后重试或选择--transport ssh')

        try:
            token = token_path.read_text(encoding='utf-8').strip()
        except (OSError, ValueError):
            token = ''
        process = _verified_live_tunnel(alias, port, url, saved_profile, token,
                                        transport=effective_transport, cf_host=cf_host, ssh_options=ssh_opts)
        if process is not None:
            profile = saved_profile.copy()
            message = (f"quant已连接（复用隧道）：本机{port} → 服务器{profile['remote_port']}，"
                       f"隧道PID{process.pid}")
        else:
            server_id = saved_profile.get('server_id')
            remote_port = saved_profile.get('remote_port')
            use_saved_identity = (effective_transport == 'cloudflared' and token
                                  and saved_profile.get('backend') == 'quant'
                                  and saved_profile.get('ssh_alias') == alias
                                  and isinstance(server_id, str) and server_id
                                  and type(remote_port) is int and 1024 <= remote_port <= 65535)
            if not use_saved_identity:
                identity = remote_identity(alias, ssh_options=ssh_opts) if ssh_opts else remote_identity(alias)
                server_id, token = identity['server_id'], identity['token']
                remote_port = identity.get('remote_port', 8765)
            tunnel_kwargs = dict(transport=effective_transport, cf_host=cf_host)
            if ssh_opts:
                tunnel_kwargs['ssh_options'] = ssh_opts
            pid = _ensure_tunnel(alias, port, server_id, remote_port, **tunnel_kwargs)
            snapshot = _verified_snapshot(url, token, server_id)
            if not use_saved_identity:
                temporary = STATE / 'api_token.tmp'
                temporary.write_text(token, encoding='utf-8')
                if os.name != 'nt':
                    temporary.chmod(0o600)
                temporary.replace(token_path)
            profile = dict(backend='quant', ssh_alias=alias, local_port=port, remote_port=remote_port,
                           url=url, server_id=server_id, data_root=str(STATE), transport='websocket')
            profile.update(ssh_opts)
            message = (f"quant已连接：本机{port} → 服务器{remote_port}；"
                       f"PAPER状态{snapshot['runtime_state']}，隧道PID{pid}")

        profile['transport_mode'] = effective_transport
        if transport_pref in ('auto', 'ssh', 'cloudflared'):
            profile['transport_preference'] = transport_pref
        if cf_host:
            profile['cf_host'] = cf_host
        if profile != saved_profile:
            profile_path.write_text(json.dumps(profile, indent=2), encoding='utf-8')

    ensure_supervisor()
    print(message, flush=True)
    return profile


def main():
    parser=argparse.ArgumentParser(description='通过独立隧道连接quant服务器的原版GUI')
    parser.add_argument('--ssh-alias',default='quant');parser.add_argument('--port',type=int,default=18765)
    parser.add_argument('--transport', choices=('auto', 'ssh', 'cloudflared'), default='auto')
    parser.add_argument('--cf-host', default=None)
    parser.add_argument('--connect-only',action='store_true')
    args,gui_args=parser.parse_known_args()
    if any(a.split('=',1)[0] in {'--url','--data-root','--client-root'} for a in gui_args):parser.error('quant连接地址和口令目录由启动器核对，请使用普通远程GUI入口指定其他地址')
    try:
        profile=connect(args.ssh_alias,args.port,transport=args.transport,cf_host=args.cf_host)
        if args.connect_only:return 0
        command=[sys.executable,str(ROOT/'scripts/run_paper_remote_gui.py'),'--url',profile['url'],
            '--data-root',str(STATE),'--client-root',str(STATE/'client'),'--no-start-server',*gui_args]
        return subprocess.run(command,cwd=ROOT).returncode
    except Exception as exc:
        print('quant连接失败：'+str(exc),file=sys.stderr)
        return 1


if __name__=='__main__':raise SystemExit(main())
