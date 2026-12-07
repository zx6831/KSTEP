from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest
import requests
from vnpy.event import EventEngine
from vnpy.trader.constant import Direction, Exchange, Offset, OrderType, Status
from vnpy.trader.object import OrderRequest

from ai_quant_factors.bitget.gateway import BitgetGateway, native_symbol
from ai_quant_factors.bitget.private import BitgetPrivateClient, OrderOutcomeUnknown


class FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return {"code": "00000", "msg": "success", "data": self._data}


class FakeSession:
    def __init__(self, data):
        self.data = data
        self.calls = []
        self.headers = {}

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return FakeResponse(self.data)

    def close(self):
        return None


def test_signed_post_uses_exact_body_bytes(monkeypatch):
    monkeypatch.setattr("ai_quant_factors.bitget.private.time.time", lambda: 1700000000)
    client = BitgetPrivateClient("key", "secret", "pass")
    fake = FakeSession({"orderId": "o1", "clientOid": "c1"})
    client.session = fake
    payload = {"category": "USDT-FUTURES", "symbol": "BTCUSDT", "qty": "0.001"}
    result = client.place_order(payload)

    method, url, kwargs = fake.calls[0]
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    expected = base64.b64encode(
        hmac.new(
            b"secret",
            ("1700000000000POST/api/v3/trade/place-order" + body).encode(),
            hashlib.sha256,
        ).digest()
    ).decode("ascii")
    assert method == "POST"
    assert url.endswith("/api/v3/trade/place-order")
    assert kwargs["data"] == body.encode("utf-8")
    assert kwargs["headers"]["ACCESS-SIGN"] == expected
    assert result["orderId"] == "o1"


def test_demo_client_uses_paper_trading_header():
    client = BitgetPrivateClient("key", "secret", "pass", demo=True)
    assert client.session.headers["paptrading"] == "1"
    client.close()


def test_post_timeout_is_unknown_not_rejected():
    client = BitgetPrivateClient("key", "secret", "pass")

    class TimeoutSession:
        headers = {}

        def request(self, *args, **kwargs):
            raise requests.ReadTimeout("response lost")

        def close(self):
            pass

    client.session = TimeoutSession()
    with pytest.raises(OrderOutcomeUnknown):
        client.place_order({"clientOid": "same-id"})


@pytest.mark.parametrize("failure", ["http-500", "invalid-json"])
def test_post_ambiguous_response_is_unknown(failure):
    client = BitgetPrivateClient("key", "secret", "pass")

    class AmbiguousResponse:
        status_code = 500 if failure == "http-500" else 200

        def raise_for_status(self):
            if self.status_code == 500:
                error = requests.HTTPError("server error")
                error.response = self
                raise error

        def json(self):
            raise ValueError("invalid response body")

    class AmbiguousSession:
        headers = {}

        def request(self, *args, **kwargs):
            return AmbiguousResponse()

        def close(self):
            pass

    client.session = AmbiguousSession()
    with pytest.raises(OrderOutcomeUnknown, match="结果未知"):
        client.place_order({"clientOid": "same-id"})


def test_enable_live_with_existing_position_enters_recovery_only(monkeypatch):
    class RecoveryClient:
        def get_account_info(self):
            return {"permissions": ["uta_trade"], "permType": "read-and-write"}

        def get_account_settings(self):
            return {"holdMode": "hedge_mode"}

        def get_unfilled_orders(self, *args, **kwargs):
            return {"list": []}

        def get_positions(self, *args, **kwargs):
            return {"list": [{
                "symbol": "BTCUSDT", "posSide": "long", "total": "0.002",
                "frozen": "0", "avgPrice": "70000", "unrealisedPnl": "1",
            }]}

        def get_account_assets(self):
            return {"accountEquity": "1000", "effEquity": "1000"}

        def get_fills(self, *args, **kwargs):
            return {"list": []}

        def close(self):
            pass

    client = RecoveryClient()
    monkeypatch.setattr(
        BitgetPrivateClient, "from_env", classmethod(lambda cls, demo=False: client)
    )
    monkeypatch.setattr("ai_quant_factors.bitget.gateway.threading.Thread.start", lambda self: None)
    gateway = BitgetGateway(EventEngine(), "BITGET")
    accounts = []
    gateway.on_account = accounts.append
    gateway.enable_live_trading()

    assert gateway.live_trading_enabled
    assert gateway.private_state_ready
    assert gateway.recovery_only
    assert [account.balance for account in accounts] == [1000]
    assert next(iter(gateway.live_positions.values())).volume == 0.002
    gateway.live_trading_enabled = False
    gateway.private_client = None
    gateway.close()


def test_gateway_live_order_ack_is_followed_by_terminal_query():
    class FakeClient:
        def place_order(self, payload):
            assert payload["clientOid"] == "client-1"
            return {"orderId": "exchange-1", "clientOid": "client-1"}

        def get_order_info(self, **kwargs):
            return {
                "orderId": "exchange-1", "clientOid": "client-1",
                "symbol": "BTCUSDT", "side": "buy", "orderType": "limit",
                "price": "71000", "qty": "0.001", "cumExecQty": "0.001",
                "orderStatus": "filled", "reduceOnly": "no",
                "updatedTime": "1700000000000",
            }

    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway.private_client = FakeClient()
    gateway.live_trading_enabled = True
    observed = []
    gateway.on_order = observed.append
    request = OrderRequest(
        symbol=native_symbol("BTCUSDT"), exchange=Exchange.GLOBAL,
        direction=Direction.LONG, type=OrderType.LIMIT,
        volume=0.001, price=71000, offset=Offset.OPEN,
    )
    order = request.create_order_data("client-1", "BITGET")
    gateway._place_order(request, order)

    assert gateway.exchange_orderids["client-1"] == "exchange-1"
    assert [item.status for item in observed] == [Status.NOTTRADED, Status.ALLTRADED]
    gateway.live_trading_enabled = False
    gateway.private_client = None
    gateway.close()


def test_position_snapshot_emits_zero_when_exchange_row_disappears():
    gateway = BitgetGateway(EventEngine(), "BITGET")
    observed = []
    gateway.on_position = observed.append
    row = {
        "symbol": "BTCUSDT", "posSide": "long", "total": "0.002",
        "avgPrice": "70000", "unrealisedPnl": "12.5",
    }

    gateway._publish_position_snapshot([row])
    gateway._publish_position_snapshot([])

    assert [item.volume for item in observed] == [0.002, 0]
    assert observed[-1].pnl == 0
    gateway.close()


def test_open_order_snapshot_queries_terminal_state_for_missing_order():
    class FakeClient:
        def get_order_info(self, **kwargs):
            assert kwargs["client_oid"] == "client-2"
            return {
                "orderId": "exchange-2", "clientOid": "client-2",
                "symbol": "BTCUSDT", "side": "sell", "orderType": "limit",
                "price": "72000", "qty": "0.001", "cumExecQty": "0",
                "orderStatus": "cancelled", "reduceOnly": "no",
                "updatedTime": "1700000000000",
            }

    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway.private_client = FakeClient()
    observed = []
    gateway.on_order = observed.append
    row = {
        "orderId": "exchange-2", "clientOid": "client-2",
        "symbol": "BTCUSDT", "side": "sell", "orderType": "limit",
        "price": "72000", "qty": "0.001", "cumExecQty": "0",
        "orderStatus": "live", "reduceOnly": "no",
        "updatedTime": "1700000000000",
    }

    gateway._publish_open_order_snapshot([row])
    gateway._publish_open_order_snapshot([])

    assert [item.status for item in observed] == [Status.NOTTRADED, Status.CANCELLED]
    assert not gateway.live_open_orders
    gateway.private_client = None
    gateway.close()


@pytest.mark.parametrize("null_list", ["positions", "orders", "fills", None])
def test_enable_zero_balance_account_accepts_empty_exchange_lists(monkeypatch, null_list):
    """Exercise the real route switch with zero equity and success/list:null responses."""
    class EmptyAccountClient:
        def get_account_info(self):
            return {"permissions": ["uta_trade"], "permType": "read-and-write"}
        def get_account_settings(self):
            return {"holdMode": "one_way_mode"}
        def get_account_assets(self):
            return {"accountEquity": "0", "effEquity": "0", "unrealisedPnl": "0"}
        def get_positions(self, *args, **kwargs):
            return {"list": None if null_list == "positions" else []}
        def get_unfilled_orders(self, *args, **kwargs):
            return {"list": None if null_list == "orders" else []}
        def get_fills(self, *args, **kwargs):
            return {"list": None if null_list == "fills" else []}
        def close(self):
            pass
    client = EmptyAccountClient()
    monkeypatch.setattr(BitgetPrivateClient, "from_env", classmethod(lambda cls, demo=False: client))
    monkeypatch.setattr("ai_quant_factors.bitget.gateway.threading.Thread.start", lambda self: None)
    gateway = BitgetGateway(EventEngine(), "BITGET")
    accounts = []
    gateway.on_account = accounts.append
    try:
        gateway.enable_live_trading()
        assert gateway.live_trading_enabled
        assert gateway.private_state_ready
        assert not gateway.recovery_only
        assert gateway.latest_account_equity == 0
        assert accounts[-1].balance == 0
        assert gateway.seen_fills == set()
        gateway.disable_live_trading()
        assert not gateway.live_trading_enabled
    finally:
        gateway.live_trading_enabled = False
        gateway.private_client = None
        gateway.close()


@pytest.mark.parametrize("payload", [None, {}, [], {"list": {}}, {"list": ""}, {"list": [None]}])
def test_malformed_private_collection_is_not_treated_as_empty(payload):
    from ai_quant_factors.bitget.private import private_list_rows
    with pytest.raises(RuntimeError, match="list"):
        private_list_rows(payload, "positions")


def test_private_sync_accepts_null_collections_and_clears_closed_positions(monkeypatch):
    from types import SimpleNamespace
    gateway = BitgetGateway(EventEngine(), "BITGET")
    gateway._publish_position_snapshot([{
        "symbol": "BTCUSDT", "posSide": "long", "total": "0.002",
        "avgPrice": "70000", "unrealisedPnl": "12.5",
    }])
    gateway.private_client = SimpleNamespace(
        get_account_assets=lambda: {"accountEquity": "0", "effEquity": "0"},
        get_account_settings=lambda: {"holdMode": "one_way_mode"},
        get_positions=lambda *args, **kwargs: {"list": None},
        get_unfilled_orders=lambda *args, **kwargs: {"list": None},
        get_fills=lambda *args, **kwargs: {"list": None},
    )
    gateway.live_trading_enabled = True
    gateway.live_generation = 1
    logs, positions, accounts, trades = [], [], [], []
    gateway.write_log = logs.append
    gateway.on_position = positions.append
    gateway.on_account = accounts.append
    gateway.on_trade = trades.append
    monkeypatch.setattr("ai_quant_factors.bitget.gateway.time.sleep",
                        lambda seconds: setattr(gateway, "live_trading_enabled", False))
    try:
        gateway._sync_private_state(1)
        assert logs == []
        assert positions[-1].volume == 0
        assert positions[-1].pnl == 0
        assert gateway.live_positions == {}
        assert gateway.live_open_orders == {}
        assert accounts[-1].balance == 0
        assert trades == []
    finally:
        gateway.private_client = None
        gateway.close()
