"""Scoped account-management operations: preview, one write, durable readback."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid
import requests

from vnpy.event import Event
from vnpy.trader.constant import Direction
from .private import OrderOutcomeUnknown, PrivateRequestRejected, actual_account_data, private_list_rows

EVENT_MARGIN_OPERATION = "eBitgetMarginOperation"
PENDING = {"submitting", "confirming", "unknown"}


def decimal_value(value, *, positive=True):
    try:
        if isinstance(value, bool):
            raise ValueError("数值无效")
        result = Decimal(str(value))
        if not result.is_finite() or (positive and result <= 0):
            raise ValueError("数值必须为有限正数")
        return result
    except (InvalidOperation, TypeError):
        raise ValueError("数值无效") from None


def number_text(value):
    return format(decimal_value(value, positive=False), "f").rstrip("0").rstrip(".") if "." in format(decimal_value(value, positive=False), "f") else format(decimal_value(value, positive=False), "f")


@dataclass(frozen=True)
class ManagementScope:
    symbol: str
    margin_mode: str
    pos_side: str
    category: str = "USDT-FUTURES"

    def __post_init__(self):
        symbol = self.symbol.removeprefix("BITGET_USDT-FUTURES_")
        if not re.fullmatch(r"[A-Z0-9_]{2,40}", symbol) or self.category != "USDT-FUTURES":
            raise ValueError("当前仅支持已接入的 USDT 合约")
        if self.margin_mode not in {"crossed", "isolated"}:
            raise ValueError("请选择全仓或逐仓")
        if self.margin_mode == "crossed" and self.pos_side != "both":
            raise ValueError("全仓杠杆按合约多空共享，不能只修改一侧")
        if self.margin_mode == "isolated" and self.pos_side not in {"long", "short"}:
            raise ValueError("逐仓必须选择多仓或空仓")
        object.__setattr__(self, "symbol", symbol)

    def payload_scope(self):
        return dict(category=self.category, symbol=self.symbol, marginMode=self.margin_mode)

    def to_dict(self):
        return dict(symbol=self.symbol, margin_mode=self.margin_mode, pos_side=self.pos_side, category=self.category)


class ManagementJournal:
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        if not self.path.exists():
            return None
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("status") not in PENDING | {"confirmed", "failed"}:
            raise ValueError("保证金操作记录无效，请保留文件并核对账户")
        return data

    def write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(self.path)

    @contextmanager
    def lock(self):
        """The OS releases this lock on process death; the pending journal remains."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a+b") as handle:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise RuntimeError("另一进程正在调整杠杆或保证金") from None
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class MarginManagementService:
    def __init__(self, gateway, *, journal_path=None, attempts=4, poll_delay=.3,
                 clock=time.monotonic, sleep=time.sleep):
        self.gateway = gateway
        self.main_engine = None
        self.attempts, self.poll_delay = attempts, poll_delay
        self.clock, self.sleep = clock, sleep
        self._lock = threading.Lock()
        self.running = False
        self.quote = None
        self.journal = ManagementJournal(journal_path or Path.cwd()/".vntrader"/"bitget_margin_operation.json")
        try:
            self.state = self.journal.read() or {"status": "idle", "message": "请选择操作范围并预览变更"}
        except Exception as exc:
            self.state = {"status": "unknown", "message": str(exc), "invalid_journal": True}

    def bind(self, main_engine):
        self.main_engine = main_engine

    @property
    def blocking(self):
        return self.running or self.state.get("status") in PENDING

    def _emit(self):
        self.gateway.event_engine.put(Event(EVENT_MARGIN_OPERATION, deepcopy(self.state)))

    def _load_pending(self):
        data = self.journal.read()
        if data and data.get("status") in PENDING:
            self.state = data
            return True
        return False

    @contextmanager
    def _work(self):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("已有杠杆/保证金操作正在处理")
        self.running = True
        try:
            with self.gateway.margin_io_lock, self.journal.lock():
                yield
        finally:
            self.running = False
            self._lock.release()
            self._emit()

    def _client_context(self):
        g = self.gateway
        if not g.live_trading_enabled or g.private_client is None or not g.private_state_ready:
            raise RuntimeError("请先完成 BITGET 账户路由与持仓同步")
        if getattr(g.private_client, "demo", g.server == "DEMO") != (g.server == "DEMO"):
            raise RuntimeError("账户客户端与 REAL/DEMO 环境不一致")
        return g.private_client, g.live_generation, g.server

    def _assert_same_context(self, client, generation, environment):
        if (self.gateway.private_client is not client or self.gateway.live_generation != generation
                or self.gateway.server != environment or not self.gateway.live_trading_enabled):
            raise RuntimeError("账户路由已变化，请重新预览")

    def _strategy_guard(self):
        if self.main_engine is None or not callable(getattr(self.main_engine, "get_engine", None)):
            raise RuntimeError("尚未绑定策略状态，不能修改账户配置")
        cta = self.main_engine.get_engine("CtaStrategy")
        active = [name for name, strategy in getattr(cta, "strategies", {}).items() if strategy.trading]
        if active:
            raise RuntimeError("请先停止 CTA 策略：" + ", ".join(active))
        if self.gateway.tracked_orders:
            raise RuntimeError("仍有未决委托，不能调整杠杆或保证金")
        orders = getattr(self.main_engine, "get_all_active_orders", lambda: [])()
        if any(order.gateway_name == self.gateway.gateway_name for order in orders):
            raise RuntimeError("仍有本地活动实盘委托")

    def _read(self, client, *, write_permission=False, order_guard=False):
        info = client.get_account_info()
        if not isinstance(info, dict):
            raise ValueError("账户权限响应无效")
        permissions = set(info.get("permissions") or [])
        if "uta_mgt" not in permissions:
            raise RuntimeError("API Key 缺少 UTA 账户管理权限")
        if write_permission and str(info.get("permType", "")).replace("_", "-") not in {"read-and-write", "read-write"}:
            raise RuntimeError("API Key 缺少 UTA 账户管理写权限")
        settings = client.get_account_settings()
        self.gateway._validate_account_settings(settings)
        uid = str(settings.get("uid") or info.get("userId") or "")
        if not uid or (settings.get("uid") and info.get("userId") and str(settings["uid"]) != str(info["userId"])):
            raise RuntimeError("无法确认账户身份")
        if settings.get("holdMode") != self.gateway.hold_mode:
            raise RuntimeError("持仓模式已变化，请重新确认交易路由")
        rows = private_list_rows(client.get_positions("USDT-FUTURES"), "持仓")
        positions = self.gateway._validated_positions(rows)
        account = actual_account_data(client.get_account_assets(), environment=self.gateway.server)
        if order_guard and private_list_rows(client.get_unfilled_orders("USDT-FUTURES"), "活动委托"):
            raise RuntimeError("交易所仍有活动委托，请先撤单并同步终态")
        return dict(uid=uid, settings=settings, positions=positions, account=account, rows=rows)

    @staticmethod
    def _matching(data, scope):
        return [p for p in data["positions"].values()
                if p.category == scope.category and p.symbol.removeprefix("BITGET_USDT-FUTURES_") == scope.symbol
                and p.margin_mode == scope.margin_mode
                and (scope.pos_side == "both" or p.direction == (Direction.LONG if scope.pos_side == "long" else Direction.SHORT))]

    @staticmethod
    def _configuration_values(data, scope):
        result = []
        for row in data["settings"].get("symbolConfigList", []):
            if row.get("category") != scope.category or row.get("symbol") != scope.symbol or row.get("marginMode") != scope.margin_mode:
                continue
            if scope.margin_mode == "isolated" and data["settings"].get("holdMode") == "hedge_mode":
                value = row.get("longLeverage" if scope.pos_side == "long" else "shortLeverage")
                if value is None and row.get("posSide") == scope.pos_side:
                    value = row.get("leverage")
            else:
                value = row.get("leverage")
            if value is not None:
                try:
                    result.append(number_text(decimal_value(value)))
                except ValueError:
                    # Undocumented/unscoped arrays cannot confirm a side. A
                    # matching position row remains an authoritative source.
                    continue
        return result

    @staticmethod
    def _raw_matching(data, scope, *, include_zero=False):
        return [row for row in data["rows"] if row.get("category", "USDT-FUTURES") == scope.category
                and row.get("symbol") == scope.symbol and row.get("marginMode") == scope.margin_mode
                and (scope.pos_side == "both" or row.get("posSide") == scope.pos_side)
                and (include_zero or decimal_value(row.get("total", row.get("size", "0")), positive=False) != 0)]

    def _leverages(self, data, scope):
        values = self._configuration_values(data, scope)
        for row in self._raw_matching(data, scope, include_zero=True):
            if row.get("leverage") is None:
                raise ValueError("该仓杠杆未返回，无法核对")
            values.append(number_text(decimal_value(row["leverage"])))
        return values

    def _signature(self, data, scope):
        return dict(uid=data["uid"], hold_mode=data["settings"]["holdMode"],
                    leverages=self._leverages(data, scope),
                    positions=sorted([[self.gateway._position_from_row(row).vt_positionid,
                                       number_text(row.get("total", row.get("size"))),
                                       number_text(row["avgPrice"]), number_text(row.get("frozen", "0")),
                                       number_text(row["positionBalance"]) if row.get("positionBalance") is not None else None,
                                       str(row.get("createdTime", ""))]
                                      for row in self._raw_matching(data, scope)]))

    def _invariants(self, data, scope):
        return sorted([[self.gateway._position_from_row(row).vt_positionid,
                        number_text(row.get("total", row.get("size"))), number_text(row["avgPrice"]),
                        str(row.get("createdTime", ""))] for row in self._raw_matching(data, scope)])

    def _publish_read(self, data):
        g = self.gateway
        g.account_settings = deepcopy(data["settings"])
        g.settings_received_at = self.clock()
        g.account_risk = data["account"].extra["bitget_risk"]
        g.account_received_at = self.clock()
        g.latest_account_equity = data["account"].balance
        for name in ("account", "positions", "settings"):
            g.margin_errors.pop(name, None)
        g.on_account(data["account"])
        g._publish_position_snapshot(data["rows"])

    def prepare(self, scope, action, value):
        if not isinstance(scope, ManagementScope) or action not in {"leverage", "add", "remove"}:
            raise ValueError("无效的账户配置操作")
        value = decimal_value(value)
        if value.as_tuple().exponent < -8 or (action == "leverage" and value < 1):
            raise ValueError("数值精度最多8位，杠杆不能低于1倍")
        if action != "leverage" and scope.margin_mode != "isolated":
            raise ValueError("只能增减逐仓保证金")
        with self._work():
            if self._load_pending():
                raise RuntimeError("上次操作结果未确认；只能重新核对，不能再次提交")
            client, generation, environment = self._client_context()
            self._strategy_guard()
            data = self._read(client, write_permission=True, order_guard=True)
            payload = scope.payload_scope()
            positions = self._matching(data, scope)
            before_values = self._leverages(data, scope)
            if action == "leverage":
                if not before_values or len(set(before_values)) != 1:
                    raise ValueError("缺少可核对的该范围杠杆，或当前读数不一致")
                max_leverage = self.gateway.instrument_specs.get(scope.symbol, {}).get("maxLeverage")
                if max_leverage is not None and value > decimal_value(max_leverage):
                    raise ValueError("超过该合约返回的最大杠杆")
                field = ("longLeverage" if scope.pos_side == "long" else "shortLeverage") if scope.margin_mode == "isolated" and data["settings"]["holdMode"] == "hedge_mode" else "leverage"
                payload[field] = number_text(value)
                if scope.margin_mode == "isolated":
                    payload["posSide"] = scope.pos_side
                preview_payload = {key: item for key, item in payload.items() if key != "posSide"}
                preview_payload["marginMode"] = "cross" if scope.margin_mode == "crossed" else "isolated"
                preview = client.preview_leverage(preview_payload)
                if not isinstance(preview, dict):
                    raise ValueError("杠杆预览响应无效")
                before, expected, currency = before_values[0], number_text(value), "x"
            else:
                if len(positions) != 1 or positions[0].margin_balance is None:
                    raise ValueError("必须选择一个已同步的独立逐仓仓位")
                position = positions[0]
                if position.margin_coin != "USDT":
                    raise ValueError("当前仅支持 USDT 保证金")
                raw_positions = self._raw_matching(data, scope)
                if len(raw_positions) != 1:
                    raise ValueError("逐仓身份无法唯一核对")
                balance = decimal_value(raw_positions[0]["positionBalance"])
                target = balance + value if action == "add" else balance - value
                if target <= 0:
                    raise ValueError("减少后保证金必须大于0；可减上限仍由交易所校验")
                payload = dict(category=scope.category, symbol=scope.symbol, posSide=scope.pos_side,
                               operation=action, amount=number_text(value))
                preview = {"localEstimate": True, "marginChange": number_text(value if action == "add" else -value)}
                before, expected, currency = number_text(balance), number_text(target), position.margin_coin
            self._assert_same_context(client, generation, environment)
            self._publish_read(data)
            self.quote = dict(token=uuid.uuid4().hex, scope=scope.to_dict(), action=action,
                              value=number_text(value), before=before, expected=expected, currency=currency,
                              payload=payload, preview=preview, signature=self._signature(data, scope),
                              invariants=self._invariants(data, scope), uid=data["uid"],
                              environment=environment, generation=generation, created_at=self.clock(),
                              simulated=bool(getattr(client, "simulated", False)))
            self.state = dict(self.quote, status="prepared", message="预览完成，请核对范围和目标值后确认")
            return deepcopy(self.state)

    def _finish(self, op, status, message):
        result = dict(op, status=status, message=message)
        try:
            self.journal.write(result)
        except Exception as exc:
            result.update(status="unknown", message=f"记录保存失败，保持待核对：{exc}")
        self.state = result
        self._emit()
        return deepcopy(result)

    def _readback(self, op, client):
        scope = ManagementScope(**op["scope"])
        reason = "回读值尚未达到目标"
        generation, environment = self.gateway.live_generation, self.gateway.server
        for attempt in range(self.attempts):
            try:
                data = self._read(client)
                if data["uid"] != op["uid"] or self.gateway.server != op["environment"]:
                    raise RuntimeError("账户身份或环境变化，禁止核对到其他账户")
                self._assert_same_context(client, generation, environment)
                self._publish_read(data)
                if data["settings"]["holdMode"] != op["signature"]["hold_mode"]:
                    reason = "持仓模式已变化，不能确认原操作范围"
                elif self._invariants(data, scope) != op["invariants"]:
                    reason = "仓位数量/均价或身份已变化，不能自动判定操作结果"
                elif op["action"] == "leverage":
                    values = self._leverages(data, scope)
                    if values and all(decimal_value(item) == decimal_value(op["expected"]) for item in values):
                        return self._finish(op, "confirmed", "已回读确认杠杆修改")
                else:
                    positions = self._raw_matching(data, scope)
                    if len(positions) == 1 and positions[0].get("positionBalance") is not None:
                        if decimal_value(positions[0]["positionBalance"]) == decimal_value(op["expected"]):
                            return self._finish(op, "confirmed", "已回读确认逐仓保证金调整")
            except Exception as exc:
                reason = f"回读失败：{exc}"
            if attempt + 1 < self.attempts:
                self.sleep(self.poll_delay)
        return self._finish(op, "unknown", reason + "；仅可重新核对，禁止重复提交")

    def commit(self, token, *, confirmed=False):
        if not confirmed:
            raise ValueError("需要明确确认修改范围和目标")
        with self._work():
            if self._load_pending():
                raise RuntimeError("上次操作仍待核对，禁止重复提交")
            quote = self.quote
            if not quote or token != quote["token"] or self.clock() - quote["created_at"] > 30:
                raise ValueError("预览已过期或已失效，请重新预览")
            client, generation, environment = self._client_context()
            self._strategy_guard()
            if generation != quote["generation"] or environment != quote["environment"]:
                raise RuntimeError("账户路由已变化，请重新预览")
            scope = ManagementScope(**quote["scope"])
            data = self._read(client, write_permission=True, order_guard=True)
            if self._signature(data, scope) != quote["signature"]:
                self.quote = None
                raise ValueError("账户/仓位/杠杆已变化，预览失效，请重新预览")
            self._assert_same_context(client, generation, environment)
            self._strategy_guard()
            op = dict(quote, status="submitting", message="正在提交配置变更")
            self.journal.write(op)  # Must succeed before the one and only POST.
            self.quote = None
            self.state = op
            self._emit()
            try:
                if op["action"] == "leverage":
                    client.set_leverage(op["payload"])
                else:
                    client.set_margin(op["payload"])
            except OrderOutcomeUnknown:
                self._finish(op, "unknown", "请求结果未知，正在只读核对")
            except PrivateRequestRejected as exc:
                return self._finish(op, "failed", f"交易所拒绝配置变更：{exc}")
            except requests.HTTPError as exc:
                status = getattr(getattr(exc, "response", None), "status_code", 0)
                if status in {401, 403, 404, 405, 429}:
                    return self._finish(op, "failed", f"交易所拒绝配置变更：{exc}")
                self._finish(op, "unknown", f"请求结果未知，正在只读核对：{exc}")
            except Exception as exc:
                self._finish(op, "unknown", f"请求结果未知，正在只读核对：{exc}")
            else:
                self._finish(op, "confirming", "交易所已受理，正在回读确认")
            return self._readback(op, client)

    def reconcile(self):
        with self._work():
            self._load_pending()
            op = deepcopy(self.state)
            if op.get("status") not in PENDING or "scope" not in op:
                raise ValueError("没有可核对的未决操作")
            client, _, environment = self._client_context()
            if environment != op["environment"]:
                raise RuntimeError("请连接原操作的 REAL/DEMO 环境")
            return self._readback(op, client)

    def invalidate_preview(self):
        self.quote = None
        if self.state.get("status") == "prepared":
            self.state = dict(status="idle", message="输入已变化，请重新预览")
