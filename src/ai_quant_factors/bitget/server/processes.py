"""Process entry points and a loopback-only JSON bridge to the PAPER core."""
from __future__ import annotations

import argparse
import hmac
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .store import ProtocolError, encoded

PROJECT = Path(__file__).resolve().parents[4]


def prepare_root(root):
    root = Path(root).resolve()
    if root == PROJECT or root == Path.home():
        raise RuntimeError("data-root必须是新的专用PAPER目录，不能使用项目或用户根目录")
    marker = root / "paper_server.json"
    if not marker.exists() and (root / ".vntrader").exists():
        raise RuntimeError("拒绝接管没有PAPER服务标记的已有.vntrader目录")
    root.mkdir(parents=True, exist_ok=True)
    if not marker.exists():
        marker.write_text(encoded({"schema": 1, "environment": "PAPER"}), encoding="utf-8")
    elif json.loads(marker.read_text(encoding="utf-8")).get("environment") != "PAPER":
        raise RuntimeError("服务数据目录不是PAPER环境")
    (root / ".vntrader").mkdir(exist_ok=True)
    return root


def private_free_env():
    # Never forward workstation Bitget credentials or dotenv configuration to children.
    env = dict(os.environ)
    for name in list(env):
        if name.startswith(("BITGET_", "PAPER_")):
            env.pop(name)
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = os.pathsep.join((str(PROJECT / "src"), str(PROJECT)))
    return env


def secret_file(root, name):
    import secrets
    path = root / name
    if not path.exists():
        with path.open("x", encoding="utf-8") as out:
            out.write(secrets.token_urlsafe(36))
        if os.name != "nt":
            path.chmod(0o600)
    return path


def run_core(args):
    # This ordering matters on Windows spawn as well as Unix: NO vn.py import above.
    root = prepare_root(args.data_root)
    os.chdir(root)
    for name in list(os.environ):
        if name.startswith(("BITGET_", "PAPER_")):
            os.environ.pop(name)
    from ..file_lock import exclusive_file_lock
    try:
        with exclusive_file_lock(root / "runtime.lock"):
            from .recovery import validate_ledger
            validate_ledger(root / ".vntrader" / "paper_equity.json")
            from .runtime import PaperRuntime
            source_root = Path(args.source_root).resolve() if args.source_root else PROJECT
            runtime = PaperRuntime(root, source_root, offline=args.offline, balance=args.balance, archive=args.archive)
            token = (root / "core_token").read_text(encoding="utf-8").strip()
            stop = threading.Event()

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def respond(self, data, code=200, raw=False):
                    body = data.encode("utf-8") if raw else encoded(data).encode("utf-8")
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass

                def authorized(self):
                    return hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token)

                def do_GET(self):
                    if not self.authorized():
                        return self.respond({"detail": "Unauthorized"}, 401)
                    parsed = urlsplit(self.path)
                    if parsed.path == "/v1/snapshot":
                        symbol = parse_qs(parsed.query).get("symbol", [None])[0]
                        if symbol is None:
                            return self.respond(runtime.snapshot_json, raw=True)
                        try:
                            return self.respond(runtime.get_snapshot_json(symbol), raw=True)
                        except ProtocolError as exc:
                            return self.respond({"detail": str(exc)}, exc.status)
                    if parsed.path.startswith("/v1/commands/"):
                        record = runtime.store.get(parsed.path.rsplit("/", 1)[-1])
                        return self.respond(record or {"detail": "Command not found"}, 200 if record else 404)
                    self.respond({"detail": "Not found"}, 404)

                def do_POST(self):
                    if not self.authorized():
                        return self.respond({"detail": "Unauthorized"}, 401)
                    if self.path == "/internal/shutdown":
                        stop.set()
                        return self.respond({"stopping": True})
                    if self.path not in {"/v1/commands","/v1/query"}:
                        return self.respond({"detail": "Not found"}, 404)
                    try:
                        size = int(self.headers.get("Content-Length", "0"))
                        if not 0 < size <= 32768:
                            raise ProtocolError("JSON请求大小无效", 413)
                        self.connection.settimeout(5)
                        request = json.loads(self.rfile.read(size))
                        self.respond(runtime.query(request) if self.path=="/v1/query" else runtime.submit(request))
                    except ProtocolError as exc:
                        self.respond({"detail": str(exc)}, exc.status)
                    except (json.JSONDecodeError, ValueError):
                        self.respond({"detail": "无效JSON"}, 400)
                    except Exception:
                        self.respond({"detail": "核心执行失败；请按原命令ID查询并检查服务日志"}, 500)

            server = ThreadingHTTPServer(("127.0.0.1", args.core_port), Handler)
            server.daemon_threads = True
            server.timeout = .25
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda *_: stop.set())
            try:
                while not stop.is_set():
                    server.handle_request()
            finally:
                server.server_close()
                runtime.close()
    except RuntimeError as exc:
        message = str(exc)
        if message == "另一进程正在更新 K 线归档或缓存":
            message = "PAPER运行目录已被另一核心持锁；拒绝第二个写入主体"
        print(message, file=sys.stderr)
        return 1
    return 0


def run_api(args):
    import uvicorn
    from .api import create_app
    root = prepare_root(args.data_root)
    app = create_app(root=root, core_url="http://127.0.0.1:" + str(args.core_port),
                     api_port=args.port, allowed_host=args.allowed_host)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning",
                access_log=False, ws="websockets",ws_max_size=32768,ws_max_queue=8,
                ws_ping_interval=15,ws_ping_timeout=15,ws_per_message_deflate=True)
    return 0


def run_pool(args):
    from .paper_pool import PaperPool
    from ..file_lock import exclusive_file_lock
    root = prepare_root(args.data_root)
    stop = threading.Event()
    for kind in (signal.SIGTERM, signal.SIGINT):
        signal.signal(kind, lambda *_: stop.set())
    pool = PaperPool(root, offline=args.offline)
    with exclusive_file_lock(root / 'paper_pool.lock'):
        try:
            while not stop.is_set():
                shutdown = root / 'pool_stop.request'
                if shutdown.is_file() and shutdown.read_text(encoding='utf-8').strip() == str(os.getpid()):
                    shutdown.unlink()
                    break
                pool.tick()
                stop.wait(.5)
        finally:
            pool.close()
    return 0


def supervise(args):
    import requests
    local_http = requests.Session()
    local_http.trust_env = False
    root = prepare_root(args.data_root)
    for name in ("core_token", "api_token", "session_key"):
        secret_file(root, name)
    env = private_free_env()
    base = [sys.executable, "-m", "ai_quant_factors.bitget.server.processes",
            "--data-root", str(root), "--core-port", str(args.core_port), "--port", str(args.port),
            "--balance", str(args.balance)]
    if args.offline:
        base.append("--offline")
    if args.archive:
        base.extend(("--archive", str(Path(args.archive).resolve())))
    if args.allowed_host:
        base.extend(("--allowed-host", args.allowed_host))
    if args.source_root:
        base.extend(("--source-root", str(Path(args.source_root).resolve())))
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    logs = {}
    def launch(role):
        if role in logs:
            logs[role].close()
        stream = (root / (role + ".log")).open("a", encoding="utf-8")
        logs[role]=stream
        child = subprocess.Popen([*base, "--role", role], cwd=root, env=env,
                                 stdin=subprocess.DEVNULL, stdout=stream, stderr=stream)
        return child
    def stop_child(child):
        if child.poll() is not None:
            return
        # The local offline supervisor has no dedicated child console groups.
        # Keep the pool/core graceful shutdown paths below and terminate on fallback.
        if os.name == "nt" and not args.offline and hasattr(signal, "CTRL_BREAK_EVENT"):
            try:
                child.send_signal(signal.CTRL_BREAK_EVENT)
                child.wait(timeout=8)
                return
            except (OSError, subprocess.TimeoutExpired):
                pass
        else:
            child.terminate()
            try:
                child.wait(timeout=10)
                return
            except subprocess.TimeoutExpired:
                pass
        child.kill()
        child.wait(timeout=5)
    core = launch("core")
    api = launch("api")
    pool = launch("pool")
    token = (root / "core_token").read_text(encoding="utf-8").strip()
    shutdown = root / 'supervisor_stop.request'
    try:
        print("PAPER后台：http://127.0.0.1:" + str(args.port), flush=True)
        print("独立数据：" + str(root), flush=True)
        print("访问口令文件：" + str(root / "api_token") + "（请勿分享）", flush=True)
        print("关闭远程终端不影响后台；此窗口Ctrl+C停止后台。", flush=True)
        while not stop.wait(.5):
            if args.offline and shutdown.is_file() and shutdown.read_text(encoding='utf-8').strip() == str(os.getpid()):
                shutdown.unlink()
                break
            if core.poll() is not None:
                stop.wait(1)
                if not stop.is_set():
                    core = launch('core')
            if api.poll() is not None:
                stop.wait(1)
                if not stop.is_set():
                    api = launch("api")
            if pool.poll() is not None:
                stop.wait(1)
                if not stop.is_set():
                    pool = launch('pool')
        return 0
    finally:
        if api:
            stop_child(api)
        if pool:
            if pool.poll() is None:
                (root / 'pool_stop.request').write_text(str(pool.pid), encoding='utf-8')
                try:
                    pool.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    pass
            stop_child(pool)
        if core.poll() is None:
            try:
                local_http.post("http://127.0.0.1:" + str(args.core_port) + "/internal/shutdown",
                              headers={"Authorization": "Bearer " + token}, timeout=2)
                core.wait(timeout=12)
            except (requests.RequestException, subprocess.TimeoutExpired):
                pass
        stop_child(core)
        for stream in logs.values():
            stream.close()


def main():
    parser = argparse.ArgumentParser(description="独立PAPER服务；禁止私有/真实/Demo执行")
    parser.add_argument("--data-root", default=str(PROJECT / ".paper-server"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--core-port", type=int, default=8766)
    parser.add_argument("--role", choices=("supervisor", "core", "api", "pool"), default="supervisor")
    parser.add_argument("--offline", action="store_true", help="显式合成行情测试，零交易所网络")
    parser.add_argument("--balance", type=float, default=100000)
    parser.add_argument("--archive", help="专用服务的历史归档路径；不会自动迁移本机账户")
    parser.add_argument("--allowed-host", help="TLS反向代理域名；接口仍只监听loopback")
    parser.add_argument("--source-root", help="市场行情数据根目录（默认项目目录）")
    args = parser.parse_args()
    if args.port == args.core_port or not all(1024 <= p <= 65535 for p in (args.port, args.core_port)):
        parser.error("API与核心需使用不同的1024~65535端口")
    if not math_is_positive(args.balance):
        parser.error("初始PAPER余额必须为有限正数")
    try:
        return {"core": run_core, "api": run_api, "pool": run_pool, "supervisor": supervise}[args.role](args)
    except (RuntimeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def math_is_positive(value):
    import math
    return math.isfinite(value) and value > 0


if __name__ == "__main__":
    raise SystemExit(main())
