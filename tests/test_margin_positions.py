from dataclasses import replace
from decimal import Decimal
import pytest
from vnpy.trader.object import OrderRequest
from vnpy.trader.constant import Direction, Exchange, Offset, OrderType
from vnpy.event import EventEngine
from ai_quant_factors.bitget.gateway import BitgetGateway
from ai_quant_factors.bitget.private import parse_actual_account


def row(mode='crossed', side='long', leverage='3', **values):
    result = dict(category='USDT-FUTURES', symbol='BTCUSDT', marginCoin='USDT',
                  holdMode='hedge_mode', posSide=side, marginMode=mode,
                  total='0.01', available='0.008', frozen='0.002', avgPrice='70000',
                  leverage=leverage, positionBalance='140', unrealisedPnl='2',
                  liquidationPrice='52000', mmr='0.005', markPrice='70200',
                  profitRate='0.0142857', updatedTime='1794670407426')
    result.update(values)
    return result


def test_cross_and_isolated_same_side_do_not_overwrite():
    gateway = BitgetGateway(EventEngine(), 'BITGET')
    gateway.on_position = lambda position: None
    gateway._publish_position_snapshot([row(), row('isolated', leverage='10')])
    assert len(gateway.live_positions) == 2
    gateway.close()


def test_exchange_margin_fields_survive_native_position_conversion():
    gateway = BitgetGateway(EventEngine(), 'BITGET')
    position = gateway._position_from_row(row('isolated', leverage='10', curRealisedPnl='1.5',
                                                totalFunding='-0.01', openFeeTotal='-0.02', closeFeeTotal='0'))
    assert getattr(position, 'leverage', None) == 10
    assert getattr(position, 'maintenance_margin_rate', None) == .005
    assert getattr(position, 'margin_mode', None) == 'isolated'
    assert (position.realized_pnl, position.funding_fee, position.open_fee, position.close_fee) == (1.5, -.01, -.02, 0.)
    assert position.realized_net_pnl == Decimal('1.47')
    assert position.trading_fee == Decimal('-0.02')
    assert position.return_percent == Decimal('1.4285700')
    gateway.close()


def test_profit_rate_fallback_uses_official_initial_margin_inputs_only():
    gateway = BitgetGateway(EventEngine(), 'BITGET')
    position = gateway._position_from_row(row(profitRate='', marginCoinIndexPrice='1', positionBalance='140'))
    assert float(position.return_percent) == pytest.approx(2 / (70000 * .01 / 3) * 100)
    missing_index = gateway._position_from_row(row(profitRate='', marginCoinIndexPrice=''))
    assert missing_index.return_percent is None
    gateway.close()


def test_account_mmr_remains_an_amount_not_a_position_rate():
    snapshot = parse_actual_account(dict(accountEquity='1000', effEquity='900',
                                        mmr='12', imr='100', mgnRatio='0.12',
                                        positionMgnRatio='0.013', leverage='1.4'))
    assert getattr(snapshot, 'maintenance_margin', None) == 12
    assert getattr(snapshot, 'margin_ratio', None) == .12


def test_native_compatibility_events_sum_scopes_and_update_when_one_closes():
    gateway = BitgetGateway(EventEngine(), 'BITGET')
    events = []
    gateway.on_position = events.append
    gateway._publish_position_snapshot([row(), row('isolated', leverage='10')])
    assert len(events) == 1 and events[-1].volume == .02
    assert events[-1].frozen == .004 and events[-1].pnl == 4
    gateway._publish_position_snapshot([row('isolated', leverage='5')])
    assert len(gateway.live_positions) == 1
    assert events[-1].volume == .01
    key = next(iter(gateway.live_positions))
    gateway._publish_position_snapshot([row('isolated', leverage='7')])
    assert next(iter(gateway.live_positions)) == key
    gateway._publish_position_snapshot([])
    assert events[-1].volume == 0 and events[-1].pnl == 0
    gateway.close()


@pytest.mark.parametrize('bad', [dict(total='bad'), dict(marginMode='other'), dict(frozen='1'), dict(avgPrice='nan')])
def test_bad_snapshot_is_atomic_and_preserves_previous_scopes(bad):
    gateway = BitgetGateway(EventEngine(), 'BITGET')
    gateway.on_position = lambda _: None
    gateway._publish_position_snapshot([row()])
    previous = gateway.live_positions
    invalid = row('isolated')
    invalid.update(bad)
    with pytest.raises(ValueError):
        gateway._publish_position_snapshot([row(), invalid])
    assert gateway.live_positions is previous
    gateway.close()


def test_duplicate_identity_is_rejected_instead_of_last_row_wins():
    gateway = BitgetGateway(EventEngine(), 'BITGET')
    with pytest.raises(ValueError, match='重复'):
        gateway._publish_position_snapshot([row(), row(leverage='10')])
    assert not gateway.live_positions
    gateway.close()


def request(volume=.005):
    return OrderRequest(symbol='BITGET_USDT-FUTURES_BTCUSDT', exchange=Exchange.GLOBAL,
                        direction=Direction.SHORT, type=OrderType.LIMIT,
                        volume=volume, price=70000, offset=Offset.CLOSE)


def test_reduction_and_payload_use_only_selected_margin_scope():
    gateway = BitgetGateway(EventEngine(), 'BITGET')
    gateway.on_position = lambda _: None
    gateway._publish_position_snapshot([row(), row('isolated', leverage='10')])
    req = request()
    with pytest.raises(ValueError, match='明确'):
        gateway._is_verified_reduction(req)
    req.margin_mode = 'isolated'
    assert gateway._is_verified_reduction(req)
    assert gateway._order_payload(req, 'test')['marginMode'] == 'isolated'
    req.volume = .012  # Smaller than both positions combined, exceeds this scope.
    assert not gateway._is_verified_reduction(req)
    gateway.private_state_ready = True
    with pytest.raises(RuntimeError, match='可平数量不足'):
        gateway._validate_live_risk(req)
    gateway.close()


def test_optional_absent_metrics_are_unknown_and_zero_liquidation_is_preserved():
    gateway = BitgetGateway(EventEngine(), 'BITGET')
    item = row()
    item.update(leverage='', mmr=None, liquidationPrice='0', markPrice='nan')
    position = gateway._position_from_row(item)
    assert position.leverage is None and position.maintenance_margin_rate is None
    assert position.mark_price is None and position.liquidation_price == 0
    gateway.close()


def test_invalid_initial_position_snapshot_cannot_enable_route_or_publish_account(monkeypatch):
    from types import SimpleNamespace
    from ai_quant_factors.bitget.private import BitgetPrivateClient
    invalid = row()
    invalid['avgPrice'] = 'nan'
    closed=[]
    client = SimpleNamespace(
        get_account_info=lambda: {'permissions':['uta_trade'],'permType':'read-and-write'},
        get_account_settings=lambda: {'holdMode':'hedge_mode'},
        get_unfilled_orders=lambda *_: {'list':[]},
        get_positions=lambda *_: {'list':[invalid]},
        close=lambda:closed.append(True),
    )
    monkeypatch.setattr(BitgetPrivateClient,'from_env',classmethod(lambda cls, demo=False:client))
    gateway=BitgetGateway(EventEngine(),'BITGET')
    published=[]
    gateway.on_account=published.append
    with pytest.raises(ValueError,match='avgPrice'):
        gateway.enable_live_trading()
    assert not gateway.live_trading_enabled and not gateway.private_state_ready
    assert gateway.hold_mode=='one_way_mode' and gateway.private_client is None
    assert not published and closed==[True]
    gateway.close()
