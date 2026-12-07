"""Shared signed UTA accounting formulas for REAL positions and account views."""

from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone, timedelta


def decimal_amount(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() else None


def format_amount(value, *, minimum_places=2, positive_sign=False):
    """Format a financial value without rounding a nonzero amount down to zero."""
    amount = decimal_amount(value)
    if amount is None:
        return "—"
    places = max(minimum_places, max(0, -amount.as_tuple().exponent))
    sign = "+" if positive_sign and amount > 0 else ""
    return format(amount, f"{sign},.{places}f")


def trading_fee(open_fee, close_fee):
    opening, closing = decimal_amount(open_fee), decimal_amount(close_fee)
    if opening is None or closing is None:
        return None
    return opening + closing


def realized_net(gross, fee, funding):
    values = tuple(decimal_amount(value) for value in (gross, fee, funding))
    if any(value is None for value in values):
        return None
    return sum(values, Decimal(0))


def account_profit(equity, initial_capital, external_cash_flow):
    values = tuple(decimal_amount(value) for value in (equity, initial_capital, external_cash_flow))
    if any(value is None for value in values):
        return None, None
    current, initial, flows = values
    if initial <= 0:
        return None, None
    profit = current - initial - flows
    return profit, profit / initial * Decimal(100)


def position_return_percent(profit_rate):
    rate = decimal_amount(profit_rate)
    return rate * Decimal(100) if rate is not None else None


def position_return(unrealized, average_price, size, leverage, margin_coin_index_price,
                    profit_rate=None):
    """Return (percent, source); never substitute positionBalance for initial margin."""
    rate = decimal_amount(profit_rate)
    if rate is not None:
        return rate * Decimal(100), "profitRate"
    pnl, price, quantity, multiplier, index_price = tuple(
        decimal_amount(value) for value in
        (unrealized, average_price, size, leverage, margin_coin_index_price)
    )
    if any(value is None for value in (pnl, price, quantity, multiplier, index_price)):
        return None, None
    if price <= 0 or quantity <= 0 or multiplier <= 0 or index_price <= 0:
        return None, None
    initial_margin = price * quantity / multiplier / index_price
    if initial_margin <= 0:
        return None, None
    return pnl / initial_margin * Decimal(100), "calculated"


def position_accounting(row):
    """Normalize current UTA position accounting fields without losing sign or precision."""
    gross = decimal_amount(row.get("curRealisedPnl"))
    opening_fee = decimal_amount(row.get("openFeeTotal"))
    closing_fee = decimal_amount(row.get("closeFeeTotal"))
    funding = decimal_amount(row.get("totalFunding", row.get("totalFundingFee")))
    fees = (opening_fee + closing_fee
            if opening_fee is not None and closing_fee is not None else None)
    net = realized_net(gross, fees, funding)
    profit_rate = decimal_amount(row.get("profitRate"))
    rate, rate_source = position_return(
        row.get("unrealisedPnl", row.get("unrealizedPnl")),
        row.get("avgPrice", row.get("averageOpenPrice", row.get("openPriceAvg"))),
        row.get("total", row.get("size")), row.get("leverage"),
        row.get("marginCoinIndexPrice"), profit_rate,
    )
    return dict(realized_gross=gross, open_fee=opening_fee, close_fee=closing_fee,
                fee_total=fees, funding_fee=funding, realized_net=net,
                profit_rate=profit_rate, profit_rate_percent=rate,
                profit_rate_source=rate_source)


def daily_equity_change(equity_start, equity_end, external_cash_flow):
    start, end, flows = tuple(decimal_amount(value) for value in
                              (equity_start, equity_end, external_cash_flow))
    if any(value is None for value in (start, end, flows)):
        return None
    return end - start - flows


EXTERNAL_FLOW_SIGNS = {
    "TRANSFER_IN": 1, "TRANSFER_OUT": -1,
    "WITHDRAW_TRANSFER_IN": 1, "WITHDRAW_TRANSFER_OUT": -1,
    "ON_CHAIN_TRANSFER_REFUND": 1, "ON_CHAIN_TRANSFER_OUT": -1,
    "MT5_TRANSFER_IN": 1, "MT5_TRANSFER_OUT": -1, "MT5_REFUND_IN": 1,
    "TRACE_TRANSFER_USER_IN": 1, "TRACE_TRANSFER_USER_OUT": -1, "TRACE_TRANSFER_REFUND_IN": 1,
    "FINANCIAL_TRANSFER_IN": 1, "FINANCIAL_TRANSFER_OUT": -1,
    "BGPAY_REFUND_IN": 1, "BGPAY_TRANSFER_OUT": -1,
}

_KNOWN_INTERNAL_PREFIXES = (
    "ORDER_", "OPEN_", "CLOSE_", "FORCE_", "BURST_", "OFFSET_", "BUY_", "SELL_",
    "MARGIN_", "MARIN_", "FIXED_", "CONTRACT_", "RWA_", "DELIVERY_", "LIQ_",
    "RISK_", "INTEREST_", "BORROW", "REPAYMENT", "CONVERSION_", "DELIST_",
    "CONFISCATE_", "SMALL_ASSET_", "ADL_", "TRACE_SHARE_", "BONUS_", "REBASE_",
    "EXCHANGE_", "CASH_", "SYSTEM_", "INS_LOAN_", "ACTIVITY_", "FEE_", "PAPTRADING_",
    "RESERVE_TRANSFER_",
)


def cash_flow_records(value):
    """Distinguish an authoritative empty feed from absent or malformed evidence."""
    if isinstance(value, (list, tuple)) and all(
        isinstance(row, dict) and isinstance(row.get("type"), str) for row in value
    ):
        return value
    return None


def external_cash_flows(records, *, start_ms, end_ms, coverage_start_ms, source_complete):
    """Return signed USDT external flows; unknown types/assets make the total incomplete."""
    coverage = decimal_amount(coverage_start_ms)
    records = cash_flow_records(records)
    result = dict(complete=bool(source_complete and records is not None
                               and coverage is not None and 0 <= coverage <= start_ms),
                  total=Decimal(0), by_day={}, events=[])
    seen = {}
    for row in records or ():
        try:
            stamp = int(row.get("ts"))
        except (TypeError, ValueError, OverflowError):
            result["complete"] = False
            continue
        if not start_ms <= stamp <= end_ms:
            continue
        identity = (row.get("category"), row.get("id"))
        if not all(isinstance(part, str) and part for part in identity):
            result["complete"] = False
            continue
        if identity in seen:
            if seen[identity] != row:
                result["complete"] = False
            continue
        seen[identity] = row
        kind = row.get("type")
        if kind in EXTERNAL_FLOW_SIGNS:
            amount = decimal_amount(row.get("amount"))
            if row.get("coin") != "USDT" or amount is None:
                result["complete"] = False
                continue
            flow = abs(amount) * EXTERNAL_FLOW_SIGNS[kind]
            event_day = datetime.fromtimestamp(stamp / 1000, timezone.utc).astimezone(
                timezone(timedelta(hours=8))).date().isoformat()
            result["by_day"][event_day] = result["by_day"].get(event_day, Decimal(0)) + flow
            result["total"] += flow
            result["events"].append((stamp, flow))
        elif not kind.startswith(_KNOWN_INTERNAL_PREFIXES):
            result["complete"] = False
    result["events"].sort(key=lambda item: item[0])
    return result


def daily_twr_returns(samples, *, initial_capital, start_ms, flow_events):
    """Chain Modified Dietz sub-period returns into time-weighted NAV and return %."""
    opening = decimal_amount(initial_capital)
    if opening is None or opening <= 0:
        return {}
    nav = Decimal(1)
    prev_cutoff = start_ms - 1
    prev_sample_ms = None
    valid = True
    events = sorted(flow_events, key=lambda item: item[0])
    series = {}
    for day, raw_equity, sample_ms in samples:
        closing = decimal_amount(raw_equity)
        if not valid or closing is None or sample_ms is None or opening is None or opening <= 0:
            series[day] = dict(period_return=None, nav=None, cumulative_return_percent=None)
            valid = False
            continue
        period_events = [(ts, amt) for ts, amt in events if prev_cutoff < ts <= sample_ms]
        period_flow = sum((amt for _, amt in period_events), Decimal(0))
        period_start = max(start_ms, prev_sample_ms) if prev_sample_ms is not None else min(start_ms, sample_ms)
        duration = sample_ms - period_start
        if duration > 0:
            weighted_flow = sum(
                (amt * Decimal(sample_ms - max(period_start, min(ts, sample_ms))) / Decimal(duration)
                 for ts, amt in period_events),
                Decimal(0),
            )
        else:
            weighted_flow = Decimal(0)
        denominator = opening + weighted_flow
        if denominator <= 0:
            series[day] = dict(period_return=None, nav=None, cumulative_return_percent=None)
            valid = False
            continue
        period_pnl = closing - opening - period_flow
        period_return = period_pnl / denominator
        growth = Decimal(1) + period_return
        if growth <= 0:
            if closing == 0:
                nav = Decimal(0)
                series[day] = dict(period_return=period_return, nav=nav,
                                   cumulative_return_percent=Decimal(-100))
            else:
                series[day] = dict(period_return=None, nav=None, cumulative_return_percent=None)
            valid = False
        else:
            nav = nav * growth
            series[day] = dict(period_return=period_return, nav=nav,
                               cumulative_return_percent=(nav - Decimal(1)) * Decimal(100))
        opening = closing
        prev_cutoff = max(prev_cutoff, sample_ms)
        prev_sample_ms = sample_ms
    return series
