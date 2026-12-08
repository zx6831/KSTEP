"""PAPER execution host. Imported only AFTER CLI establishes .vntrader."""
from __future__ import annotations

import importlib
import json
import math
import os
import threading
import time
import traceback
import uuid
from collections import deque
from copy import copy, deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from vnpy.event import Event, EventEngine
from vnpy.trader.constant import Direction, Exchange, Offset, OrderType
from vnpy.trader.engine import MainEngine
from vnpy.trader.database import DB_TZ
from vnpy.trader.event import EVENT_CONTRACT, EVENT_LOG, EVENT_ORDER, EVENT_TICK, EVENT_TRADE
from vnpy.trader.object import OrderRequest, SubscribeRequest, TickData
from vnpy_ctastrategy.engine import CtaEngine
from vnpy_paperaccount.engine import PaperEngine

from ..gateway import BitgetGateway, api_symbol, contract_from_instrument, native_symbol
from ..market_storage import available_datasets, data_root, resolve_runtime_archive
from ..paper_account import PaperAccountService
from ..paper_funding import PaperFundingWorker
from ..paper_ledger import PaperEquityLedger
from ..paper_margin import install_paper_margin
from ..private import BitgetPrivateClient
from ..realtime_chart import (
    API_PERIODS, RealtimeCandles, make_bar, parse_kline_message_with_symbol,
)
from .store import ID, ProtocolError, RuntimeStore, encoded
from .real_account import RealAccountReader
from ..strategy_catalog import parameter_help, strategy_template_help

COMMAND = "eHostedPaperCommand"
QUERY = "eHostedWorkbenchQuery"
PULSE = "eHostedPaperPulse"
INIT_DONE = "eHostedPaperInitDone"
CANDLES = "eHostedPaperCandles"
SYMBOL = "BITGET_USDT-FUTURES_BTCUSDT"
VT_SYMBOL = SYMBOL + ".GLOBAL"
TEMPLATES = {
    "PaperHeartbeatStrategy": ("paper_heartbeat_v1", "PAPER 执行心跳"),
    "PaperBarSignalStrategy": ("paper_bar_signal_v1", "PAPER K线信号诊断"),
    "MarginCandleProbeStrategy": ("margin_candle_probe_v1", "PAPER K线与杠杆测试"),
    "BtcUsdtV13StrictStrategy": ("btcusdt_v13_strict_vnpy_adapter", "V13 严格手数"),
    "BtcUsdtV14DualCoreStrategy": ("btcusdt_v14_dual_core", "V14 双主仓 D0"),
}
PARAM_LABELS = {
    "fixed_size": "每次数量", "hold_seconds": "持仓秒数", "flat_seconds": "空仓等待秒数",
    "max_round_trips": "最多开平轮次", "warmup_days": "历史预热天数", "margin_mode": "保证金模式",
    "strategy_leverage": "策略杠杆", "expected_leverage": "策略杠杆", "entry_side": "入场方向",
    "order_timeout_seconds": "委托超时秒数", "cancel_ack_timeout_seconds": "撤单确认超时秒数",
    "crossing_bps": "主动成交偏移 bp", "allow_live": "实盘许可（禁用）",
    "signal_window": "信号参考K线数", "signal_threshold_bps": "收盘偏离阈值 bp",
    "hold_bars": "持仓收盘K线数", "max_tick_gap_seconds": "行情断档阈值秒数",
    "one_side_cost": "单边交易成本率", "order_slippage_bps": "委托滑点 bp",
}


def deny_private(*args, **kwargs):
    raise RuntimeError("PAPER服务禁止初始化私有客户端或操作真实/Demo账户")


def _strategy_api_symbol(strategy) -> str:
    raw = getattr(strategy, "symbol", None) or getattr(strategy, "vt_symbol", "")
    return api_symbol(str(raw).split(".", 1)[0])


class PublicOnlyGateway(BitgetGateway):
    """Inherited public market transport; all private paths are hard-disabled."""

    enable_live_trading = deny_private
    disable_live_trading = deny_private
    send_order = deny_private
    cancel_order = deny_private
    send_quote = deny_private
    cancel_quote = deny_private
    query_account = deny_private
    query_position = deny_private
    query_account_settings = deny_private
    _sync_private_state = deny_private
    _place_order = deny_private
    _cancel_order = deny_private


class HostedCtaEngine(CtaEngine):
    """Retain native dispatch, but record exceptions hidden by upstream flags."""

    def __init__(self, main_engine, event_engine):
        self.failures = {}
        super().__init__(main_engine, event_engine)

    def call_strategy_func(self, strategy, func, params=None):
        try:
            if params is not None:
                func(params)
            else:
                func()
        except Exception:
            strategy.inited = False
            strategy.trading = False
            self.failures[strategy.strategy_name] = traceback.format_exc()
            self.write_log("策略回调失败，托管闭锁：" + self.failures[strategy.strategy_name], strategy)


class HostedPaperEngine(PaperEngine):
    def send_order(self, req, gateway_name):
        if not req.volume or not self.main_engine.get_contract(req.vt_symbol):
            return ""
        identity = self.hosted_store.allocate_order_id()
        order = req.create_order_data(identity, "PAPER")
        self.put_event(EVENT_ORDER, copy(order))
        self.put_event("ePaperNewOrder", order)
        return order.vt_orderid


class PaperRuntime:
    def __init__(self, root: Path, source_root: Path, *, offline=False, balance=100000, archive=None):
        import vnpy.trader.utility as utility

        self.root = root.resolve()
        self.source_root = Path(source_root).resolve()
        self.data_root = data_root(os.getenv("BITGET_DATA_ROOT") or self.source_root / "data/bitget")
        if utility.TEMP_DIR.resolve() != self.root / ".vntrader":
            raise RuntimeError("必须先隔离data-root再导入vn.py；拒绝访问现有账户目录")
        # A process-wide trap supplements the public-only gateway and final router.
        BitgetPrivateClient.__init__ = deny_private
        BitgetPrivateClient.from_env = classmethod(deny_private)
        self.offline = offline
        self.epoch = uuid.uuid4().hex
        self.store = RuntimeStore(self.root / "control.sqlite")
        self.seq = 0
        self.logs = deque(maxlen=300)
        self.errors = {}
        self.paused = set()
        self.initializing = set()
        self.recovery_blocked = False
        self.stop_event = threading.Event()
        self.snapshot_json = "{}"
        self._snapshot_json_symbol = None
        self.symbol_lock = threading.RLock()
        self._available_cache = (0.0, [])
        datasets = self._refresh_available_datasets(force=True)
        self.active_symbol = "BTCUSDT" if any(d["symbol"] == "BTCUSDT" for d in datasets) else datasets[0]["symbol"]
        self.subscribed_symbols = {self.active_symbol}
        self._recent_symbols = deque([self.active_symbol], maxlen=12)
        self.ticks = {}
        self.tick_at_by_symbol = {}
        self.tick_count_by_symbol = {}
        self.pending = threading.BoundedSemaphore(32)
        self.candles_by_symbol = {self.active_symbol: RealtimeCandles(self.active_symbol)}
        self.history_by_symbol = {self.active_symbol: {p: [] for p in API_PERIODS}}
        self._candles_versions = {}
        self._chart_cache = {}
        self._templates_cache = (-1, [])
        self._strategy_sync = {}
        self._history_fetching = set()
        self._snapshot_cache = {}
        self._overview_tickers = {}
        self._overview_sparklines = {}
        self._overview_sparkline_at = {}
        self._offline_overview_cache = {}
        self.feed = None
        self.workers = []
        self.archive_sync = None
        self.archive_status = dict(state='offline' if offline else 'starting',message='')

        self.main = MainEngine(EventEngine())
        self.main.manual_orders_enabled = False
        self.main.add_gateway(PublicOnlyGateway, "BITGET")
        self.gateway = self.main.get_gateway("BITGET")
        self.gateway.history_source = "AUTO"
        if self.data_root.is_dir():
            self.gateway.data_root = self.data_root
        if archive:
            self.gateway.archive_path = Path(archive).resolve()
        elif offline:
            self.gateway.archive_path = self.root/'market-history.sqlite'
        else:
            shared_archive = resolve_runtime_archive(self.root, self.active_symbol, data_root=self.data_root)
            if shared_archive.is_file():
                self.gateway.archive_path = shared_archive.resolve()
        paper = self.main.add_engine(HostedPaperEngine)
        paper.hosted_store = self.store
        self.paper = paper
        # PaperEngine globally patches the router; in this host PAPER is the ONLY route.
        native_send = self.main.send_order
        native_cancel = self.main.cancel_order
        self.ledger = PaperEquityLedger(balance, path=self.root / ".vntrader" / "paper_equity.json")
        previous = self.ledger.margin_state or {}
        had_pending = any(o.get("active") for o in previous.get("orders", {}).values())
        self.accounts = PaperAccountService(self.main, self.ledger)
        self.main.paper_account_service = self.accounts
        self.margin = install_paper_margin(self.main, self.accounts)
        original_execution=self.margin.strategy_execution
        def hosted_execution(req,scope):
            if req.reference=='REMOTE_MANUAL':
                return dict(owner='MANUAL',leverage=self.margin.book.leverage(scope['symbol'],scope['mode'],scope['side']))
            result=original_execution(req,scope)
            if result is None and req.reference.startswith('CtaStrategy_'):
                return dict(owner=req.reference,leverage=self.margin.book.leverage(scope['symbol'],scope['mode'],scope['side']))
            return result
        self.margin.strategy_execution=hosted_execution
        # HostedPaperEngine commits its own durable sequence before publishing each order.
        # A restored gross book is authoritative; old native net positions are a projection.
        self.recovery_blocked = bool(self.margin.book.state["positions"] or had_pending)
        self.pre_restart_pending = had_pending
        for identity, order in list(self.margin.book.state["orders"].items()):
            if not order["active"] and order.get("status") not in {"已撤销", "全部成交", "拒单"} and had_pending:
                # No external broker exists for PAPER: process death cancels local pending orders.
                self.margin.book.release(identity, "重启取消")
        cross = self.paper.cross_order
        def guarded_cross(order, tick):
            metadata = self.margin.book.state["orders"].get(order.vt_orderid, {})
            owner = metadata.get("owner", "").removeprefix("CtaStrategy_")
            # Older templates have no leverage/owner snapshot; resolve native CTA map.
            strategy = self.cta.orderid_strategy_map.get(order.vt_orderid)
            name = strategy.strategy_name if strategy else owner
            if not metadata.get("close") and (self.recovery_blocked or self.errors or name in self.paused or name in self.cta.failures):
                self.margin.reject(order, "暂停/恢复闭锁期间取消新增风险委托")
                return
            cross(order, tick)
        self.paper.cross_order = guarded_cross
        self.main.send_order = self._guard_orders(self.main.send_order)
        self.main.cancel_order = lambda req, route: native_cancel(req, route) if route == "PAPER" else deny_private()
        self.main.send_quote = deny_private
        self.main.cancel_quote = deny_private

        events = self.main.event_engine
        events.register(EVENT_TICK, self.on_tick)
        events.register(EVENT_LOG, self.on_log)
        events.register(EVENT_TRADE, self.on_trade)
        self.cta = self.main.add_engine(HostedCtaEngine)
        self.cta.openings_paused=lambda name:name in self.paused
        # Load only explicit PAPER-capable packages; no GUI/backtester loader import.
        from ai_quant_factors.strategy_packages import inspect_strategy_packages
        packages = {p["name"]: p for p in inspect_strategy_packages(source_root / "strategies")}
        for name, (package, _) in TEMPLATES.items():
            info = packages.get(package)
            if info is None or info["errors"] or info["metadata"].get("live_trading_allowed", False):
                continue
            # Explicit whitelist is the execution permission, not an arbitrary uploaded manifest.
            module = importlib.import_module("strategies." + package + ".strategy")
            self.cta.classes[name] = getattr(module, name)
        from .jobs import load_classes, JobController
        self.cta.classes.update(load_classes(source_root))
        self.cta.load_strategy_data()
        self.cta.register_event()
        for row in self.store.strategies():
            if row["class_name"] not in self.cta.classes:
                raise RuntimeError("已保存的模板不在PAPER白名单：" + row["class_name"])
            vt_sym = row.get("symbol") or VT_SYMBOL
            self.cta.add_strategy(row["class_name"], row["name"], vt_sym, row["parameters"])
        events.register(COMMAND, self.on_command)
        events.register(QUERY, self.on_query)
        events.register(INIT_DONE, self.on_init_done)
        events.register(CANDLES, self.on_candles)
        events.register(PULSE, self.on_pulse)
        from .workbench import Workbench
        self.workbench = Workbench(self)
        self.real = RealAccountReader(self.root, source_root)
        self.jobs = JobController(self.root,source_root,self.gateway.archive_path,offline,data_root=self.data_root)
        if offline:
            self.gateway.market.get = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("离线测试禁止公共网络"))
            self._offline_contract()
            self._seed_offline_charts()
        else:
            self._worker(self._connect_public, "paper-public-connect")
            from ..cache_sync import ArchiveSyncService
            from .history_sync import sync_public_histories
            from functools import partial
            def sync_notice(status):
                self.archive_status=dict(state=status.state,message=status.message,updated_at=time.time(),
                    inserted=status.report.inserted if status.report else None,
                    by_symbol=getattr(status.report,'by_symbol',{}))
            self.archive_sync=ArchiveSyncService(sync=partial(sync_public_histories,self.root,self._required_symbols,log=self.log),interval=60,notify=sync_notice)
            self.archive_sync.start()
        self._worker(self._clock, "paper-runtime-clock")
        if self.recovery_blocked:
            self.log("重启发现PAPER持仓/未完成委托，新增风险闭锁；不会自动续跑策略")
        self.log("独立PAPER核心已建立；私有客户端/真实及Demo交易入口禁用")
        self.funding_worker = None if self.offline else PaperFundingWorker(self.ledger, self.log)

    def _worker(self, target, name):
        thread = threading.Thread(target=target, name=name, daemon=True)
        self.workers.append(thread)
        thread.start()

    def log(self, message):
        self.main.write_log(message, "PAPER_SERVER")

    def on_log(self, event):
        msg = str(event.data.msg or "")
        entry = dict(time=time.time(), source=event.data.gateway_name, message=msg)
        for token in msg.replace(".GLOBAL", "").split():
            if token.startswith("BITGET_USDT-FUTURES_"):
                try:
                    entry["symbol"] = api_symbol(token)
                    break
                except ValueError:
                    pass
        self.logs.append(entry)

    @property
    def tick(self):
        return self.ticks.get(self.active_symbol)

    @property
    def tick_at(self):
        return self.tick_at_by_symbol.get(self.active_symbol, 0.0)

    @tick_at.setter
    def tick_at(self, value):
        if value <= 0:
            self.tick_at_by_symbol.clear()
        else:
            self.tick_at_by_symbol[self.active_symbol] = value

    @property
    def tick_count(self):
        return self.tick_count_by_symbol.get(self.active_symbol, 0)

    @property
    def candles(self):
        return self.candles_by_symbol[self.active_symbol]

    @property
    def history(self):
        return self.history_by_symbol[self.active_symbol]

    def _refresh_available_datasets(self, force=False):
        now = time.monotonic()
        with self.symbol_lock:
            cached_at, cached = self._available_cache
            if not force and cached and now - cached_at < 15:
                return cached
            try:
                items = available_datasets(self.data_root, allow_fallback_scan=False) if self.data_root.is_dir() else []
            except Exception:
                items = []
            if not items:
                items = [dict(symbol="BTCUSDT", category="USDT-FUTURES", price_type="trade",
                              path="", first_ms=None, last_ms=None, row_count=0, status="fallback")]
            self._available_cache = (now, items)
            return items

    def available_symbol_list(self):
        return [d["symbol"] for d in self._refresh_available_datasets()]

    def _allowed_symbols(self):
        allowed = set(self.available_symbol_list())
        if not self.offline:
            with self.symbol_lock:
                allowed.update(self._overview_tickers.keys())
            allowed.update(self.gateway.instrument_specs.keys())
        for p in list(self.margin.book.state["positions"].values()):
            try:
                allowed.add(api_symbol(p["symbol"]))
            except ValueError:
                pass
        for o in list(self.margin.book.state["orders"].values()):
            if o.get("active"):
                try:
                    allowed.add(api_symbol(o["symbol"]))
                except ValueError:
                    pass
        for s in list(self.cta.strategies.values()):
            try:
                allowed.add(_strategy_api_symbol(s))
            except ValueError:
                pass
        return allowed

    def _required_symbols(self):
        with self.symbol_lock:
            required = {self.active_symbol} | set(self._recent_symbols)
        for p in list(self.margin.book.state["positions"].values()):
            try:
                required.add(api_symbol(p["symbol"]))
            except ValueError:
                pass
        for o in list(self.margin.book.state["orders"].values()):
            if o.get("active"):
                try:
                    required.add(api_symbol(o["symbol"]))
                except ValueError:
                    pass
        for s in list(self.cta.strategies.values()):
            try:
                required.add(_strategy_api_symbol(s))
            except ValueError:
                pass
        return sorted(required)

    def _ensure_valid_active_symbol(self):
        datasets = self._refresh_available_datasets()
        allowed = self._allowed_symbols()
        if self.active_symbol not in allowed:
            next_sym = next((d["symbol"] for d in datasets if d["symbol"] in allowed), None)
            if next_sym is None:
                next_sym = next(iter(sorted(allowed)), "BTCUSDT")
            self.active_symbol = next_sym
            self.ensure_symbol_active(self.active_symbol)
        return self.active_symbol

    def _offline_spec(self, sym):
        if sym == "BTCUSDT":
            return dict(symbol="BTCUSDT", minOrderQty="0.0001", quantityMultiplier="0.0001",
                        quantityPrecision="4", minOrderAmount="5", maxOrderQty="100",
                        maxMarketOrderQty="100", pricePrecision="1", priceMultiplier="0.1")
        from ..client_chart_exchange import SyntheticChartSource
        base, _, _, _, decimals = SyntheticChartSource.base_profile(sym)
        price_step = format(10 ** -decimals, f".{decimals}f")
        if base >= 1000:
            q_prec, q_step = "4", "0.0001"
        elif base >= 100:
            q_prec, q_step = "2", "0.01"
        elif base >= 1:
            q_prec, q_step = "1", "0.1"
        else:
            q_prec, q_step = "0", "1"
        max_qty = str(max(100, int(100000 / max(base, 0.1))))
        return dict(symbol=sym, minOrderQty=q_step, quantityMultiplier=q_step,
                    quantityPrecision=q_prec, minOrderAmount="5", maxOrderQty=max_qty,
                    maxMarketOrderQty=max_qty, pricePrecision=str(decimals), priceMultiplier=price_step)

    def _offline_overview_stats(self, sym):
        cached = self._offline_overview_cache.get(sym)
        if cached is not None:
            return cached
        import hashlib
        from ..client_chart_exchange import SyntheticChartSource
        digest = int.from_bytes(hashlib.sha256(sym.encode("utf-8")).digest()[:8], "big")
        if sym == "BTCUSDT":
            base, amp1, decimals = 70000.0, 90.0, 1
            open_p, high_p, low_p, base_last = 70000.0, 70010.0, 69990.0, 70000.0
            turnover = 3_500_000_000.0
        else:
            base, amp1, _, _, decimals = SyntheticChartSource.base_profile(sym)
            open_p = round(base, decimals)
            high_p = round(base + amp1, decimals)
            low_p = round(max(10 ** -decimals, base - amp1), decimals)
            drift_pct = (((digest % 1900) - 700) / 100.0) / 100.0
            base_last = round(max(10 ** -decimals, open_p * (1.0 + drift_pct)), decimals)
            high_p = max(high_p, base_last)
            low_p = min(low_p, base_last)
            turnover_tiers = {
                "ETHUSDT": 1_310_000_000.0,
                "SOLUSDT": 224_460_000.0,
                "BNBUSDT": 182_300_000.0,
                "XRPUSDT": 104_690_000.0,
            }
            turnover = turnover_tiers.get(sym, round(18_000_000.0 + (digest % 140_000_000), 2))
        volume = round(turnover / max(base, 1e-6), 4)
        change_pct = round((base_last - open_p) / open_p, 6) if open_p else 0.0
        funding_rate = round((((digest >> 8) % 24) - 6) * 0.000015, 6)
        phase = (digest % 628) / 100.0
        amp_spark = max(abs(high_p - low_p) * 0.35, base_last * 0.006)
        sparkline = []
        for idx in range(24):
            frac = idx / 23.0
            trend = open_p + (base_last - open_p) * frac
            wave = amp_spark * (0.55 * math.sin(phase + idx * 0.52) + 0.3 * math.cos(phase * 0.7 + idx * 0.95))
            val = trend + wave * math.sin(math.pi * frac)
            val = max(low_p, min(high_p, val))
            sparkline.append(round(val, decimals))
        sparkline[-1] = round(base_last, decimals)
        entry = dict(
            last=base_last,
            open_24h=open_p,
            high_24h=high_p,
            low_24h=low_p,
            volume_24h=volume,
            turnover_24h=turnover,
            change_percent=change_pct,
            mark_price=base_last,
            funding_rate=funding_rate,
            sparkline=sparkline,
            decimals=decimals,
        )
        self._offline_overview_cache[sym] = entry
        return entry

    def _synthesize_offline_tick(self, sym, n=0):
        from ..client_chart_exchange import SyntheticChartSource
        now = datetime.now(timezone.utc)
        native = native_symbol(sym)
        stats = self._offline_overview_stats(sym)
        if sym == "BTCUSDT":
            price = round(70000 + math.sin(n / 20) * 10, 1)
            step = 0.1
            open_p, high_p, low_p = 70000.0, 70010.0, 69990.0
        else:
            base, amp1, _, spread, decimals = SyntheticChartSource.base_profile(sym)
            price = round(base + math.sin(n / 20) * (amp1 * 0.2), decimals)
            step = 10 ** -decimals
            open_p = base
            high_p = round(base + amp1, decimals)
            low_p = round(max(step, base - amp1), decimals)
        change_pct = (price - open_p) / open_p if open_p else 0.0
        now_ms = int(now.timestamp() * 1000)
        slot_ms = 8 * 3600 * 1000
        next_funding_ms = ((now_ms // slot_ms) + 1) * slot_ms
        tick = TickData(gateway_name="BITGET", symbol=native, exchange=Exchange.GLOBAL,
                        datetime=now, last_price=price, bid_price_1=round(max(step, price - step), 8),
                        ask_price_1=round(price + step, 8), bid_volume_1=1, ask_volume_1=1,
                        open_price=open_p, high_price=high_p, low_price=low_p,
                        volume=stats["volume_24h"], turnover=stats["turnover_24h"])
        tick.extra = dict(bitget_market=dict(
            change_percent=change_pct,
            mark_price=price,
            funding_rate=stats["funding_rate"],
            next_funding_time=next_funding_ms,
        ))
        return tick

    def ensure_symbol_active(self, symbol):
        sym = api_symbol(symbol)
        if sym not in self._allowed_symbols():
            raise ProtocolError("该币种暂无完整本地数据，暂不支持切换", 400)
        with self.symbol_lock:
            self.subscribed_symbols.add(sym)
            if sym in self._recent_symbols:
                self._recent_symbols.remove(sym)
            self._recent_symbols.append(sym)
            self.candles_by_symbol.setdefault(sym, RealtimeCandles(sym))
            self.history_by_symbol.setdefault(sym, {p: [] for p in API_PERIODS})
            need_charts = not any(self.history_by_symbol[sym].values())
        if self.offline:
            if sym not in self.gateway.instrument_specs:
                spec = self._offline_spec(sym)
                self.gateway.instrument_specs[sym] = spec
                contract = contract_from_instrument(spec, "BITGET")
                oms = self.main.get_engine("oms")
                if oms is not None:
                    oms.contracts[contract.vt_symbol] = contract
                self.gateway.on_contract(contract)
            if need_charts:
                self._seed_offline_charts(sym)
            if sym not in self.ticks:
                tick = self._synthesize_offline_tick(sym, 0)
                native = native_symbol(sym)
                self.gateway.ticks[native] = tick
                self.gateway.tick_received_at[native] = time.monotonic()
                self.ticks[sym] = copy(tick)
                self.tick_at_by_symbol[sym] = time.monotonic()
                self.tick_count_by_symbol[sym] = self.tick_count_by_symbol.get(sym, 0) + 1
                self._update_chart_tick(sym, tick)
                self.paper.ticks[tick.vt_symbol] = copy(tick)
                self.margin.mark_tick(tick)
                self.gateway.on_tick(tick)
        else:
            if self.gateway.ws_api:
                self.gateway.subscribe(SubscribeRequest(native_symbol(sym), Exchange.GLOBAL))
            if need_charts:
                with self.symbol_lock:
                    if sym not in self._history_fetching:
                        self._history_fetching.add(sym)
                        self._worker(lambda s=sym: self._fetch_initial_symbol(s), f"paper-init-{sym}")
        return sym

    def _fetch_initial_symbol(self, sym):
        try:
            if sym not in self.gateway.instrument_specs:
                self.gateway.ensure_contract(sym)
            self._fetch_symbol_history(sym)
        except Exception as exc:
            self.log(f"{sym} 初始公共行情拉取待重试：{exc}")
        finally:
            with self.symbol_lock:
                self._history_fetching.discard(sym)

    def _ensure_strategy_contract(self, sym, vt_symbol):
        if self.offline:
            self.ensure_symbol_active(sym)
        if self.main.get_contract(vt_symbol) is None:
            try:
                spec = self.gateway.ensure_contract(sym)
                contract = contract_from_instrument(spec, self.gateway.gateway_name)
                # This command runs on the event thread, so the queued contract event
                # cannot update OMS until the command returns.
                self.main.get_engine("oms").process_contract_event(Event(EVENT_CONTRACT, contract))
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                raise ProtocolError(f"{sym} 合约规格尚未就绪：{exc}") from exc
        if not self.offline:
            self.ensure_symbol_active(sym)

    def _fresh(self, symbol=None):
        sym = api_symbol(symbol) if symbol else self.active_symbol
        ts = self.tick_at_by_symbol.get(sym, 0.0)
        return ts > 0 and time.monotonic() - ts < 10

    def _guard_orders(self, original):
        def send(req, route):
            if route != "PAPER":
                deny_private()
            if req.offset == Offset.OPEN:
                name = req.reference.removeprefix("CtaStrategy_")
                manual = req.reference == "REMOTE_MANUAL" and getattr(getattr(self,"workbench",None),"manual_gate",False)
                reason = None
                if not manual and (not req.reference.startswith("CtaStrategy_") or name not in self.cta.strategies):
                    reason = "仅允许已注册PAPER策略开仓"
                elif self.recovery_blocked or self.errors or self.stop_event.is_set():
                    reason = "账户处于恢复或停止闭锁"
                elif (manual and self.paused) or name in self.paused or name in self.initializing or name in self.cta.failures:
                    reason = "策略暂停开仓、初始化或异常闭锁"
                elif not manual and (not self.cta.strategies[name].inited or not self.cta.strategies[name].trading):
                    reason = "策略尚未处于可执行生命周期"
                elif not self._fresh(api_symbol(str(req.symbol).split(".", 1)[0])):
                    reason = "行情陈旧，暂停新增风险"
                if reason:
                    self.log("委托拒绝：" + reason)
                    return ""
            return original(req, route)
        return send

    def _offline_contract(self):
        # Explicit synthetic fixture metadata, never represented as exchange specifications.
        oms = self.main.get_engine("oms")
        for sym in sorted(set(self.available_symbol_list()) | set(self._required_symbols()) | {"BTCUSDT"}):
            spec = self._offline_spec(sym)
            self.gateway.instrument_specs[sym] = spec
            contract = contract_from_instrument(spec, "BITGET")
            if oms is not None:
                oms.contracts[contract.vt_symbol] = contract
            self.gateway.on_contract(contract)

    def _seed_offline_charts(self, symbol=None):
        from ..client_chart_exchange import INTERVALS, SyntheticChartSource
        sym = api_symbol(symbol or self.active_symbol)
        source = SyntheticChartSource()
        for period, (seconds, _) in INTERVALS.items():
            end = source.closed_end(period)
            rows = source.fetch(period, end - 400*seconds*1000, end, symbol=sym)
            bars = [make_bar(period, round(row['time']*1000),
                [row['open'], row['high'], row['low'], row['close'], row['volume'], 0], symbol=sym) for row in rows]
            with self.symbol_lock:
                self.history_by_symbol.setdefault(sym, {p: [] for p in API_PERIODS})[period] = bars

    def _fetch_symbol_history(self, sym):
        for period, api_period in API_PERIODS.items():
            if self.stop_event.is_set():
                return
            try:
                rows = self.gateway.market.get("/api/v3/market/candles",
                    {"category": "USDT-FUTURES", "symbol": sym,
                     "interval": api_period, "limit": "200"})
                bars = [make_bar(period, int(row[0]), row[1:7], symbol=sym) for row in rows]
                self.main.event_engine.put(Event(CANDLES, (sym, period, bars, int(time.time()*1000), True)))
            except Exception as exc:
                self.log(f"{sym} 公共图表历史待重试：" + str(exc))
            if self.stop_event.wait(.15):
                return

    def _poll_public_overview_tickers(self):
        from .public_market import parse_v3_ticker

        try:
            rows = self.gateway.market.get("/api/v3/market/tickers", {"category": "USDT-FUTURES"})
        except Exception:
            return
        if not isinstance(rows, list):
            return
        allowed = self._allowed_symbols() if self.offline else None
        parsed = {}
        for row in rows:
            item = parse_v3_ticker(row)
            if item is None:
                continue
            sym = item["symbol"]
            if allowed is not None and sym not in allowed:
                continue
            parsed[sym] = item
        if parsed:
            with self.symbol_lock:
                self._overview_tickers.update(parsed)

    def _overview_worker(self):
        while not self.stop_event.is_set():
            self._poll_public_overview_tickers()
            now_mono = time.monotonic()
            with self.symbol_lock:
                ranked = sorted(
                    self._overview_tickers.items(),
                    key=lambda kv: float(kv[1].get("turnover_24h") or 0.0),
                    reverse=True,
                )
            for sym, _ in ranked[:30]:
                if self.stop_event.is_set():
                    return
                with self.symbol_lock:
                    fresh_at = self._overview_sparkline_at.get(sym, 0.0)
                if now_mono - fresh_at < 900:
                    continue
                try:
                    rows = self.gateway.market.get(
                        "/api/v3/market/candles",
                        {"category": "USDT-FUTURES", "symbol": sym, "interval": "1H", "limit": "24"},
                    )
                    if isinstance(rows, list):
                        closes = []
                        for row in rows:
                            if isinstance(row, (list, tuple)) and len(row) >= 5:
                                c = float(row[4])
                                if math.isfinite(c):
                                    closes.append(c)
                        if len(closes) >= 2:
                            with self.symbol_lock:
                                self._overview_sparklines[sym] = closes[-24:]
                                self._overview_sparkline_at[sym] = time.monotonic()
                except Exception:
                    pass
                if self.stop_event.wait(0.25):
                    return
            if self.stop_event.wait(8):
                return

    def _connect_public(self):
        try:
            symbols = self.available_symbol_list()
            self.gateway.kline_intervals = tuple(API_PERIODS.values())
            self.gateway.kline_handler = self._kline_message
            while not self.stop_event.is_set():
                self.gateway.connect({
                    "服务器": "REAL",
                    "默认合约": self.active_symbol,
                    "合约列表": symbols,
                    "自动订阅": "YES",
                    "本地归档": str(self.gateway.archive_path),
                    "数据根目录": str(self.data_root),
                })
                if self.gateway.instrument_specs.get(self.active_symbol):
                    break
                if self.stop_event.wait(10):
                    return
            if self.stop_event.is_set():
                return
            self._worker(self._overview_worker, "paper-overview-tickers")
            for sym in self._required_symbols():
                self.gateway.subscribe(SubscribeRequest(native_symbol(sym), Exchange.GLOBAL))
            # Unsigned public chart snapshots. No fabricated volume/history.
            while not self.stop_event.is_set():
                for sym in self._required_symbols():
                    if self.stop_event.is_set():
                        return
                    self.gateway.subscribe(SubscribeRequest(native_symbol(sym), Exchange.GLOBAL))
                    self._fetch_symbol_history(sym)
                if self.stop_event.wait(60):
                    return
        except Exception as exc:
            self.log("公共行情连接失败：" + str(exc))

    def _kline_message(self, message):
        try:
            result = parse_kline_message_with_symbol(message)
            if result:
                self.main.event_engine.put(Event(CANDLES, (*result, False)))
        except Exception as exc:
            self.log("公共K线消息无效：" + str(exc))

    def on_candles(self, event):
        data = event.data
        if len(data) == 4:
            period, bars, asof, history = data
            sym = api_symbol(bars[0].symbol) if bars else self.active_symbol
        else:
            sym, period, bars, asof, history = data
            sym = api_symbol(sym)
        with self.symbol_lock:
            bucket = self.history_by_symbol.setdefault(sym, {p: [] for p in API_PERIODS})
            if sym not in self.candles_by_symbol:
                self.candles_by_symbol[sym] = RealtimeCandles(sym)
            if history:
                bucket[period] = bars
            if self.candles_by_symbol[sym].reconcile(period, bars, asof):
                key = (sym, period)
                self._candles_versions[key] = self._candles_versions.get(key, 0) + 1

    def _update_chart_tick(self, sym, tick):
        with self.symbol_lock:
            if sym not in self.candles_by_symbol:
                self.candles_by_symbol[sym] = RealtimeCandles(sym)
                self.history_by_symbol.setdefault(sym, {p: [] for p in API_PERIODS})
            if self.candles_by_symbol[sym].update_tick(tick.last_price, tick.datetime.timestamp()):
                for period in API_PERIODS:
                    key = (sym, period)
                    self._candles_versions[key] = self._candles_versions.get(key, 0) + 1

    def _clock(self):
        n = 0
        while not self.stop_event.wait(.25):
            if self.offline:
                now_mono = time.monotonic()
                for sym in self._required_symbols():
                    tick = self._synthesize_offline_tick(sym, n)
                    if sym not in self.gateway.instrument_specs:
                        spec = self._offline_spec(sym)
                        self.gateway.instrument_specs[sym] = spec
                        self.gateway.on_contract(contract_from_instrument(spec, "BITGET"))
                    native = tick.symbol
                    self.gateway.ticks[native] = tick
                    self.gateway.tick_received_at[native] = now_mono
                    self.gateway.on_tick(tick)
            if n % 2 == 0:
                self.main.event_engine.put(Event(PULSE))
            n += 1

    def on_tick(self, event):
        try:
            sym = api_symbol(event.data.symbol)
        except ValueError:
            return
        if sym not in self._allowed_symbols():
            return
        tick = copy(event.data)
        self.ticks[sym] = tick
        self.tick_at_by_symbol[sym] = time.monotonic()
        self.tick_count_by_symbol[sym] = self.tick_count_by_symbol.get(sym, 0) + 1
        self._update_chart_tick(sym, tick)

    def on_trade(self, event):
        # PAPER fills are already atomically committed by PaperMarginService.
        # Persist CTA's processed state after its native trade handler has run.
        self.main.event_engine.put(Event(PULSE))

    def query(self, request, timeout=5):
        return self.submit(request, timeout, query=True)

    def submit(self, request, timeout=5, query=False):
        if not self.pending.acquire(blocking=False):
            raise ProtocolError("控制队列繁忙，请按原command_id查询/重试", 429)
        ticket = SimpleNamespace(request=request, done=threading.Event(), result=None, error=None)
        self.main.event_engine.put(Event(QUERY if query else COMMAND, ticket))
        if not ticket.done.wait(timeout):
            raise ProtocolError("命令接收尚未确认，请按原command_id查询；不要创建新ID重发", 504)
        if ticket.error:
            raise ticket.error
        return ticket.result

    def on_query(self,event):
        ticket=event.data
        try:
            if not isinstance(ticket.request,dict):raise ProtocolError('查询必须为JSON对象',400)
            if ticket.request.get('_internal')=='snapshot':
                sym=ticket.request.get('symbol') or self.active_symbol
                self.ensure_symbol_active(sym)
                payload=encoded(self.snapshot(sym))
                with self.symbol_lock:
                    self._snapshot_cache[sym]=(self.seq,payload)
                ticket.result=payload
            else:
                ticket.result=self.workbench.query(ticket.request)
                ticket.result['context']=dict(server_id=self.store.server_id,engine_epoch=self.epoch,
                    environment=ticket.request.get('view','PAPER'),account_id=ticket.request.get('account_id'),
                    request_id=ticket.request.get('request_id'))
        except Exception as exc:
            ticket.error=exc if isinstance(exc,ProtocolError) else ProtocolError(str(exc),400)
        finally:
            ticket.done.set();self.pending.release()

    def on_command(self, event):
        ticket = event.data
        try:
            record, new = self.store.receive(ticket.request, self.epoch)
            if new:
                request = ticket.request
                try:
                    self._validate_version(request)
                    self.store.finish(record["command_id"], "running")
                    message = self._execute(request)
                    if message is not None:
                        record = self.store.finish(record["command_id"], "succeeded", message,result_version=self._result_version())
                    else:
                        record = self.store.get(record["command_id"])
                except Exception as exc:
                    record = self.store.finish(record["command_id"], "failed", str(exc),result_version=self._result_version())
            ticket.result = record
        except Exception as exc:
            ticket.error = exc
        finally:
            self.on_pulse(None)
            ticket.done.set()
            self.pending.release()

    def _validate_version(self, request):
        if request["expires_at"] <= time.time():
            raise ProtocolError("命令在执行前已过期")
        if request['action'] in {'job.start','job.cancel','market.reconnect'}:
            version=self.store.registry_version
        elif not request["action"].startswith('strategy.'):
            version=self.margin.book.state['revision']
        elif request["action"] in {"strategy.create", "recovery.close"}:
            version = self.store.registry_version if request["action"] == "strategy.create" else self.margin.book.state["revision"]
        else:
            row = next((r for r in self.store.strategies() if r["name"] == request.get("strategy_id")), None)
            if row is None:
                raise ProtocolError("策略实例不存在")
            version = row["version"]
        if request["expected_version"] != version:
            raise ProtocolError("状态版本已变化，请同步后重新操作")

    def _result_version(self):
        return dict(position_version=self.margin.book.state['revision'],registry_version=self.store.registry_version,
                    strategies={r['name']:r['version'] for r in self.store.strategies()})

    def _execute(self, request):
        action = request["action"]
        if action=='recovery.ack':
            return self._recovery_ack(request)
        if not action.startswith('strategy.') and action!='recovery.close':
            return self.workbench.execute(request)
        name = request.get("strategy_id")
        params = request.get("parameters", {})
        if action == "recovery.close":
            return self._recovery_close(request)
        if action == "strategy.create":
            if not isinstance(name, str) or not ID.fullmatch(name):
                raise ProtocolError("策略名称仅允许字母、数字、下划线和短横线")
            if name in self.cta.strategies:
                raise ProtocolError("策略名称已存在")
            cls = request.get("class_name")
            if cls not in self.cta.classes or not isinstance(params, dict):
                raise ProtocolError("模板或参数无效")
            defaults = self.cta.classes[cls].get_class_parameters()
            if set(params) - set(defaults):
                raise ProtocolError("存在未知策略参数")
            for key, value in params.items():
                default = defaults[key]
                if isinstance(value, (dict, list)) or (isinstance(value, float) and not math.isfinite(value)):
                    raise ProtocolError("参数必须是有限标量")
                if isinstance(default, bool):
                    if type(value) is not bool:
                        raise ProtocolError(key + "必须是布尔值")
                elif isinstance(default, (int, float)):
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        raise ProtocolError(key + "必须是数字")
                    if isinstance(default, int) and type(value) is not int:
                        raise ProtocolError(key + "必须是整数")
                elif not isinstance(value, type(default)):
                    raise ProtocolError(key + "参数类型无效")
            if params.get("allow_live") is True:
                raise ProtocolError("PAPER服务禁止实盘许可")
            raw_sym = str(request.get("symbol") or request.get("vt_symbol") or self.active_symbol)
            if "." in raw_sym and not raw_sym.endswith(".GLOBAL"):
                raise ProtocolError("不支持的合约代码", 400)
            try:
                api_sym = api_symbol(raw_sym.removesuffix(".GLOBAL"))
            except ValueError:
                raise ProtocolError("不支持的合约代码", 400) from None
            if api_sym not in self._allowed_symbols():
                raise ProtocolError("该币种暂无完整本地数据，暂不支持创建策略", 400)
            vt_sym = f"{native_symbol(api_sym)}.GLOBAL"
            self._ensure_strategy_contract(api_sym, vt_sym)
            self.cta.add_strategy(cls, name, vt_sym, params)
            if name not in self.cta.strategies:
                raise ProtocolError("策略创建失败，请查看日志")
            self.store.put_strategy(name, cls, params, symbol=vt_sym)
            return "PAPER策略实例已创建，尚未启动"

        strategy = self.cta.strategies[name]
        if name in self.initializing:
            raise ProtocolError("策略初始化尚未结束")
        if action=='strategy.edit':
            owner = 'CtaStrategy_' + name
            book = self.margin.book.state
            owns_position = any(p.get('owner') == owner for p in book['positions'].values())
            owns_order = any(o.get('active') and o.get('owner') == owner for o in book['orders'].values())
            owns_active_order = any(
                self.cta.orderid_strategy_map.get(o.vt_orderid) is strategy
                or getattr(o, 'reference', '') == owner
                or (getattr(o, 'extra', None) or {}).get('strategy_owner') == owner
                for o in self.main.get_all_active_orders()
            )
            if strategy.trading or strategy.pos or owns_position or owns_order or owns_active_order:
                raise ProtocolError('请先停止、平仓并清空委托，再修改参数')
            if not isinstance(params,dict) or set(params)-set(strategy.parameters) or params.get('allow_live') is True:
                raise ProtocolError('策略参数无效或请求实盘权限')
            setting=dict(strategy.get_parameters(),**params)
            vt_symbol=strategy.vt_symbol
            # Validate original constructor before replacing the stopped flat instance.
            type(strategy)(self.cta,name,vt_symbol,setting)
            class_name=type(strategy).__name__
            if not self.cta.remove_strategy(name):raise ProtocolError('原引擎拒绝重建该实例')
            self.cta.strategy_data.pop(name,None)
            self.cta.add_strategy(class_name,name,vt_symbol,setting)
            self.store.edit_strategy(name,setting)
            self.cta.failures.pop(name,None)
            self.paused.discard(name)
            return '策略参数已保存；空仓实例已重建，请重新初始化'
        if action == "strategy.init":
            if self.recovery_blocked:
                raise ProtocolError("PAPER账户存在恢复仓位，核对并减仓前禁止初始化")
            if strategy.inited:
                return "策略已经初始化"
            self._ensure_strategy_contract(_strategy_api_symbol(strategy), strategy.vt_symbol)
            self.cta.failures.pop(name, None)
            self.initializing.add(name)
            self.store.bump(name)
            future = self.cta.init_strategy(name)
            def done(result):
                error = result.exception()
                self.main.event_engine.put(Event(INIT_DONE, (name, request["command_id"], str(error) if error else "")))
            future.add_done_callback(done)
            return None

        if action in {"strategy.start", "strategy.resume"}:
            if self.recovery_blocked or self.errors:
                raise ProtocolError("账户恢复闭锁，禁止启动或恢复开仓")
            if not self._fresh(_strategy_api_symbol(strategy)):
                raise ProtocolError("等待新鲜行情")
            if not strategy.inited or name in self.cta.failures:
                raise ProtocolError("策略未成功初始化或存在回调异常")
            if strategy.trading and (getattr(strategy, "restart_blocked", False) or getattr(strategy, "execution_blocked", False)):
                raise ProtocolError("策略自身执行闭锁，请核对诊断")
            if not strategy.trading:
                self.cta.start_strategy(name)
                if name in self.cta.failures:
                    strategy.trading = False
                    strategy.inited = False
                    raise ProtocolError("启动回调失败：" + self.cta.failures[name])
                if getattr(strategy, "execution_blocked", False) or getattr(strategy, "restart_blocked", False):
                    strategy.trading = False
                    raise ProtocolError("策略启动后闭锁：" + str(getattr(strategy, "last_reason",None) or getattr(strategy,"adapter_status",None) or getattr(strategy,"health_status",'请查看日志')))
            self.paused.discard(name)
            self.store.bump(name)
            return "策略已托管于独立PAPER核心"

        if action == "strategy.pause":
            if not strategy.trading:
                raise ProtocolError("策略未运行")
            self.paused.add(name)
            # Keep verified close orders; cancel ONLY risk-increasing active orders.
            for order in list(self.main.get_all_active_orders()):
                if order.reference == "CtaStrategy_" + name and order.offset == Offset.OPEN:
                    self.main.cancel_order(order.create_cancel_request(), "PAPER")
            self.store.bump(name)
            return "已暂停新增风险；策略仍可处理已核验退出"

        if action in {"strategy.stop", "strategy.remove"}:
            owned = [p for p in self.margin.book.state["positions"].values()
                     if p.get("owner") in {"", "CtaStrategy_" + name}]
            active = [o for o in self.main.get_all_active_orders() if
                getattr(o,'reference','')=='CtaStrategy_'+name or self.cta.orderid_strategy_map.get(o.vt_orderid) is strategy]
            if strategy.pos or owned or active or self.accounts.pending_fills:
                if action == "strategy.stop":
                    raise ProtocolError("仍有持仓、委托或待处理成交；请先暂停开仓并等待退出，再安全停止")
                if owned or active or self.accounts.pending_fills:
                    raise ProtocolError("账户尚未平仓/清空委托，不允许移除")
            if action == "strategy.remove":
                if strategy.trading:
                    raise ProtocolError("先停止策略再移除")
                if not self.cta.remove_strategy(name):
                    raise ProtocolError("原生引擎拒绝移除策略")
                self.store.remove_strategy(name)
                self.paused.discard(name)
                return "策略实例已移除"
            self.cta.stop_strategy(name)
            if strategy.trading or name in self.cta.failures:
                raise ProtocolError("停止回调失败，请查看日志")
            self.paused.discard(name)
            self.store.bump(name)
            return "策略已停止；服务器行情和账户服务继续运行"
        raise ProtocolError("操作未实现", 400)

    def on_init_done(self, event):
        name, command_id, error = event.data
        self.initializing.discard(name)
        strategy = self.cta.strategies[name]
        error = error or self.cta.failures.get(name, "")
        self.store.bump(name)
        restored=False
        if (not error and not self.recovery_blocked
                and (strategy.pos or name in getattr(self,'verified_strategy_recoveries',set()))):
            try:
                if name not in getattr(self,'verified_strategy_recoveries',set()):
                    raise ProtocolError('策略仓位尚未核验')
                self._validate_strategy_recovery(name, restored=True)
                restored=True
            except ProtocolError as exc:
                error=str(exc)
        if error:
            strategy.inited = False
            strategy.trading = False
            self.cta.failures[name] = error
            self.store.finish(command_id, "failed", "初始化实际回调失败：" + error,result_version=self._result_version())
        elif self.recovery_blocked or (strategy.pos and not restored):
            strategy.inited = False
            self.store.finish(command_id, "failed", "初始化恢复状态非空；禁止未经核验续跑",result_version=self._result_version())
        else:
            getattr(self,'verified_strategy_recoveries',set()).discard(name)
            self.store.finish(command_id, "succeeded", "策略初始化完成；尚未启动",result_version=self._result_version())
        self.on_pulse(None)

    def _validate_strategy_recovery(self, name, *, restored=False):
        from .strategy_recovery import validate_strategy_recovery

        strategy = self.cta.strategies.get(name)
        symbol = _strategy_api_symbol(strategy) if strategy is not None else self.active_symbol
        context = SimpleNamespace(
            errors=self.errors, accounts=self.accounts, main=self.main, margin=self.margin,
            cta=self.cta, initializing=self.initializing, _fresh=lambda: self._fresh(symbol),
        )
        return validate_strategy_recovery(context, name, restored=restored)

    def _recovery_ack(self, request):
        """Acknowledge reconciled manual holdings without altering their book."""
        if request.get('confirmed') is not True:
            raise ProtocolError('请明确确认保留已核对的手动PAPER仓位')
        if not self.recovery_blocked:
            return 'PAPER恢复保护已解除；仓位保留，策略仍需手动启动'
        symbols = {api_symbol(p['symbol']) for p in self.margin.book.state['positions'].values()}
        if self.errors or self.accounts.accounting_error or any(
                not self._fresh(sym) for sym in (symbols or {self.active_symbol})):
            raise ProtocolError('账本异常或行情陈旧，不能确认恢复')
        if self.main.get_all_active_orders() or self.accounts.pending_fills or any(o['active'] for o in self.margin.book.state['orders'].values()):
            raise ProtocolError('仍有活动委托或待处理成交，先核对最终状态')
        if any(s.trading or s.pos or s.inited for s in self.cta.strategies.values()):
            raise ProtocolError('策略须全部停止且未初始化、无策略持仓，才能认领手动仓位')
        if request.get('strategy_id'):
            result=self._validate_strategy_recovery(request['strategy_id'])
            if not hasattr(self,'verified_strategy_recoveries'):
                self.verified_strategy_recoveries=set()
            self.verified_strategy_recoveries.add(request['strategy_id'])
            self.recovery_blocked=False
            return result
        if any(p.get('owner')!='MANUAL' for p in self.margin.book.state['positions'].values()):
            raise ProtocolError('存在策略或未知归属仓位，不能按手动仓位恢复')
        self.recovery_blocked=False
        return '手动PAPER仓位已核对并保留，恢复保护已解除；策略不会自动启动'

    def _recovery_close(self, request):
        if not self.recovery_blocked:
            raise ProtocolError("当前不处于恢复阶段")
        if any(s.trading for s in self.cta.strategies.values()):
            raise ProtocolError("恢复减仓仅在全部策略停止的恢复阶段可用")
        if self.main.get_all_active_orders() or self.accounts.pending_fills or any(o["active"] for o in self.margin.book.state["orders"].values()):
            raise ProtocolError("仍有活动委托或待处理成交，不能提交恢复减仓")
        if self.errors or self.accounts.accounting_error:
            raise ProtocolError("账本或发布异常，禁止恢复减仓；先核对故障")
        p = self.margin.book.state["positions"].get(request.get("position_id"))
        if p is None:
            raise ProtocolError("该恢复仓位已经变化")
        if not self._fresh(api_symbol(p["symbol"])):
            raise ProtocolError("行情不新鲜，不能恢复减仓")
        qty = self.margin.book.available_qty(p["symbol"], p["mode"], p["side"])
        if qty <= 0 or qty != p["qty"]:
            raise ProtocolError("存在冻结或可用量不完整，先核对未决委托")
        order = OrderRequest(symbol=p["symbol"], exchange=Exchange.GLOBAL,
                             direction=Direction.SHORT if p["side"] == "long" else Direction.LONG,
                             type=OrderType.MARKET, volume=qty, offset=Offset.CLOSE,
                             reference="SERVER_RECOVERY")
        order.margin_mode = p["mode"]
        identity = self.main.send_order(order, "PAPER")
        if not identity:
            raise ProtocolError("恢复减仓被PAPER风险校验拒绝")
        return "恢复减仓委托已提交：" + identity + "；成交结果请核对仓位"

    def on_pulse(self, event):
        if self.stop_event.is_set():
            return
        try:
            active_syncs = {}
            for name, strategy in list(self.cta.strategies.items()):
                if not strategy.inited:
                    continue
                now = time.monotonic()
                variables = strategy.get_variables()
                saved = self._strategy_sync.get(name)
                if saved is None or saved[0] is not strategy or now - saved[1] >= 5 or saved[2] != variables:
                    saved = (strategy, now, deepcopy(variables))
                    self.cta.sync_strategy_data(strategy)
                active_syncs[name] = saved
            self._strategy_sync = active_syncs
            # After explicit recovery flatten, remove/recreate stale strategy state before start.
            if self.accounts.accounting_error:
                self.errors["accounting"] = self.accounts.accounting_error
            if self.recovery_blocked and not self.errors and not self.cta.strategies and not self.margin.book.state["positions"] and not self.main.get_all_active_orders():
                self.recovery_blocked = False
            self.margin.publish()
            target_sym = self._ensure_valid_active_symbol()
            next_seq = self.seq + 1
            payload = encoded(self.snapshot(target_sym, seq=next_seq))
            self.seq = next_seq
            with self.symbol_lock:
                self.snapshot_json = payload
                self._snapshot_json_symbol = target_sym
                self._snapshot_cache = {target_sym: (self.seq, payload)}
        except Exception as exc:
            self.recovery_blocked = True
            self.errors["snapshot"] = str(exc)
            self.main.write_log('SNAPSHOT_FAILED: '+str(exc),'PAPER_SERVER')
            self.logs.append(dict(time=time.time(), source="PAPER_SERVER", message="状态/持久化失败，闭锁：" + str(exc)))

    def get_snapshot_json(self, symbol=None):
        if symbol is None:
            return self.snapshot_json
        try:
            sym = api_symbol(symbol)
        except ValueError:
            raise ProtocolError("不支持的合约代码", 400) from None
        if sym not in self._allowed_symbols():
            raise ProtocolError("该币种暂无完整本地数据，暂不支持切换", 400)
        with self.symbol_lock:
            if sym == self.active_symbol and self._snapshot_json_symbol == sym and self.snapshot_json != "{}":
                return self.snapshot_json
            cached = self._snapshot_cache.get(sym)
            if cached is not None and cached[0] == self.seq:
                return cached[1]
        if getattr(self.main.event_engine, "_active", False):
            return self.submit({"_internal": "snapshot", "symbol": sym}, timeout=5, query=True)
        self.ensure_symbol_active(sym)
        payload = encoded(self.snapshot(sym))
        with self.symbol_lock:
            self._snapshot_cache[sym] = (self.seq, payload)
        return payload

    def _snapshot_charts(self, sym):
        with self.symbol_lock:
            if sym not in self.candles_by_symbol:
                self.candles_by_symbol[sym] = RealtimeCandles(sym)
            history = self.history_by_symbol.setdefault(sym, {p: [] for p in API_PERIODS})
            candles = self.candles_by_symbol[sym]
            charts = {}
            for period in API_PERIODS:
                bars = history[period]
                key = (sym, period)
                version = (id(bars), len(bars), self._candles_versions.get(key, 0))
                cached = self._chart_cache.get(key)
                if cached is None or cached[0] != version:
                    rows = [dict(time=bar.datetime.timestamp(), open=bar.open_price, high=bar.high_price,
                                 low=bar.low_price, close=bar.close_price, volume=bar.volume)
                            for bar in candles.merge(period, bars)[-400:]]
                    cached = (version, bars, rows)
                    self._chart_cache[key] = cached
                charts[period] = cached[2]
            return charts

    def _snapshot_templates(self):
        classes = self.cta.classes
        if self._templates_cache[0] != len(classes):
            templates = []
            for name, strategy_class in classes.items():
                defaults = strategy_class.get_class_parameters()
                details = {key: parameter_help(key, value) for key, value in defaults.items()}
                templates.append(dict(class_name=name, title=strategy_template_help(name)[0], defaults=defaults,
                                      labels={key: detail[0] for key, detail in details.items()},
                                      hints={key: detail[1] for key, detail in details.items()}))
            self._templates_cache = (len(classes), templates)
        return self._templates_cache[1]

    def snapshot(self, symbol=None, *, seq=None):
        from ..order_sizing import quantity_step
        if symbol is None:
            self._ensure_valid_active_symbol()
        sym = api_symbol(symbol) if symbol else self.active_symbol
        if sym not in self._allowed_symbols():
            raise ProtocolError("该币种暂无完整本地数据，暂不支持切换", 400)
        tick = self.ticks.get(sym)
        fresh = self._fresh(sym)
        market = (getattr(tick, "extra", None) or {}).get("bitget_market", {}) if tick else {}
        with self.ledger.lock:
            ledger = self.ledger.trading_snapshot()
            positions = self.margin.book.positions()
            account = self.margin.book.risk()
        state = ledger["margin_state"]
        orders = [dict(id=k, symbol=o["symbol"].removeprefix("BITGET_USDT-FUTURES_"),
                       native=o["symbol"], mode=o["mode"], buy=o["buy"], close=o["close"],
                       positionSide=o.get("side"), leverage=o.get("leverage"),
                       orderType=o.get("order_type"),
                       category="USDT-FUTURES" if o["symbol"].startswith("BITGET_USDT-FUTURES_") else None,
                       marginCoin="USDT" if o["symbol"].startswith("BITGET_USDT-FUTURES_") else None,
                       price=o["price"], qty=o["qty"], status=o.get("status", ""),
                       active=o["active"], time=o.get("time"), owner=o.get("owner", ""))
                  for k, o in state["orders"].items()]
        fills = [dict(id=f["tradeid"], symbol=f["symbol"].split(".")[0].removeprefix("BITGET_USDT-FUTURES_"),
                      native=f["symbol"].split(".")[0], buy=f["direction"] == Direction.LONG.value,
                      price=f["price"], qty=f["volume"], time=f["time"])
                 for f in ledger["fills"]]
        strategies = []
        config = {r["name"]: r for r in self.store.strategies()}
        for name, s in self.cta.strategies.items():
            blocked = bool(self.recovery_blocked or name in self.cta.failures or
                           getattr(s, "execution_blocked", False) or getattr(s, "restart_blocked", False))
            lifecycle = "初始化中" if name in self.initializing else (
                "异常闭锁" if blocked else "暂停开仓" if name in self.paused else
                "运行中" if s.trading else "已初始化" if s.inited else "未初始化")
            strategies.append(dict(name=name, symbol=s.vt_symbol, className=type(s).__name__,
                route="PAPER", state=lifecycle, blocked=blocked, version=config[name]["version"],
                parameters=s.get_parameters(), parameterLabels={k:parameter_help(k,v)[0] for k,v in s.get_parameters().items()}, variables=s.get_variables(),
                error=self.cta.failures.get(name, ""), paused=name in self.paused,
                initializing=name in self.initializing))
        charts = self._snapshot_charts(sym)
        datasets = self._refresh_available_datasets()
        symbols_catalog = []
        with self.symbol_lock:
            overview_tickers = dict(self._overview_tickers)
            overview_sparks = dict(self._overview_sparklines)
        if not self.offline and overview_tickers:
            by_sym = {d["symbol"]: d for d in datasets}
            ranked_public = sorted(
                overview_tickers.keys(),
                key=lambda s: float(overview_tickers[s].get("turnover_24h") or 0.0),
                reverse=True,
            )
            merged_entries = list(datasets)
            seen_syms = set(by_sym)
            for psym in ranked_public:
                if psym in seen_syms:
                    continue
                seen_syms.add(psym)
                merged_entries.append(dict(symbol=psym, row_count=0, first_ms=None, last_ms=None))
                if len(merged_entries) >= 200:
                    break
            catalog_entries = merged_entries
        else:
            catalog_entries = datasets
        database_rows = {}
        for row in self.jobs.overview_data.get('database', ()):
            if row.get('exchange') != 'GLOBAL' or row.get('interval') != '1m' or not row.get('count'):
                continue
            try:
                db_symbol = api_symbol(row['symbol'])
                dates = [datetime.fromisoformat(row[key]) for key in ('start', 'end')]
                first_ms, last_ms = (int((dt if dt.tzinfo else dt.replace(tzinfo=DB_TZ)).timestamp() * 1000)
                                     for dt in dates)
            except (TypeError, ValueError, KeyError):
                continue
            database_rows[db_symbol] = dict(symbol=db_symbol, row_count=row['count'], first_ms=first_ms, last_ms=last_ms)
        catalog_symbols = {entry['symbol'] for entry in catalog_entries}
        catalog_entries = [*catalog_entries, *(row for sym, row in database_rows.items() if sym not in catalog_symbols)]
        for d in catalog_entries:
            dsym = d["symbol"]
            if not d.get('row_count'):
                d = database_rows.get(dsym, d)
            spec = self.gateway.instrument_specs.get(dsym, {})
            dtick = self.ticks.get(dsym)
            dmkt = (getattr(dtick, "extra", None) or {}).get("bitget_market", {}) if dtick else {}
            ov = self._offline_overview_stats(dsym) if (self.offline and dtick is None) else overview_tickers.get(dsym, {})
            h1_bars = self.history_by_symbol.get(dsym, {}).get("1h", [])
            if len(h1_bars) >= 2:
                spark = [b.close_price for b in h1_bars[-24:]]
            elif not self.offline and dsym in overview_sparks:
                spark = overview_sparks[dsym]
            elif self.offline:
                spark = self._offline_overview_stats(dsym)["sparkline"]
            else:
                spark = []
            last_v = dtick.last_price if dtick else ov.get("last")
            open_v = getattr(dtick, "open_price", None) if dtick else ov.get("open_24h")
            high_v = getattr(dtick, "high_price", None) if dtick else ov.get("high_24h")
            low_v = getattr(dtick, "low_price", None) if dtick else ov.get("low_24h")
            vol_v = getattr(dtick, "volume", None) if dtick else ov.get("volume_24h")
            turn_v = getattr(dtick, "turnover", None) if dtick else ov.get("turnover_24h")
            chg_v = dmkt.get("change_percent") if dmkt.get("change_percent") is not None else ov.get("change_percent")
            if chg_v is None and last_v is not None and open_v:
                chg_v = (last_v - open_v) / open_v
            symbols_catalog.append(dict(
                symbol=dsym,
                base=dsym.removesuffix("USDT"),
                row_count=d.get("row_count", 0),
                first_ms=d.get("first_ms"),
                last_ms=d.get("last_ms"),
                price_step=spec.get("priceMultiplier"),
                quantity_step=spec.get("quantityMultiplier"),
                price_precision=spec.get("pricePrecision"),
                quantity_precision=spec.get("quantityPrecision"),
                last=last_v,
                open_24h=open_v,
                high_24h=high_v,
                low_24h=low_v,
                volume_24h=vol_v,
                turnover_24h=turn_v,
                change_percent=chg_v,
                mark_price=dmkt.get("mark_price") if dmkt.get("mark_price") is not None else ov.get("mark_price"),
                funding_rate=dmkt.get("funding_rate") if dmkt.get("funding_rate") is not None else ov.get("funding_rate"),
                sparkline=spark,
                fresh=self._fresh(dsym),
            ))
        tickers = {}
        for tsym, t in list(self.ticks.items()):
            tmkt = (getattr(t, "extra", None) or {}).get("bitget_market", {})
            tickers[tsym] = dict(
                last=t.last_price,
                bid_price_1=getattr(t, "bid_price_1", None),
                ask_price_1=getattr(t, "ask_price_1", None),
                open=getattr(t, "open_price", None),
                high=getattr(t, "high_price", None),
                low=getattr(t, "low_price", None),
                volume=getattr(t, "volume", None),
                turnover=getattr(t, "turnover", None),
                fresh=self._fresh(tsym),
                **tmkt,
            )
        status = "BLOCKED" if self.recovery_blocked or self.errors else "READY" if fresh else "DEGRADED"
        price = tick.last_price if tick else None
        ws_api = self.gateway.ws_api
        ws_health = ws_api.health() if ws_api else {}
        kline_health = dict(ws_health, shared_with_ticker=True) if ws_health else {}
        if self.feed is not None:
            kline_health = self.feed.health()
        return dict(protocol_version=1, server_id=self.store.server_id, engine_epoch=self.epoch,
            snapshot_seq=(self.seq if seq is None else seq), generated_at=time.time(), core_pid=os.getpid(),
            engine_generation=self.store.engine_generation,
            environment="PAPER", account_id="SIM", runtime_state=status,
            market_source="SYNTHETIC_OFFLINE" if self.offline else "BITGET_PUBLIC",
            market_fresh=fresh, tick_count=self.tick_count_by_symbol.get(sym, 0), errors=self.errors,
            registry_version=self.store.registry_version, position_version=state["revision"],
            recovery_blocked=self.recovery_blocked, private_access="DISABLED",
            gui_created=False, gui_modules=[n for n in ("PySide6.QtWidgets", "PySide6.QtWebEngineWidgets") if n in __import__("sys").modules],
            guard=["PAPER", self.epoch, "PAPER"], route="PAPER", theme="light", symbol=sym,
            active_symbol=self.active_symbol, symbols=symbols_catalog, tickers=tickers,
            account=account, positions=positions, positionsKnown=True,
            orders=sorted(orders, key=lambda r:r["time"] or "", reverse=True)[:1000],
            fills=sorted(fills, key=lambda r:r["time"], reverse=True)[:1000],
            logs=list(reversed(self.logs)), strategies=strategies,
            templates=self._snapshot_templates(),
            ticker=dict(last=price, open=getattr(tick,"open_price",None),
                        high=getattr(tick,"high_price",None), low=getattr(tick,"low_price",None),
                        volume=getattr(tick,"volume",None), turnover=getattr(tick,"turnover",None), **market),
            asks=[dict(price=getattr(tick,"ask_price_"+str(i),0),qty=getattr(tick,"ask_volume_"+str(i),0)) for i in range(1,6)] if tick else [],
            bids=[dict(price=getattr(tick,"bid_price_"+str(i),0),qty=getattr(tick,"bid_volume_"+str(i),0)) for i in range(1,6)] if tick else [],
            mini=[b["close"] for b in charts["15m"]], charts=charts, bars=charts["15m"], period="15m",
            marks=[dict(symbol=f["symbol"].split(".")[0].removeprefix("BITGET_USDT-FUTURES_"),
                        time=datetime.fromisoformat(f["time"]).timestamp(),
                        price=f["price"],buy=f["direction"]==Direction.LONG.value,
                        strategy=(f.get("strategy_owner") or "PAPER").removeprefix('CtaStrategy_'),route="PAPER") for f in ledger["fills"][-1000:]],
            strategy="", form=self.workbench.form({"symbol": sym}),
            real_account=self.real.snapshot(),jobs=self.jobs.snapshot()['jobs'],
            data_overview=self.jobs.overview_data,
            archive_sync=self.archive_status,
            instrument_specs=self.gateway.instrument_specs,
            paper_management=dict(settings=self.margin.gateway.account_settings),
            market_connections=dict(ticker=ws_health, kline=kline_health),
            capabilities=dict(strategy_control=True,manual_orders=True,live=False,real_readonly=True,local_tools=True))

    def close(self):
        self.stop_event.set()
        if self.funding_worker:
            self.funding_worker.close()
        self.real.close()
        self.jobs.close()
        if self.archive_sync:self.archive_sync.stop()
        if self.feed:
            self.feed.close()
        self.cta.init_executor.shutdown(wait=True, cancel_futures=True)
        for s in self.cta.strategies.values():
            if s.inited:
                self.cta.sync_strategy_data(s)
        self.main.close()
        self.store.close()
