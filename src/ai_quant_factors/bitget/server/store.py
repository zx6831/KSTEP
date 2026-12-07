"""Small durable command/config store. No trading or GUI dependencies."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
ACTIONS = {
    "strategy.create", "strategy.init", "strategy.start", "strategy.pause",
    "strategy.resume", "strategy.stop", "strategy.remove", "recovery.close", "recovery.ack",
    "strategy.edit",
    "manual.order", "manual.cancel", "manual.cancel_all", "margin.commit", "account.configure",
    "market.reconnect", "job.start", "job.cancel",
}


class ProtocolError(ValueError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class RuntimeStore:
    def __init__(self, path: Path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS commands(
                id TEXT PRIMARY KEY, hash TEXT NOT NULL, request TEXT NOT NULL,
                state TEXT NOT NULL, result TEXT NOT NULL, updated REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS strategies(
                name TEXT PRIMARY KEY,class_name TEXT NOT NULL,parameters TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                symbol TEXT NOT NULL DEFAULT 'BITGET_USDT-FUTURES_BTCUSDT.GLOBAL');
        """)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(strategies)").fetchall()}
        if "symbol" not in cols:
            self.db.execute(
                "ALTER TABLE strategies ADD COLUMN symbol TEXT NOT NULL DEFAULT 'BITGET_USDT-FUTURES_BTCUSDT.GLOBAL'"
            )
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO meta VALUES('server_id',?)", (uuid.uuid4().hex,))
            self.db.execute("INSERT OR IGNORE INTO meta VALUES('registry_version','1')")
            self.db.execute("INSERT OR IGNORE INTO meta VALUES('order_sequence','0')")
            self.db.execute("INSERT OR IGNORE INTO meta VALUES('engine_generation','0')")
            self.db.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='engine_generation'")
            # Nothing accepted by a previous process is automatically replayed.
            self.db.execute(
                "UPDATE commands SET state='failed',result=?,updated=? WHERE state='accepted'",
                (encoded({"message": "核心重启取消了尚未派发的命令；未自动重放"}), time.time()),
            )
            self.db.execute(
                "UPDATE commands SET state='unknown',result=?,updated=? WHERE state='running'",
                (encoded({"message": "核心执行期间中断；请核对实际状态，禁止自动重发"}), time.time()),
            )
        self.server_id = self.db.execute("SELECT value FROM meta WHERE key='server_id'").fetchone()[0]
        self.engine_generation=int(self.db.execute("SELECT value FROM meta WHERE key='engine_generation'").fetchone()[0])

    @property
    def registry_version(self):
        with self.lock:
            return int(self.db.execute("SELECT value FROM meta WHERE key='registry_version'").fetchone()[0])

    def strategies(self):
        with self.lock:
            return [dict(name=r[0], class_name=r[1], parameters=json.loads(r[2]), version=r[3], symbol=r[4])
                    for r in self.db.execute("SELECT name, class_name, parameters, version, symbol FROM strategies ORDER BY name")]

    def put_strategy(self, name, class_name, parameters, symbol="BITGET_USDT-FUTURES_BTCUSDT.GLOBAL"):
        with self.lock, self.db:
            self.db.execute("INSERT INTO strategies(name, class_name, parameters, version, symbol) VALUES(?,?,?,1,?)",
                            (name, class_name, encoded(parameters), symbol))
            self.db.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='registry_version'")

    def bump(self, name):
        with self.lock, self.db:
            self.db.execute("UPDATE strategies SET version=version+1 WHERE name=?", (name,))

    def edit_strategy(self,name,parameters):
        with self.lock,self.db:
            self.db.execute('UPDATE strategies SET parameters=?,version=version+1 WHERE name=?',(encoded(parameters),name))

    def remove_strategy(self, name):
        with self.lock, self.db:
            self.db.execute("DELETE FROM strategies WHERE name=?", (name,))
            self.db.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='registry_version'")

    def get(self, command_id):
        with self.lock:
            row = self.db.execute(
                "SELECT id,request,state,result,updated FROM commands WHERE id=?", (command_id,)
            ).fetchone()
            if row is None:
                return None
            return dict(command_id=row[0], request=json.loads(row[1]), state=row[2],
                        result=json.loads(row[3]), updated_at=row[4])

    def receive(self, request, epoch):
        if not isinstance(request, dict):
            raise ProtocolError("命令必须是JSON对象", 400)
        command_id = request.get("command_id", "")
        if not isinstance(command_id, str) or not ID.fullmatch(command_id):
            raise ProtocolError("command_id无效", 400)
        try:
            body = encoded(request)
        except (ValueError, TypeError):
            raise ProtocolError("命令含有非法数值", 400) from None
        if len(body.encode()) > 32768:
            raise ProtocolError("命令过大", 413)
        digest = hashlib.sha256(body.encode()).hexdigest()
        with self.lock:
            previous = self.db.execute("SELECT hash FROM commands WHERE id=?", (command_id,)).fetchone()
            if previous:
                if previous[0] != digest:
                    raise ProtocolError("同一command_id不能使用不同参数")
                return self.get(command_id), False
            if request.get("environment") != "PAPER" or request.get("account_id") != "SIM":
                raise ProtocolError("本服务仅允许独立PAPER账户", 403)
            if request.get('view','PAPER')!='PAPER':
                raise ProtocolError('REAL账户视图为只读，禁止交易性命令',403)
            if request.get("server_id") != self.server_id or request.get("engine_epoch") != epoch:
                raise ProtocolError("服务身份或运行代次已变化，请重新同步")
            if request.get("action") not in ACTIONS:
                raise ProtocolError("不支持该操作；实盘和手动开仓入口未启用", 403)
            expiry = request.get("expires_at")
            if isinstance(expiry, bool) or not isinstance(expiry, (int, float)):
                raise ProtocolError("expires_at无效", 400)
            if not time.time() < expiry <= time.time() + 120:
                raise ProtocolError("命令已过期或有效期超过120秒")
            if type(request.get("expected_version")) is not int:
                raise ProtocolError("expected_version必须是整数", 400)
            with self.db:
                self.db.execute("INSERT INTO commands VALUES(?,?,?,?,?,?)",
                                (command_id, digest, body, "accepted", "{}", time.time()))
            return self.get(command_id), True

    def finish(self, command_id, state, message="", **result):
        with self.lock, self.db:
            self.db.execute("UPDATE commands SET state=?,result=?,updated=? WHERE id=?",
                            (state, encoded(dict(message=message, **result)), time.time(), command_id))
        return self.get(command_id)

    def close(self):
        self.db.close()

    def allocate_order_id(self):
        # Commit before publishing an order, including orders that never fill.
        with self.lock, self.db:
            self.db.execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='order_sequence'")
            number = self.db.execute("SELECT value FROM meta WHERE key='order_sequence'").fetchone()[0]
        return "S" + self.server_id + "_" + number
