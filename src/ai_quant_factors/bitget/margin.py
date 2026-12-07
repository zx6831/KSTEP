"""Exchange margin scopes, independent of native vn.py position aggregation."""
from dataclasses import dataclass
from math import isfinite
from vnpy.trader.object import PositionData
from .real_accounting import position_return, realized_net, trading_fee

EVENT_MARGIN_SNAPSHOT = "eBitgetMarginSnapshot"


def optional_number(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if isfinite(number) else None
    except (TypeError, ValueError):
        return None


def required_number(row, field):
    value = optional_number(row.get(field))
    if value is None:
        raise ValueError(f"持仓字段 {field} 缺失或无效")
    return value


@dataclass
class MarginPosition(PositionData):
    environment: str = "REAL"
    category: str = "USDT-FUTURES"
    margin_coin: str = "USDT"
    margin_mode: str = "unknown"
    hold_mode: str = "unknown"
    leverage: float | None = None
    margin_balance: float | None = None
    maintenance_margin_rate: float | None = None
    liquidation_price: float | None = None
    mark_price: float | None = None
    available_volume: float | None = None
    profit_rate: float | None = None
    profit_rate_raw: str | None = None
    margin_coin_index_price: float | None = None
    updated_ms: int | None = None
    unrealized_pnl_raw: str | None = None
    unrealized_pnl_available: bool = False
    realized_pnl: float | None = None
    realized_pnl_raw: str | None = None
    funding_fee: float | None = None
    funding_fee_raw: str | None = None
    open_fee: float | None = None
    open_fee_raw: str | None = None
    close_fee: float | None = None
    close_fee_raw: str | None = None
    created_ms: float | None = None
    read_fields: dict | None = None

    def __post_init__(self):
        super().__post_init__()
        # A leverage edit updates this row; it never creates another identity.
        self.vt_positionid = ".".join((self.gateway_name, self.environment, self.category,
                                      self.vt_symbol, self.margin_coin, self.margin_mode,
                                      self.direction.name))

    @property
    def trading_fee(self):
        opening = self.open_fee_raw if self.open_fee_raw is not None else self.open_fee
        closing = self.close_fee_raw if self.close_fee_raw is not None else self.close_fee
        return trading_fee(opening, closing)

    @property
    def realized_net_pnl(self):
        gross = self.realized_pnl_raw if self.realized_pnl_raw is not None else self.realized_pnl
        funding = self.funding_fee_raw if self.funding_fee_raw is not None else self.funding_fee
        return realized_net(gross, self.trading_fee, funding)

    @property
    def return_percent(self):
        pnl = self.unrealized_pnl_raw if self.unrealized_pnl_raw is not None else (
            self.pnl if self.unrealized_pnl_available else None)
        rate = self.profit_rate_raw if self.profit_rate_raw is not None else self.profit_rate
        return position_return(pnl, self.price, self.volume, self.leverage,
                               self.margin_coin_index_price, rate)[0]


def aggregate_native_positions(positions):
    """Native converters only understand symbol+side. Never feed partial scopes."""
    totals = {}
    for position in positions:
        key = (position.gateway_name, position.symbol, position.exchange, position.direction)
        if key not in totals:
            totals[key] = PositionData(gateway_name=position.gateway_name, symbol=position.symbol,
                                      exchange=position.exchange, direction=position.direction)
            totals[key].extra = {"margin_aggregate": True}
        total = totals[key]
        quantity = total.volume + position.volume
        total.price = ((total.price * abs(total.volume) + position.price * abs(position.volume))
                       / (abs(total.volume) + abs(position.volume))) if (abs(total.volume) + abs(position.volume)) else 0
        total.volume = quantity
        total.frozen += position.frozen
        total.pnl += position.pnl
    return {item.vt_positionid: item for item in totals.values()}


@dataclass(frozen=True)
class MarginSnapshot:
    gateway_name: str
    environment: str
    account: object
    settings: dict
    positions: tuple
    account_at: float
    positions_at: float
    settings_at: float
    errors: dict
