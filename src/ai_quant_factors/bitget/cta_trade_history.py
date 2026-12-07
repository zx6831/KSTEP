"""Read-only attribution of durable PAPER fills to strategy opening/closing rows.

The account uses weighted entry cost. Reduce all live opening lots pro rata on a
close, so their profit adds up to that account's realized profit, rather than
silently introducing a different FIFO accounting rule.
"""
from dataclasses import dataclass, field
from datetime import datetime
import math


EPS = 1e-12  # Same flat-position tolerance as PaperMarginBook.


def symbol_name(value):
    return str(value).split('.')[0].removeprefix('BITGET_USDT-FUTURES_')


def finite(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


@dataclass
class TradeRow:
    identity: str
    time: str
    symbol: str
    mode: str
    side: str
    owner: str
    close: bool
    price: float | None
    quantity: float
    fee: float | None
    remaining: float = 0
    gross: float | None = 0
    realized: float | None = 0
    floating: float | None = 0
    allocated_fees: float = 0
    status: str = ''
    matched: list[str] = field(default_factory=list)

    @property
    def scope(self):
        return self.symbol, self.mode, self.side, self.owner


@dataclass
class StrategyHistory:
    rows: list[TradeRow]
    warnings: list[str]
    realized: float | None
    floating: float | None


def strategy_history(ledger, strategy, marks, *, positions=None):
    """Never modifies the ledger; missing attribution/cost/quotes stay unknown."""
    rows, warnings, pools, seen = [], [], {}, {}
    owner = 'CtaStrategy_' + strategy

    def warn(message):
        if message not in warnings:
            warnings.append(message)

    # Durable ledger order is chronological, including tie order for equal times.
    def stamp(fill):
        try:
            return datetime.fromisoformat(fill['time']).timestamp()
        except (ValueError, TypeError, KeyError):
            return 0

    for fill in sorted(ledger.get('fills', []), key=stamp):
        identity = str(fill.get('tradeid', ''))
        if not identity:
            warn('存在缺少成交编号的记录，未参与配对')
            continue
        if identity in seen:
            if seen[identity] != fill:
                warn('存在重复编号但内容冲突的成交，请核对账本')
            continue
        seen[identity] = fill
        side = fill.get('position_side')
        mode = fill.get('margin_mode')
        direction = str(fill.get('direction', '')).lower()
        buy = direction in {'多', 'long', 'buy'}
        if side not in {'long', 'short'} or mode not in {'crossed', 'isolated'} or direction not in {'多', '空', 'long', 'short', 'buy', 'sell'}:
            warn('旧成交缺少持仓方向或保证金范围，无法归属的记录未计入策略盈亏')
            continue
        price, qty, fee = (finite(fill.get(k)) for k in ('price', 'volume', 'fee'))
        if price is None or price <= 0 or qty is None or qty <= 0 or fee is None or fee < 0:
            warn('存在无效成交价格、数量或手续费，未参与配对')
            continue
        closing = buy != (side == 'long')
        symbol = symbol_name(fill.get('symbol', ''))
        fill_owner = str(fill.get('strategy_owner') or '')
        # A liquidation can have no owner in old records. Only a unique live
        # scope can provide its attribution; explicit MANUAL/other owners win.
        if closing and not fill_owner:
            candidates = [key for key, lots in pools.items()
                          if key[:3] == (symbol, mode, side) and sum(r.remaining for r in lots) > EPS]
            if len(candidates) == 1:
                fill_owner = candidates[0][3]
        row = TradeRow(identity, str(fill.get('time', '')), symbol, mode, side,
                       fill_owner, closing, price, qty, fee)
        rows.append(row)
        lots = pools.setdefault(row.scope, [])
        if not closing:
            row.remaining = qty
            row.status = '未平仓'
            lots.append(row)
            continue
        row.status = '平仓成交'
        available = sum(r.remaining for r in lots)
        gross = finite(fill.get('realized'))
        row.gross = gross
        expected = sum((price - r.price) * r.remaining for r in lots) * (1 if side == 'long' else -1)
        expected = expected * qty / available if available > EPS else None
        if available + EPS < qty or gross is None or expected is None or not math.isclose(expected, gross, abs_tol=1e-7, rel_tol=1e-7):
            row.realized = None
            row.status = '成本待核对'
            if fill_owner == owner:
                warn('平仓缺少完整开仓成本或与账本不一致；净盈亏显示待核对')
            for opening in lots:
                opening.realized = None
                opening.floating = None
                opening.status = '成本待核对'
            continue
        entry_fees = 0
        for opening in lots:
            if opening.remaining <= 0:
                continue
            matched_qty = opening.remaining * min(1, qty / available)
            exit_fee = fee * matched_qty / qty
            entry_fee = opening.fee * matched_qty / opening.quantity
            gain = (price - opening.price) * matched_qty * (1 if side == 'long' else -1)
            opening.remaining = max(0, opening.remaining - matched_qty)
            opening.gross += gain
            opening.allocated_fees += entry_fee + exit_fee
            if opening.realized is not None:
                opening.realized = opening.gross - opening.allocated_fees
            opening.status = '已平仓' if opening.remaining <= EPS else '部分已平'
            opening.matched.append(identity)
            row.matched.append(opening.identity)
            entry_fees += entry_fee
        if sum(opening.remaining for opening in lots) < EPS:
            for opening in lots:
                opening.remaining = 0
                opening.status = '已平仓'
        row.allocated_fees = entry_fees + fee
        row.realized = gross - row.allocated_fees

    selected = [row for row in rows if row.owner == owner]
    missing_position_history = False
    if positions is not None:
        actual = {}
        for p in positions:
            if p.get('owner') == owner:
                key = symbol_name(p.get('symbol', '')), p.get('mode'), p.get('side'), owner
                actual[key] = p
        keys = {r.scope for r in selected if not r.close} | set(actual)
        for key in keys:
            lots = [r for r in pools.get(key, []) if r.remaining > 0]
            qty = sum(r.remaining for r in lots)
            position = actual.get(key, {})
            expected_qty = finite(position.get('qty', 0))
            entry = sum(r.price * r.remaining for r in lots) / qty if qty > EPS else 0
            expected_entry = finite(position.get('entry', 0))
            consistent = expected_qty is not None and math.isclose(qty, expected_qty, abs_tol=EPS, rel_tol=1e-8)
            consistent = consistent and (qty <= EPS or (expected_entry is not None and math.isclose(entry, expected_entry, abs_tol=1e-7, rel_tol=1e-8)))
            if not consistent:
                missing_position_history = True
                warn('成交重建仓位与当前策略仓位不一致，剩余数量及浮盈待核对')
                for row in lots:
                    row.floating = None
                    row.status = '持仓待核对'
    for row in selected:
        if row.close or row.remaining <= 0:
            continue
        mark = finite(marks.get(row.symbol))
        if row.floating is not None:
            row.floating = (mark - row.price) * row.remaining * (1 if row.side == 'long' else -1) if mark and mark > 0 else None
        if row.floating is None:
            warn('行情缺失、陈旧或持仓待核对，浮动盈亏暂不估算')
    closes = [r.realized for r in selected if r.close]
    floating = [r.floating for r in selected if not r.close]
    return StrategyHistory(selected, warnings, None if None in closes else sum(closes),
                           None if None in floating or missing_position_history else sum(floating))


def real_strategy_history(fills, strategy, marks):
    """Pair confirmed REAL fills using weighted-cost pro-rata accounting.

    Real fill journals carry confirmed execution prices and quantities without
    per-fill exchange fees, so realized/floating PnL reflect price spread.
    Missing prices or incomplete opening history remain None (rendered as '—').
    """
    from datetime import timezone
    rows, warnings, pools = [], [], {}

    def stamp(pair):
        index, fill = pair
        raw = fill.get('confirmed_at')
        try:
            return float(raw), index
        except (ValueError, TypeError):
            return 0.0, index

    for _, fill in sorted(enumerate(fills or []), key=stamp):
        identity = str(fill.get('order_id') or fill.get('id') or '')
        at = fill.get('confirmed_at')
        try:
            iso_time = datetime.fromtimestamp(float(at), timezone.utc).isoformat()
        except (ValueError, TypeError, OSError):
            iso_time = str(at or '')
        symbol = symbol_name(fill.get('symbol', ''))
        mode = str(fill.get('mode') or '')
        side = str(fill.get('side') or '')
        closing = bool(fill.get('close'))
        price = finite(fill.get('price'))
        if price is not None and price <= 0:
            price = None
        qty = finite(fill.get('quantity')) or 0.0
        row = TradeRow(
            identity, iso_time, symbol, mode, side, strategy, closing,
            price, qty, None, remaining=0.0, gross=None, realized=None,
            floating=None, status='已确认成交',
        )
        rows.append(row)
        if qty <= EPS or side not in {'long', 'short'}:
            continue
        lots = pools.setdefault((symbol, mode, side), [])
        if not closing:
            row.remaining = qty
            row.gross = 0.0
            row.realized = 0.0
            row.status = '未平仓'
            lots.append(row)
            continue

        available = sum(r.remaining for r in lots)
        if available + EPS < qty:
            row.status = '已确认成交'
            continue
        row.status = '平仓成交'
        close_gross = 0.0 if price is not None else None
        for opening in lots:
            if opening.remaining <= EPS:
                continue
            matched_qty = opening.remaining * min(1.0, qty / available)
            opening.remaining = max(0.0, opening.remaining - matched_qty)
            opening.matched.append(identity)
            row.matched.append(opening.identity)
            opening.status = '已平仓' if opening.remaining <= EPS else '部分已平'
            if price is not None and opening.price is not None:
                gain = (price - opening.price) * matched_qty * (1 if side == 'long' else -1)
                if opening.gross is not None:
                    opening.gross += gain
                    opening.realized = opening.gross
                if close_gross is not None:
                    close_gross += gain
            else:
                close_gross = None
                opening.gross = None
                opening.realized = None
        if sum(opening.remaining for opening in lots) <= EPS:
            for opening in lots:
                opening.remaining = 0.0
                opening.status = '已平仓'
        row.gross = close_gross
        row.realized = close_gross

    for row in rows:
        if row.close or row.remaining <= EPS:
            continue
        mark = finite((marks or {}).get(row.symbol))
        if mark is not None and mark > 0 and row.price is not None:
            row.floating = (mark - row.price) * row.remaining * (1 if row.side == 'long' else -1)

    if rows:
        warnings.append('时间为账本确认时间；配对盈亏按成交价差估算（不含手续费与资金费）')
    else:
        warnings.append('暂无此策略已确认成交')

    closes = [r.realized for r in rows if r.close]
    open_floats = [r.floating for r in rows if not r.close and r.remaining > EPS]
    total_realized = None if (not closes or None in closes) else sum(closes)
    total_floating = (0.0 if not open_floats else (None if None in open_floats else sum(open_floats)))
    return StrategyHistory(rows, warnings, total_realized, total_floating)
