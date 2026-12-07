"""Shared REAL position facts and read availability, independent of GUI and order routing."""

import time
from math import isfinite

from .real_accounting import decimal_amount, position_accounting

REAL_POSITION_MAX_AGE = 15
REMOTE_SNAPSHOT_MAX_AGE = 5
LOCAL_POSITION_MAX_AGE = 10


def finite_timestamp(value):
    return type(value) in (float, int) and isfinite(value)


def fresh_timestamp(stamp, now, max_age):
    return finite_timestamp(stamp) and stamp > 0 and 0 <= now - stamp < max_age


def real_position_valid_until(real):
    """Expiry is derived from the private observation, never from publication time."""
    received = real.get("received_at")
    if (real.get("account_id") in (None, "", "BITGET_REAL")
            or real.get("status") not in ("READY", "SYNCING")
            or not finite_timestamp(received) or received <= 0):
        return None
    return received + REAL_POSITION_MAX_AGE


def real_account_fresh(snapshot, now=None):
    now = time.time() if now is None else now
    real = snapshot.get("real_account") or {}
    expiry = real_position_valid_until(real)
    published_expiry = real.get("positions_valid_until", expiry)
    return bool(snapshot.get("server_id") and expiry is not None
                and finite_timestamp(published_expiry)
                and real["received_at"] <= now < min(expiry, published_expiry)
                and fresh_timestamp(snapshot.get("generated_at"), now, REMOTE_SNAPSHOT_MAX_AGE))


def real_position_rows(snapshot, now=None):
    """Return None for unavailable, [] for confirmed flat, or the authoritative rows."""
    if not real_account_fresh(snapshot, now):
        return None
    rows = snapshot["real_account"].get("positions")
    return rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else None


def local_positions_known(snapshot, now=None):
    now = time.monotonic() if now is None else now
    return bool(snapshot and fresh_timestamp(snapshot.positions_at, now, LOCAL_POSITION_MAX_AGE)
                and not snapshot.errors.get("positions"))


def field_number(row, *keys):
    for key in keys:
        if row.get(key) not in (None, ""):
            value = decimal_amount(row[key])
            if value is not None:
                number = float(value)
                return number if isfinite(number) else None
            return None
    return None


def position_side(raw_side, signed_quantity):
    return "short" if raw_side.lower() == "short" or signed_quantity < 0 else "long"


def exchange_position_fields(row):
    """Project current exchange positions into the same shape for both adapters."""
    qty = field_number(row, "total", "size")
    if qty is None:
        raise ValueError("持仓数量缺失或无效，未完成账户对账")
    accounting = position_accounting(row)
    fields = {
        "qty": abs(qty),
        "side": position_side(str(row.get("posSide") or "net"), qty),
        "mode": row.get("marginMode"),
        "margin_coin": row.get("marginCoin"),
        "available": field_number(row, "available"),
        "entry": field_number(row, "avgPrice", "averageOpenPrice", "openPriceAvg"),
        "mark_price": field_number(row, "markPrice"),
        "pnl": field_number(row, "unrealisedPnl", "unrealizedPnl", "unrealizedPL"),
        "margin": field_number(row, "positionBalance", "marginBalance", "marginSize"),
        "leverage": field_number(row, "leverage"),
        "mmr": field_number(row, "mmr", "maintenanceMarginRate"),
        "liquidation": field_number(row, "liquidationPrice"),
        "margin_coin_index_price": field_number(row, "marginCoinIndexPrice"),
        "created_ms": field_number(row, "createdTime"),
        "realized_gross_raw": row.get("curRealisedPnl"),
        "open_fee_raw": row.get("openFeeTotal"),
        "close_fee_raw": row.get("closeFeeTotal"),
        "funding_fee_raw": row.get("totalFunding", row.get("totalFundingFee")),
        "profit_rate_source": accounting["profit_rate_source"],
    }
    for key in ("realized_gross", "funding_fee", "open_fee", "close_fee",
                "fee_total", "profit_rate", "profit_rate_percent"):
        fields[key] = float(accounting[key]) if accounting[key] is not None else None
    realized = accounting["realized_net"]
    fields["realized_pnl"] = float(realized) if realized is not None else None
    return fields


def native_position_view(position):
    """Keep the native action ID, including for net positions."""
    fields = position.read_fields
    if fields is None:
        def raw(attr, alternate):
            value = getattr(position, attr)
            return getattr(position, alternate) if value is None else value
        fields = exchange_position_fields(dict(
            total=position.volume, posSide=position.direction.name.lower(),
            marginMode=position.margin_mode, marginCoin=position.margin_coin,
            available=position.available_volume, avgPrice=position.price, markPrice=position.mark_price,
            unrealisedPnl=raw("unrealized_pnl_raw", "pnl") if position.unrealized_pnl_available else None,
            positionBalance=position.margin_balance, leverage=position.leverage, mmr=position.maintenance_margin_rate,
            liquidationPrice=position.liquidation_price, marginCoinIndexPrice=position.margin_coin_index_price,
            createdTime=position.created_ms, curRealisedPnl=raw("realized_pnl_raw", "realized_pnl"),
            openFeeTotal=raw("open_fee_raw", "open_fee"), closeFeeTotal=raw("close_fee_raw", "close_fee"),
            totalFunding=raw("funding_fee_raw", "funding_fee"), profitRate=raw("profit_rate_raw", "profit_rate"),
        ))
    prefix = "BITGET_" + position.category + "_"
    return dict(fields, id=position.vt_positionid, symbol=position.symbol.removeprefix(prefix),
                native=position.symbol, category=position.category)
