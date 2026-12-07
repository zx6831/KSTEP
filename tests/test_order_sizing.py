from decimal import Decimal
import pytest
from ai_quant_factors.bitget.order_sizing import percentage,fraction_quantity

@pytest.mark.parametrize('value',[True,None,'NaN','Infinity',-1,101])
def test_invalid_percentage(value):
    with pytest.raises(ValueError):percentage(value)

@pytest.mark.parametrize('maximum,value,step,result',[
    ('.009',35,'.001','.003'),('.004',100,'.001','.004'),('.009',0,'.001','0.000'),
    ('2',37.5,'.001','0.750'),('10',25,'1','2')])
def test_floor_to_step(maximum,value,step,result):
    assert Decimal(fraction_quantity(maximum,value,Decimal(step)))==Decimal(result)


def test_api_step_min_quantity_notional_and_market_maximum():
    from types import SimpleNamespace
    from ai_quant_factors.bitget.order_sizing import opening_limits,preview_quantity
    spec=dict(quantityMultiplier='.02',quantityPrecision='2',minOrderQty='.05',minOrderAmount='1',maxOrderQty='20',maxMarketOrderQty='3',priceMultiplier='.1')
    main=SimpleNamespace(get_gateway=lambda _:SimpleNamespace(instrument_specs={'BTCUSDT':spec}),get_contract=lambda _:None)
    limit=opening_limits(main,'BITGET_USDT-FUTURES_BTCUSDT',13)
    assert limit['known'] and Decimal(limit['minimum'])==Decimal('.08')
    assert opening_limits(main,'BITGET_USDT-FUTURES_BTCUSDT',13,True)['maximum']=='3'
    assert Decimal(preview_quantity(main,'BITGET_USDT-FUTURES_BTCUSDT','0',13))==Decimal('.08')
    assert Decimal(fraction_quantity('.5',10,Decimal('.02'),limit['minimum']))==0
    assert Decimal(fraction_quantity('.5',20,Decimal('.02'),limit['minimum']))==Decimal('.10')
    assert Decimal(fraction_quantity('100',100,Decimal('.02'),limit['minimum'],'3'))==3
    assert Decimal(opening_limits(main,'BITGET_USDT-FUTURES_BTCUSDT',5)['minimum'])==Decimal('.20')
    spec.pop('minOrderAmount')
    assert not opening_limits(main,'BITGET_USDT-FUTURES_BTCUSDT',13)['known']


def test_quantity_precision_zero_is_a_whole_unit_step():
    from types import SimpleNamespace
    from ai_quant_factors.bitget.order_sizing import quantity_step
    main=SimpleNamespace(get_gateway=lambda _:SimpleNamespace(instrument_specs={'BTCUSDT':{'quantityPrecision':'0'}}),get_contract=lambda _:None)
    assert quantity_step(main,'BITGET_USDT-FUTURES_BTCUSDT')==1
    from ai_quant_factors.bitget.order_sizing import spec_quantity_step
    assert spec_quantity_step(dict(quantityMultiplier='.003',quantityPrecision='2'))==Decimal('.03')
    assert spec_quantity_step(dict(quantityMultiplier='.002',quantityPrecision='2'))==Decimal('.01')


def test_actual_gateway_market_min_notional_maximum_and_stale_quote():
    import time
    from types import SimpleNamespace
    from vnpy.trader.object import OrderRequest
    from vnpy.trader.constant import Direction,Exchange,Offset,OrderType
    from ai_quant_factors.bitget.gateway import BitgetGateway
    g=BitgetGateway.__new__(BitgetGateway)
    g.instrument_specs={'BTCUSDT':dict(quantityMultiplier='.001',minOrderQty='.001',minOrderAmount='5',maxOrderQty='10',maxMarketOrderQty='.1')}
    native='BITGET_USDT-FUTURES_BTCUSDT';g.ticks={native:SimpleNamespace(ask_price_1=100,bid_price_1=99)};g.tick_received_at={native:time.monotonic()}
    req=OrderRequest(symbol=native,exchange=Exchange.GLOBAL,direction=Direction.LONG,offset=Offset.OPEN,type=OrderType.MARKET,volume=.04)
    with pytest.raises(ValueError,match='名义额'):g._validate_order_values('BTCUSDT',req)
    req.volume=.05;g._validate_order_values('BTCUSDT',req)
    req.volume=.2
    with pytest.raises(ValueError,match='最大值'):g._validate_order_values('BTCUSDT',req)
    req.volume=.05;g.tick_received_at[native]-=11
    with pytest.raises(ValueError,match='新鲜盘口'):g._validate_order_values('BTCUSDT',req)
    req.offset=Offset.CLOSE;req.volume=.001;g._validate_order_values('BTCUSDT',req)


@pytest.mark.parametrize('available,value,percent,exact,expected',[
    ('.0001',100,True,True,'.0001'),('.0001','.0001',False,True,'.0001'),
    ('.0015',100,True,True,'.0015'),('.0035',50,True,True,'.001'),
    ('.0001',50,True,True,'0'),('.0001',0,True,True,'0'),
    ('.0001',100,True,False,'0'),('.0035',100,True,False,'.003')])
def test_close_quantity_preserves_only_verified_paper_full_remainder(available,value,percent,exact,expected):
    from ai_quant_factors.bitget.order_sizing import close_quantity
    result=close_quantity(available,value,Decimal('.001'),percent=percent,exact_full=exact)
    assert Decimal(result)==Decimal(expected)


@pytest.mark.parametrize('available,value,percent,exact',[
    ('.0015','.0005',False,True),('.0001','.0002',False,True),
    ('.0001','.0001',False,False),('0',100,True,True),
    ('.0001',101,True,True),('.0001',True,True,True),
    ('.0001','NaN',False,True),('.0001','0',False,True)])
def test_close_quantity_rejects_overclose_invalid_or_partial_off_grid(available,value,percent,exact):
    from ai_quant_factors.bitget.order_sizing import close_quantity
    with pytest.raises((ValueError,RuntimeError)):
        close_quantity(available,value,Decimal('.001'),percent=percent,exact_full=exact)
