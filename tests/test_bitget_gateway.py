from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import websocket
from vnpy.event import EventEngine
from vnpy.trader.constant import Direction, Exchange, Interval, Offset, OrderType, Product
from vnpy.trader.object import HistoryRequest, OrderRequest, PositionData, TickData

from ai_quant_factors.bitget import gateway as gateway_module
from ai_quant_factors.bitget.gateway import (
    BitgetGateway,
    BitgetPublicWebsocket,
    api_symbol,
    contract_from_instrument,
    depth_from_message,
    native_symbol,
    tick_from_message,
)


def test_symbol_round_trip():
    assert native_symbol("BTCUSDT") == "BITGET_USDT-FUTURES_BTCUSDT"
    assert api_symbol("BITGET_USDT-FUTURES_BTCUSDT") == "BTCUSDT"


def test_contract_mapping():
    contract = contract_from_instrument(
        {
            "symbol": "BTCUSDT",
            "priceMultiplier": "0.1",
            "minOrderQty": "0.001",
            "maxOrderQty": "100",
        },
        "BITGET",
    )
    assert contract.product == Product.SWAP
    assert contract.pricetick == 0.1
    assert contract.min_volume == 0.001
    assert contract.history_data is True
    assert contract.vt_symbol == "BITGET_USDT-FUTURES_BTCUSDT.GLOBAL"


def test_ticker_mapping():
    tick = tick_from_message(
        {
            "arg": {"topic": "ticker", "symbol": "BTCUSDT"},
            "ts": "1700000000000",
            "data": [{
                "lastPrice": "42000.1", "bid1Price": "42000.0",
                "ask1Price": "42000.2", "bid1Size": "1.2", "ask1Size": "0.8",
                "volume24h": "100", "turnover24h": "4200000",
                "openPrice24h": "41000", "highPrice24h": "43000",
                "lowPrice24h": "40000", "openInterest": "1234",
            }],
        },
        "BITGET",
    )
    assert tick.last_price == 42000.1
    assert tick.bid_price_1 == 42000
    assert tick.ask_price_1 == 42000.2
    assert tick.datetime == datetime.fromtimestamp(1700000000, timezone.utc)


def test_books5_mapping_preserves_all_five_levels():
    symbol, dt, asks, bids = depth_from_message({
        "arg": {"topic": "books5", "symbol": "BTCUSDT"},
        "data": [{
            "ts": "1700000000000",
            "a": [[str(101 + i), str(i + 1)] for i in range(5)],
            "b": [[str(100 - i), str(i + 6)] for i in range(5)],
        }],
    })
    assert symbol == "BTCUSDT"
    assert dt == datetime.fromtimestamp(1700000000, timezone.utc)
    assert asks == [(101, 1), (102, 2), (103, 3), (104, 4), (105, 5)]
    assert bids[-1] == (96, 10)


class FakePublicSocket:
    def __init__(self, receive):
        self.receive = receive
        self.sent = []
        self.closed = False

    def settimeout(self, timeout):
        pass

    def send(self, payload):
        self.sent.append(payload)

    def recv(self):
        return self.receive()

    def close(self):
        self.closed = True


@pytest.fixture
def public_ws_clock(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(gateway_module, "time", SimpleNamespace(
        monotonic=lambda: clock.now,
        time=lambda: 1_700_000_000 + clock.now,
        sleep=lambda _: None,
    ))
    return clock


def test_gateway_subscribes_and_routes_klines_on_its_public_socket(monkeypatch, public_ws_clock):
    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway.kline_intervals = ("1m", "4H")
    received = []
    gateway.kline_handler = received.append
    instrument = {"symbol": "BTCUSDT", "priceMultiplier": "0.1", "minOrderQty": "0.001"}
    monkeypatch.setattr(gateway.market, "get", lambda *args: [instrument])
    started = []
    monkeypatch.setattr(BitgetPublicWebsocket, "start", lambda client: started.append(client))
    gateway.connect({})
    client = gateway.ws_api
    assert started == [client]

    kline = {
        "arg": {"instType": "usdt-futures", "topic": "kline", "symbol": "BTCUSDT", "interval": "4H"},
        "data": [{"close": "42000"}],
    }

    def receive():
        client.active.clear()
        return json.dumps(kline)

    socket = FakePublicSocket(receive)
    monkeypatch.setattr(gateway_module.websocket, "create_connection", lambda *a, **kw: socket)
    try:
        client.active.set()
        client._run()

        assert client.connection_count == 1
        assert [json.loads(payload) for payload in socket.sent] == [{
            "op": "subscribe",
            "args": [
                {"instType": "usdt-futures", "topic": "ticker", "symbol": "BTCUSDT"},
                {"instType": "usdt-futures", "topic": "books5", "symbol": "BTCUSDT"},
                {"instType": "usdt-futures", "topic": "kline", "symbol": "BTCUSDT", "interval": "1m"},
                kline["arg"],
            ],
        }]
        assert received == [kline]
    finally:
        gateway.close()


@pytest.mark.parametrize("operation", ["subscribe", "unsubscribe"])
def test_public_ws_batches_mixed_topic_requests(operation):
    intervals = ["1m", "5m", "15m", "30m", "1H", "4H", "1D"]
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT"]
    client = BitgetPublicWebsocket(
        "wss://ws.bitget.com/v3/ws/public", lambda _: None, lambda _: None,
        kline_intervals=intervals,
    )
    socket = FakePublicSocket(lambda: None)
    client.ws = socket

    send = client._send_subscriptions if operation == "subscribe" else client._send_unsubscriptions
    assert send(symbols)

    frames = [json.loads(payload) for payload in socket.sent]
    assert [len(frame["args"]) for frame in frames] == [50, 4]
    assert all(frame["op"] == operation for frame in frames)
    args = [arg for frame in frames for arg in frame["args"]]
    assert all(arg["instType"] == "usdt-futures" for arg in args)
    channels = [("ticker", None), ("books5", None)]
    channels.extend(("kline", interval) for interval in intervals)
    assert {(arg["symbol"], arg["topic"], arg.get("interval")) for arg in args} == {
        (symbol, topic, interval) for symbol in symbols for topic, interval in channels
    }


@pytest.mark.parametrize(
    "ping_interval,silent_timeout,error_fragment,expects_ping",
    [(1, 30, "pong", True), (20, 3, "静默", False)],
    ids=["pong-timeout", "silent-timeout"],
)
def test_public_ws_reconnects_after_timeout(
    monkeypatch, public_ws_clock, ping_interval, silent_timeout, error_fragment, expects_ping
):
    client = BitgetPublicWebsocket(
        "wss://ws.bitget.com/v3/ws/public", lambda _: None, lambda _: None,
        ping_interval=ping_interval, pong_timeout=2, silent_timeout=silent_timeout,
    )
    client.subscribe("BTCUSDT")

    def timeout():
        public_ws_clock.now += 1
        if public_ws_clock.now > 110:
            client.active.clear()
        raise websocket.WebSocketTimeoutException()

    def stop_after_reconnect():
        client.active.clear()
        return "pong"

    first = FakePublicSocket(timeout)
    second = FakePublicSocket(stop_after_reconnect)
    sockets = iter((first, second))
    prior_errors = []

    def connect(*args, **kwargs):
        prior_errors.append(client.last_error)
        socket = next(sockets, None)
        if socket is None:
            client.active.clear()
            raise RuntimeError("Unexpected reconnect")
        return socket

    monkeypatch.setattr(gateway_module.websocket, "create_connection", connect)
    client.active.set()
    client._run()

    assert client.connection_count == 2
    assert error_fragment in prior_errors[1]
    assert ("ping" in first.sent) is expects_ping
    assert json.loads(first.sent[0]) == json.loads(second.sent[0])
    assert first.closed and second.closed


def test_public_ws_pong_clears_pending_ping(monkeypatch, public_ws_clock):
    client = BitgetPublicWebsocket(
        "wss://ws.bitget.com/v3/ws/public", lambda _: None, lambda _: None,
        ping_interval=1, pong_timeout=2,
    )
    responses = iter((None, "pong", "pong"))

    def receive():
        response = next(responses, None)
        public_ws_clock.now += 1
        if public_ws_clock.now >= 103:
            client.active.clear()
        if response is None:
            raise websocket.WebSocketTimeoutException()
        return response

    socket = FakePublicSocket(receive)
    def connect(*args, **kwargs):
        if client.connection_count:
            client.active.clear()
            raise RuntimeError("Unexpected reconnect")
        return socket

    monkeypatch.setattr(gateway_module.websocket, "create_connection", connect)
    client.subscribe("BTCUSDT")
    client.active.set()
    client._run()

    assert socket.sent.count("ping") == 2
    assert client.last_pong_at == 1_700_000_103
    assert client.connection_count == 1
    assert not client.last_error


def test_public_ws_unsubscribe_removes_symbol_and_sends_frame():
    client = BitgetPublicWebsocket("wss://ws.bitget.com/v3/ws/public", lambda _: None, lambda _: None)
    client.subscribe("BTCUSDT")
    client.subscribe("ETHUSDT")
    socket = FakePublicSocket(lambda: None)
    client.ws = socket
    client.connected.set()

    client.unsubscribe("ethusdt")
    client.unsubscribe("ETHUSDT")

    assert client.subscriptions == {"BTCUSDT"}
    assert [json.loads(payload) for payload in socket.sent] == [{
        "op": "unsubscribe",
        "args": [
            {"instType": "usdt-futures", "topic": topic, "symbol": "ETHUSDT"}
            for topic in ("ticker", "books5")
        ],
    }]


def test_public_ws_replays_subscription_after_live_send_fails(monkeypatch, public_ws_clock):
    client = BitgetPublicWebsocket("wss://ws.bitget.com/v3/ws/public", lambda _: None, lambda _: None)
    active_socket = FakePublicSocket(lambda: None)
    aborted = []

    def failed_send(_):
        raise OSError("socket closed during subscribe")

    active_socket.send = failed_send
    active_socket.abort = lambda: aborted.append(True)
    client.ws = active_socket
    client.connected.set()
    client.subscribe("ETHUSDT")
    assert aborted == [True]
    assert not client.connected.is_set()
    assert client.subscriptions == {"ETHUSDT"}

    def finish():
        client.active.clear()
        return "pong"

    replacement = FakePublicSocket(finish)
    monkeypatch.setattr(gateway_module.websocket, "create_connection", lambda *a, **kw: replacement)
    client.active.set()
    client._run()
    assert len(replacement.sent) == 1
    assert {arg["symbol"] for arg in json.loads(replacement.sent[0])["args"]} == {"ETHUSDT"}


def test_live_order_payload_one_way_and_hedge_modes():
    gateway = BitgetGateway(EventEngine(), "BITGET")
    request = OrderRequest(
        symbol=native_symbol("BTCUSDT"), exchange=Exchange.GLOBAL,
        direction=Direction.SHORT, type=OrderType.LIMIT,
        volume=0.001, price=71000, offset=Offset.CLOSE,
    )
    payload = gateway._order_payload(request, "vn-test")
    assert payload["side"] == "sell"
    assert payload["reduceOnly"] == "yes"
    assert payload["timeInForce"] == "gtc"

    gateway.hold_mode = "hedge_mode"
    payload = gateway._order_payload(request, "vn-test")
    assert payload["posSide"] == "long"
    assert "reduceOnly" not in payload
    gateway.close()


def test_live_order_rejects_misaligned_quantity_before_api_call():
    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway.instrument_specs["BTCUSDT"] = {
        "minOrderQty": "0.0001", "maxOrderQty": "100",
        "quantityMultiplier": "0.0001", "priceMultiplier": "0.1",
        "minOrderAmount": "5",
    }
    request = OrderRequest(
        symbol=native_symbol("BTCUSDT"), exchange=Exchange.GLOBAL,
        direction=Direction.LONG, type=OrderType.LIMIT,
        volume=0.00015, price=71000, offset=Offset.OPEN,
    )
    with pytest.raises(ValueError, match="整数倍"):
        gateway._order_payload(request, "vn-test")
    gateway.close()


def test_live_risk_requires_fresh_tick_and_enforces_notional(monkeypatch):
    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway.private_state_ready = True
    request = OrderRequest(
        symbol=native_symbol("BTCUSDT"), exchange=Exchange.GLOBAL,
        direction=Direction.LONG, type=OrderType.LIMIT,
        volume=0.001, price=71000, offset=Offset.OPEN,
    )
    with pytest.raises(RuntimeError, match="陈旧"):
        gateway._validate_live_risk(request)
    tick = TickData(
        gateway_name="BITGET", symbol=native_symbol("BTCUSDT"),
        exchange=Exchange.GLOBAL, datetime=datetime.now(timezone.utc),
        last_price=71000,
    )
    gateway.ticks[tick.symbol] = tick
    gateway.tick_received_at[tick.symbol] = time.monotonic()
    gateway._validate_live_risk(request)
    monkeypatch.setenv("BITGET_MAX_ORDER_NOTIONAL_USDT", "50")
    with pytest.raises(RuntimeError, match="单笔名义金额"):
        gateway._validate_live_risk(request)
    gateway.close()


def test_live_risk_always_allows_verified_reduction(monkeypatch):
    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway.private_state_ready = True
    gateway.recovery_only = True
    gateway.live_positions["BITGET.test"] = PositionData(
        gateway_name="BITGET", symbol=native_symbol("BTCUSDT"),
        exchange=Exchange.GLOBAL, direction=Direction.LONG,
        volume=0.01, frozen=0, price=50_000,
    )
    monkeypatch.setenv("BITGET_MAX_GROSS_EXPOSURE_USDT", "500")
    monkeypatch.setenv("BITGET_MAX_DAILY_ORDERS", "0")
    monkeypatch.setenv("BITGET_MAX_DAILY_TURNOVER_USDT", "0")
    close_request = OrderRequest(
        symbol=native_symbol("BTCUSDT"), exchange=Exchange.GLOBAL,
        direction=Direction.SHORT, type=OrderType.LIMIT,
        volume=0.001, price=50_000, offset=Offset.CLOSE,
    )
    gateway._validate_live_risk(close_request)

    over_close = OrderRequest(
        symbol=native_symbol("BTCUSDT"), exchange=Exchange.GLOBAL,
        direction=Direction.SHORT, type=OrderType.LIMIT,
        volume=0.011, price=50_000, offset=Offset.CLOSE,
    )
    with pytest.raises(RuntimeError, match="恢复模式"):
        gateway._validate_live_risk(over_close)
    gateway.close()


@pytest.mark.parametrize("side,pos_side,reduce_only,expected", [
    ("buy", "long", "no", Offset.OPEN),
    ("sell", "short", "no", Offset.OPEN),
    ("sell", "long", "no", Offset.CLOSE),
    ("buy", "short", "no", Offset.CLOSE),
])
def test_fill_mapping_preserves_hedge_open_close(side, pos_side, reduce_only, expected):
    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway.hold_mode = "hedge_mode"
    trade = gateway._trade_from_row({
        "symbol": "BTCUSDT", "clientOid": "c", "execId": "t",
        "side": side, "posSide": pos_side, "reduceOnly": reduce_only,
        "execPrice": "70000", "execQty": "0.001",
    })
    assert trade.offset == expected
    gateway.close()


def test_local_history_minute_and_hour(tmp_path):
    archive = tmp_path / "archive.sqlite"
    db = sqlite3.connect(archive)
    db.execute(
        """CREATE TABLE candles(
        timestamp_ms INTEGER PRIMARY KEY, open REAL, high REAL, low REAL,
        close REAL, base_volume REAL, quote_turnover REAL)"""
    )
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    start_ms = int(start.timestamp() * 1000)
    rows = [
        (start_ms + i * 60_000, 100 + i, 102 + i, 99 + i, 101 + i, 1, 100)
        for i in range(120)
    ]
    db.executemany("INSERT INTO candles VALUES (?,?,?,?,?,?,?)", rows)
    db.commit()
    db.close()

    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway.archive_path = archive
    gateway.history_source = "LOCAL"
    minute_bars = gateway.query_history(HistoryRequest(
        symbol=native_symbol("BTCUSDT"), exchange=Exchange.GLOBAL,
        start=start, end=start + timedelta(minutes=120), interval=Interval.MINUTE,
    ))
    hour_bars = gateway.query_history(HistoryRequest(
        symbol=native_symbol("BTCUSDT"), exchange=Exchange.GLOBAL,
        start=start, end=start + timedelta(hours=2), interval=Interval.HOUR,
    ))
    gateway.close()

    assert len(minute_bars) == 120
    assert len(hour_bars) == 2
    assert hour_bars[0].open_price == 100
    assert hour_bars[0].close_price == 160
    assert hour_bars[0].volume == 60
