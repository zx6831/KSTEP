"""Durable PAPER strategy trigger scores reconstructed outside the execution core."""
import json
import logging
import math
import sqlite3
import time
from collections import OrderedDict
from contextlib import closing, nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, RLock, Thread
from types import SimpleNamespace

from ..market_storage import resolve_runtime_archive
from ..strategy_catalog import normalized_strategy_symbol
from ..trigger_presentation import with_entry_cooldown

STEP = 15 * 60
DAY = 24 * 60 * 60
HOUR = 60 * 60
V13 = "BtcUsdtV13StrictStrategy"
V14 = "BtcUsdtV14DualCoreStrategy"
SUPPORTED = {V13, V14}
logger = logging.getLogger(__name__)


class ArchivePending(ValueError):
    """The closed-minute archive has yet to reach the current decision."""


class ReplayMismatch(ValueError):
    """Archived inputs could not explain the recorded strategy state."""


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("策略历史需要带时区的时间")
    return stamp.timestamp()


def read_db(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2))


def same_lots(a, b):
    return math.isclose(a, b, rel_tol=0, abs_tol=1e-10)


def reason_label(reason):
    labels = {
        "core_entry": "主仓开仓",
        "core_entry+tactical_entry": "主仓+战术仓开仓",
        "tactical_entry": "战术加仓",
        "tactical_exit": "战术退出",
        "core_5atr_stop": "5 ATR 止损",
        "core_trend_exit": "主趋势退出",
        "core_time_exit": "超时退出",
        "core_profit_lock_75pct": "盈利保护减仓",
        "soft_drawdown_cut_50pct": "账户回撤减仓",
    }
    if reason.startswith(('core1_', 'core2_')) or '+core' in reason:
        parts = []
        for part in reason.split('+'):
            if part.startswith(('core1_', 'core2_')):
                slot, suffix = part.split('_', 1)
                parts.append('第' + slot[-1] + '主仓 · ' + labels.get('core_' + suffix, suffix))
            else:
                parts.append(labels.get(part, part))
        return ' / '.join(parts)
    return labels.get(reason, reason)


def action_label(reason, previous, target, symbol="BTCUSDT"):
    side = "多" if (previous or target) > 0 else "空"
    if not previous:
        verb = "开"
    elif abs(target) > abs(previous):
        verb = "加"
    else:
        verb = "减" if target else "平"
    unit = normalized_strategy_symbol(symbol).removesuffix("USDT")
    size = f"{abs(target - previous):g} {unit}".strip()
    return f"{verb}{side} {size} · {reason_label(reason)}"


class ArchivedFeatures:
    """Extend verified minute input without reprocessing the warmup on every request."""

    def __init__(self, archive, first, warmup_days):
        from strategies.btcusdt_v13_strict_vnpy_adapter.runtime import FeatureEngine

        self.archive = archive
        self.key = (first, warmup_days)
        self.engine = FeatureEngine()
        self.features = {}
        # The first complete decision closes shortly after the initial history read.
        self.next_minute = (first - STEP - warmup_days * DAY) * 1000

    def load(self, latest):
        upper = latest * 1000
        if self.next_minute >= upper:
            return
        if not self.archive.is_file():
            raise ArchivePending("等待此合约的分钟归档")
        with read_db(self.archive) as db:
            rows = db.execute(
                "SELECT timestamp_ms,open,high,low,close FROM candles "
                "WHERE timestamp_ms>=? AND timestamp_ms<? ORDER BY timestamp_ms",
                (self.next_minute, upper),
            )
            for stamp, o, h, l, c in rows:
                if stamp != self.next_minute:
                    raise ArchivePending("分钟归档暂有缺口，等待补齐")
                feature = self.engine.update_minute(SimpleNamespace(
                    datetime=datetime.fromtimestamp(stamp / 1000, timezone.utc),
                    open_price=o, high_price=h, low_price=l, close_price=c,
                ))
                if feature and (closed := int(feature.when.timestamp())) >= self.key[0]:
                    self.features[closed] = feature
                self.next_minute = stamp + 60_000
        if self.next_minute < upper:
            raise ArchivePending("等待最新已收盘分钟线进入服务器归档")


class EquityReplay:
    """Reconstruct single-symbol equity from posted cash flows and actual fills."""

    def __init__(self, ledger, symbol, owner):
        self.cash = float(ledger["initial_balance"])
        self.quantity = 0.0
        self.owner = owner
        self.events = []
        self.symbol = normalized_strategy_symbol(symbol)
        for fill in ledger["fills"]:
            fill_symbol = normalized_strategy_symbol(fill.get("symbol"))
            fill_owner = fill.get("strategy_owner") or fill.get("owner")
            if fill_symbol != self.symbol and (fill_symbol or fill_owner != self.owner):
                continue
            signed = float(fill["volume"]) * (1 if fill["direction"] in {"多", "Long", "long"} else -1)
            self.events.append((timestamp(fill["time"]), signed, -signed * fill["price"] - fill["fee"], fill))
        self.events.extend((timestamp(row["time"]), 0.0, row["amount"], None) for row in ledger["cashflows"])
        self.events.sort(key=lambda row: row[0])
        self.index = 0

    def advance(self, limit):
        owned = []
        while self.index < len(self.events) and self.events[self.index][0] < limit:
            stamp, qty, cash, fill = self.events[self.index]
            self.quantity += qty
            self.cash += cash
            if fill and (fill.get("strategy_owner") or fill.get("owner")) == self.owner:
                owned.append({"time": stamp, "quantity": qty, "price": fill["price"], "symbol": self.symbol})
            self.index += 1
        return owned

    def equity(self, price):
        return self.cash + self.quantity * price


def replay(name, symbol, ledger, features, decisions, terminal, checkpoint):
    from strategies.btcusdt_v13_strict_vnpy_adapter.runtime import V13Runtime

    from .trigger_score import trigger_score

    account = EquityReplay(ledger, symbol, "CtaStrategy_" + name)
    runtime = V13Runtime(ledger["initial_balance"], terminal["cost"])
    if terminal.get('schema') == 14:
        from strategies.btcusdt_v14_dual_core.runtime import V14Runtime
        runtime = V14Runtime(ledger['initial_balance'], terminal['cost'])
    for key in ("step_size", "min_qty", "min_notional"):
        setattr(runtime, key, terminal[key])
    if checkpoint:
        runtime.restore_state(checkpoint)
    else:
        runtime.index = terminal["index"] - (decisions[-1] - decisions[0]) // STEP - 1
        account.advance(decisions[0])
        if (first_feature := features.get(decisions[0])) is None:
            raise ArchivePending("归档指标尚未满足策略预热要求")
        runtime.equity = runtime.equity_peak = account.equity(first_feature.price)

    rows = []
    for stamp in decisions:
        feature = features.get(stamp)
        if feature is None:
            raise ArchivePending("归档指标尚未满足策略预热要求")
        account.advance(stamp)
        if stamp == decisions[-1]:
            feature = replace(feature, price=terminal["previous_price"])
        previous = runtime.target_qty
        terminal_qty = terminal["core_qty"] + terminal["tactical_qty"]
        marked_equity = account.equity(feature.price)
        if stamp == decisions[-1] and same_lots(previous, terminal_qty):
            marked_equity = terminal["equity"]
        elapsed = max(1, (stamp - int(timestamp(runtime.last_when))) // STEP) if runtime.last_when else 1
        index = runtime.index + elapsed
        score = trigger_score(dict(runtime.state_dict(), equity=marked_equity, index=index), feature)[0]
        decision = runtime.step(feature, account_equity=marked_equity)
        change = decision.target_qty - previous
        orders = account.advance(stamp + STEP)
        if not same_lots(change, sum(order["quantity"] for order in orders)):
            raise ReplayMismatch(f"{feature.when.isoformat()} 的复算仓位变动与成交账本不符")
        acted = not same_lots(change, 0)
        if acted != (score["score"] == 100):
            raise ReplayMismatch("评分满值与复算目标变化不一致")
        if runtime.core_entry_bar == terminal["core_entry_bar"] and runtime.core_qty and not previous:
            runtime.core_entry = terminal["core_entry"]
            runtime.core_entry_atr = terminal["core_entry_atr"]
            runtime.total_fraction = terminal["total_fraction"]
        rows.append({"time": stamp, "symbol": account.symbol, "price": feature.price, "score": score["score"], "action": score["action"],
                         "condition": score["condition"], "trade": action_label(decision.reason, previous, decision.target_qty, symbol=account.symbol)
                         if acted else "", "fills": orders, "source": "archive_replay"})
    if any(not same_lots(getattr(runtime, key), terminal[key])
           for key in (("core_qty", "tactical_qty", "cool_until", "tactical_cool_until", "index") +
                       (('core1_qty', 'core2_qty', 'second_used', 'last_primary_cut') if terminal.get('schema') == 14 else ()))):
        raise ReplayMismatch("复算分仓或冷却期与服务器决策状态不一致")
    return rows


class TriggerHistory:
    def __init__(self, root, snapshot, *, start_worker=True):
        self.root = Path(root)
        self.snapshot = snapshot
        self.lock = RLock()
        self.stop = Event()
        self.refresh_event = Event()
        self.worker = None
        self.features = None
        self.feature_symbol = "BTCUSDT"
        self._feature_cache = OrderedDict()
        self.path = self.root / "cta_trigger_progress.sqlite"
        with closing(self.database()) as db, db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS samples(
                    instance TEXT NOT NULL, time INTEGER NOT NULL, point TEXT NOT NULL,
                    PRIMARY KEY(instance, time));
                CREATE TABLE IF NOT EXISTS checkpoints(
                    instance TEXT PRIMARY KEY, time INTEGER NOT NULL, runtime TEXT NOT NULL,
                    warning TEXT NOT NULL);
            """)
        if start_worker:
            self.worker = Thread(target=self.hourly, name="cta-trigger-history", daemon=True)
            self.worker.start()

    def database(self):
        return sqlite3.connect(self.path, timeout=3)

    def hourly(self):
        while not self.stop.is_set():
            self.refresh_event.clear()
            started = time.monotonic()
            for _ in range(5):
                try:
                    state = self.snapshot()
                    pending = False
                    for strategy in state.get("strategies", []):
                        if strategy.get("className") in SUPPORTED:
                            result = self.page(strategy, sync=True)
                            pending |= result["status"] == "waiting"
                    if not pending:
                        break
                except Exception:
                    logger.exception("CTA signal history refresh failed")
                if self.stop.wait(20):
                    return
            self.refresh_event.wait(max(0, HOUR - (time.monotonic() - started)))

    def close(self):
        self.stop.set()
        self.refresh_event.set()
        if self.worker:
            self.worker.join(timeout=8)

    def deployment(self, strategy, latest, index):
        with read_db(self.root / "control.sqlite") as db:
            rows = db.execute(
                """SELECT id,updated,json_extract(request,'$.action') FROM commands
                   WHERE state='succeeded' AND json_extract(request,'$.strategy_id')=?
                   ORDER BY updated, id""",
                (strategy,),
            ).fetchall()
        create = max((i for i, row in enumerate(rows) if row[2] == "strategy.create"), default=-1)
        if create < 0:
            raise ReplayMismatch("找不到此策略实例的创建记录")
        first = latest - index * STEP
        return f"{rows[create][0]}:{first}", first, rows[create:]

    @staticmethod
    def decision_times(first, latest, lifecycle):
        active = False
        commands = iter(lifecycle)
        command = next(commands, None)
        times = []
        for stamp in range(first, latest + 1, STEP):
            while command and command[1] <= stamp:
                action = command[2]
                if action in {"strategy.start", "strategy.resume", "strategy.pause"}:
                    active = True
                elif action in {"strategy.stop", "strategy.remove", "strategy.edit", "strategy.create"}:
                    active = False
                command = next(commands, None)
            if active:
                times.append(stamp)
        return times

    def page(self, strategy, *, before=None, sync=False):
        if before is not None and (type(before) is not int or before < 1):
            raise ValueError("历史触发进度游标无效")
        if strategy.get("className") not in SUPPORTED:
            return {"status": "unsupported", "message": "此策略未提供触发进度", "points": [], "has_more": False}
        terminal = json.loads(strategy.get("variables", {}).get("runtime_state") or "{}")
        if not terminal.get("last_when"):
            return {"status": "empty", "message": "等待策略完成第一个决策周期", "points": [], "has_more": False}
        latest = int(timestamp(terminal["last_when"]))
        symbol = normalized_strategy_symbol(strategy.get("symbol"))
        try:
            instance, first, lifecycle = self.deployment(strategy["name"], latest, terminal["index"])
            # Legacy samples used the BTC archive. Preserve them for BTC deployments.
            if symbol and symbol != "BTCUSDT":
                instance = f"{instance}:{symbol}"
        except ReplayMismatch as exc:
            return {"status": "incomplete", "message": str(exc), "points": [], "has_more": False, "latest_decision": latest}
        # Replay owns the feature engine lock. WAL readers must stay independent
        # so an HTTP page never queues behind a 90-day warmup.
        with (self.lock if sync else nullcontext()), closing(self.database()) as db, db:
            if not sync:
                db.execute('BEGIN')
            saved = db.execute("SELECT time,runtime,warning FROM checkpoints WHERE instance=?", (instance,)).fetchone()
            status, message = "ready", saved[2] if saved else ""
            if message:
                status = "incomplete"
            if not sync and (saved is None or saved[0] < latest):
                status = "waiting"
                message = message or "触发记录正在后台补算，请稍后刷新"
                self.refresh_event.set()
            if sync and (saved is None or saved[0] < latest):
                try:
                    self.catch_up(db, instance, strategy, terminal, first, latest, lifecycle, saved)
                    status, message = "ready", ""
                except ArchivePending as exc:
                    status, message = "waiting", str(exc)
                except ReplayMismatch as exc:
                    message = str(exc)
                    if time.time() - latest < 120:
                        status = "waiting"
                    else:
                        status = "incomplete"
                        # Keep verified samples, then resume from a known live state.
                        self.checkpoint(db, instance, latest, terminal, message)
            upper = min(latest + 1, before) if before else latest + 1
            cutoff = upper - DAY
            points = [json.loads(row[0]) for row in db.execute(
                "SELECT point FROM samples WHERE instance=? AND time>=? AND time<? ORDER BY time",
                (instance, cutoff, upper),
            )]
            older = db.execute(
                "SELECT max(time) FROM samples WHERE instance=? AND time<?",
                (instance, cutoff),
            ).fetchone()[0]
        for point in points:
            point["symbol"] = symbol
            for fill in point.get("fills", []):
                fill["symbol"] = symbol
        points = with_entry_cooldown(points, terminal, latest)
        return {"instance": instance, "points": points, "has_more": older is not None,
                    "before": (points[0]["time"] if points else older + 1) if older is not None else None,
                    "latest_decision": latest, "status": status, "message": message}

    @staticmethod
    def checkpoint(db, instance, latest, terminal, warning):
        db.execute("INSERT INTO checkpoints VALUES(?,?,?,?) ON CONFLICT(instance) DO UPDATE SET "
                   "time=excluded.time,runtime=excluded.runtime,warning=excluded.warning "
                   "WHERE excluded.time>=checkpoints.time",
                   (instance, latest, json.dumps(terminal, allow_nan=False), warning))

    def catch_up(self, db, instance, strategy, terminal, first, latest, lifecycle, saved):
        symbol = normalized_strategy_symbol(strategy.get("symbol"))
        if not symbol:
            raise ReplayMismatch("策略合约无效，无法选择分钟归档")
        warmup = max(14, int(strategy["parameters"].get("warmup_days", 90)))
        key = (symbol, first, warmup)
        archive = resolve_runtime_archive(self.root, symbol)
        if (self.features is None or (self.feature_symbol, *self.features.key) != key
                or getattr(self.features, "archive", archive) != archive):
            features = self._feature_cache.pop(key, None)
            if features is None or features.archive != archive:
                features = ArchivedFeatures(archive, first, warmup)
            self._feature_cache[key] = features
            if len(self._feature_cache) > 4:
                self._feature_cache.popitem(last=False)
            self.features, self.feature_symbol = features, symbol
        self.features.load(latest)
        after = saved[0] if saved else first - STEP
        decisions = [stamp for stamp in self.decision_times(first, latest, lifecycle) if stamp > after]
        if not decisions or decisions[-1] != latest:
            raise ReplayMismatch("服务器实例启停记录与最新决策时间无法对齐")
        ledger = json.loads((self.root / ".vntrader/paper_equity.json").read_text(encoding="utf-8"))
        if (stamp := ledger.get("history_started_at")) and timestamp(stamp) > decisions[0]:
            raise ReplayMismatch("模拟账本已重置，旧决策权益无法复原")
        rows = replay(strategy["name"], strategy["symbol"], ledger, self.features.features, decisions,
                      terminal, json.loads(saved[1]) if saved else None)
        db.executemany("INSERT OR IGNORE INTO samples VALUES(?,?,?)",
                       ((instance, row["time"], json.dumps(row, ensure_ascii=False, allow_nan=False)) for row in rows))
        self.checkpoint(db, instance, latest, terminal, "")
