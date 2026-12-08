"""Project a saved local CTA result onto the fields used by the backtest page."""

import json
from collections import Counter, defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from math import expm1, fsum, isfinite, log, sqrt
from statistics import mean, stdev

from .backtest_archive import normalized_symbol, saved_pricetick

BEIJING = timezone(timedelta(hours=8))
DIRECTIONS = {"long": 1, "short": -1, "多": 1, "空": -1}
OPEN = {"open", "开"}
CLOSE = {"close", "closetoday", "closeyesterday", "平", "平今", "平昨"}


def finite(value):
    return float(value) if isinstance(value, (int, float)) and isfinite(value) else None


def local_time(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return stamp.replace(tzinfo=BEIJING) if stamp.tzinfo is None else stamp.astimezone(BEIJING)


def display_time(value):
    try:
        return local_time(value).isoformat(sep=" ", timespec="seconds") if isinstance(value, str) else None
    except ValueError:
        return None


def order_time(order_times, fill):
    return display_time(order_times.get(fill.get("orderid")))


def execution_keys(fills):
    counts = Counter(fill.get("id") for fill in fills)
    return {
        id(fill): (
            str(fill["id"]) if fill.get("id") and counts[fill["id"]] == 1
            else json.dumps([fill.get(key) for key in (
                "id", "orderid", "time", "direction", "offset", "price", "volume"
            )], ensure_ascii=False, separators=(",", ":"))
        )
        for fill in fills
    }


class TradeReplays:
    """Link the report's FIFO rows to completed flat-to-flat position cycles."""

    def __init__(self, fills, job):
        self.job = job
        self.keys = execution_keys(fills)
        self.counts = Counter(self.keys.values())
        self.active = defaultdict(list)
        self.pairs = defaultdict(list)
        self.trades = {}
        self.by_fill = {}

    def identify(self, scope, side, *keys):
        value = json.dumps([self.job, scope, side, *keys], separators=(",", ":"))
        return sha256(value.encode()).hexdigest()[:24]

    def record(self, side, fill, action):
        timestamp = local_time(fill["time"])
        event = {
            "id": fill.get("id"),
            "action": action,
            "time": timestamp.isoformat(sep=" "),
            "time_ms": timestamp.timestamp() * 1000,
            "price": fill["price"],
            "quantity": fill["volume"],
        }
        if action in ("reduce", "exit") and fill.get("close_reason"):
            event["reason"] = fill["close_reason"]
        self.active[side].append((id(fill), event))

    def complete(self, side, size):
        executions = self.active.pop(side)
        pairs = [pair for pair, _, _ in self.pairs.pop(side)]
        first, *_, last = executions
        key = self.keys[first[0]]
        if self.counts[key] != 1:
            return  # An indistinguishable legacy opening cannot identify a cycle.
        trade_id = self.identify("position", side, key)
        events = [event for _, event in executions]
        opens = [event for event in events if event["action"] in ("entry", "add")]
        closes = [event for event in events if event["action"] in ("reduce", "exit")]
        quantity = fsum(event["quantity"] for event in opens)
        entry_value = fsum(event["price"] * event["quantity"] for event in opens)
        exit_value = fsum(event["price"] * event["quantity"] for event in closes)
        exit_quantity = fsum(event["quantity"] for event in closes)
        pnl = fsum(pair["pnl"] for pair in pairs)
        summary = {
            "id": trade_id, "side": side, "entry": first[1], "exit": last[1],
            "entry_price": entry_value / quantity, "exit_price": exit_value / exit_quantity,
            "quantity": quantity, "pnl": pnl, "return": pnl / (entry_value * size),
            "events": events,
        }
        self.trades[trade_id] = summary
        for pair in pairs:
            pair["replay_id"] = trade_id
        self.by_fill.update((reference, trade_id) for reference, _ in executions)

    def record_open_position_pairs(self, size):
        """Keep realized allocations inspectable when the overall position is still open."""
        for side, pairs in self.pairs.items():
            events = dict(self.active[side])
            exits = Counter(exit_ for _, _, exit_ in pairs)
            for pair, entry, exit_ in pairs:
                keys = [self.keys[entry], self.keys[exit_]]
                if any(self.counts[key] != 1 for key in keys):
                    continue
                trade_id = self.identify("allocation", side, *keys)
                quantity = pair["quantity"]
                opening = {**events[entry], "allocated": quantity}
                closing = {**events[exit_], "allocated": quantity}
                self.trades[trade_id] = {
                    "id": trade_id, "side": side, "allocation": True,
                    "entry": opening, "exit": closing, "events": [opening, closing],
                    "entry_price": pair["entry_price"], "exit_price": pair["exit_price"],
                    "quantity": quantity, "pnl": pair["pnl"],
                    "return": pair["pnl"] / (pair["entry_price"] * quantity * size),
                }
                pair["replay_id"] = trade_id
                if exits[exit_] == 1:
                    self.by_fill[exit_] = trade_id


def closed_fills(fills, spec, order_times=None, replays=None):
    """Match explicit close fills to earlier opposing opens and allocate both costs."""
    if not fills:
        return []
    rate, slip, size = (finite(spec.get(key)) for key in ("rate", "slippage", "size"))
    slip_rate = finite(spec.get("slippage_rate", 0))
    if None in (rate, slip, size, slip_rate) or min(rate, slip, slip_rate) < 0 or size <= 0:
        return None
    order_times = order_times or {}
    try:
        ordered = sorted(fills, key=lambda fill: local_time(fill["time"]))
    except (AttributeError, ValueError, KeyError, TypeError):
        return None
    books = defaultdict(deque)
    closed = []
    for fill in ordered:
        side = DIRECTIONS.get(str(fill.get("direction", "")).lower())
        offset = str(fill.get("offset", "")).lower()
        price = finite(fill.get("price"))
        volume = finite(fill.get("volume"))
        if side is None or price is None or price <= 0 or volume is None or volume <= 0:
            return None
        if offset in OPEN:
            if replays is not None:
                replays.record(side, fill, "add" if books[side] else "entry")
            books[side].append([fill, volume])
            continue
        if offset not in CLOSE:
            return None
        book = books[-side]
        while volume > 1e-12 and book:
            entry, remainder = book[0]
            quantity = min(volume, remainder)
            entry_price = entry["price"]
            notional = quantity * size
            pnl = ((price - entry_price) * -side - (price + entry_price) * (rate + slip_rate) - 2 * slip) * notional
            start, end = local_time(entry["time"]), local_time(fill["time"])
            minutes = int((end - start).total_seconds()) // 60
            days, rest = divmod(minutes, 1440)
            hours, mins = divmod(rest, 60)
            duration = f"{days} 天 {hours} 小时" if days else f"{hours} 小时 {mins} 分钟" if hours else f"{mins} 分钟"
            closed.append({
                "id": fill.get("orderid") or fill.get("id") or "—", "entry": start.isoformat(sep=" ", timespec="seconds"),
                "exit": end.isoformat(sep=" ", timespec="seconds"), "direction": "多头" if side == -1 else "空头",
                "entry_order_time": order_time(order_times, entry),
                "entry_price": entry_price, "exit_price": price, "duration": duration, "quantity": quantity, "pnl": pnl,
            })
            if replays is not None:
                replays.pairs[-side].append((closed[-1], id(entry), id(fill)))
            volume -= quantity
            if remainder - quantity <= 1e-12:
                book.popleft()
            else:
                book[0][1] = remainder - quantity
        if volume > 1e-12:
            return None
        if replays is not None and replays.pairs[-side]:
            replays.record(-side, fill, "reduce" if book else "exit")
            if not book:
                replays.complete(-side, size)
    if replays is not None:
        replays.record_open_position_pairs(size)
    return closed


def trade_page(rows, page, size=8):
    """Return a bounded newest-first page without copying the entire history."""
    total = len(rows)
    pages = max(1, (total + size - 1) // size)
    page = min(pages, max(1, page))
    end = total - (page - 1) * size
    start = max(0, end - size)
    return {"rows": rows[start:end][::-1], "page": page, "pages": pages,
            "total": total, "first": total - end + 1 if total else 0, "last": total - start}


def build_report(result, *, include_replay=False):
    manifest = result.get("research_manifest") or {}
    spec = manifest.get("parameters") or {}
    data = manifest.get("data") or {}
    contract = normalized_symbol(spec.get("vt_symbol"), spec.get("symbol"), data.get("contract"), default="BTCUSDT")
    contract_spec = spec.get("contract_spec") or {}
    pricetick = saved_pricetick(spec)
    stats = result.get("statistics") or {}
    span = manifest.get("evaluation_range") or {}
    capital = finite(spec.get("capital")) or finite(stats.get("capital"))
    if capital is not None and capital <= 0:
        capital = None
    first = last = None
    if "start_ms" in span and "end_ms" in span:
        first, last = (datetime.fromtimestamp(span[key] / 1000, BEIJING).date() for key in ("start_ms", "end_ms"))
    daily, annual, returns = [], [], []
    previous = peak = annual_base = capital
    annual_start = None
    rows = result.get("daily") or []
    if not rows and spec.get("kind") == "backtest" and result.get("trades") == [] and capital and first and last:
        # Some saved zero-fill results omit the daily frame. Replayed bars still
        # establish which days were observed at unchanged capital and zero P&L.
        replay_days = {
            datetime.fromtimestamp(stamp, BEIJING).date()
            for bar in result.get("bars") or []
            if (stamp := finite(bar.get("time"))) is not None
            and span["start_ms"] <= stamp * 1000 < span["end_ms"]
        }
        rows = [{"date": day, "balance": capital, "net_pnl": 0} for day in replay_days]
    for row in sorted(rows, key=lambda row: str(row.get("date"))):
        try:
            day = date.fromisoformat(str(row.get("date"))[:10])
        except ValueError:
            continue
        balance, pnl = (finite(row.get(key)) for key in ("balance", "net_pnl"))
        if capital is None or balance is None or pnl is None:
            continue
        if annual_start is None or day.year != annual_start.year:
            if annual_start is not None:
                append_year(annual, annual_start, daily[-1], annual_base)
            annual_start, annual_base = day, previous
        peak = max(peak, balance)
        returns.append(balance / previous - 1 if previous > 0 else None)
        daily.append({"date": day.isoformat(), "balance": balance, "pnl": pnl, "nav": balance / capital,
                          "drawdown": (balance / peak - 1) * 100})
        previous = balance
    if daily:
        append_year(annual, annual_start, daily[-1], annual_base)
        first = first or date.fromisoformat(daily[0]["date"])
        last = last or (date.fromisoformat(daily[-1]["date"]) + timedelta(days=1))
    sample_years = (last - first).days / 365.25 if first and last else 0
    end = daily[-1]["balance"] if daily else None
    total = end / capital - 1 if end is not None else None
    cagr = None
    if sample_years > 0 and end is not None and end > 0:
        try:
            cagr = expm1((log(end) - log(capital)) / sample_years)
        except OverflowError:
            pass
    drawdown = min((row["drawdown"] for row in daily), default=None)
    deviation = stdev(returns) if len(returns) > 1 and None not in returns else 0
    order_times = {row.get("id"): row.get("time") for row in result.get("orders") or [] if row.get("id")}
    fills = result.get("trades") or []
    replays = TradeReplays(fills, manifest.get("job_id")) if include_replay else None
    closed = closed_fills(fills, spec, order_times, replays)
    for row in closed or []:
        row["symbol"] = contract
    closed_count = len(closed) if closed is not None else None
    metrics = {
        "end": end, "return": total, "cagr": cagr, "drawdown": drawdown,
        "sharpe": sqrt(365) * mean(returns) / deviation if deviation else None,
        "calmar": cagr / (-drawdown / 100) if cagr is not None and drawdown and drawdown < 0 else None,
        "win": sum(row["pnl"] > 0 for row in closed) / closed_count if closed_count else None,
        "frequency": closed_count / sample_years if closed_count is not None and sample_years > 0 else None,
        "mean_pnl": mean(row["pnl"] for row in daily) if daily else None,
    }
    scope = " · ".join(piece for piece in (
        contract, spec.get("class_name"), spec.get("interval"),
        f"{first} 至 {last}（不含）" if first and last else None,
    ) if piece)
    config = None
    if spec and first and last:
        source = spec.get("data_source")
        if source not in {"local", "personal"}:
            personal = (spec.get("use_personal") or data.get("dataset_id") == "personal-csv"
                        or data.get("verification_status") == "personal_local")
            source = "personal" if personal else "local"
        config = {"strategy": spec.get("class_name"), "contract": contract, "symbol": spec.get("interval"),
                      "dataSource": source,
                      "startDate": first.isoformat(), "endDate": last.isoformat(),
                      "capital": capital, "fee": (finite(spec.get("rate")) or 0) * 100,
                      "slip": (spec.get("slippage_rate") or 0) * 100 if "slippage_rate" in spec else None,
                      "multiplier": spec.get("size"), "tick": pricetick}
    executions = [
        {"id": fill.get("id"), "symbol": contract, "orderid": fill.get("orderid"), "time": display_time(fill.get("time")),
         "order_time": order_time(order_times, fill), "direction": fill.get("direction"), "offset": fill.get("offset"),
         "price": finite(fill.get("price")), "volume": finite(fill.get("volume"))}
        for fill in fills
    ]
    report = {"daily": daily, "annual": annual, "closed": closed or [], "fills": executions, "pairing_available": closed is not None,
              "metrics": {key: finite(value) for key, value in metrics.items()}, "scope": scope, "config": config,
              "symbol": contract, "contract": contract, "pricetick": pricetick,
              "quantity_step": finite(contract_spec.get("quantity_step"))}
    if replays is not None:
        report["replays"] = replays.trades
        for fill, row in zip(fills, executions):
            if replay_id := replays.by_fill.get(id(fill)):
                row["replay_id"] = replay_id
    return report


def append_year(annual, start, last, base):
    if base > 0:
        annual.append({"year": start.year, "value": last["balance"] / base - 1,
                           "partial": (start.month, start.day) != (1, 1) or last["date"][5:] != "12-31"})
