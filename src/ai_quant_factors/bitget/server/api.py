"""Authenticated versioned HTTP API, independent of vn.py and the GUI."""
from __future__ import annotations

import base64
import hashlib
import re
import hmac
import json
import secrets
import time
import uuid
import hashlib
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware

from .store import encoded

COOKIE = "paper_session"
ASSETS = Path(__file__).resolve().parents[1] / "web_terminal"


def create_app(*, root: Path, core_url: str, api_port=8765, allowed_host=None,readonly_reader_factory=None):
    app = FastAPI(title="PAPER Remote Control", version="1", docs_url=None, redoc_url=None)
    # A full authoritative chart snapshot exceeds 170KB. Compress transport so
    # remote SSH links meet the same freshness gates as local clients.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
    access = (root / "api_token").read_text(encoding="utf-8").strip()
    ipc = (root / "core_token").read_text(encoding="utf-8").strip()
    signing = (root / "session_key").read_bytes()
    hosts = {"127.0.0.1", "localhost"}
    if allowed_host:
        if "/" in allowed_host or ":" in allowed_host:
            raise ValueError("allowed_host必须是纯域名")
        hosts.add(allowed_host.lower())
    # A small independent API process may block on core HTTP; it never owns execution state.
    client = httpx.Client(base_url=core_url, timeout=7, trust_env=False)
    login_attempts = {}

    def valid_host(raw):
        return bool(re.fullmatch(r'(?:'+ '|'.join(re.escape(h) for h in hosts)+r')(?::[0-9]{1,5})?',raw.lower()))

    def connection_policy(request):
        scheme='wss' if request.url.scheme=='https' else 'ws'
        return "'self' "+scheme+'://'+request.headers['host']

    def bearer(request):
        auth = request.headers.get("authorization", "")
        return hmac.compare_digest(auth, "Bearer " + access)

    def session_valid(request):
        value = request.cookies.get(COOKIE, "")
        try:
            data, sig = value.split(".")
            expected = hmac.new(signing, data.encode(), hashlib.sha256).hexdigest()
            decoded = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
            return hmac.compare_digest(sig, expected) and time.time() < decoded["exp"]
        except (ValueError, KeyError, TypeError):
            return False

    def same_origin(request):
        origin = request.headers.get("origin")
        if origin is None:
            return False
        expected_host = request.headers.get("host", "").lower()
        parsed = urlparse(origin)
        return parsed.scheme in {"http", "https"} and parsed.netloc.lower() == expected_host and not parsed.path

    def require(request, write=False):
        if bearer(request):
            return
        if not session_valid(request):
            raise HTTPException(401, "请登录PAPER服务")
        if write and (not same_origin(request) or request.headers.get("x-paper-client") != "terminal-v1"):
            raise HTTPException(403, "拒绝跨来源控制请求")

    @app.middleware("http")
    async def boundaries(request: Request, call_next):
        raw_host = request.headers.get("host", "")
        host = raw_host.split(":", 1)[0].lower()
        if not valid_host(raw_host):
            return JSONResponse({"detail": "Host不在允许列表"}, 403)
        if request.method not in {"GET", "HEAD"}:
            # Reject browser cross-origin calls even if someone supplied a bearer.
            if request.headers.get("origin") and not same_origin(request):
                return JSONResponse({"detail": "Origin不匹配"}, 403)
            length = request.headers.get("content-length")
            maximum=16*1024*1024 if request.url.path=='/v1/imports' else 32768
            if length is None or not length.isdigit() or int(length) > maximum:
                return JSONResponse({"detail": "请求体大小无效"}, 413)
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self'; connect-src "+connection_policy(request)+"; frame-ancestors 'none'"
        )
        return response

    def upstream_core(method, path, body=None):
        try:
            response = client.request(method, path, json=body,
                                      headers={"Authorization": "Bearer " + ipc})
            data = response.json()
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "交易核心暂不可达；请勿换新ID重复提交命令") from None
        if response.status_code >= 400:
            raise HTTPException(response.status_code, data.get("detail", "核心拒绝操作"))
        return data

    from .public_market import PublicMarketFeed, PublicMarketOverlay
    public_feed = PublicMarketFeed()
    primary_upstream = PublicMarketOverlay(upstream_core, public_feed, include_default_catalog=False)
    from .readonly_bridge import ReadOnlyBridge
    primary=ReadOnlyBridge(primary_upstream,root,Path(__file__).resolve().parents[4],readonly_reader_factory)
    from .paper_accounts import AccountHub, AccountRegistry
    core=AccountHub(primary,AccountRegistry(root),Path(__file__).resolve().parents[4],public_feed=public_feed)

    @app.post("/v1/session")
    async def login(request: Request):
        if not bearer(request) and not same_origin(request):
            raise HTTPException(403, "登录需要同源请求或Bearer认证")
        ip = request.client.host if request.client else "local"
        failures = [t for t in login_attempts.get(ip, []) if t > time.time() - 60]
        login_attempts[ip] = failures
        if len(failures) >= 10:
            raise HTTPException(429, "登录尝试过多，请稍后重试")
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "登录请求无效") from None
        if not bearer(request) and (not isinstance(body, dict) or not hmac.compare_digest(str(body.get("token", "")), access)):
            failures.append(time.time())
            raise HTTPException(401, "访问口令不正确")
        payload = base64.urlsafe_b64encode(encoded({"exp": time.time() + 8*3600,
                                                   "nonce": secrets.token_hex(16)}).encode()).decode().rstrip("=")
        signature = hmac.new(signing, payload.encode(), hashlib.sha256).hexdigest()
        response = JSONResponse({"authenticated": True, "environment": "PAPER", "expires_in": 8*3600})
        # TLS reverse proxy must preserve X-Forwarded-Proto using trusted proxy configuration.
        secure = request.url.scheme == "https"
        response.set_cookie(COOKIE, payload + "." + signature, max_age=8*3600,
                            httponly=True, secure=secure, samesite="strict", path="/")
        return response

    @app.delete("/v1/session")
    def logout(request: Request):
        require(request, write=True)
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(COOKIE)
        return response

    @app.get("/v1/snapshot")
    def snapshot(request: Request):
        require(request)
        from urllib.parse import urlencode
        params = {}
        for key in ("paper_account", "symbol"):
            if request.query_params.get(key):
                params[key] = request.query_params[key]
        suffix = "?" + urlencode(params) if params else ""
        data = core("GET", "/v1/snapshot" + suffix)
        if not data.get("engine_epoch"):
            raise HTTPException(503, "核心正在初始化")
        return data

    @app.get("/v1/strategies")
    def strategies(request: Request):
        data = snapshot(request)
        return {"strategies": data["strategies"], "templates": data["templates"],
                "engine_epoch": data["engine_epoch"], "registry_version": data["registry_version"]}

    @app.get("/v1/{collection}")
    def collection(collection: str, request: Request, offset: int = 0, limit: int = 100):
        if collection not in {"trades", "logs"}:
            raise HTTPException(404, "接口不存在")
        if offset < 0 or not 1 <= limit <= 500:
            raise HTTPException(400, "分页范围无效")
        require(request)
        from urllib.parse import urlencode
        suffix = "?" + urlencode({"paper_account": request.query_params["paper_account"]}) if request.query_params.get("paper_account") else ""
        data = core("GET", "/v1/snapshot" + suffix)
        if not data.get("engine_epoch"):
            raise HTTPException(503, "核心正在初始化")
        rows = data["fills" if collection == "trades" else "logs"]
        symbol = request.query_params.get("symbol")
        if symbol:
            from ..gateway import api_symbol
            try:
                sym = api_symbol(symbol)
            except ValueError:
                raise HTTPException(400, "不支持的合约代码") from None
            if collection == "trades":
                rows = [row for row in rows if row.get("symbol") == sym]
            else:
                sym_pattern = re.compile(rf"(?<![A-Z0-9]){re.escape(sym)}(?![A-Z0-9])")
                rows = [
                    row for row in rows
                    if row.get("symbol") == sym
                    or (
                        not row.get("symbol")
                        and sym_pattern.search(str(row.get("message", "")).replace("BITGET_USDT-FUTURES_", "")) is not None
                    )
                ]
        return {"items": rows[offset:offset+limit], "total_visible": len(rows),
                "offset": offset, "limit": limit}

    @app.post('/v1/imports')
    async def import_csv(request: Request):
        require(request,write=True)
        body=await request.body()
        if not body or len(body)>16*1024*1024:raise HTTPException(413,'CSV为空或超过16MB')
        try:body.decode('utf-8-sig')
        except UnicodeDecodeError:raise HTTPException(400,'CSV必须使用UTF-8编码') from None
        try:owner_root=core.registry.account_root(request.query_params.get('paper_account','SIM'))
        except ValueError:raise HTTPException(404,'模拟账户不存在') from None
        folder=owner_root/'imports';folder.mkdir(exist_ok=True)
        identity=uuid.uuid4().hex
        with (folder/(identity+'.csv')).open('xb') as stream:stream.write(body)
        return dict(upload_id=identity,sha256=hashlib.sha256(body).hexdigest(),bytes=len(body))

    @app.post("/v1/query")
    async def workbench_query(request: Request):
        require(request,write=True)
        try:body=await request.json()
        except ValueError:raise HTTPException(400,'查询JSON无效') from None
        return await run_in_threadpool(core,'POST','/v1/query',body)

    @app.post("/v1/commands")
    async def command(request: Request):
        require(request, write=True)
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "命令JSON无效") from None
        return await run_in_threadpool(core, "POST", "/v1/commands", body)

    @app.get('/v1/jobs/{job_id}')
    def job_result(job_id: str,request: Request):
        require(request)
        from .store import ID
        if not ID.fullmatch(job_id):raise HTTPException(400,'任务编号无效')
        try:owner_root=core.registry.account_root(request.query_params.get('paper_account','SIM'))
        except ValueError:raise HTTPException(404,'模拟账户不存在') from None
        folder=owner_root/'jobs'/job_id
        if not (folder/'state.json').is_file():raise HTTPException(404,'任务不存在')
        data=json.loads((folder/'state.json').read_text(encoding='utf-8'))
        if data.get('has_result'):data['result']=json.loads((folder/'result.json').read_text(encoding='utf-8'))
        return data

    @app.get("/v1/commands/{command_id}")
    def command_status(command_id: str, request: Request):
        require(request)
        from .store import ID
        if not ID.fullmatch(command_id):
            raise HTTPException(400, "command_id无效")
        from urllib.parse import urlencode
        suffix = '?' + urlencode({'paper_account': request.query_params['paper_account']}) if 'paper_account' in request.query_params else ''
        return core("GET", "/v1/commands/" + command_id + suffix)

    @app.get("/health/live")
    def live():
        import os
        return {"api": "alive", "environment": "PAPER", "api_pid": os.getpid()}

    @app.get("/health/ready")
    def ready(request: Request):
        require(request)
        data = core("GET", "/v1/snapshot")
        owners=data.get('paper_snapshots',{'SIM':data})
        okay = any(value.get('generated_at') and time.time()-value['generated_at']<5
                   and value.get('runtime_state')=='READY' for value in owners.values())
        return JSONResponse({"ready": bool(okay), "runtime_state": 'READY' if okay else data.get("runtime_state")},
                            status_code=200 if okay else 503)

    @app.get("/")
    def index(request:Request):
        # Native file:// terminal retains connect-src none plus LocalOnly interceptor.
        # HTTP mode needs same-origin API access, without permitting third-party hosts.
        source = (ASSETS / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(source.replace("connect-src 'none'", "connect-src "+connection_policy(request)))

    @app.get("/{asset}")
    def asset(asset: str):
        if asset not in {"terminal.js", "remote.js", "live.js", "theme_init.js", "remote.css", "workbench.js",
                         "workbench.css", "loading_skeleton.css", "quantum-noise.js", "coin_icons.js",
                         "overlay_scrollbar.js", "terminal-motion.css", "terminal-motion.js",
                         "kstep-mark-light.svg", "kstep-mark-dark.svg",
                         "kstep-theme.css", "JetBrainsMono.ttf", "JetBrainsMono-OFL.txt"}:
            raise HTTPException(404, "文件不存在")
        return FileResponse(ASSETS / asset, headers={"Cache-Control": "public, max-age=3600"})

    @app.on_event("shutdown")
    def close_client():
        core.close()
        public_feed.close()
        client.close()

    from .stream import install_stream
    install_stream(app,core=core,valid_host=valid_host,same_origin=same_origin,bearer=bearer,session_valid=session_valid)

    return app
