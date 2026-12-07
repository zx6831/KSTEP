from __future__ import annotations

from .margin import (MarginPosition, MarginSnapshot, EVENT_MARGIN_SNAPSHOT, optional_number, required_number, aggregate_native_positions)
from .position_data import exchange_position_fields

import gzip
import json
import os
import sqlite3
import threading
import time
import zlib
from copy import copy
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from collections.abc import Callable

import websocket
from vnpy.event import Event, EventEngine
from vnpy.trader.constant import (
    Direction, Exchange, Interval, Offset, OrderType, Product, Status,
)
from vnpy.trader.gateway import BaseGateway
from vnpy.trader.object import (
    BarData,
    CancelRequest,
    ContractData,
    HistoryRequest,
    OrderData,
    OrderRequest,
    PositionData,
    SubscribeRequest,
    TickData,
    TradeData,
)

from .history import CATEGORY, INTERVALS, PublicMarket, fetch_history, to_bars
from .private import (
    BitgetPrivateClient, OrderOutcomeUnknown, actual_account_data, fill_account_amounts, private_list_rows,
)

NATIVE_PREFIX = f"BITGET_{CATEGORY}_"
REAL_WS_URL = os.getenv("BITGET_WS_REAL_URL", "wss://ws.bitget.com/v3/ws/public")
DEMO_WS_URL = os.getenv("BITGET_WS_DEMO_URL", "wss://wspap.bitget.com/v3/ws/public")
from .market_storage import default_archive
DEFAULT_ARCHIVE = str(default_archive())


def native_symbol(api_symbol: str) -> str:
    """Keep venue and market in vn.py's symbol while using GLOBAL exchange."""
    symbol = api_symbol.upper()
    if not symbol.isalnum() or not symbol.endswith("USDT"):
        raise ValueError("Expected a USDT futures symbol, e.g. BTCUSDT")
    return f"{NATIVE_PREFIX}{symbol}"


def api_symbol(symbol: str) -> str:
    """Accept either BTCUSDT or the gateway's native symbol."""
    value = symbol.upper()
    if value.startswith(NATIVE_PREFIX):
        value = value[len(NATIVE_PREFIX):]
    if not value.isalnum() or not value.endswith("USDT"):
        raise ValueError(f"Unsupported Bitget symbol: {symbol}")
    return value


def contract_from_instrument(data: dict[str, Any], gateway_name: str) -> ContractData:
    symbol = api_symbol(str(data["symbol"]))
    return ContractData(
        gateway_name=gateway_name,
        symbol=native_symbol(symbol),
        exchange=Exchange.GLOBAL,
        name=f"Bitget {symbol} USDT perpetual",
        product=Product.SWAP,
        size=1,
        pricetick=float(data["priceMultiplier"]),
        min_volume=float(data["minOrderQty"]),
        max_volume=float(data.get("maxOrderQty") or 0),
        stop_supported=False,
        net_position=True,
        history_data=True,
    )


def tick_from_message(
    payload: dict[str, Any], gateway_name: str, received_at: datetime | None = None
) -> TickData:
    arg = payload.get("arg") or {}
    rows = payload.get("data") or []
    if not rows:
        raise ValueError("Ticker message has no data")
    row = rows[0]
    symbol = api_symbol(str(arg.get("symbol") or row.get("symbol")))
    ts = int(row.get("ts") or payload.get("ts") or 0)
    dt = (
        datetime.fromtimestamp(ts / 1000, timezone.utc)
        if ts
        else (received_at or datetime.now(timezone.utc))
    )
    tick = TickData(
        gateway_name=gateway_name,
        symbol=native_symbol(symbol),
        exchange=Exchange.GLOBAL,
        datetime=dt,
        name=f"Bitget {symbol} USDT perpetual",
        volume=float(row.get("volume24h") or 0),
        turnover=float(row.get("turnover24h") or 0),
        open_interest=float(row.get("openInterest") or 0),
        last_price=float(row.get("lastPrice") or 0),
        open_price=float(row.get("openPrice24h") or 0),
        high_price=float(row.get("highPrice24h") or 0),
        low_price=float(row.get("lowPrice24h") or 0),
        bid_price_1=float(row.get("bid1Price") or 0),
        bid_volume_1=float(row.get("bid1Size") or 0),
        ask_price_1=float(row.get("ask1Price") or 0),
        ask_volume_1=float(row.get("ask1Size") or 0),
    )
    tick.extra = {"bitget_market": {
        "mark_price": optional_number(row.get("markPrice")),
        "index_price": optional_number(row.get("indexPrice")),
        "funding_rate": optional_number(row.get("fundingRate")),
        "next_funding_time": int(row["nextFundingTime"]) if str(row.get("nextFundingTime", "")).isdigit() else None,
        "change_percent": optional_number(row.get("price24hPcnt")),
    }}
    return tick


def depth_from_message(payload: dict[str, Any]) -> tuple[str, datetime, list, list]:
    """Parse one complete V3 books5 snapshot."""
    arg = payload.get("arg") or {}
    rows = payload.get("data") or []
    if not rows:
        raise ValueError("Depth message has no data")
    row = rows[0]
    symbol = api_symbol(str(arg.get("symbol") or row.get("symbol")))
    ts = int(row.get("ts") or payload.get("ts") or 0)
    dt = datetime.fromtimestamp(ts / 1000, timezone.utc) if ts else datetime.now(timezone.utc)

    def normalize(levels: Any) -> list[tuple[float, float]]:
        result: list[tuple[float, float]] = []
        for level in list(levels or [])[:5]:
            if not isinstance(level, list) or len(level) < 2:
                raise ValueError("Malformed books5 level")
            result.append((float(level[0]), float(level[1])))
        return result

    return symbol, dt, normalize(row.get("a")), normalize(row.get("b"))


class BitgetPublicWebsocket:
    """Small reconnecting client for Bitget V3 public market streams."""

    def __init__(
        self,
        url: str,
        on_message: Callable[[dict[str, Any]], None],
        on_log: Callable[[str], None],
        *,
        kline_intervals: tuple[str, ...] | list[str] = (),
        ping_interval: float = 20.0,
        pong_timeout: float = 15.0,
        silent_timeout: float = 45.0,
    ) -> None:
        self.url = url
        self.on_message = on_message
        self.on_log = on_log
        self.kline_intervals = tuple(kline_intervals)
        self.ping_interval = float(ping_interval)
        self.pong_timeout = float(pong_timeout)
        self.silent_timeout = float(silent_timeout)
        self.active = threading.Event()
        self.connected = threading.Event()
        # Subscription changes and reconnect replay share this lock. Wire writes only take
        # _send_lock, so the receive loop never holds it while entering subscription code.
        self.lock = threading.RLock()
        self._send_lock = threading.Lock()
        self.subscriptions: set[str] = set()
        self.ws: websocket.WebSocket | None = None
        self.thread: threading.Thread | None = None
        self.connection_count = 0
        self.message_count = 0
        self.last_message_at = 0.0
        self.last_pong_at = 0.0
        self.last_error = ""

    def start(self) -> None:
        with self.lock:
            if self.active.is_set() or (self.thread and self.thread.is_alive()):
                return
            self.active.set()
            self.thread = threading.Thread(target=self._run, name="bitget-public-ws", daemon=True)
            self.thread.start()

    def _ws_send(self, payload: str) -> None:
        with self._send_lock:
            ws = self.ws
            if ws is None:
                raise ConnectionError("WebSocket not connected")
            ws.send(payload)

    def subscribe(self, symbol: str) -> None:
        symbol = api_symbol(symbol)
        with self.lock:
            if symbol in self.subscriptions:
                return
            self.subscriptions.add(symbol)
            if self.connected.is_set() and not self._send_subscriptions([symbol]):
                self.reconnect()

    def unsubscribe(self, symbol: str) -> None:
        symbol = api_symbol(symbol)
        with self.lock:
            if symbol not in self.subscriptions:
                return
            self.subscriptions.discard(symbol)
            if self.connected.is_set() and not self._send_unsubscriptions([symbol]):
                self.reconnect()

    def close(self) -> None:
        with self.lock:
            self.active.clear()
            self.connected.clear()
            ws, thread = self.ws, self.thread
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        if thread and thread is not threading.current_thread():
            thread.join(timeout=3)

    def _send_subscriptions(self, symbols: list[str]) -> bool:
        if self.ws is None:
            return False
        try:
            self._send_subscription_frames("subscribe", symbols)
            return True
        except Exception as exc:
            self.on_log(f"订阅发送失败，将自动重连：{exc}")
            return False

    def _send_unsubscriptions(self, symbols: list[str]) -> bool:
        if self.ws is None or not symbols:
            return False
        try:
            self._send_subscription_frames("unsubscribe", symbols)
            return True
        except Exception:
            return False

    def _send_subscription_frames(self, operation: str, symbols: list[str]) -> None:
        args = [
            {"instType": "usdt-futures", "topic": topic, "symbol": symbol}
            for symbol in symbols
            for topic in ("ticker", "books5")
        ]
        args.extend(
            {"instType": "usdt-futures", "topic": "kline", "symbol": symbol, "interval": interval}
            for symbol in symbols
            for interval in self.kline_intervals
        )
        max_args = 50
        for start in range(0, len(args), max_args):
            request = {"op": operation, "args": args[start:start + max_args]}
            self._ws_send(json.dumps(request, separators=(",", ":")))

    @staticmethod
    def _decode(raw: Any) -> str:
        if isinstance(raw, str):
            return raw
        for decoder in (gzip.decompress, zlib.decompress):
            try:
                return decoder(raw).decode("utf-8")
            except Exception:
                continue
        return bytes(raw).decode("utf-8")

    def _has_active_subscriptions(self) -> bool:
        with self.lock:
            return bool(self.subscriptions)

    def _run(self) -> None:
        while self.active.is_set():
            socket = None
            try:
                from .network import websocket_options
                socket = websocket.create_connection(self.url, timeout=15, **websocket_options(self.url))
                socket.settimeout(5)
                with self.lock:
                    if not self.active.is_set():
                        return
                    self.ws = socket
                    self.connection_count += 1
                    self.last_error = ""
                    symbols = sorted(self.subscriptions)
                    if symbols and not self._send_subscriptions(symbols):
                        raise ConnectionError("公共行情重连订阅发送失败")
                    self.connected.set()
                self.on_log(f"公共行情 WebSocket 已连接：{self.url}")
                last_ping = time.monotonic()
                ping_sent_at: float | None = None
                last_activity = last_ping
                while self.active.is_set():
                    now_mono = time.monotonic()
                    if ping_sent_at is not None and now_mono - ping_sent_at >= self.pong_timeout:
                        raise ConnectionError("Bitget WebSocket pong 超时，主动重连")
                    if self._has_active_subscriptions() and now_mono - last_activity >= self.silent_timeout:
                        raise ConnectionError("Bitget WebSocket 静默超时，主动重连")
                    if ping_sent_at is None and now_mono - last_ping >= self.ping_interval:
                        self._ws_send("ping")
                        last_ping = now_mono
                        ping_sent_at = now_mono
                    try:
                        raw = socket.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if raw is None or raw == "":
                        raise ConnectionError("WebSocket connection closed")
                    last_activity = time.monotonic()
                    text = self._decode(raw)
                    if text == "pong":
                        ping_sent_at = None
                        self.last_pong_at = time.time()
                        continue
                    if text == "ping":
                        self._ws_send("pong")
                        continue
                    message = json.loads(text)
                    if message.get("event") == "error":
                        arg = message.get("arg") or {}
                        bad_sym = arg.get("symbol")
                        if bad_sym:
                            with self.lock:
                                self.subscriptions.discard(str(bad_sym).upper())
                        self.on_log(f"Bitget WebSocket 错误：{message}")
                    elif message.get("data"):
                        self.message_count += 1
                        self.last_message_at = time.time()
                        self.on_message(message)
            except Exception as exc:
                self.last_error = str(exc)
                if self.active.is_set():
                    self.on_log(f"公共行情连接中断，3 秒后重试：{exc}")
            finally:
                with self.lock:
                    self.connected.clear()
                    self.ws = None
                if socket is not None:
                    try:
                        socket.close()
                    except Exception:
                        pass
            if self.active.is_set():
                time.sleep(3)

    def reconnect(self):
        """Drop only the socket; the active worker reopens and resubscribes."""
        with self.lock:
            socket = self.ws
            self.connected.clear()
        if socket is not None:
            socket.abort()

    def health(self):
        return dict(connected=self.connected.is_set(),connections=self.connection_count,
                    messages=self.message_count,last_message_at=self.last_message_at,
                    last_pong_at=self.last_pong_at,last_error=self.last_error)


class BitgetGateway(BaseGateway):
    """Bitget V3 gateway with public data and explicitly enabled live REST trading."""

    default_name = "BITGET"
    default_setting = {
        "服务器": ["REAL", "DEMO"],
        "默认合约": "BTCUSDT",
        "自动订阅": ["YES", "NO"],
        "历史数据源": ["AUTO", "LOCAL", "REST"],
        "本地归档": DEFAULT_ARCHIVE,
    }
    exchanges = [Exchange.GLOBAL]

    def __init__(self, event_engine: EventEngine, gateway_name: str) -> None:
        super().__init__(event_engine, gateway_name)
        self.market = PublicMarket()
        self.ws_api: BitgetPublicWebsocket | None = None
        self.kline_intervals: tuple[str, ...] = ()
        self.kline_handler: Callable[[dict[str, Any]], None] | None = None
        self.history_source = "AUTO"
        self.archive_path = Path(DEFAULT_ARCHIVE)
        self.data_root: Path | None = None
        self.ticks: dict[str, TickData] = {}
        self.tick_received_at: dict[str, float] = {}
        self.depth_emit_at: dict[str, float] = {}
        self.instrument_specs: dict[str, dict[str, Any]] = {}
        self.private_client: BitgetPrivateClient | None = None
        self.server = "REAL"
        self.live_trading_enabled = False
        self.recovery_only = False
        self.live_generation = 0
        self.hold_mode = "one_way_mode"
        self.order_count = 0
        self.order_lock = threading.Lock()
        self.exchange_orderids: dict[str, str] = {}
        self.tracked_orders: set[str] = set()
        self.seen_fills: set[str] = set()
        self.live_positions: dict[str, PositionData] = {}
        self._native_positions = {}
        self.account_risk = None
        self.account_settings = {}
        self.account_received_at = 0.0
        self.positions_received_at = 0.0
        self.settings_received_at = 0.0
        self.margin_errors = {}
        self.margin_io_lock = threading.RLock()
        from .margin_management import MarginManagementService
        self.margin_management = MarginManagementService(self)
        self.live_open_orders: dict[str, OrderData] = {}
        self.known_orders: dict[str, OrderData] = {}
        self.private_state_ready = False
        self.latest_account_equity = 0.0
        self.session_start_equity = 0.0
        self.daily_turnover = 0.0
        self.daily_order_count = 0

    def _register_instrument(self, row: dict[str, Any]) -> str:
        symbol = api_symbol(str(row["symbol"]))
        self.instrument_specs[symbol] = row
        self.on_contract(contract_from_instrument(row, self.gateway_name))
        return symbol

    def load_instruments(
        self, symbols: list[str] | tuple[str, ...] | set[str] | None = None, *, default_symbol: str = "BTCUSDT"
    ) -> dict[str, dict[str, Any]]:
        wanted: list[str] = []
        if symbols is not None:
            seen: set[str] = set()
            for raw in symbols:
                sym = api_symbol(str(raw))
                if sym not in seen:
                    seen.add(sym)
                    wanted.append(sym)
        if not wanted or len(wanted) > 1:
            try:
                rows = self.market.get("/api/v3/market/instruments", {"category": CATEGORY})
            except Exception:
                rows = None
            if isinstance(rows, list) and rows:
                wanted_set = set(wanted)
                for row in rows:
                    raw_sym = str(row.get("symbol") or "")
                    try:
                        sym = api_symbol(raw_sym)
                    except ValueError:
                        continue
                    if not wanted_set or sym in wanted_set:
                        self._register_instrument(row)
                if self.instrument_specs:
                    return self.instrument_specs
        target = wanted[0] if wanted else api_symbol(default_symbol)
        instruments = self.market.get(
            "/api/v3/market/instruments", {"category": CATEGORY, "symbol": target}
        )
        if not instruments:
            raise ValueError(f"Bitget 未返回合约：{target}")
        self._register_instrument(instruments[0])
        return self.instrument_specs

    def ensure_contract(self, symbol: str) -> dict[str, Any]:
        sym = api_symbol(symbol)
        existing = self.instrument_specs.get(sym)
        if existing is not None:
            return existing
        instruments = self.market.get(
            "/api/v3/market/instruments", {"category": CATEGORY, "symbol": sym}
        )
        if not instruments:
            raise ValueError(f"Bitget 未返回合约：{sym}")
        self._register_instrument(instruments[0])
        return self.instrument_specs[sym]

    def connect(self, setting: dict[str, Any]) -> None:
        server = str(setting.get("服务器", "REAL")).upper()
        pending_environment = self.margin_management.state.get("environment")
        if self.margin_management.running or (self.margin_management.blocking and pending_environment and server != pending_environment):
            raise RuntimeError("杠杆/保证金操作仍待核对，不能变更连接环境")
        if server not in {"REAL", "DEMO"}:
            raise ValueError("服务器必须是 REAL 或 DEMO")
        self.server = server
        symbol = api_symbol(str(setting.get("默认合约", "BTCUSDT")))
        symbols_setting = setting.get("合约列表")
        self.history_source = str(setting.get("历史数据源", "AUTO")).upper()
        self.archive_path = Path(str(setting.get("本地归档", DEFAULT_ARCHIVE)))
        if setting.get("数据根目录"):
            self.data_root = Path(str(setting["数据根目录"]))

        try:
            if symbols_setting:
                if isinstance(symbols_setting, str):
                    requested = [s.strip() for s in symbols_setting.split(",") if s.strip()]
                else:
                    requested = list(symbols_setting)
                if symbol not in [api_symbol(str(s)) for s in requested]:
                    requested.insert(0, symbol)
                self.load_instruments(requested, default_symbol=symbol)
                self.write_log(f"已载入 {len(self.instrument_specs)} 个 USDT 永续合约规格")
            else:
                instruments = self.market.get(
                    "/api/v3/market/instruments", {"category": CATEGORY, "symbol": symbol}
                )
                if not instruments:
                    raise ValueError(f"Bitget 未返回合约：{symbol}")
                self._register_instrument(instruments[0])
                self.write_log(f"合约信息已载入：{native_symbol(symbol)}.GLOBAL")
        except Exception as exc:
            self.write_log(f"合约信息加载失败：{exc}")
            return

        url = DEMO_WS_URL if server == "DEMO" else REAL_WS_URL
        self.ws_api = BitgetPublicWebsocket(
            url, self._on_ws_message, self.write_log, kline_intervals=self.kline_intervals,
        )
        self.ws_api.start()
        if str(setting.get("自动订阅", "YES")).upper() == "YES":
            self.subscribe(SubscribeRequest(native_symbol(symbol), Exchange.GLOBAL))

        self.write_log("BITGET 公共行情网关已启动；账户模式默认为模拟盘")

    def subscribe(self, req: SubscribeRequest) -> None:
        if self.ws_api is None:
            self.write_log("请先连接 BITGET 网关")
            return
        try:
            self.ws_api.subscribe(api_symbol(req.symbol))
        except ValueError as exc:
            self.write_log(str(exc))

    def send_order(self, req: OrderRequest) -> str:
        if not self.live_trading_enabled or self.private_client is None:
            self.write_log("实盘模式未启用，拒绝向 Bitget 发送委托")
            return ""
        try:
            req = copy(req)
            req.margin_mode = self._resolve_margin_mode(req)
            self._validate_live_risk(req)
        except Exception as exc:
            self.write_log(f"实盘风控拒绝委托：{exc}")
            return ""
        client_oid = self._new_client_oid()
        order = req.create_order_data(client_oid, self.gateway_name)
        order.extra = {"margin_mode": req.margin_mode}
        order.status = Status.SUBMITTING
        order.datetime = datetime.now(timezone.utc)
        self.on_order(order)
        self.tracked_orders.add(client_oid)
        self.known_orders[client_oid] = copy(order)
        self.daily_order_count += 1
        threading.Thread(
            target=self._place_order, args=(req, order),
            name=f"bitget-order-{client_oid}", daemon=True,
        ).start()
        return order.vt_orderid

    def cancel_order(self, req: CancelRequest) -> None:
        if not self.live_trading_enabled or self.private_client is None:
            self.write_log("实盘模式未启用，无法撤销 Bitget 委托")
            return
        threading.Thread(
            target=self._cancel_order, args=(req,),
            name=f"bitget-cancel-{req.orderid}", daemon=True,
        ).start()

    def query_account(self) -> None:
        with self.margin_io_lock:
            if self.private_client is None:
                return
            context = (self.private_client, self.live_generation, self.server)
            try:
                data = context[0].get_account_assets()
                if not self._private_read_current(context):
                    return
                account = actual_account_data(data, environment=context[2])
                self.latest_account_equity = account.balance
                self.account_risk = account.extra["bitget_risk"]
                self.account_received_at = time.monotonic()
                self.margin_errors.pop("account", None)
                self.on_account(account)
                self._publish_margin_state()
            except Exception as exc:
                if not self._private_read_current(context):
                    return
                self.margin_errors["account"] = str(exc)
                self._publish_margin_state()
                self.write_log(f"实盘账户查询失败：{exc}")

    def query_position(self) -> None:
        with self.margin_io_lock:
            if self.private_client is None:
                return
            context = (self.private_client, self.live_generation, self.server)
            try:
                data = context[0].get_positions(CATEGORY)
                if not self._private_read_current(context):
                    return
                self._publish_position_snapshot(private_list_rows(data, "持仓"))
            except Exception as exc:
                if not self._private_read_current(context):
                    return
                self.margin_errors["positions"] = str(exc)
                self._publish_margin_state()
                self.write_log(f"实盘持仓查询失败：{exc}")

    def _private_read_current(self, context):
        return context == (self.private_client, self.live_generation, self.server)

    def enable_live_trading(self) -> None:
        """Validate live credentials/permissions before allowing real orders."""
        if self.margin_management.running:
            raise RuntimeError("杠杆/保证金操作正在处理，不能切换路由")
        pending_environment = self.margin_management.state.get("environment")
        if self.margin_management.blocking and pending_environment and pending_environment != self.server:
            raise RuntimeError("请连接未决杠杆/保证金操作的原环境")
        client = BitgetPrivateClient.from_env(demo=self.server == "DEMO")
        try:
            info = client.get_account_info()
            permissions = set(info.get("permissions") or [])
            perm_type = str(info.get("permType") or "").replace("_", "-")
            if "uta_trade" not in permissions or perm_type not in {"read-and-write", "read-write"}:
                raise RuntimeError("API Key 缺少 UTA trade 读写权限")
            settings = client.get_account_settings()
            self._validate_account_settings(settings)
            hold_mode = str(settings.get("holdMode") or "one_way_mode")
            open_orders = private_list_rows(client.get_unfilled_orders(CATEGORY), "活动委托")
            positions = private_list_rows(client.get_positions(CATEGORY), "持仓")
            self._validated_positions(positions)
            nonzero_positions = [
                row for row in positions
                if abs(float(row.get("total") or row.get("size") or 0)) > 0
            ]
            account = actual_account_data(client.get_account_assets(), environment=self.server)
            fills = client.get_fills(CATEGORY)
            seen_fills = {
                str(row.get("execId") or row.get("tradeId") or "")
                for row in private_list_rows(fills, "成交")
                if row.get("execId") or row.get("tradeId")
            }
        except Exception:
            client.close()
            raise
        old = self.private_client
        self.private_client = client
        if old is not None:
            old.close()
        self.hold_mode = hold_mode
        self.account_settings = dict(settings)
        self.settings_received_at = time.monotonic()
        self.account_risk = account.extra["bitget_risk"]
        self.account_received_at = time.monotonic()
        self.margin_errors.clear()
        self.latest_account_equity = account.balance
        self.session_start_equity = account.balance
        self.seen_fills = seen_fills
        self.on_account(account)
        self.live_trading_enabled = True
        self.private_state_ready = True
        self.recovery_only = bool(open_orders or nonzero_positions)
        self._publish_position_snapshot(positions)
        self._publish_open_order_snapshot(open_orders)
        self.live_generation += 1
        generation = self.live_generation
        environment = "Demo" if self.server == "DEMO" else "实盘"
        if self.recovery_only:
            self.write_log(
                f"Bitget {environment}恢复路由已启用；仅允许撤单和已验证减仓，"
                f"活动委托 {len(open_orders)}，非零持仓 {len(nonzero_positions)}"
            )
        else:
            self.write_log(f"Bitget {environment}交易路由已启用；持仓模式：{self.hold_mode}")
        threading.Thread(
            target=self._sync_private_state, args=(generation,),
            name="bitget-private-sync", daemon=True,
        ).start()

    def disable_live_trading(self) -> None:
        if self.margin_management.blocking:
            raise RuntimeError("杠杆/保证金操作尚未确认，请先重新核对")
        if self.private_client is not None and self.live_trading_enabled:
            self._assert_flat_account(self.private_client)
        self.live_trading_enabled = False
        self.private_state_ready = False
        self.recovery_only = False
        self.live_generation += 1
        self._publish_margin_state()
        self.write_log("已切换为模拟盘；Bitget 实盘委托路由已关闭")

    @staticmethod
    def _assert_flat_account(client: BitgetPrivateClient) -> None:
        orders = private_list_rows(client.get_unfilled_orders(CATEGORY), "活动委托")
        if orders:
            raise RuntimeError("Bitget 仍有活动委托，确认全部终态后才能切换路由")
        positions = private_list_rows(client.get_positions(CATEGORY), "持仓")
        nonzero = [
            row for row in positions
            if abs(float(row.get("total") or row.get("size") or 0)) > 0
        ]
        if nonzero:
            raise RuntimeError("Bitget 仍有持仓；当前版本只允许从空仓启动或退出交易路由")

    def _validate_live_risk(self, req: OrderRequest) -> None:
        if not self.private_state_ready:
            raise RuntimeError("账户、持仓和活动委托尚未完成对账")
        self._resolve_margin_mode(req)
        if self._is_verified_reduction(req):
            # Exchange-side reduceOnly/hedge close semantics prevent reversal.
            # Exits must remain possible after an exposure, loss, turnover or
            # kill-switch threshold has stopped risk-increasing orders.
            return
        if self.margin_management.blocking:
            raise RuntimeError("杠杆/保证金操作待核对，暂不允许新增风险")
        if self.recovery_only:
            raise RuntimeError("恢复模式仅允许撤单或不超过现有持仓的减仓委托")
        if req.offset in {Offset.CLOSE, Offset.CLOSETODAY, Offset.CLOSEYESTERDAY}:
            raise RuntimeError("指定保证金模式的可平数量不足，拒绝跨全仓/逐仓减仓")
        if self.margin_errors:
            raise RuntimeError("保证金/仓位同步异常，请等待重新同步")
        kill_switch = Path(os.getenv(
            "BITGET_KILL_SWITCH_FILE", ".vntrader/bitget_live_kill_switch"
        ))
        if kill_switch.exists():
            raise RuntimeError(f"持久化停止开关已启用：{kill_switch}")
        symbol = api_symbol(req.symbol)
        received = self.tick_received_at.get(native_symbol(symbol), 0.0)
        max_age = float(os.getenv("BITGET_MAX_TICK_AGE_SECONDS", "10"))
        if not received or time.monotonic() - received > max_age:
            raise RuntimeError("行情缺失或已陈旧")
        tick = self.ticks.get(native_symbol(symbol))
        reference = req.price if req.type != OrderType.MARKET else (tick.last_price if tick else 0)
        if reference <= 0:
            raise RuntimeError("无法确定委托名义金额")
        notional = abs(reference * req.volume)
        max_order = float(os.getenv("BITGET_MAX_ORDER_NOTIONAL_USDT", "100"))
        if notional > max_order:
            raise RuntimeError(f"单笔名义金额 {notional:.2f} 超过限额 {max_order:.2f} USDT")
        current_exposure = 0.0
        for position in self.live_positions.values():
            position_tick = self.ticks.get(position.symbol)
            mark = position_tick.last_price if position_tick else position.price
            current_exposure += abs(position.volume * mark)
        max_exposure = float(os.getenv("BITGET_MAX_GROSS_EXPOSURE_USDT", "500"))
        if current_exposure + notional > max_exposure:
            raise RuntimeError("总名义敞口将超过账户级限额")
        max_orders = int(os.getenv("BITGET_MAX_DAILY_ORDERS", "200"))
        if self.daily_order_count >= max_orders:
            raise RuntimeError("当日委托次数已达限额")
        max_turnover = float(os.getenv("BITGET_MAX_DAILY_TURNOVER_USDT", "10000"))
        if self.daily_turnover + notional > max_turnover:
            raise RuntimeError("预计当日成交额将超过限额")
        max_loss = float(os.getenv("BITGET_MAX_SESSION_LOSS_USDT", "100"))
        if (
            self.session_start_equity > 0
            and self.latest_account_equity < self.session_start_equity - max_loss
        ):
            raise RuntimeError("会话亏损已达到停止交易限额")

    def _is_verified_reduction(self, req: OrderRequest) -> bool:
        if req.offset not in {Offset.CLOSE, Offset.CLOSETODAY, Offset.CLOSEYESTERDAY}:
            return False
        symbol = native_symbol(api_symbol(req.symbol))
        margin_mode = self._resolve_margin_mode(req)
        available = 0.0
        for position in self.live_positions.values():
            if position.symbol != symbol:
                continue
            if getattr(position, "margin_mode", "crossed") != margin_mode:
                continue
            volume = float(position.volume)
            frozen = max(float(position.frozen), 0.0)
            reported = getattr(position, "available_volume", None)
            if reported is not None:
                frozen = max(frozen, abs(volume) - reported)
            if position.direction == Direction.LONG and req.direction == Direction.SHORT:
                available += max(volume - frozen, 0.0)
            elif position.direction == Direction.SHORT and req.direction == Direction.LONG:
                available += max(volume - frozen, 0.0)
            elif position.direction == Direction.NET:
                if volume > 0 and req.direction == Direction.SHORT:
                    available += max(volume - frozen, 0.0)
                elif volume < 0 and req.direction == Direction.LONG:
                    available += max(abs(volume) - frozen, 0.0)
        return req.volume > 0 and req.volume <= available + 1e-12

    def query_history(self, req: HistoryRequest) -> list[BarData]:
        try:
            symbol = api_symbol(req.symbol)
            interval = self._interval_name(req.interval)
            start = self._as_utc(req.start)
            end = self._as_utc(req.end or datetime.now(timezone.utc))
            step = INTERVALS[interval][0]
            start_ms = int(start.timestamp() * 1000) // step * step
            end_ms = int(end.timestamp() * 1000) // step * step
            if end_ms <= start_ms:
                return []

            if self.history_source in {"AUTO", "LOCAL"}:
                bars = self._query_local(symbol, interval, start_ms, end_ms)
                if bars is not None:
                    self.write_log(f"从本地归档读取 {len(bars)} 根 {interval} K线")
                    return bars
                if self.history_source == "LOCAL":
                    self.write_log("本地归档未完整覆盖请求区间")
                    return []

            server_time = self.market.get("/api/v3/market/time")
            now_ms = int(server_time.get("serverTime") if isinstance(server_time, dict) else server_time)
            if self.history_source == "AUTO" and interval == "1m":
                local_rows = self._query_local_rows(symbol, start_ms, end_ms)
                if local_rows and int(local_rows[0][0]) == start_ms and all(
                    int(row[0]) == start_ms + i * 60_000
                    for i, row in enumerate(local_rows)
                ):
                    tail_start = int(local_rows[-1][0]) + 60_000
                    if tail_start < end_ms:
                        remote_rows = fetch_history(
                            self.market.get, symbol, interval, tail_start, end_ms,
                            now_ms=now_ms,
                        )
                        rows = [list(row) for row in local_rows] + remote_rows
                        bars = to_bars(rows, symbol, interval)
                        for bar in bars:
                            bar.gateway_name = self.gateway_name
                        self.write_log(
                            f"本地归档读取 {len(local_rows)} 根并从 Bitget REST "
                            f"补齐 {len(remote_rows)} 根 {interval} K线"
                        )
                        return bars
            rows = fetch_history(
                self.market.get, symbol, interval, start_ms, end_ms, now_ms=now_ms
            )
            bars = to_bars(rows, symbol, interval)
            for bar in bars:
                bar.gateway_name = self.gateway_name
            self.write_log(f"从 Bitget REST 读取 {len(bars)} 根 {interval} K线")
            return bars
        except Exception as exc:
            self.write_log(f"历史 K 线查询失败：{exc}")
            return []

    def close(self) -> None:
        if self.live_trading_enabled and (self.live_open_orders or any(
            abs(position.volume) > 0 for position in self.live_positions.values()
        )):
            self.write_log(
                "高危：网关在仍有实盘委托或持仓时被底层关闭；"
                "交易所订单/持仓不会随本地进程自动撤销或平仓"
            )
        self.live_trading_enabled = False
        self.private_state_ready = False
        self.recovery_only = False
        if self.ws_api is not None:
            self.ws_api.close()
            self.ws_api = None
        self.market.close()
        if self.private_client is not None:
            self.private_client.close()
            self.private_client = None

    def _on_ws_message(self, message: dict[str, Any]) -> None:
        try:
            topic = (message.get("arg") or {}).get("topic")
            if topic == "ticker":
                tick = tick_from_message(message, self.gateway_name)
                previous = self.ticks.get(tick.symbol)
                if previous is not None:
                    self._copy_depth(previous, tick)
                self.ticks[tick.symbol] = tick
                self.tick_received_at[tick.symbol] = time.monotonic()
                self.on_tick(copy(tick))
            elif topic == "books5":
                self._update_depth(message)
            elif topic == "kline" and self.kline_handler is not None:
                self.kline_handler(message)
        except Exception as exc:
            self.write_log(f"行情消息解析失败：{exc}")

    @staticmethod
    def _copy_depth(source: TickData, target: TickData) -> None:
        for side in ("bid", "ask"):
            for level in range(1, 6):
                setattr(target, f"{side}_price_{level}", getattr(source, f"{side}_price_{level}"))
                setattr(target, f"{side}_volume_{level}", getattr(source, f"{side}_volume_{level}"))

    def _update_depth(self, message: dict[str, Any]) -> None:
        symbol, dt, asks, bids = depth_from_message(message)
        native = native_symbol(symbol)
        tick = self.ticks.get(native)
        if tick is None:
            tick = TickData(
                gateway_name=self.gateway_name, symbol=native,
                exchange=Exchange.GLOBAL, datetime=dt,
                name=f"Bitget {symbol} USDT perpetual",
            )
            self.ticks[native] = tick
        tick.datetime = dt
        for side, levels in (("ask", asks), ("bid", bids)):
            for level in range(1, 6):
                price, volume = levels[level - 1] if level <= len(levels) else (0.0, 0.0)
                setattr(tick, f"{side}_price_{level}", price)
                setattr(tick, f"{side}_volume_{level}", volume)
        now = time.monotonic()
        if tick.last_price and now - self.depth_emit_at.get(native, 0) >= 0.1:
            self.depth_emit_at[native] = now
            self.tick_received_at[native] = now
            self.on_tick(copy(tick))

    def _new_client_oid(self) -> str:
        with self.order_lock:
            self.order_count = (self.order_count + 1) % 10_000
            return f"vn{int(time.time() * 1000)}{self.order_count:04d}"[:32]

    def _resolve_margin_mode(self, req):
        explicit = getattr(req, "margin_mode", None)
        if explicit is not None:
            if explicit not in {"crossed", "isolated"}:
                raise ValueError("保证金模式必须明确选择全仓或逐仓")
            return explicit
        symbol = native_symbol(api_symbol(req.symbol))
        modes = {getattr(item, "margin_mode", "crossed") for item in self.live_positions.values()
                 if item.symbol == symbol and abs(item.volume) > 0}
        for order in self.live_open_orders.values():
            if order.symbol == symbol:
                modes.add((order.extra or {}).get("margin_mode", "unknown"))
        if not modes:
            modes = {item.get("marginMode", "unknown") for item in self.account_settings.get("symbolConfigList", [])
                     if item.get("symbol") == api_symbol(req.symbol) and item.get("category") == CATEGORY}
        if len(modes) > 1 or "unknown" in modes:
            raise ValueError("同合约存在多个或未知保证金模式，必须明确全仓/逐仓后下单")
        return next(iter(modes), "crossed")

    def _order_payload(self, req: OrderRequest, client_oid: str) -> dict[str, str]:
        if req.type not in {OrderType.LIMIT, OrderType.MARKET, OrderType.FAK, OrderType.FOK}:
            raise ValueError(f"Bitget 暂不支持此委托类型：{req.type.value}")
        symbol = api_symbol(req.symbol)
        self._validate_order_values(symbol, req)
        payload: dict[str, str] = {
            "category": CATEGORY,
            "marginMode": self._resolve_margin_mode(req),
            "symbol": symbol,
            "qty": format(req.volume, ".12g"),
            "side": "buy" if req.direction == Direction.LONG else "sell",
            "orderType": "market" if req.type == OrderType.MARKET else "limit",
            "clientOid": client_oid,
        }
        if payload["orderType"] == "limit":
            payload["price"] = format(req.price, ".12g")
            payload["timeInForce"] = {
                OrderType.FAK: "ioc", OrderType.FOK: "fok",
            }.get(req.type, "gtc")
        if self.hold_mode == "hedge_mode":
            if req.offset == Offset.OPEN:
                payload["posSide"] = "long" if req.direction == Direction.LONG else "short"
            elif req.offset in {Offset.CLOSE, Offset.CLOSETODAY, Offset.CLOSEYESTERDAY}:
                payload["posSide"] = "short" if req.direction == Direction.LONG else "long"
            else:
                raise ValueError("双向持仓模式必须选择开仓或平仓")
        else:
            payload["reduceOnly"] = (
                "yes" if req.offset in {Offset.CLOSE, Offset.CLOSETODAY, Offset.CLOSEYESTERDAY}
                else "no"
            )
        return payload

    def _validate_order_values(self, symbol: str, req: OrderRequest) -> None:
        spec = self.instrument_specs.get(symbol)
        if not spec:
            return
        volume = Decimal(str(req.volume))
        minimum = Decimal(str(spec.get("minOrderQty") or "0"))
        maximum = Decimal(str(spec.get("maxMarketOrderQty" if req.type==OrderType.MARKET else "maxOrderQty") or "0"))
        from .order_sizing import spec_quantity_step
        quantity_step = spec_quantity_step(spec)
        if volume < minimum:
            raise ValueError(f"委托数量低于最小值 {minimum}")
        if maximum and volume > maximum:
            raise ValueError(f"委托数量超过最大值 {maximum}")
        if quantity_step and volume % quantity_step:
            raise ValueError(f"委托数量必须是 {quantity_step} 的整数倍")
        if req.type != OrderType.MARKET:
            price = Decimal(str(req.price))
            price_step = Decimal(str(spec.get("priceMultiplier") or "0"))
            if price <= 0:
                raise ValueError("限价委托价格必须大于0")
            if price_step and price % price_step:
                raise ValueError(f"委托价格必须是 {price_step} 的整数倍")
            minimum_amount = Decimal(str(spec.get("minOrderAmount") or "0"))
            if minimum_amount and price * volume < minimum_amount:
                raise ValueError(f"委托金额不得低于 {minimum_amount} USDT")
        elif req.offset==Offset.OPEN and Decimal(str(spec.get('minOrderAmount') or 0)):
            native=native_symbol(symbol);tick=self.ticks.get(native);stamp=self.tick_received_at.get(native,0)
            if not tick or not stamp or time.monotonic()-stamp>10:raise ValueError('市价开仓需等待新鲜盘口以校验最低名义额')
            price=Decimal(str(tick.ask_price_1 if req.direction==Direction.LONG else tick.bid_price_1))
            if price<=0 or price*volume<Decimal(str(spec['minOrderAmount'])):raise ValueError('市价开仓名义额低于合约最低要求')

    def _place_order(self, req: OrderRequest, order: OrderData) -> None:
        try:
            data = self.private_client.place_order(self._order_payload(req, order.orderid))
            exchange_id = str(data.get("orderId") or "")
            if exchange_id:
                self.exchange_orderids[order.orderid] = exchange_id
            order.status = Status.NOTTRADED
            self.on_order(copy(order))
            self.write_log(f"Bitget 已受理实盘委托：{order.orderid}")
            self._poll_order(order.orderid, order)
        except OrderOutcomeUnknown as exc:
            self.write_log(f"Bitget 委托结果未知，按 clientOid 对账：{order.orderid}；{exc}")
            self._poll_order(order.orderid, order)
        except Exception as exc:
            order.status = Status.REJECTED
            self.tracked_orders.discard(order.orderid)
            self.on_order(copy(order))
            self.write_log(f"Bitget 实盘委托失败：{exc}")

    def _cancel_order(self, req: CancelRequest) -> None:
        try:
            exchange_id = self.exchange_orderids.get(req.orderid)
            self.private_client.cancel_order(order_id=exchange_id, client_oid=None if exchange_id else req.orderid)
            self.write_log(f"Bitget 已受理撤单请求：{req.orderid}")
        except Exception as exc:
            self.write_log(f"Bitget 撤单请求失败：{exc}")

    def _poll_order(
        self, client_oid: str, base: OrderData, attempts: int = 60, delay: float = 1
    ) -> bool:
        for _ in range(attempts):
            try:
                row = self.private_client.get_order_info(
                    order_id=self.exchange_orderids.get(client_oid), client_oid=client_oid,
                )
                order = self._order_from_row(row, base)
                self.on_order(order)
                if not order.is_active():
                    self.tracked_orders.discard(client_oid)
                    return True
            except Exception as exc:
                self.write_log(f"委托状态查询失败 {client_oid}：{exc}")
            time.sleep(delay)
        self.write_log(f"委托仍未确认终态，保持未决并继续由账户同步对账：{client_oid}")
        return False

    def _sync_private_state(self, generation: int) -> None:
        while (
            self.live_trading_enabled
            and generation == self.live_generation
            and self.private_client is not None
        ):
            self.query_account()
            self.query_position()
            if time.monotonic() - self.settings_received_at > 30:
                self.query_account_settings()
            try:
                data = self.private_client.get_unfilled_orders(category=CATEGORY)
                self._publish_open_order_snapshot(private_list_rows(data, "活动委托"))
                fills = self.private_client.get_fills(category=CATEGORY)
                for row in private_list_rows(fills, "成交"):
                    trade = self._trade_from_row(row)
                    if trade.tradeid not in self.seen_fills:
                        self.seen_fills.add(trade.tradeid)
                        self.daily_turnover += abs(trade.price * trade.volume)
                        self.on_trade(trade)
            except Exception as exc:
                self.write_log(f"实盘委托/成交同步失败：{exc}")
            time.sleep(3)

    def margin_snapshot(self):
        from copy import deepcopy
        return MarginSnapshot(self.gateway_name, self.server, self.account_risk,
                              deepcopy(self.account_settings), tuple(copy(p) for p in self.live_positions.values()),
                              self.account_received_at, self.positions_received_at,
                              self.settings_received_at, dict(self.margin_errors))

    def _publish_margin_state(self):
        self.event_engine.put(Event(EVENT_MARGIN_SNAPSHOT, self.margin_snapshot()))

    def query_account_settings(self):
        with self.margin_io_lock:
            if self.private_client is None:
                return
            context = (self.private_client, self.live_generation, self.server)
            try:
                settings = context[0].get_account_settings()
                if not self._private_read_current(context):
                    return
                self._validate_account_settings(settings)
                hold_mode = settings.get("holdMode")
                if hold_mode and hold_mode != self.hold_mode:
                    self.private_state_ready = False
                    raise RuntimeError("交易所持仓模式已变化，请重新确认交易路由")
                self.account_settings = dict(settings)
                self.settings_received_at = time.monotonic()
                self.margin_errors.pop("settings", None)
            except Exception as exc:
                if not self._private_read_current(context):
                    return
                self.margin_errors["settings"] = str(exc)
                self.write_log(f"实盘杠杆设置同步失败：{exc}")
            self._publish_margin_state()

    @staticmethod
    def _validate_account_settings(settings):
        if not isinstance(settings, dict):
            raise ValueError("账户设置响应无效")
        if settings.get("holdMode", "one_way_mode") not in {"one_way_mode", "hedge_mode"}:
            raise ValueError("账户持仓模式无效")
        configs = settings.get("symbolConfigList", [])
        if not isinstance(configs, list) or any(not isinstance(row, dict) for row in configs):
            raise ValueError("杠杆配置列表无效")

    def _validated_positions(self, rows):
        current = {}
        for row in rows:
            position = self._position_from_row(row)
            if position.vt_positionid in current:
                raise ValueError("重复仓位身份，未应用持仓快照")
            current[position.vt_positionid] = position
        return {key: item for key, item in current.items() if abs(item.volume) > 0}

    def _publish_position_snapshot(self, rows):
        """Validate atomically, retain detailed scopes, publish native aggregates."""
        current = self._validated_positions(rows)
        native = aggregate_native_positions(current.values())
        previous = self._native_positions
        self.live_positions = current
        self._native_positions = native
        self.positions_received_at = time.monotonic()
        self.margin_errors.pop("positions", None)
        for position in native.values():
            self.on_position(position)
        for positionid, position in previous.items():
            if positionid not in native:
                closed = copy(position)
                closed.volume = closed.frozen = closed.pnl = 0
                self.on_position(closed)
        self._publish_margin_state()

    def _publish_open_order_snapshot(self, rows: list[dict[str, Any]]) -> None:
        """Reconcile the complete unfilled-order snapshot with prior live rows."""
        current: dict[str, OrderData] = {}
        for row in rows:
            order = self._order_from_row(row)
            current[order.orderid] = order
            self.on_order(order)

        missing = set(self.live_open_orders).difference(current)
        for client_oid in missing:
            previous = self.live_open_orders[client_oid]
            try:
                row = self.private_client.get_order_info(
                    order_id=self.exchange_orderids.get(client_oid),
                    client_oid=client_oid,
                )
                order = self._order_from_row(row, previous)
                self.on_order(order)
                if order.is_active():
                    current[client_oid] = order
            except Exception as exc:
                current[client_oid] = previous
                self.write_log(f"委托快照对账失败 {client_oid}：{exc}")
        self.live_open_orders = current

    def _order_from_row(self, row: dict[str, Any], base: OrderData | None = None) -> OrderData:
        client_oid = str(row.get("clientOid") or (base.orderid if base else row.get("orderId")))
        if row.get("orderId"):
            self.exchange_orderids[client_oid] = str(row["orderId"])
        status = {
            "live": Status.NOTTRADED, "new": Status.NOTTRADED,
            "partially_filled": Status.PARTTRADED, "filled": Status.ALLTRADED,
            "cancelled": Status.CANCELLED, "canceled": Status.CANCELLED,
        }.get(str(row.get("orderStatus") or "").lower(), Status.SUBMITTING)
        direction = Direction.LONG if str(row.get("side")).lower() == "buy" else Direction.SHORT
        pos_side = str(row.get("posSide") or "").lower()
        reduce_only = str(row.get("reduceOnly") or "no").lower() == "yes"
        offset = Offset.CLOSE if reduce_only else Offset.OPEN
        if self.hold_mode == "hedge_mode" and pos_side:
            offset = Offset.OPEN if (
                (direction == Direction.LONG and pos_side == "long")
                or (direction == Direction.SHORT and pos_side == "short")
            ) else Offset.CLOSE
        type_ = OrderType.MARKET if str(row.get("orderType")).lower() == "market" else OrderType.LIMIT
        timestamp = int(row.get("updatedTime") or row.get("createdTime") or 0)
        order = OrderData(
            gateway_name=self.gateway_name,
            symbol=native_symbol(str(row.get("symbol") or api_symbol(base.symbol))),
            exchange=Exchange.GLOBAL, orderid=client_oid, type=type_,
            direction=direction, offset=offset,
            price=float(row.get("price") or (base.price if base else 0)),
            volume=float(row.get("qty") or (base.volume if base else 0)),
            traded=float(row.get("cumExecQty") or 0), status=status,
            datetime=datetime.fromtimestamp(timestamp / 1000, timezone.utc) if timestamp else None,
            reference=base.reference if base else "Bitget",
        )
        order.extra = {"margin_mode": row.get("marginMode") or ((base.extra or {}).get("margin_mode") if base else "unknown")}
        self.known_orders[client_oid] = copy(order)
        return order

    def _trade_from_row(self, row: dict[str, Any]) -> TradeData:
        direction = Direction.LONG if str(row.get("side")).lower() == "buy" else Direction.SHORT
        client_oid = str(row.get("clientOid") or row.get("orderId") or "")
        known = self.known_orders.get(client_oid)
        if known is not None:
            offset = known.offset
        else:
            pos_side = str(row.get("posSide") or "").lower()
            reduce_only = str(row.get("reduceOnly") or "no").lower() == "yes"
            offset = Offset.CLOSE if reduce_only else Offset.OPEN
            if self.hold_mode == "hedge_mode" and pos_side:
                offset = Offset.OPEN if (
                    (direction == Direction.LONG and pos_side == "long")
                    or (direction == Direction.SHORT and pos_side == "short")
                ) else Offset.CLOSE
        timestamp = int(row.get("execTime") or row.get("createdTime") or row.get("updatedTime") or 0)
        trade = TradeData(
            gateway_name=self.gateway_name,
            symbol=native_symbol(str(row.get("symbol") or "BTCUSDT")),
            exchange=Exchange.GLOBAL,
            orderid=client_oid,
            tradeid=str(row.get("execId") or row.get("tradeId") or ""),
            direction=direction, offset=offset,
            price=float(row.get("execPrice") or 0), volume=float(row.get("execQty") or 0),
            datetime=datetime.fromtimestamp(timestamp / 1000, timezone.utc) if timestamp else datetime.now(timezone.utc),
        )
        trade.extra = fill_account_amounts(row)
        return trade

    def _position_from_row(self, row):
        if not row.get("symbol"):
            raise ValueError("持仓缺少 symbol")
        side = str(row.get("posSide") or "net").lower()
        if side not in {"long", "short", "net"}:
            raise ValueError("持仓方向无效")
        direction = {"long": Direction.LONG, "short": Direction.SHORT}.get(side, Direction.NET)
        quantity_field = "total" if row.get("total") is not None else "size"
        volume = required_number(row, quantity_field)
        frozen = optional_number(row.get("frozen", "0"))
        if frozen is None or frozen < 0 or frozen > abs(volume):
            raise ValueError("持仓冻结数量无效")
        available = optional_number(row.get("available"))
        if available is not None and (available < 0 or available > abs(volume)):
            raise ValueError("持仓可平数量无效")
        if direction != Direction.NET and volume < 0:
            raise ValueError("多空持仓数量不能为负")
        mode = str(row.get("marginMode") or "unknown")
        if mode not in {"crossed", "isolated", "unknown"}:
            raise ValueError("持仓保证金模式无效")
        fields = exchange_position_fields(row)
        if fields["entry"] is None:
            raise ValueError("持仓字段 avgPrice 缺失或无效")
        leverage = fields["leverage"]
        return MarginPosition(
            gateway_name=self.gateway_name, environment=self.server,
            category=str(row.get("category") or CATEGORY),
            symbol=native_symbol(str(row["symbol"])), exchange=Exchange.GLOBAL,
            direction=direction, volume=volume, frozen=frozen,
            price=fields["entry"], pnl=fields["pnl"] if fields["pnl"] is not None else 0.0,
            margin_coin=str(row.get("marginCoin") or "USDT"), margin_mode=mode,
            hold_mode=str(row.get("holdMode") or "unknown"),
            leverage=leverage if leverage and leverage > 0 else None,
            margin_balance=optional_number(row.get("positionBalance")),
            maintenance_margin_rate=optional_number(row.get("mmr")),
            liquidation_price=optional_number(row.get("liquidationPrice")),
            mark_price=fields["mark_price"], available_volume=available,
            profit_rate=optional_number(row.get("profitRate")),
            profit_rate_raw=row.get("profitRate"),
            margin_coin_index_price=optional_number(row.get("marginCoinIndexPrice")),
            updated_ms=int(row["updatedTime"]) if str(row.get("updatedTime", "")).isdigit() else None,
            unrealized_pnl_raw=row.get("unrealisedPnl", row.get("unrealizedPnl")),
            unrealized_pnl_available=fields["pnl"] is not None,
            realized_pnl=optional_number(row.get("curRealisedPnl")),
            realized_pnl_raw=row.get("curRealisedPnl"),
            funding_fee=optional_number(row.get("totalFunding")),
            funding_fee_raw=row.get("totalFunding", row.get("totalFundingFee")),
            open_fee=optional_number(row.get("openFeeTotal")),
            open_fee_raw=row.get("openFeeTotal"),
            close_fee=optional_number(row.get("closeFeeTotal")),
            close_fee_raw=row.get("closeFeeTotal"),
            created_ms=fields["created_ms"], read_fields=fields,
        )

    @staticmethod
    def _interval_name(interval: Interval) -> str:
        if interval == Interval.MINUTE:
            return "1m"
        if interval == Interval.HOUR:
            return "1H"
        raise ValueError("GUI 历史查询当前支持 1m 和 1h；5m/15m 由 BarGenerator 本地合成")

    @staticmethod
    def _as_utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _query_local(
        self, symbol: str, interval: str, start_ms: int, end_ms: int
    ) -> list[BarData] | None:
        minute_start = start_ms
        minute_end = end_ms
        rows = self._query_local_rows(symbol, minute_start, minute_end)
        if rows is None:
            return None

        expected = (minute_end - minute_start) // 60_000
        if len(rows) != expected or any(
            int(row[0]) != minute_start + i * 60_000 for i, row in enumerate(rows)
        ):
            return None
        normalized = [list(row) for row in rows]
        if interval == "1H":
            normalized = self._aggregate_hours(normalized)
        bars = to_bars(normalized, symbol, interval)
        for bar in bars:
            bar.gateway_name = self.gateway_name
        return bars

    def _query_local_rows(
        self, symbol: str, start_ms: int, end_ms: int
    ) -> list[tuple] | None:
        try:
            sym = api_symbol(symbol)
        except ValueError:
            return None
        from .market_storage import archive_path as storage_archive_path
        candidates: list[Path] = []
        if sym == "BTCUSDT" and self.archive_path.is_file():
            candidates.append(self.archive_path)
        canonical = storage_archive_path(sym, self.data_root)
        if canonical.is_file() and canonical not in candidates:
            candidates.append(canonical)
        if self.archive_path.is_file() and self.archive_path not in candidates:
            candidates.append(self.archive_path)
        for path in candidates:
            try:
                db = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True, timeout=2)
                try:
                    db.execute("PRAGMA query_only=ON")
                    has_meta = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'"
                    ).fetchone()
                    if not has_meta:
                        if sym != "BTCUSDT":
                            continue
                    else:
                        meta = dict(db.execute("SELECT key,value FROM metadata").fetchall())
                        if meta.get("symbol") != sym:
                            continue
                        if meta.get("category") and meta["category"] != CATEGORY:
                            continue
                    rows = db.execute(
                        """SELECT timestamp_ms,open,high,low,close,base_volume,quote_turnover
                           FROM candles WHERE timestamp_ms>=? AND timestamp_ms<?
                           ORDER BY timestamp_ms""",
                        (start_ms, end_ms),
                    ).fetchall()
                    return rows
                finally:
                    db.close()
            except (sqlite3.Error, OSError):
                continue
        return None

    @staticmethod
    def _aggregate_hours(rows: list[list[Any]]) -> list[list[Any]]:
        result: list[list[Any]] = []
        for offset in range(0, len(rows), 60):
            chunk = rows[offset:offset + 60]
            if len(chunk) != 60:
                raise ValueError("1h 聚合区间必须由 60 根完整 1m K线组成")
            result.append([
                chunk[0][0],
                chunk[0][1],
                max(row[2] for row in chunk),
                min(row[3] for row in chunk),
                chunk[-1][4],
                sum(row[5] for row in chunk),
                sum(row[6] for row in chunk),
            ])
        return result
