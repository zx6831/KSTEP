"""Real process-level PAPER acceptance. All data is temporary and synthetic."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
import requests

from ai_quant_factors.bitget.server.store import ProtocolError, RuntimeStore

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def eventually(function, timeout=25):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            value = function()
            if value:
                return value
        except (requests.RequestException, KeyError, ValueError) as exc:
            last = exc
        time.sleep(.15)
    raise AssertionError("Timed out: " + str(last))


def _ensure_test_market_source(source_root: Path) -> Path:
    data_root = source_root / "data" / "bitget"
    if (data_root / "catalog.sqlite").is_file() and (source_root / "strategies").is_dir():
        return source_root
    from contextlib import closing
    from datetime import datetime, timezone
    import shutil
    import sqlite3
    from ai_quant_factors.bitget.market_storage import archive_path, record_dataset

    strategies_dst = source_root / "strategies"
    if not strategies_dst.exists() and (ROOT / "strategies").is_dir():
        shutil.copytree(
            ROOT / "strategies",
            strategies_dst,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.zip"),
        )
    if (data_root / "catalog.sqlite").is_file():
        return source_root

    minute = 60_000
    start = int(datetime(2026, 2, 1, tzinfo=timezone.utc).timestamp() * 1000)
    for sym, base_price in (("BTCUSDT", 70000.0), ("ETHUSDT", 3200.0)):
        path = archive_path(sym, data_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript(
                "CREATE TABLE IF NOT EXISTS candles(timestamp_ms INTEGER PRIMARY KEY, open REAL, high REAL, "
                "low REAL, close REAL, base_volume REAL, quote_turnover REAL);"
                "CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT);"
            )
            db.executemany(
                "INSERT OR REPLACE INTO metadata VALUES (?, ?)",
                [("symbol", sym), ("category", "USDT-FUTURES")],
            )
            db.executemany(
                "INSERT OR REPLACE INTO candles VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        start + i * minute,
                        base_price + i * 0.1,
                        base_price + i * 0.1 + 1.0,
                        base_price + i * 0.1 - 1.0,
                        base_price + i * 0.1 + 0.5,
                        10.0,
                        1000.0,
                    )
                    for i in range(120)
                ],
            )
            db.commit()
        record_dataset(path, sym, data_root)
    return source_root


class RunningServer:
    def __init__(self, root, offline=True, source_root=None):
        self.root = root
        self.port, self.core_port = free_port(), free_port()
        self.url = "http://127.0.0.1:" + str(self.port)
        self.core_url = "http://127.0.0.1:" + str(self.core_port)
        self.stream = (root / "supervisor-test.log").open("w", encoding="utf-8")
        env = dict(os.environ, PYTHONUTF8="1")
        env["BITGET_API_KEY"] = "MUST_NOT_REACH_CHILD"
        if source_root is None and offline:
            source_root = _ensure_test_market_source(Path(root).parent / (Path(root).name + "_market_source"))
        arguments = [sys.executable, str(ROOT / "scripts/run_paper_server.py"),
                     "--data-root", str(root), "--port", str(self.port),"--core-port", str(self.core_port)]
        if offline:
            arguments.append("--offline")
        if source_root is not None:
            arguments.extend(["--source-root", str(source_root)])
        self.process = subprocess.Popen(
            arguments,
            cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=self.stream, stderr=self.stream,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.token = eventually(lambda: (root / "api_token").read_text() if (root / "api_token").exists() else None)
        self.headers = {"Authorization": "Bearer " + self.token}
        try:
            eventually(lambda: self.snapshot() if self.process.poll() is None else self._failed())
        except Exception:
            self.stop()
            raise

    def _failed(self):
        paths = ("supervisor-test.log", "core.log", "api.log")
        raise AssertionError("\n".join((self.root / p).read_text(encoding="utf-8") for p in paths if (self.root / p).exists()))

    def snapshot(self):
        response = requests.get(self.url + "/v1/snapshot", headers=self.headers, timeout=3)
        response.raise_for_status()
        return response.json()

    def request(self, action, name=None, **extra):
        snap = self.snapshot()
        version = snap["registry_version"]
        if action == "recovery.close":
            version = snap["position_version"]
        elif action != "strategy.create":
            version = next(s["version"] for s in snap["strategies"] if s["name"] == name)
        return dict(command_id=uuid.uuid4().hex, environment="PAPER", account_id="SIM",
                    server_id=snap["server_id"], engine_epoch=snap["engine_epoch"],
                    expected_version=version, expires_at=time.time()+45,
                    action=action, strategy_id=name, **extra)

    def send(self, command):
        response = requests.post(self.url + "/v1/commands", headers=self.headers, json=command, timeout=8)
        response.raise_for_status()
        record = response.json()
        if record["state"] in {"accepted", "running"}:
            record = eventually(lambda: self.result(command["command_id"]), timeout=20)
        return record

    def result(self, identity):
        response = requests.get(self.url + "/v1/commands/" + identity, headers=self.headers, timeout=3)
        response.raise_for_status()
        data = response.json()
        return data if data["state"] not in {"accepted", "running"} else None

    def stop(self):
        # Multi-account supervisors keep other cores alive when the primary
        # exits. Terminate only this test's verified process tree on Windows.
        if (self.root / 'paper_accounts.sqlite').is_file():
            import psutil
            try:
                parent=psutil.Process(self.process.pid)
                children=parent.children(recursive=True)
                # An account core adopted after a killed pool is no longer a
                # descendant. Match its exact test data root before cleanup.
                root=self.root.resolve()
                for candidate in psutil.process_iter(['cmdline']):
                    args=candidate.info['cmdline'] or []
                    try:
                        if ('ai_quant_factors.bitget.server.processes' not in args
                                or '--data-root' not in args):continue
                        owner=Path(args[args.index('--data-root')+1]).resolve()
                        if owner==root or owner.is_relative_to(root/'paper_accounts'):
                            if all(item.pid!=candidate.pid for item in children):children.append(candidate)
                    except (OSError,ValueError,IndexError,psutil.Error):pass
                parent.terminate()
                for child in reversed(children):
                    try:child.terminate()
                    except psutil.NoSuchProcess:pass
                _,alive=psutil.wait_procs([parent,*children],timeout=8)
                for child in alive:
                    try:child.kill()
                    except psutil.NoSuchProcess:pass
                self.process.wait(timeout=5)
            except psutil.NoSuchProcess:
                pass
            self.stream.close()
            return
        if self.process.poll() is None:
            try:
                token = (self.root / "core_token").read_text().strip()
                requests.post(self.core_url + "/internal/shutdown", headers={"Authorization":"Bearer "+token}, timeout=2)
            except (requests.RequestException, OSError):
                pass
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.stream.close()


@pytest.fixture
def server(tmp_path):
    host = RunningServer(tmp_path)
    try:
        yield host
    finally:
        host.stop()


def test_public_runtime_uses_one_socket_for_klines_and_reconnect(tmp_path, monkeypatch):
    from vnpy.event import EventEngine

    from ai_quant_factors.bitget.gateway import BitgetPublicWebsocket
    from ai_quant_factors.bitget.realtime_chart import API_PERIODS
    from ai_quant_factors.bitget.server.runtime import CANDLES, PaperRuntime, PublicOnlyGateway
    from ai_quant_factors.bitget.server.workbench import Workbench

    symbols = ["BTCUSDT", "ETHUSDT"]
    instruments = [
        {"symbol": sym, "priceMultiplier": "0.1", "minOrderQty": "0.001"} for sym in symbols
    ]
    started, reconnected, events, errors = [], [], [], []
    monkeypatch.setattr(BitgetPublicWebsocket, "start", lambda client: started.append(client))
    monkeypatch.setattr(BitgetPublicWebsocket, "reconnect", lambda client: reconnected.append(client))
    runtime = PaperRuntime.__new__(PaperRuntime)
    runtime.gateway = PublicOnlyGateway(EventEngine(), "BITGET")
    monkeypatch.setattr(runtime.gateway.market, "get", lambda *args: instruments)
    runtime.feed = None
    runtime.offline = False
    runtime.active_symbol = symbols[0]
    runtime.available_symbol_list = runtime._required_symbols = lambda: symbols
    runtime.data_root = tmp_path
    runtime.stop_event = threading.Event()
    runtime._worker = lambda *_: None
    runtime._fetch_symbol_history = lambda _: runtime.stop_event.set()
    runtime.log = errors.append
    runtime.main = SimpleNamespace(event_engine=SimpleNamespace(put=events.append))
    runtime.store = SimpleNamespace(server_id="paper-test")
    runtime.epoch = "test-epoch"
    runtime.tick_at_by_symbol = {symbols[0]: time.monotonic()}

    try:
        runtime._connect_public()
        client = runtime.gateway.ws_api
        assert not errors
        assert started == [client]
        assert runtime.feed is None
        assert client.kline_intervals == tuple(API_PERIODS.values())
        assert client.subscriptions == set(symbols)

        client.on_message({
            "arg": {"instType": "usdt-futures", "topic": "kline", "symbol": "ETHUSDT", "interval": "1m"},
            "ts": 1_700_000_000_000,
            "data": [{"start": 1_699_999_980_000, "open": "10", "high": "12", "low": "9",
                      "close": "11", "volume": "1", "turnover": "11"}],
        })
        event, = events
        assert event.type == CANDLES
        symbol, period, bars, _, history = event.data
        assert (symbol, period, bars[0].close_price, history) == ("ETHUSDT", "1m", 11, False)

        Workbench(runtime).execute({
            "action": "market.reconnect", "server_id": runtime.store.server_id,
            "engine_epoch": runtime.epoch, "environment": "PAPER", "account_id": "SIM",
        })
        assert reconnected == [client]
        assert not runtime.tick_at_by_symbol
    finally:
        runtime.gateway.close()


def test_real_headless_paper_roundtrip_and_durable_idempotency(server):
    snap = eventually(lambda: server.snapshot() if server.snapshot()["market_fresh"] else None)
    assert snap["private_access"] == "DISABLED"
    assert snap["gui_modules"] == []
    assert snap["environment"] == "PAPER"
    assert snap["market_source"] == "SYNTHETIC_OFFLINE"
    assert snap["market_connections"] == {"ticker": {}, "kline": {}}
    command = server.request("strategy.create", "heartbeat", class_name="PaperHeartbeatStrategy",
                             parameters={"hold_seconds":1,"flat_seconds":1,"max_round_trips":1})
    first = server.send(command)
    assert first["state"] == "succeeded", first
    assert server.send(command) == first
    changed = dict(command, class_name="BtcUsdtV13StrictStrategy")
    response = requests.post(server.url + "/v1/commands", headers=server.headers, json=changed, timeout=5)
    assert response.status_code == 409
    assert server.send(server.request("strategy.init", "heartbeat"))["state"] == "succeeded"
    assert server.send(server.request("strategy.start", "heartbeat"))["state"] == "succeeded"
    completed = eventually(lambda: server.snapshot() if len(server.snapshot()["fills"]) >= 2 else None, 20)
    assert len(completed["fills"]) == 2
    assert completed["positions"] == []
    assert completed["strategies"][0]["variables"]["round_trips"] == 1
    stop = server.send(server.request("strategy.stop", "heartbeat"))
    assert stop["state"] == "succeeded", stop
    before = server.snapshot()
    time.sleep(.8)  # no GUI/client attached
    after = server.snapshot()
    assert before["core_pid"] == after["core_pid"]
    assert before["engine_epoch"] == after["engine_epoch"]
    assert after["tick_count"] > before["tick_count"]
    ledger = json.loads((server.root / ".vntrader/paper_equity.json").read_text(encoding="utf-8"))
    assert len(ledger["fills"]) == 2


def test_auth_origin_host_environment_expiry_and_version(server):
    assert requests.get(server.url + "/v1/snapshot", timeout=3).status_code == 401
    assert requests.get(server.url + "/v1/snapshot", headers={**server.headers,"Host":"evil.test"}, timeout=3).status_code == 403
    command = server.request("strategy.create", "blocked", class_name="PaperHeartbeatStrategy")
    for field, value, status in [("environment","REAL",403),("action","live.enable",403),
                                  ("expires_at",time.time()-1,409),("engine_epoch","old",409)]:
        bad = dict(command, command_id=uuid.uuid4().hex, **{field:value})
        response = requests.post(server.url+"/v1/commands", headers=server.headers, json=bad, timeout=5)
        assert response.status_code == status, response.text
    conflict = server.send(dict(command, expected_version=-1))
    assert conflict["state"] == "failed"
    browser = requests.Session()
    login = browser.post(server.url+"/v1/session", json={"token":server.token},
                         headers={"Origin":server.url}, timeout=3)
    assert login.status_code == 200
    assert "HttpOnly" in login.headers["set-cookie"]
    assert browser.get(server.url+"/v1/snapshot", timeout=3).status_code == 200
    response = browser.post(server.url+"/v1/commands", json=command,
                            headers={"Origin":"https://evil.test","X-Paper-Client":"terminal-v1"}, timeout=3)
    assert response.status_code == 403
    response = browser.post(server.url+"/v1/commands", json=command, timeout=3)
    assert response.status_code == 403


def test_store_does_not_replay_commands_after_crash(tmp_path):
    path = tmp_path / "control.sqlite"
    store = RuntimeStore(path)
    body = dict(command_id="abc",environment="PAPER",account_id="SIM",server_id=store.server_id,
                engine_epoch="one",expected_version=1,expires_at=time.time()+30,
                action="strategy.start",strategy_id="one")
    store.receive(body,"one")
    store.finish("abc","running")
    store.close()
    restarted = RuntimeStore(path)
    assert restarted.get("abc")["state"] == "unknown"
    same, new = restarted.receive(body,"two")
    assert not new and same["state"] == "unknown"
    restarted.close()


def test_api_restart_pause_and_viewer_exit_leave_core_running(server):
    assert server.send(server.request("strategy.create", "survivor", class_name="PaperHeartbeatStrategy",
        parameters={"hold_seconds":2,"flat_seconds":1,"max_round_trips":3}))["state"] == "succeeded"
    assert server.send(server.request("strategy.init", "survivor"))["state"] == "succeeded"
    assert server.send(server.request("strategy.start", "survivor"))["state"] == "succeeded"
    before = eventually(lambda: server.snapshot() if server.snapshot()["positions"] else None)
    assert server.send(server.request("strategy.stop", "survivor"))["state"] == "failed"
    assert server.send(server.request("strategy.pause", "survivor"))["state"] == "succeeded"
    api_pid = requests.get(server.url+"/health/live", timeout=3).json()["api_pid"]
    os.kill(api_pid, signal.SIGTERM)
    after = eventually(lambda: server.snapshot())
    assert after["core_pid"] == before["core_pid"]
    assert after["engine_epoch"] == before["engine_epoch"]
    eventually(lambda: not server.snapshot()["positions"] and len(server.snapshot()["fills"]) == 2)
    time.sleep(1.5)
    assert len(server.snapshot()["fills"]) == 2  # paused cannot reopen
    report = server.root / "viewer.json"
    command = [sys.executable, str(ROOT/"scripts/run_paper_remote_gui.py"), "--url", server.url,
               "--data-root",str(server.root),"--smoke-report",str(report),"--capture",str(server.root/"viewer.png")]
    viewer = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=35,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    assert viewer.returncode == 0, viewer.stdout + viewer.stderr + (report.read_text(encoding="utf-8") if report.exists() else "")
    observed = json.loads(report.read_text(encoding="utf-8"))
    assert observed["connected"] and observed["manager"] and not observed["local_execution_created"]
    assert not observed["console_errors"]
    after_close = server.snapshot()
    assert after_close["core_pid"] == before["core_pid"]
    assert after_close["strategies"][0]["variables"]["trading"]
    count = after_close["tick_count"]
    time.sleep(.7)
    assert server.snapshot()["tick_count"] > count
    assert server.send(server.request("strategy.stop", "survivor"))["state"] == "succeeded"


def test_core_kill_restores_positions_without_auto_start(server):
    assert server.send(server.request("strategy.create", "recovery", class_name="PaperHeartbeatStrategy",
        parameters={"hold_seconds":60,"flat_seconds":1,"max_round_trips":1}))["state"] == "succeeded"
    assert server.send(server.request("strategy.init", "recovery"))["state"] == "succeeded"
    assert server.send(server.request("strategy.start", "recovery"))["state"] == "succeeded"
    before = eventually(lambda: server.snapshot() if server.snapshot()["positions"] else None)
    os.kill(before["core_pid"], signal.SIGTERM)
    server.process.wait(timeout=20)
    restarted = RunningServer(server.root)
    try:
        after = eventually(lambda: restarted.snapshot() if restarted.snapshot()["market_fresh"] else None)
        assert after["server_id"] == before["server_id"]
        assert after["engine_epoch"] != before["engine_epoch"]
        assert after["recovery_blocked"] and after["runtime_state"] == "BLOCKED"
        assert after["positions"][0]["qty"] == before["positions"][0]["qty"]
        assert not after["strategies"][0]["variables"]["trading"]
        assert restarted.send(restarted.request("strategy.init","recovery"))["state"] == "failed"
        assert restarted.send(restarted.request("strategy.start","recovery"))["state"] == "failed"
        time.sleep(.7)
        assert len(restarted.snapshot()["fills"]) == 1
        command = restarted.request("recovery.close", position_id=after["positions"][0]["id"])
        result = restarted.send(command)
        assert result["state"] == "succeeded", result
        flat = eventually(lambda: restarted.snapshot() if not restarted.snapshot()["positions"] else None)
        assert len(flat["fills"]) == 2
        assert len({o["id"] for o in flat["orders"]}) == 2
        assert len({f["id"] for f in flat["fills"]}) == 2
        assert not flat["strategies"][0]["variables"]["trading"]
        assert flat["recovery_blocked"]  # explicit remove/recreate required after flatten
        assert restarted.send(command) == result  # no duplicate close
        assert restarted.send(restarted.request("strategy.remove","recovery"))["state"] == "succeeded"
        assert not restarted.snapshot()["recovery_blocked"]
    finally:
        restarted.stop()


def test_real_callback_failures_and_private_entry_traps(tmp_path):
    env = dict(os.environ,PYTHONUTF8="1")
    result = subprocess.run([sys.executable,str(ROOT/"tests/paper_server_callback_probe.py"),str(tmp_path)],
        cwd=ROOT,env=env,capture_output=True,text=True,timeout=30,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    assert result.returncode == 0, result.stdout+result.stderr
    assert '"private_traps": 12' in result.stdout


def test_second_writer_rejected(server):
    before = server.snapshot()
    child = subprocess.run([sys.executable,str(ROOT/"scripts/run_paper_server.py"),"--role","core",
        "--data-root",str(server.root),"--offline"],cwd=ROOT,capture_output=True,text=True,timeout=15)
    assert child.returncode != 0
    assert "锁" in child.stderr or "lock" in child.stderr.lower(),child.stderr
    assert server.snapshot()["core_pid"] == before["core_pid"]


def test_durable_order_sequence_and_corrupt_ledger_rejection(tmp_path):
    from ai_quant_factors.bitget.server.recovery import validate_ledger
    store=RuntimeStore(tmp_path/"control.sqlite")
    identities=[store.allocate_order_id(),store.allocate_order_id()]
    store.close()
    store=RuntimeStore(tmp_path/"control.sqlite")
    identities.append(store.allocate_order_id())
    assert len(set(identities)) == 3
    assert identities[-1].endswith("_3")
    store.close()
    ledger=tmp_path/"bad.json"
    ledger.write_text('{"schema_version":2,"initial_balance":NaN}',encoding="utf-8")
    with pytest.raises(RuntimeError,match="账本校验失败"):
        validate_ledger(ledger)
    assert "NaN" in ledger.read_text()  # never silently reset


def test_actual_remote_frontend_create_init_start_stop_and_reconnect(server):
    report=server.root/"ui-probe.json"
    child=subprocess.run([sys.executable,str(ROOT/"tests/paper_remote_ui_probe.py"),server.url,
        str(server.root),str(report)],cwd=ROOT,capture_output=True,text=True,timeout=45,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    assert child.returncode == 0, child.stdout+child.stderr+(report.read_text(encoding="utf-8") if report.exists() else "")
    data=json.loads(report.read_text(encoding="utf-8"))
    assert data["passed"] and data["manual_disabled"] and data["qt_bridge_absent"]
    assert data["token_storage"] == []
    assert not data["console_errors"]
    before=server.snapshot()
    viewer=subprocess.Popen([sys.executable,str(ROOT/"scripts/run_paper_remote_gui.py"),"--url",server.url,
        "--data-root",str(server.root)],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        time.sleep(2)
        assert viewer.poll() is None
        viewer.kill()
        viewer.wait(timeout=5)
        after=server.snapshot()
        assert after["core_pid"] == before["core_pid"] and after["engine_epoch"] == before["engine_epoch"]
        assert after["tick_count"] > before["tick_count"]
        assert len(after["fills"]) == 2
    finally:
        if viewer.poll() is None:
            viewer.kill()


def test_pending_order_pause_restart_releases_reservation_without_reusing_id(server):
    assert server.send(server.request("strategy.create","pending",class_name="PaperHeartbeatStrategy",
        parameters={"crossing_bps":-5000.0,"hold_seconds":60,"flat_seconds":1,"max_round_trips":1}))["state"] == "succeeded"
    assert server.send(server.request("strategy.init","pending"))["state"] == "succeeded"
    assert server.send(server.request("strategy.start","pending"))["state"] == "succeeded"
    initial=eventually(lambda: server.snapshot() if any(o["active"] for o in server.snapshot()["orders"]) else None)
    assert not initial["fills"]
    assert server.send(server.request("strategy.pause","pending"))["state"] == "succeeded"
    eventually(lambda: not any(o["active"] for o in server.snapshot()["orders"]))
    assert server.send(server.request("strategy.resume","pending"))["state"] == "succeeded"
    pending=eventually(lambda: server.snapshot() if any(o["active"] for o in server.snapshot()["orders"]) else None)
    old_ids={o["id"] for o in pending["orders"]}
    os.kill(pending["core_pid"],signal.SIGTERM)
    server.process.wait(timeout=20)
    restarted=RunningServer(server.root)
    try:
        restored=eventually(lambda: restarted.snapshot() if restarted.snapshot()["market_fresh"] else None)
        assert restored["recovery_blocked"] and not restored["fills"] and not restored["positions"]
        assert not any(o["active"] for o in restored["orders"])
        assert {o["id"] for o in restored["orders"]} == old_ids
        assert restarted.send(restarted.request("strategy.remove","pending"))["state"] == "succeeded"
        assert restarted.send(restarted.request("strategy.create","new",class_name="PaperHeartbeatStrategy",
            parameters={"hold_seconds":1,"flat_seconds":1,"max_round_trips":1}))["state"] == "succeeded"
        assert restarted.send(restarted.request("strategy.init","new"))["state"] == "succeeded"
        assert restarted.send(restarted.request("strategy.start","new"))["state"] == "succeeded"
        final=eventually(lambda: restarted.snapshot() if len(restarted.snapshot()["fills"])==2 else None)
        assert len({o["id"] for o in final["orders"]}) == len(old_ids)+2
        assert not old_ids.intersection({f["id"] for f in final["fills"]})
    finally:
        restarted.stop()
