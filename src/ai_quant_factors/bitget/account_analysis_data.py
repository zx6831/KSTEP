"""Shared account analysis calculations; usable without Qt, vn.py or trading state."""
import time
from datetime import date, datetime, timedelta, timezone
from math import isclose, isfinite

from .position_data import real_account_fresh, real_position_rows
from .real_accounting import (account_profit, cash_flow_records, daily_equity_change,
                              decimal_amount, external_cash_flows, realized_net)

INITIAL_REAL_CAPITAL = 100
INITIAL_REAL_DATE = "2026-11-19"

def remote_real_snapshot(snapshot, now=None):
    real = snapshot.get("real_account") or {}
    now = time.time() if now is None else now
    if not snapshot.get("server_id") or not real.get("account_id") or real["account_id"] == "BITGET_REAL":
        return {}
    received = real.get("received_at") or 0
    fresh = real_account_fresh(snapshot, now)
    account = real.get("account") or {}
    return dict(identity=f"{snapshot['server_id']}:{real['account_id']}", fresh=fresh,
                received=received, equity=account.get("display_equity"),equity_raw=account.get("equity_raw"),
                unrealized_usdt_raw=account.get("unrealized_usdt_raw"),
                cash_balance=account.get("cash"),
                unrealized=account.get("pnl") if account.get("currency") == "USD" else None,
                unrealized_usdt=account.get("pnl_usdt"), fills=real.get("fills"),
                positions=real_position_rows(snapshot, now),
                cash_flows=real.get("cash_flows"),cash_flow_status=real.get("cash_flow_status"),
                cash_flow_received_at=real.get("cash_flow_received_at"),
                cash_flow_coverage_start_ms=real.get("cash_flow_coverage_start_ms"),
                cash_flow_reconciling=bool(real.get("cash_flow_reconciling")),
                closed_positions=real.get("closed_positions"),
                position_history_status=real.get("position_history_status"),
                position_history_coverage_start_ms=real.get("position_history_coverage_start_ms"),
                trade_daily=real.get("trade_daily"),
                trade_history_status=real.get("trade_history_status"),
                trade_history_received_at=real.get("trade_history_received_at"),
                trade_history_coverage_start_ms=real.get("trade_history_coverage_start_ms"),
                server_equity_history=(real.get("equity_history")
                    if real.get("equity_history_account_id") == real.get("account_id") else None),
                equity_history_error=real.get("equity_history_error"))


def position_totals(positions):
    if not isinstance(positions, list):
        return {}
    if any(row.get("category") != "USDT-FUTURES" or row.get("margin_coin") != "USDT" for row in positions):
        return {key: None for key in ("realized_gross", "fees", "funding_fee", "realized")}
    rows = positions
    totals = {}
    for metric, fields in (("realized_gross", ("realized_gross_raw", "realized_gross")),
                           ("fees", ("open_fee_raw", "open_fee", "close_fee_raw", "close_fee")),
                           ("funding_fee", ("funding_fee_raw", "funding_fee"))):
        values = []
        for row in rows:
            if metric == "fees":
                opening = decimal_amount(row.get("open_fee_raw", row.get("open_fee")))
                closing = decimal_amount(row.get("close_fee_raw", row.get("close_fee")))
                values.extend((opening, closing))
            else:
                values.append(decimal_amount(row.get(fields[0], row.get(fields[-1]))))
        totals[metric] = sum(values, decimal_amount(0)) if None not in values else None
    totals["realized"] = (realized_net(totals["realized_gross"], totals["fees"], totals["funding_fee"])
                          if None not in (totals["realized_gross"], totals["fees"], totals["funding_fee"]) else None)
    return {key: float(value) if value is not None else None for key, value in totals.items()}


def real_snapshot_performance(history, source):
    """Interpret the same flow evidence for the desktop and read-only adapters."""
    records = cash_flow_records(source.get("cash_flows"))
    status = source.get("cash_flow_status") or "UNKNOWN"
    if source.get("cash_flow_reconciling"):
        status = "RECONCILING"
    elif status == "READY" and records is None:
        status = "UNKNOWN"
    rows, summary, detail = recorded_performance(
        history if isinstance(history, dict) else {},
        cash_flows=records,
        cash_flow_status=status,
        coverage_start_ms=source.get("cash_flow_coverage_start_ms"),
        trade_daily=source.get("trade_daily"),
        trade_history_status=source.get("trade_history_status") or "UNKNOWN",
    )
    return rows, summary, detail, status


def recorded_performance(history, *, cash_flows=None, cash_flow_status="UNKNOWN", coverage_start_ms=None,
                         trade_daily=None, trade_history_status="UNKNOWN"):
    """Calculate equity returns and UTC+8 daily changes only with complete flow coverage."""
    trade_daily = trade_daily if isinstance(trade_daily, dict) else {}
    if not history and not trade_daily:
        return {}, {}, ""
    history = dict(sorted(history.items()))
    base = INITIAL_REAL_CAPITAL
    first_day = next(iter(history), None)
    if first_day is None:
        first_day = next(iter(trade_daily))
    last_row = next(reversed(history.values())) if history else {}
    start_ms = (history[first_day].get("baseline_ms") if first_day in history else None) or int(
        datetime.fromisoformat(first_day + "T00:00:00+08:00").timestamp() * 1000)
    end_ms = (int(datetime.fromisoformat(last_row["sample_time"]).timestamp() * 1000)
              if last_row.get("sample_time") else start_ms)
    flow_result = (external_cash_flows(
        cash_flows, start_ms=start_ms, end_ms=end_ms, coverage_start_ms=coverage_start_ms,
        source_complete=cash_flow_status == "READY",
    ) if history else dict(complete=False, total=decimal_amount(0), by_day={}, events=[]))
    daily = {}
    for day in sorted(set(history) | set(trade_daily)):
        row = history.get(day, {})
        trade = trade_daily.get(day) if trade_history_status == "READY" else None
        prior_day = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        previous = history.get(prior_day)
        is_start = day == first_day
        start_day = datetime.fromtimestamp(start_ms / 1000, timezone(timedelta(hours=8))).date().isoformat()
        opening = (previous.get("equity_raw", previous["equity"]) if previous
                   else base if is_start and (start_day == day or (day == INITIAL_REAL_DATE and row.get("source") == "reconstructed_mark"))
                   else None)
        start = (decimal_amount(previous.get("sample_unrealized_raw", previous["sample_unrealized"])) if previous else
                 decimal_amount(0) if is_start and row.get("start_unrealized_known") else None)
        end = decimal_amount(row.get("sample_unrealized_raw", row.get("sample_unrealized")))
        observed_change = end - start if start is not None and end is not None else None
        cash_flow = flow_result["by_day"].get(day, decimal_amount(0)) if flow_result["complete"] else None
        sample_ms = (int(datetime.fromisoformat(row["sample_time"]).timestamp() * 1000)
                     if row.get("sample_time") else None)
        if cash_flow is not None and sample_ms is not None:
            day_start_ms = int(datetime.fromisoformat(day + "T00:00:00+08:00").timestamp() * 1000)
            cash_flow = sum((amount for stamp, amount in flow_result["events"]
                             if day_start_ms <= stamp <= sample_ms), decimal_amount(0))
        equity = row.get("equity_raw", row.get("equity"))
        pnl = daily_equity_change(opening, equity, cash_flow) if opening is not None and equity is not None else None
        cumulative_flow = (sum((amount for stamp, amount in flow_result["events"] if stamp <= sample_ms),
                               decimal_amount(0)) if flow_result["complete"] and sample_ms is not None else None)
        cumulative, _ = account_profit(equity, base, cumulative_flow) if cumulative_flow is not None and equity is not None else (None, None)
        net_capital = decimal_amount(base) + cumulative_flow if cumulative_flow is not None else None
        cumulative_return = (cumulative / net_capital * 100
                             if cumulative is not None and net_capital is not None and net_capital > 0 else None)
        nav = (decimal_amount(1) + cumulative_return / 100) if cumulative_return is not None else None
        settled = decimal_amount(trade.get("daily_settled_change")) if trade else None
        change = pnl - settled if pnl is not None and settled is not None else observed_change
        if start is None and end is not None and change is not None:
            start = end - change
        daily[day] = {**row,
                      "realized": trade.get("realized") if trade else None,
                      "fees": trade.get("fees") if trade else None,
                      "trades": trade.get("trades") if trade else None,
                      "turnover": trade.get("turnover") if trade else None,
                      "funding_fee": trade.get("funding_fee") if trade else None,
                      "equity": row.get("equity"),
                      "external_cash_flow": float(cash_flow) if cash_flow is not None else None,
                      "profit": float(cumulative) if cumulative is not None else None,
                      "nav": float(nav) if nav is not None else None,
                      "cumulative_return_percent": float(cumulative_return) if cumulative_return is not None else None,
                      "drawdown_equity": float(decimal_amount(base) * nav) if nav is not None else None,
                      "daily_account_pnl": float(pnl) if pnl is not None else None,
                      "unrealized_start": float(start) if start is not None else None,
                      "unrealized_change": float(change) if change is not None else None,
                      "daily_settled_change": float(settled) if settled is not None else None,
                      "pnl_basis": (row.get("valuation_basis") or
                                    ("按逐笔成交、手续费及资金费汇总" if settled is not None
                                     else "成交历史或资金费尚未核全"))}
    latest_day = next(reversed(history), None) if history else None
    latest = daily.get(latest_day, {}) if latest_day else {}
    pnl, _ = account_profit(latest.get("equity_raw", latest.get("equity")), base, flow_result["total"]) if flow_result["complete"] else (None, None)
    return_percent = latest.get("cumulative_return_percent") if flow_result["complete"] else None
    summary = dict(pnl=float(pnl) if pnl is not None else None,
                   return_percent=float(return_percent) if return_percent is not None else None)
    detail = ("账户初始本金 100 USDT；累计盈亏已扣除外部资金流。累计收益率 = 累计净盈亏 / 净投入本金，净投入本金不为正时不可计算；回撤根据该收益率折算的净值计算，出入金会影响收益率和回撤。"
              if flow_result["complete"] else "账户初始本金 100 USDT；资金流水范围或币种不完整，累计盈亏与收益率暂不可核算。")
    return daily, summary, detail


def daily_settled_pnl(row, *, real):
    if real:
        return amount(row.get("daily_settled_change"))
    gross = amount(row.get("realized"))
    fees = amount(row.get("fees"))
    funding = amount(row.get("funding_fee", 0))
    return gross - fees + funding if None not in (gross, fees, funding) else None


def equity_drawdowns(daily, initial_equity=None):
    """Calculate sampled account-equity drawdowns against the full-history peak."""
    try:
        peak = float(initial_equity)
    except (TypeError, ValueError):
        peak = None
    if peak is not None and (not isfinite(peak) or peak <= 0):
        peak = None
    drawdowns = {}
    for day, row in sorted(daily.items()):
        try:
            equity = float(row.get('drawdown_equity', row.get('equity')))
        except (TypeError, ValueError):
            drawdowns[day] = None
            continue
        if not isfinite(equity):
            drawdowns[day] = None
            continue
        peak = equity if peak is None else max(peak, equity)
        drawdowns[day] = (equity / peak - 1) * 100 if peak > 0 else None
    return drawdowns


def amount(value):
    return value if isinstance(value, (int, float)) and isfinite(value) else None


def calendar_records(daily, rows, *, real):
    records = []
    for day, row in rows:
        previous_day = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        previous = daily.get(previous_day, {})
        gross = amount(row.get("realized"))
        fees = amount(row.get("fees"))
        funding = amount(row.get("funding_fee") if real else row.get("funding_fee", 0))
        settled = daily_settled_pnl(row, real=real)
        u_start, u_end = amount(previous.get("sample_unrealized")), amount(row.get("sample_unrealized"))
        before, after = amount(previous.get("profit")), amount(row.get("profit"))
        # PAPER cumulative profit excludes external balance changes. Subtract
        # consecutive samples, without bridging days lacking an equity sample.
        total = None
        if (not real and previous.get("sample_time") and row.get("sample_time")
                and before is not None and after is not None):
            total = after - before
        change = None
        if None not in (u_start, u_end, settled, total):
            candidate = u_end - u_start
            # Late fills may be in the daily ledger but outside the sample window.
            if isclose(settled + candidate, total, abs_tol=1e-8):
                change = candidate
        basis = row.get("pnl_basis") if real else None
        if real:
            u_start = amount(row.get("unrealized_start"))
            total = amount(row.get("daily_account_pnl"))
            change = amount(row.get("unrealized_change"))
        records.append(dict(date=day, equity=amount(row.get("equity")), grossClosedPnl=gross,
                            feeExpense=fees, fundingNet=funding, tradeCount=amount(row.get("trades")),
                            turnover=amount(row.get("turnover")), dailySettledPnl=settled,
                            unrealizedStart=u_start, unrealizedEnd=u_end, unrealizedChange=change,
                            dailyAccountPnl=total, pnlBasis=basis))
    return records


def real_curve_continuity(rows):
    """Display-only continuity for observed zero-P&L days with no positive contributed capital.

    Arithmetic returns/NAV stay unknown. Never bridge missing samples or incomplete ledgers.
    """
    for day,row in sorted(rows.items()):
        value=amount(row.get('cumulative_return_percent'))
        row.update(curve_return_percent=value,curve_drawdown_percent=amount(row.get('drawdown_percent')),
                   curve_status='observed' if value is not None else 'unavailable',
                   curve_source_date=day if value is not None else None)
        if value is not None:continue
        previous_day=(date.fromisoformat(day)-timedelta(days=1)).isoformat()
        previous=rows.get(previous_day,{})
        equity=decimal_amount(row.get('equity_raw',row.get('equity')))
        profit=decimal_amount(row.get('profit'))
        before=decimal_amount(previous.get('profit'))
        end=decimal_amount(row.get('sample_unrealized_raw',row.get('sample_unrealized')))
        zero_fields=('daily_account_pnl','daily_settled_change','unrealized_start',
                     'unrealized_change','realized','fees','funding_fee','trades','turnover')
        known_zero=all(decimal_amount(row.get(key))==0 for key in zero_fields)
        if (None in (equity,profit,before) or equity-profit>0 or profit!=before or end!=0 or
                not row.get('sample_time') or not previous.get('sample_time') or not known_zero or
                amount(row.get('external_cash_flow')) is None or
                amount(previous.get('curve_return_percent')) is None):
            continue
        row.update(curve_return_percent=previous['curve_return_percent'],
                   curve_drawdown_percent=previous['curve_drawdown_percent'],curve_status='flat_carry',
                   curve_source_date=previous['curve_source_date'])


def project_daily(daily, initial_equity, *, real):
    """Derive metrics over full history before either adapter selects dates."""
    drawdowns = equity_drawdowns(daily, initial_equity)
    records = calendar_records(daily, sorted(daily.items()), real=real)
    rows = {}
    for record in records:
        day = record["date"]
        rows[day] = {
            **daily[day],
            "drawdown_percent": drawdowns[day],
            "daily_account_pnl": record["dailyAccountPnl"],
            "daily_settled_change": record["dailySettledPnl"],
            "unrealized_start": record["unrealizedStart"],
            "unrealized_change": record["unrealizedChange"],
        }
    if real:real_curve_continuity(rows)
    return rows, records
