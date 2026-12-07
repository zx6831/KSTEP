"""Read a pinned cloud secret via VM service-account ADC; never persist payloads."""
import json
from pathlib import Path
import re


class CloudCredentialError(RuntimeError):
    """Only constructed from fixed messages and exception class names."""


def load_secret_credentials(config_path,*,client_factory=None):
    try:
        config=json.loads(Path(config_path).read_text(encoding='utf-8'))
        project=config['project_id'];secret=config['secret_id'];version=str(config['version'])
        if not all(isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9_-]+',s) for s in (project,secret)) or not re.fullmatch(r'[1-9][0-9]*',version):
            raise ValueError()
    except Exception:
        raise CloudCredentialError('云只读凭证配置无效：需要项目、secret名称和固定数字版本') from None
    try:
        if client_factory is None:
            from google.cloud import secretmanager
            client_factory=secretmanager.SecretManagerServiceClient
        import google_crc32c
        client=client_factory()
        try:response=client.access_secret_version(request={'name':f'projects/{project}/secrets/{secret}/versions/{version}'},timeout=10)
        finally:
            close=getattr(client,'close',None) or getattr(getattr(client,'transport',None),'close',None)
            if close:close()
        payload=response.payload
        if google_crc32c.value(payload.data)!=payload.data_crc32c:raise ValueError('integrity')
        values=json.loads(payload.data.decode('utf-8'))
        result=tuple(values.get(name) for name in ('api_key','api_secret','passphrase'))
        if not all(isinstance(v,str) and v.strip() for v in result):raise ValueError('schema')
        return tuple(v.strip() for v in result)
    except Exception as exc:
        # Exception messages may contain request details; never propagate them.
        raise CloudCredentialError('云只读凭证读取失败（'+type(exc).__name__+'）') from None
