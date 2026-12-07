"""PAPER-only account operations serialized on vn.py's event thread."""
from __future__ import annotations

import threading

from vnpy.event import Event
from vnpy.trader.event import EVENT_TIMER, EVENT_TRADE

COMMAND_EVENT = "ePaperAccountCommand"
RESULT_EVENT = "ePaperAccountResult"


class PaperAccountService:
    def __init__(self, main_engine, ledger):
        self.main_engine = main_engine
        self.ledger = ledger
        self.paper = main_engine.get_engine("PaperAccount")
        self.paper.instant_trade = False
        for key in ("trade_slippage", "timer_interval"):
            if key in ledger.matching_settings:
                setattr(self.paper, key, ledger.matching_settings[key])
        self.events = main_engine.event_engine
        self.busy = False
        self.accounting_error = ""
        self.command_lock = threading.Lock()
        self.pending_fills = set()
        put_event = self.paper.put_event
        def track_event(event_type, data):
            if event_type == EVENT_TRADE:
                self.pending_fills.add(data.vt_tradeid)
            put_event(event_type, data)
        self.paper.put_event = track_event
        self.sample_count = 0
        self.events.register(COMMAND_EVENT, self.process_command)
        self.events.register(EVENT_TRADE, self.process_trade)
        self.events.register(EVENT_TIMER, self.process_timer)
        # Gate new submissions while a queued account operation is pending.
        send_order, send_quote = main_engine.send_order, main_engine.send_quote
        def guarded_send(function, req, gateway):
            with self.command_lock:
                if gateway == "PAPER" and (self.busy or self.accounting_error):
                    self.log("模拟账户正在更新或入账失败，暂不接受新委托")
                    return ""
                return function(req, gateway)
        main_engine.send_order = lambda req, gateway: guarded_send(send_order, req, gateway)
        main_engine.send_quote = lambda req, gateway: guarded_send(send_quote, req, gateway)

    def log(self, message):
        writer = getattr(self.main_engine, "write_log", None)
        if writer:
            writer(message, "PAPER")

    def request(self, values):
        with self.command_lock:
            if self.busy:
                raise RuntimeError("模拟账户操作尚未完成")
            self.busy = True
            self.events.put(Event(COMMAND_EVENT, dict(values)))

    def assert_editable(self):
        if self.accounting_error:
            raise RuntimeError("入账失败，请保留账本并排查：" + self.accounting_error)
        if self.pending_fills:
            raise RuntimeError("模拟成交尚在入账，请稍后重试")
        gateway = self.main_engine.get_gateway("BITGET")
        if gateway and gateway.live_trading_enabled:
            raise RuntimeError("请先切换到模拟盘，再修改模拟账户")
        cta = self.main_engine.get_engine("CtaStrategy")
        for name, strategy in getattr(cta, "strategies", {}).items():
            if strategy.trading or abs(float(strategy.pos)) > 1e-12:
                raise RuntimeError(f"请先停止并平仓 CTA 策略：{name}")
        if getattr(cta, "stop_orders", {}):
            raise RuntimeError("请先撤销 CTA 本地停止单")
        if any(self.paper.active_orders.values()) or self.paper.active_quotes:
            raise RuntimeError("请先撤销全部模拟委托和报价")
        if any(order.gateway_name == "PAPER"
               for order in self.main_engine.get_all_active_orders()):
            raise RuntimeError("模拟委托仍在提交或撤销中，请等待完成")
        if any(abs(float(p.volume)) > 1e-12 for p in self.paper.positions.values()):
            raise RuntimeError("请先平掉全部模拟持仓")
        if any(abs(p.quantity) > 1e-12 for p in self.ledger.positions.values()):
            raise RuntimeError("模拟账本尚未平仓或成交尚未处理，暂不能修改")
        margin=self.ledger.margin_state or {}
        if margin.get('positions') or any(o['active'] for o in margin.get('orders',{}).values()):
            raise RuntimeError('请先平掉全部独立模拟仓位并撤销委托')

    def process_command(self, event):
        try:
            self.assert_editable()
            values = event.data
            fee = float(values["fee_rate"])
            balance = float(values["balance"])
            slippage = values["slippage"]
            interval = values["interval"]
            if not isinstance(slippage, int) or not 0 <= slippage <= 10000:
                raise ValueError("滑点跳数无效")
            if not isinstance(interval, int) or not 1 <= interval <= 60:
                raise ValueError("刷新间隔无效")
            # UI deliberately keeps next-tick matching to preserve CTA order ownership.
            archive = None
            matching = {"trade_slippage": slippage, "timer_interval": interval}
            if values.get("reset"):
                archive = self.ledger.reset(balance, fee, matching_settings=matching)
            else:
                self.ledger.configure(fee_rate=fee, balance=balance, matching_settings=matching)
            self.paper.trade_slippage = slippage
            self.paper.timer_interval = interval
            self.paper.instant_trade = False
            # The ledger atomically persists funds, fees and matching settings together.
            self.publish()
            result = {"ok": True, "message": "模拟账户已更新" +
                      (f"；旧记录已归档：{archive}" if archive else "")}
        except Exception as exc:
            result = {"ok": False, "message": str(exc)}
        finally:
            with self.command_lock:
                self.busy = False
        self.events.put(Event(RESULT_EVENT, result))

    def process_trade(self, event):
        if event.data.gateway_name != "PAPER" or self.accounting_error:
            return
        try:
            if self.ledger.process_trade(event.data):
                self.sample()
            self.pending_fills.discard(event.data.vt_tradeid)
        except Exception as exc:
            self.accounting_error = str(exc)
            self.log("模拟成交入账失败，新委托已闭锁：" + str(exc))

    def process_timer(self, event):
        self.sample_count += 1
        if self.sample_count >= 5:
            self.sample_count = 0
            try:
                if not self.accounting_error:
                    self.sample()
            except Exception as exc:
                self.accounting_error = str(exc)
                self.log("模拟账户采样失败，新委托已闭锁：" + str(exc))

    def sample(self):
        # Called on the same event thread as PaperEngine's fills and position updates.
        for position in self.paper.positions.values():
            if self.main_engine.get_contract(position.vt_symbol):
                self.paper.calculate_pnl(position)
        unrealized = sum(float(p.pnl) for p in self.paper.positions.values())
        self.ledger.record_equity(unrealized)
        self.publish()

    def publish(self):
        self.main_engine.get_gateway("BITGET").on_account(
            self.ledger.account(self.ledger.last_unrealized)
        )
