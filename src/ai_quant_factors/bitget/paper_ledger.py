from __future__ import annotations

import json
import math
import os
import threading
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any
from uuid import uuid4

from vnpy.trader.constant import Direction
from vnpy.trader.object import AccountData, TradeData

ACCOUNT_TZ = timezone(timedelta(hours=8))


def synchronized(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return wrapped



def transactional(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            nested = getattr(self, "_transaction_depth", 0)
            before = {k: deepcopy(v) for k, v in self.__dict__.items()
                      if k not in ("lock", "_transaction_depth")} if not nested else None
            self._transaction_depth = nested + 1
            try:
                return method(self, *args, **kwargs)
            except Exception:
                if before is not None:
                    lock = self.lock
                    self.__dict__.clear()
                    self.__dict__.update(before)
                    self.lock = lock
                raise
            finally:
                self._transaction_depth = nested
    return wrapped

def account_time(value=None):
    value = value or datetime.now(ACCOUNT_TZ)
    # vn.py legacy naive fills use the host local timezone.
    return value.astimezone(ACCOUNT_TZ)


@dataclass
class PaperPositionLedger:
    quantity: float = 0.0
    average_price: float = 0.0


class PaperEquityLedger:
    """Persistent cash ledger missing from vn.py's position-only PaperAccount.

    PaperAccount remains responsible for matching and position events. This
    ledger independently derives realised PnL and fees from TradeData so the
    account monitor shows reproducible equity after positions are closed.
    """

    schema_version = 2

    def __init__(
        self,
        initial_balance: float,
        fee_rate: float = 0.0006,
        path: Path | None = None,
    ) -> None:
        if not math.isfinite(initial_balance) or initial_balance <= 0:
            raise ValueError("initial_balance must be positive")
        if not math.isfinite(fee_rate) or not 0 <= fee_rate <= 1:
            raise ValueError("fee_rate must be non-negative")
        self.lock = threading.RLock()
        self.initial_balance = float(initial_balance)
        self.fee_rate = float(fee_rate)
        self.path = path
        self.matching_settings = {}
        self.net_funding = 0.0
        self.funding_fee = 0.0
        self.funding_state = None
        self.deposits = 0.0
        self.cashflows = []
        self.fills = []
        self.daily = {}
        self.started_at = account_time().isoformat()
        self.history_started_at = self.started_at
        self.last_unrealized = 0.0
        self.realized_pnl = 0.0
        self.fees = 0.0
        self.positions: dict[str, PaperPositionLedger] = {}
        self.margin_state = None
        self.seen_tradeids: set[str] = set()
        if path and path.is_file():
            self._load()

    @classmethod
    def from_environment(cls, path: Path | None = None) -> PaperEquityLedger:
        return cls(
            initial_balance=float(os.getenv("PAPER_INITIAL_BALANCE", "100000")),
            fee_rate=float(os.getenv("PAPER_FEE_RATE", "0.0006")),
            path=path,
        )

    @transactional
    def process_trade(self, trade: TradeData) -> bool:
        """Apply one fill exactly once and persist the resulting cash state."""
        identity = trade.vt_tradeid or f"{trade.vt_orderid}:{trade.datetime}:{trade.volume}"
        if identity in self.seen_tradeids:
            return False

        if trade.gateway_name != "PAPER":
            return False
        if not all(math.isfinite(v) and v > 0 for v in (trade.price, trade.volume)):
            raise ValueError("Invalid PAPER fill")
        previous_realized = self.realized_pnl
        fee = trade.price * trade.volume * self.fee_rate
        position_id = None
        scoped = (getattr(trade,'extra',None) or {}).get('paper_scope')
        if self.margin_state is not None and scoped:
            from .paper_margin import apply_scoped_fill
            realized, position_id = apply_scoped_fill(self, trade, scoped, fee, identity)
            self.realized_pnl += realized
        elif self.margin_state is not None:
            raise RuntimeError('杠杆模拟成交缺少独立仓位范围，入账已停止')
        else:
            self._apply_net_fill(trade)

        self.fees += fee
        stamp = account_time(trade.datetime)
        day = self._day(stamp)
        realized = self.realized_pnl - previous_realized
        day["realized"] += realized
        day["fees"] += fee
        day["turnover"] += abs(trade.price * trade.volume)
        day["trades"] += 1
        self.fills.append({
            "time": stamp.isoformat(), "tradeid": identity, "symbol": trade.vt_symbol,
            "direction": trade.direction.value, "price": trade.price,
            "volume": trade.volume, "realized": realized, "fee": fee,
            "margin_mode":scoped.get('mode') if scoped else None,
            "position_side":scoped.get('side') if scoped else None,
            "leverage":(getattr(trade,'extra',None) or {}).get('leverage'),
            "strategy_owner":(getattr(trade,'extra',None) or {}).get('strategy_owner',''),
        })
        if self.funding_state is not None and position_id:
            from .paper_margin import api, closing
            self.funding_state['cursors'].setdefault(api(scoped['symbol']), self.funding_state['started_ms'])
            self.fills[-1].update(funding_position_id=position_id, funding_delta=-trade.volume if closing(trade.offset) else trade.volume)
        self.seen_tradeids.add(identity)
        self._save()
        return True

    def _apply_net_fill(self,trade):
        signed = trade.volume if trade.direction == Direction.LONG else -trade.volume
        state = self.positions.setdefault(trade.vt_symbol, PaperPositionLedger())
        old_qty = state.quantity
        old_average = state.average_price

        if not old_qty or old_qty * signed > 0:
            new_qty = old_qty + signed
            state.average_price = (
                (abs(old_qty) * old_average + abs(signed) * trade.price) / abs(new_qty)
            )
            state.quantity = new_qty
        else:
            closed = min(abs(old_qty), abs(signed))
            old_side = 1.0 if old_qty > 0 else -1.0
            self.realized_pnl += (trade.price - old_average) * closed * old_side
            new_qty = old_qty + signed
            state.quantity = new_qty
            if not new_qty:
                state.average_price = 0.0
            elif old_qty * new_qty < 0:
                state.average_price = trade.price

    @transactional
    def seed_position(self, vt_symbol: str, quantity: float, average_price: float) -> None:
        """Seed a legacy PaperAccount position before the first ledger trade."""
        if vt_symbol in self.positions:
            return
        self.positions[vt_symbol] = PaperPositionLedger(
            quantity=float(quantity), average_price=float(average_price)
        )
        self._save()

    @synchronized
    def account(self, unrealized_pnl: float) -> AccountData:
        equity = self.cash_balance + unrealized_pnl
        frozen=0
        if self.margin_state is not None:
            from .paper_margin import frozen_balance
            frozen=frozen_balance(self)
        return AccountData(
            gateway_name="PAPER",
            accountid="SIM",
            balance=equity,
            frozen=frozen,
        )

    @property
    def cash_balance(self):
        return self.initial_balance + self.net_funding + self.realized_pnl - self.fees + self.funding_fee

    @synchronized
    def snapshot(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "initial_balance": self.initial_balance,
            "fee_rate": self.fee_rate,
            "matching_settings": dict(self.matching_settings),
            "net_funding": self.net_funding,
            "funding_fee": self.funding_fee,
            "funding_state": deepcopy(self.funding_state),
            "deposits": self.deposits,
            "cashflows": deepcopy(self.cashflows),
            "fills": deepcopy(self.fills),
            "daily": deepcopy(self.daily),
            "started_at": self.started_at,
            "history_started_at": self.history_started_at,
            "last_unrealized": self.last_unrealized,
            "realized_pnl": self.realized_pnl,
            "fees": self.fees,
            "positions": {key: asdict(value) for key, value in self.positions.items()},
            "margin_state":deepcopy(self.margin_state),
            "seen_tradeids": sorted(self.seen_tradeids),
        }

    @synchronized
    def trading_snapshot(self) -> dict[str, Any]:
        state = self.margin_state
        return {
            "fills": deepcopy(self.fills),
            "margin_state": None if state is None else {
                "orders": deepcopy(state["orders"]),
                "revision": state["revision"],
            },
        }

    def _day(self, stamp):
        return self.daily.setdefault(stamp.date().isoformat(), {
            "realized": 0.0, "fees": 0.0, "funding_fee": 0.0, "turnover": 0.0, "trades": 0,
            "equity": None, "profit": None, "sample_time": None,
        })

    @transactional
    def enable_funding(self, started_ms):
        if self.funding_state is not None:
            return
        from .paper_margin import api

        opening = {}
        cursors = {}
        for scope, position in (self.margin_state or {}).get('positions', {}).items():
            identity = position.setdefault('funding_position_id', f'legacy:{scope}')
            symbol = api(position['symbol'])
            opening[identity] = {'symbol': symbol, 'side': position['side'], 'qty': position['qty'], 'scope': scope}
            cursors[symbol] = started_ms
        self.funding_state = {
            'epoch': uuid4().hex, 'started_ms': started_ms, 'opening': opening, 'cursors': cursors, 'settlements': [],
        }
        self._save()

    @synchronized
    def funding_cursors(self):
        return self.funding_state['epoch'], dict(self.funding_state['cursors'])

    @synchronized
    def funding_positions(self, symbol, settlement_ms, epoch):
        from .paper_margin import api, key

        state = self.funding_state
        if epoch != state['epoch'] or settlement_ms <= state['cursors'].get(symbol, state['started_ms']):
            return {}
        positions = {identity: dict(p) for identity, p in state['opening'].items() if p['symbol'] == symbol}
        for fill in self.fills:
            identity = fill.get('funding_position_id')
            if not identity or api(fill['symbol']) != symbol:
                continue
            if datetime.fromisoformat(fill['time']).timestamp() * 1000 >= settlement_ms:
                continue
            native_symbol = fill['symbol'].rsplit('.', 1)[0]
            side = fill['position_side']
            scope = key(native_symbol, fill['margin_mode'], side)
            position = positions.setdefault(identity, {'symbol': symbol, 'side': side, 'qty': 0., 'scope': scope})
            position['qty'] += fill['funding_delta']
        return {identity: p for identity, p in positions.items() if p['qty'] > 1e-12}

    @transactional
    def settle_funding(self, symbol, settlement_ms, rate, mark_price, epoch):
        state = self.funding_state
        if epoch != state['epoch'] or settlement_ms <= state['cursors'].get(symbol, state['started_ms']):
            return False
        if not math.isfinite(rate):
            raise ValueError('无效结算费率')
        positions = self.funding_positions(symbol, settlement_ms, epoch)
        if positions and rate and (mark_price is None or not math.isfinite(mark_price) or mark_price <= 0):
            raise ValueError('缺少结算标记价')
        opened = self.margin_state['positions']
        stamp = datetime.fromtimestamp(settlement_ms / 1000, ACCOUNT_TZ)
        amount = 0.
        for identity, position in positions.items():
            cashflow = position['qty'] * (mark_price or 0) * rate * (-1 if position['side'] == 'long' else 1)
            if not math.isfinite(cashflow):
                raise ValueError('无效资金费用')
            scope = position['scope']
            current = opened.get(scope)
            if current and current.get('funding_position_id') == identity:
                current['funding_fee'] = current.get('funding_fee', 0.) + cashflow
                if current['mode'] == 'isolated':
                    # Mirror the margin released by partial closes while settlement data was pending.
                    qty = position['qty']
                    retained = 1.
                    for fill in self.fills:
                        if fill.get('funding_position_id') != identity or datetime.fromisoformat(fill['time']) < stamp:
                            continue
                        delta = fill['funding_delta']
                        if delta < 0 and qty > 0:
                            retained *= max(0., (qty + delta) / qty)
                        qty += delta
                    current['margin'] = max(0., current['margin'] + cashflow * retained)
            state['settlements'].append({
                'time': stamp.isoformat(), 'symbol': symbol, 'scope': scope, 'position_id': identity,
                'quantity': position['qty'], 'rate': rate, 'mark_price': mark_price, 'amount': cashflow,
            })
            amount += cashflow
        if positions:
            day = self._day(stamp)
            day['funding_fee'] = day.get('funding_fee', 0.) + amount
            self.funding_fee += amount
            # Backfill already sampled balances, including a delayed publication across midnight.
            for row in self.daily.values():
                if row['sample_time'] and datetime.fromisoformat(row['sample_time']) >= stamp:
                    row['profit'] += amount
                    row['equity'] += amount
            self.margin_state['revision'] += 1
        state['cursors'][symbol] = settlement_ms
        self._save()
        return bool(positions)

    @transactional
    def record_equity(self, unrealized, now=None):
        if not math.isfinite(unrealized):
            raise ValueError("Invalid unrealized P&L")
        stamp = account_time(now)
        day = self._day(stamp)
        self.last_unrealized = unrealized
        day.update(equity=self.account(unrealized).balance,
                   profit=self.realized_pnl - self.fees + self.funding_fee + unrealized,
                   sample_unrealized=unrealized,
                   sample_time=stamp.isoformat())
        self._save()

    @transactional
    def configure(self, *, fee_rate, balance=None, now=None, matching_settings=None):
        if not math.isfinite(fee_rate) or not 0 <= fee_rate <= 1:
            raise ValueError("手续费率须在 0 到 100% 之间")
        stamp = account_time(now)
        if balance is not None:
            if not math.isfinite(balance) or balance <= 0:
                raise ValueError("账户余额必须为正数")
            delta = balance - self.account(0).balance
            self.net_funding += delta
            self.deposits += max(delta, 0)
            if delta:
                self.cashflows.append({"time": stamp.isoformat(), "amount": delta})
        self.fee_rate = fee_rate
        if matching_settings is not None:
            self.matching_settings = dict(matching_settings)
        self.record_equity(0, stamp)

    @transactional
    def reset(self, initial_balance, fee_rate, now=None, matching_settings=None):
        if self.margin_state and (self.margin_state.get('positions') or any(o.get('active') for o in self.margin_state.get('orders',{}).values())):
            raise RuntimeError('杠杆模拟仍有独立仓位或冻结委托，不能重置')
        if any(abs(p.quantity) > 1e-12 for p in self.positions.values()):
            raise RuntimeError("账本仍有持仓，不能重置")
        replacement = PaperEquityLedger(initial_balance, fee_rate)
        replacement.matching_settings = dict(matching_settings or self.matching_settings)
        stamp = account_time(now)
        if self.funding_state is not None:
            replacement.enable_funding(int(stamp.timestamp() * 1000))
        archive = None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            archive = self.path.parent / (self.path.stem + ".archive-" +
                      stamp.strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8] + ".json")
            archive.write_text(json.dumps(self.snapshot(), ensure_ascii=False, indent=2),
                               encoding="utf-8")
        # Retain deduplication across account epochs; never replay an old fill.
        seen = self.seen_tradeids
        lock, path = self.lock, self.path
        self.__dict__.update(replacement.__dict__)
        self.lock, self.path, self.seen_tradeids = lock, path, seen
        self.started_at = self.history_started_at = stamp.isoformat()
        self.record_equity(0, stamp)
        return archive

    @synchronized
    def summary(self):
        net = self.realized_pnl - self.fees + self.funding_fee
        pnl = net + self.last_unrealized
        denominator = self.initial_balance + self.deposits
        return {
            "equity": self.account(self.last_unrealized).balance,
            "cash_balance": self.account(0).balance,
            "pnl": pnl, "realized": self.realized_pnl, "fees": self.fees,
            "net_realized": net, "unrealized": self.last_unrealized,
            "return_percent": pnl / denominator * 100,
            "net_funding": self.net_funding,
            "funding_fee": self.funding_fee,
        }

    def _load(self) -> None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("schema_version") not in (1, self.schema_version):
            raise ValueError("Unsupported paper ledger schema")
        # Persisted account settings take precedence over environment defaults.
        self.matching_settings = dict(data.get("matching_settings") or {})
        self.initial_balance = float(data["initial_balance"])
        self.fee_rate = float(data.get("fee_rate", self.fee_rate))
        for field in ("net_funding", "funding_fee", "deposits", "last_unrealized"):
            setattr(self, field, float(data.get(field, 0)))
        for field, default in (("cashflows", []), ("fills", []), ("daily", {})):
            setattr(self, field, data.get(field, default))
        self.started_at = data.get("started_at", self.started_at)
        self.history_started_at = data.get("history_started_at", self.history_started_at)
        self.realized_pnl = float(data.get("realized_pnl", 0))
        self.fees = float(data.get("fees", 0))
        self.positions = {
            key: PaperPositionLedger(**value)
            for key, value in dict(data.get("positions") or {}).items()
        }
        self.margin_state=data.get('margin_state')
        self.funding_state = data.get('funding_state')
        self.seen_tradeids = set(data.get("seen_tradeids") or [])

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(self.snapshot(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)
