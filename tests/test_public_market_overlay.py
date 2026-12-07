"""Tests for PublicMarketFeed & PublicMarketOverlay (Option 1: live public multi-symbol without local archives)."""
from __future__ import annotations

import json
import time
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from ai_quant_factors.bitget.paper_accounts import SHARED_MARKET_FIELDS, project_account
from ai_quant_factors.bitget.realtime_chart import API_PERIODS, RealtimeCandles, period_start
from ai_quant_factors.bitget.server import public_market
from ai_quant_factors.bitget.server.paper_accounts import AccountHub, AccountRegistry
from ai_quant_factors.bitget.server.public_market import (
    MAX_CACHED_SYMBOLS,
    PRIORITY_SYMBOLS,
    PublicMarketFeed,
    PublicMarketOverlay,
    PublicMarketWebsocket,
    parse_v3_ticker,
)
from ai_quant_factors.bitget.server.readonly_bridge import ReadOnlyBridge
from ai_quant_factors.bitget.server.stream import install_stream
from ai_quant_factors.bitget.stream_protocol import apply


class FakeBitgetPublicMarket:
    def __init__(self):
        self.calls = []

    def get(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        if path == "/api/v3/market/instruments":
            return [
                {
                    "symbol": "BTCUSDT",
                    "category": "USDT-FUTURES",
                    "status": "online",
                    "type": "perpetual",
                    "pricePrecision": "1",
                    "quantityPrecision": "4",
                    "priceMultiplier": "0.1",
                    "quantityMultiplier": "0.0001",
                    "minOrderQty": "0.0001",
                    "maxOrderQty": "100",
                    "minOrderAmount": "5",
                },
                {
                    "symbol": "ETHUSDT",
                    "category": "USDT-FUTURES",
                    "status": "online",
                    "type": "perpetual",
                    "pricePrecision": "2",
                    "quantityPrecision": "2",
                    "priceMultiplier": "0.01",
                    "quantityMultiplier": "0.01",
                    "minOrderQty": "0.01",
                    "maxOrderQty": "9900",
                    "minOrderAmount": "5",
                },
                {
                    "symbol": "SOLUSDT",
                    "category": "USDT-FUTURES",
                    "status": "online",
                    "type": "perpetual",
                    "pricePrecision": "3",
                    "quantityPrecision": "1",
                    "priceMultiplier": "0.001",
                    "quantityMultiplier": "0.1",
                    "minOrderQty": "0.1",
                    "maxOrderQty": "50000",
                    "minOrderAmount": "5",
                },
                {
                    "symbol": "DELISTUSDT",
                    "category": "USDT-FUTURES",
                    "status": "offline",
                    "type": "perpetual",
                },
            ]
        if path == "/api/v3/market/tickers":
            return [
                {
                    "symbol": "BTCUSDT",
                    "lastPrice": "70500.5",
                    "openPrice24h": "70000.0",
                    "highPrice24h": "71000.0",
                    "lowPrice24h": "69500.0",
                    "price24hPcnt": "0.00715",
                    "volume24h": "50000",
                    "turnover24h": "3500000000",
                    "markPrice": "70501.0",
                    "fundingRate": "0.0001",
                    "ask1Price": "70500.6",
                    "bid1Price": "70500.4",
                },
                {
                    "symbol": "ETHUSDT",
                    "lastPrice": "3250.25",
                    "openPrice24h": "3100.00",
                    "highPrice24h": "3280.00",
                    "lowPrice24h": "3080.00",
                    "price24hPcnt": "0.04847",
                    "volume24h": "400000",
                    "turnover24h": "1300000000",
                    "markPrice": "3250.30",
                    "fundingRate": "-0.00008",
                    "ask1Price": "3250.30",
                    "bid1Price": "3250.20",
                },
                {
                    "symbol": "SOLUSDT",
                    "lastPrice": "182.5",
                    "openPrice24h": "175.0",
                    "highPrice24h": "185.0",
                    "lowPrice24h": "172.0",
                    "price24hPcnt": "0.04286",
                    "volume24h": "1500000",
                    "turnover24h": "270000000",
                    "markPrice": "182.52",
                    "fundingRate": "0.00005",
                },
            ]
        if path == "/api/v3/market/orderbook":
            return {
                "a": [[3250.30, 12.5], [3250.40, 8.0]],
                "b": [[3250.20, 15.0], [3250.10, 6.2]],
                "ts": str(int(time.time() * 1000)),
            }
        if path == "/api/v3/market/candles":
            step_ms = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1H": 3_600_000, "4H": 14_400_000, "1D": 86_400_000}[params["interval"]]
            base = 1767225600000  # 2026-01-01T00:00:00Z (aligned to all intervals except 1D UTC+8)
            if params["interval"] == "1D":
                base = 1767196800000  # UTC+8 midnight aligned
            return [
                [str(base + i * step_ms), "3200", "3260", "3190", str(3210 + i), "100.5", "321600"]
                for i in range(5)
            ]
        raise AssertionError(f"Unexpected path: {path}")

    def close(self):
        pass


def _legacy_btc_snapshot(market_source="BITGET_PUBLIC"):
    return {
        "protocol_version": 1,
        "server_id": "srv1",
        "engine_epoch": "ep1",
        "snapshot_seq": 10,
        "generated_at": time.time(),
        "environment": "PAPER",
        "account_id": "SIM",
        "runtime_state": "READY",
        "market_source": market_source,
        "market_fresh": True,
        "symbol": "BTCUSDT",
        "ticker": {"last": 70500.0, "open": 70000.0, "high": 71000.0, "low": 69500.0, "volume": 50000.0, "turnover": 3500000000.0},
        "asks": [{"price": 70500.5, "qty": 1.0}],
        "bids": [{"price": 70499.5, "qty": 1.0}],
        "charts": {"15m": [{"time": 1767225600.0, "open": 70000, "high": 70500, "low": 69900, "close": 70400, "volume": 10}]},
        "bars": [{"time": 1767225600.0, "open": 70000, "high": 70500, "low": 69900, "close": 70400, "volume": 10}],
        "mini": [70000, 70400],
        "form": {"mode": "crossed", "operation": "open", "type": "limit", "price": "70500", "quantity": "", "quantityStep": "0.0001", "enabled": True},
        "positions": [],
        "instrument_specs": {"BTCUSDT": {"symbol": "BTCUSDT", "priceMultiplier": "0.1", "quantityMultiplier": "0.0001"}},
    }


def test_account_hub_stream_publishes_live_catalog_and_independent_symbol_updates(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCAL_RESEARCH_OFFLINE", raising=False)
    monkeypatch.setenv("KSTEP_PUBLIC_MARKET_OVERLAY", "1")
    market = FakeBitgetPublicMarket()
    feed = PublicMarketFeed(market_factory=lambda: market, enable_ws=False)
    # Pull stable REST fixtures once. Deliver subsequent market events synchronously.
    feed._started = True
    feed._poll_instruments(market)
    feed._poll_tickers(market)
    feed._fetching_all.add("ETHUSDT")
    registry = AccountRegistry(tmp_path)
    registry.create("Second paper account", 100, "create-two")
    states = {aid: dict(_legacy_btc_snapshot(), account={"equity": equity})
              for aid, equity in (("SIM", 125), ("SIM_2", 100))}
    core_calls = []

    def upstream(aid, method, path, body=None):
        core_calls.append((aid, method, path))
        assert (method, path) == ("GET", "/v1/snapshot")
        return deepcopy(states[aid])

    def reader(aid):
        market_overlay = PublicMarketOverlay(lambda *args: upstream(aid, *args), feed,
                                             include_default_catalog=False)
        root = registry.account_root(aid)
        root.mkdir(parents=True, exist_ok=True)
        return ReadOnlyBridge(market_overlay, root, tmp_path)

    router = AccountHub(reader("SIM"), registry, tmp_path, start_workers=False, public_feed=feed,
                        endpoint_factory=lambda row: reader(row["id"]))
    app = FastAPI()
    install_stream(app, core=router, valid_host=lambda _: True, same_origin=lambda _: True,
                   bearer=lambda _: True, session_valid=lambda _: False)

    def publish(topic, data, **arg):
        feed._on_ws_message({"arg": {"topic": topic, "symbol": "ETHUSDT", "instType": "usdt-futures", **arg},
                             "ts": int(time.time() * 1000), "data": [data]})

    def prices(snapshot):
        return {row["symbol"]: row["last"] for row in snapshot["symbols"]}

    def next_delta(socket, previous, predicate):
        # Sweeping the channel may emit a timestamp-only frame. Apply every delta in order.
        for _ in range(12):
            message = socket.receive_json()
            if message["type"] == "ping":
                continue
            assert message["type"] == "delta"
            assert message["snapshot_seq"] > previous["snapshot_seq"]
            previous = apply(previous, message)
            if predicate(previous):
                return previous
        pytest.fail("The symbol stream did not publish the expected delta")

    try:
        for aid in states:
            router.poll_once(aid)
        initial = router.snapshot()
        assert prices(initial)["BTCUSDT"] == 70500.0  # The REST fixture has 70500.5.
        states["SIM"].update(ticker={**states["SIM"]["ticker"], "last": 70501.0},
                             account={"equity": 126}, generated_at=time.time())
        router.poll_once("SIM")
        live = router.snapshot()
        assert live["snapshot_seq"] > initial["snapshot_seq"]
        assert prices(live)["BTCUSDT"] == 70501.0
        assert live["account"]["equity"] == 126

        feed._on_ws_message({"arg": {"topic": "ticker", "symbol": "BTCUSDT"},
                             "data": [{"lastPrice": "70600"}]})
        updated = router.snapshot()
        assert updated["snapshot_seq"] > live["snapshot_seq"]
        assert prices(updated)["BTCUSDT"] == 70501.0
        calls_after_poll = list(core_calls)

        with TestClient(app) as client, client.websocket_connect("/v1/stream?symbol=ETHUSDT") as socket:
            first = socket.receive_json()
            assert first["type"] == "snapshot"
            assert isinstance(first["server_time"], float)
            before = apply(None, first)
            assert before["symbol"] == "ETHUSDT"
            assert prices(before)["BTCUSDT"] == 70501.0
            assert before["generated_at"] >= updated["generated_at"]
            assert router("GET", "/v1/snapshot?symbol=ETHUSDT")["symbols"] is updated["symbols"]

            publish("ticker", {"lastPrice": "3252"})
            catalog = router.snapshot()
            assert catalog["snapshot_seq"] > updated["snapshot_seq"]
            assert prices(catalog)["ETHUSDT"] == 3252
            ticker = next_delta(socket, before, lambda snap: snap["ticker"]["last"] == 3252)

            publish("books5", {"a": [["3255", "4"]], "b": [["3251", "5"]]})
            book = next_delta(socket, ticker, lambda snap: snap["asks"][0]["price"] == 3255)
            assert book["asks"] == [{"price": 3255, "qty": 4}]
            assert book["bids"] == [{"price": 3251, "qty": 5}]

            publish("kline", {"start": int(period_start(time.time(), "15m") * 1000),
                              "open": "3250", "high": "3255", "low": "3245", "close": "3252",
                              "volume": "12", "turnover": "39012"}, interval="15m")
            final = next_delta(socket, book, lambda snap: snap["charts"]["15m"][-1]["volume"] == 12)
            assert final["ticker"]["last"] == 3252
            assert final["charts"]["15m"][-1]["close"] == 3252
            assert final["generated_at"] >= book["generated_at"]
            assert set(final["paper_snapshots"]) == {"SIM", "SIM_2"}
            for aid, owner in final["paper_snapshots"].items():
                assert set(SHARED_MARKET_FIELDS).isdisjoint(owner)
                projected = project_account(final, aid)
                assert projected["account"] == states[aid]["account"]
                assert projected["symbol"] == projected["active_symbol"] == "ETHUSDT"
                assert projected["form"]["enabled"] is False
                for field in SHARED_MARKET_FIELDS:
                    if field in final:
                        assert projected[field] == final[field]
        assert core_calls == calls_after_poll
    finally:
        router.close()
        feed.close()


def test_parse_v3_ticker_supports_v3_and_v2_fields():
    v3 = parse_v3_ticker({"symbol": "ETHUSDT", "lastPrice": "3200.5", "openPrice24h": "3100", "highPrice24h": "3250", "lowPrice24h": "3090", "price24hPcnt": "0.0324", "volume24h": "100", "turnover24h": "320000"})
    assert v3["symbol"] == "ETHUSDT" and v3["last"] == 3200.5 and v3["turnover_24h"] == 320000.0 and v3["change_percent"] == pytest.approx(0.0324)
    v2 = parse_v3_ticker({"symbol": "SOLUSDT", "lastPr": "180", "open24h": "175", "high24h": "185", "low24h": "170", "usdtVolume": "100000"})
    assert v2["symbol"] == "SOLUSDT" and v2["last"] == 180.0 and v2["turnover_24h"] == 100000.0


def test_ws_messages_update_watched_market_and_keep_live_ticker_ahead_of_fallback(monkeypatch):
    sym = "ETHUSDT"
    wall = 1767225601.0
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(public_market, "time", SimpleNamespace(
        time=lambda: wall, monotonic=lambda: clock.now,
    ))
    feed = PublicMarketFeed(enable_ws=False)
    feed._candles[sym] = RealtimeCandles(sym)
    market = FakeBitgetPublicMarket()
    feed._poll_tickers(market)
    version = feed._catalog_version

    feed._on_ws_message({
        "arg": {"topic": "ticker", "symbol": sym},
        "data": [{"lastPrice": "3252", "bid1Price": "3251"}],
    })

    assert feed._tickers[sym]["last"] == 3252
    assert feed._tickers[sym]["turnover_24h"] == 1_300_000_000
    assert feed._tickers_at == 100
    assert feed._catalog_version == version + 1
    view = feed.get_symbol_view(sym)
    assert view["ticker"]["last"] == 3252
    assert all(rows[-1]["close"] == 3252 for rows in view["charts"].values())
    assert feed._candles[sym].last_tick == (wall, 3252)
    feed._poll_tickers(market)
    assert feed._tickers[sym]["last"] == 3252

    feed._on_ws_message({
        "arg": {"topic": "books5", "symbol": sym},
        "data": [{"a": [["3255", "4"]], "b": [["3251", "5"]]}],
    })
    assert feed._books[sym] == ([{"price": 3255, "qty": 4}], [{"price": 3251, "qty": 5}], 100)
    assert feed.get_symbol_view(sym)["ticker"]["ask_price_1"] == 3255
    assert not feed._fetch_orderbook(market, sym)
    assert feed._books[sym][0][0]["price"] == 3255

    kline = {
        "arg": {"topic": "kline", "instType": "usdt-futures", "symbol": sym, "interval": "15m"},
        "ts": int(wall * 1000) + 50,
        "data": [{
            "start": int(period_start(wall, "15m") * 1000),
            "open": "3250", "high": "3255", "low": "3245", "close": "3251",
            "volume": "12", "turnover": "39012",
        }],
    }
    version = feed._catalog_version
    feed._on_ws_message(kline)
    assert feed._catalog_version == version
    assert feed.get_symbol_view(sym)["bars"][-1]["close"] == 3252
    assert feed.get_symbol_view(sym)["bars"][-1]["volume"] == 12

    clock.now += 2
    feed._on_ws_message(dict(kline, ts=kline["ts"] + 2000))
    assert feed._tickers[sym]["last"] == 3251
    assert feed._tickers_at == 102
    assert feed._catalog_version == version + 1
    assert feed.get_symbol_view(sym)["bars"][-1]["close"] == 3251
    feed._poll_tickers(market)
    assert feed._tickers[sym]["last"] == 3251


def test_books_loop_skips_fresh_ws_book_and_polls_after_timeout(monkeypatch):
    market = FakeBitgetPublicMarket()
    feed = PublicMarketFeed(market_factory=lambda: market, enable_ws=False)
    sym = "ETHUSDT"
    feed._candles[sym] = RealtimeCandles(sym)
    feed._watched_at[sym] = time.monotonic()
    feed._on_ws_message({
        "arg": {"topic": "books5", "symbol": sym},
        "data": [{"a": [["3255", "4"]], "b": [["3251", "5"]]}],
    })
    monkeypatch.setattr(feed.stop, "wait", lambda _: True)

    feed._books_loop()
    assert market.calls == []

    feed._ws_books_at[sym] -= 4
    feed._books_loop()
    assert [path for path, _ in market.calls] == ["/api/v3/market/orderbook"]
    assert feed._books[sym][0][0]["price"] == 3250.30


def test_symbols_catalog_prefers_fresh_core_values_and_bypasses_cache():
    feed = PublicMarketFeed(enable_ws=False)
    feed._poll_tickers(FakeBitgetPublicMarket())
    cached = feed.build_symbols_catalog()
    core = {
        "BTCUSDT": {
            "fresh": True, "last": 70600.25, "open": 70400, "high": 70700, "low": 70100,
            "volume": 2500, "turnover": 250_000_000, "change_percent": 0.0, "mark_price": 70600.5,
        },
        "ETHUSDT": {"fresh": False, "last": 999},
        "SOLUSDT": {"fresh": True, "last": None, "open": 999},
    }
    rows = {row["symbol"]: row for row in feed.build_symbols_catalog(core_tickers=core)}
    btc = rows["BTCUSDT"]
    assert btc["last"] == 70600.25
    assert [btc[field] for field in ("open_24h", "high_24h", "low_24h")] == [70400, 70700, 70100]
    assert (btc["volume_24h"], btc["turnover_24h"], btc["change_percent"]) == (2500, 250_000_000, 0)
    assert (btc["mark_price"], btc["funding_rate"], btc["fresh"]) == (70600.5, 0.0001, True)
    assert rows["ETHUSDT"]["last"] == 3250.25
    assert rows["SOLUSDT"]["open_24h"] == 175
    core["BTCUSDT"]["last"] = 70601
    assert feed.build_symbols_catalog(core_tickers=core)[0]["last"] == 70601
    assert feed.build_symbols_catalog() is cached
    assert cached[0]["last"] == 70500.5


def test_lru_eviction_unsubscribes_detail():
    feed = PublicMarketFeed(enable_ws=False)
    feed._ws = Mock(spec=PublicMarketWebsocket)
    oldest = "ETHUSDT"
    watched = [oldest, *(f"TEST{i}USDT" for i in range(MAX_CACHED_SYMBOLS))]
    for sym in watched:
        feed._candles[sym] = RealtimeCandles(sym)
        feed._history[sym] = {}
        feed._books[sym] = ([], [], 1)
        feed._watched_at[sym] = 1
    with feed.lock:
        feed._evict_lru_locked()
    feed._ws.unsubscribe_detail.assert_called_once_with(oldest)
    assert list(feed._candles) == watched[1:]
    assert oldest not in feed._history and oldest not in feed._books and oldest not in feed._watched_at


def test_symbol_overlay_can_reuse_catalog(monkeypatch):
    feed = PublicMarketFeed(enable_ws=False)
    feed._started = True
    feed._candles["ETHUSDT"] = RealtimeCandles("ETHUSDT")
    feed._on_ws_message({
        "arg": {"topic": "ticker", "symbol": "ETHUSDT"},
        "data": [{"lastPrice": "3252"}],
    })
    monkeypatch.setattr(feed, "ensure_symbol", Mock(return_value="ETHUSDT"))
    build_catalog = Mock()
    monkeypatch.setattr(feed, "build_symbols_catalog", build_catalog)
    snap = _legacy_btc_snapshot()
    snap["symbols"] = [{"symbol": "BTCUSDT", "last": 70500}]

    out = feed.overlay_snapshot(snap, "ETHUSDT", include_catalog=False)

    build_catalog.assert_not_called()
    assert out["symbols"] is snap["symbols"]
    assert out["symbol"] == "ETHUSDT"
    assert out["ticker"]["last"] == out["bars"][-1]["close"] == 3252
    assert snap["symbol"] == "BTCUSDT"


def test_public_market_socket_batches_reconnect_and_sends_subscription_deltas():
    ws = PublicMarketWebsocket("wss://ws.bitget.com/v3/ws/public", lambda _: None, lambda _: None)
    tickers = [*PRIORITY_SYMBOLS, *(f"TICK{i}USDT" for i in range(40))]
    details = [f"DETAIL{i}USDT" for i in range(8)]
    ws.subscribe_tickers(tickers)
    for sym in details:
        ws.subscribe_detail(sym)
    sent = []
    ws.ws = SimpleNamespace(send=lambda payload: sent.append(json.loads(payload)))
    ws.connected.set()

    assert ws._has_active_subscriptions()
    assert ws._send_subscriptions(sorted(ws.subscriptions))
    assert all(frame["op"] == "subscribe" and len(frame["args"]) <= 50 for frame in sent)
    args = [arg for frame in sent for arg in frame["args"]]
    assert {arg["symbol"] for arg in args if arg["topic"] == "ticker"} == set(tickers[:40])
    assert {arg["symbol"] for arg in args if arg["topic"] == "books5"} == set(details)
    assert {(arg["symbol"], arg["interval"]) for arg in args if arg["topic"] == "kline"} == {
        (sym, interval) for sym in details for interval in API_PERIODS.values()
    }
    assert all(arg["instType"] == "usdt-futures" for arg in args)

    sent.clear()
    ws.subscribe_tickers(tickers)
    ws.subscribe_detail(details[0])
    assert sent == []
    ws.unsubscribe_detail(details[0])
    assert len(sent) == 1 and sent[0]["op"] == "unsubscribe"
    assert len(sent[0]["args"]) == 8
    assert {arg["symbol"] for arg in sent[0]["args"]} == {details[0]}
    ws.subscribe_tickers([*tickers[:39], "NEWUSDT"])
    assert [(frame["op"], frame["args"][0]["symbol"]) for frame in sent[1:]] == [
        ("unsubscribe", tickers[39]), ("subscribe", "NEWUSDT"),
    ]

    sent.clear()
    ws.ws = SimpleNamespace(send=lambda payload: sent.append(json.loads(payload)))
    assert ws._send_subscriptions(sorted(ws.subscriptions))
    assert sum(len(frame["args"]) for frame in sent) == 40 + 7 * 8
    assert all(frame["op"] == "subscribe" for frame in sent)


def test_offline_snapshot_bypasses_overlay_with_zero_network():
    fake = FakeBitgetPublicMarket()
    feed = PublicMarketFeed(market_factory=lambda: fake, enable_ws=False)
    overlay = PublicMarketOverlay(lambda m, p, b=None: _legacy_btc_snapshot("SYNTHETIC_OFFLINE"), feed)
    try:
        out = overlay("GET", "/v1/snapshot")
        assert "symbols" not in out
        assert fake.calls == []
    finally:
        feed.close()


def test_live_overlay_enriches_catalog_and_switches_kline_without_local_archives():
    fake = FakeBitgetPublicMarket()
    feed = PublicMarketFeed(market_factory=lambda: fake, enable_ws=False)
    upstream_calls = []

    def upstream(method, path, body=None):
        upstream_calls.append((method, path, body))
        if method == "GET" and path.startswith("/v1/snapshot"):
            return _legacy_btc_snapshot("BITGET_PUBLIC")
        return {"ok": True, "path": path, "body": body}

    overlay = PublicMarketOverlay(upstream, feed)
    try:
        # 1. Default snapshot starts feed & enriches multi-symbol catalog
        # Wait briefly for initial background overview poll
        snap0 = overlay("GET", "/v1/snapshot")
        deadline = time.monotonic() + 3.0
        expected = {"BTCUSDT", "ETHUSDT", "SOLUSDT"}
        while time.monotonic() < deadline and not expected.issubset(
            row["symbol"] for row in snap0.get("symbols", [])
        ):
            time.sleep(0.05)
            snap0 = overlay("GET", "/v1/snapshot")
        syms = [s["symbol"] for s in snap0["symbols"]]
        assert {"BTCUSDT", "ETHUSDT", "SOLUSDT"}.issubset(set(syms))
        assert "DELISTUSDT" not in syms
        assert snap0["symbol"] == "BTCUSDT"
        assert next(row for row in snap0["symbols"] if row["symbol"] == "BTCUSDT")["last"] == snap0["ticker"]["last"]
        assert snap0["form"]["enabled"] is True

        # 2. Switching to ETHUSDT fetches live 15m K-lines + 5-level book + spec
        eth_snap = overlay("GET", "/v1/snapshot?symbol=ETHUSDT")
        assert eth_snap["symbol"] == "ETHUSDT"
        assert eth_snap["ticker"]["last"] == 3250.25
        assert len(eth_snap["asks"]) == 2 and eth_snap["asks"][0]["price"] == 3250.30
        assert len(eth_snap["bids"]) == 2 and eth_snap["bids"][0]["price"] == 3250.20
        assert len(eth_snap["charts"]["15m"]) == 5
        assert len(eth_snap["bars"]) == 5
        assert "ETHUSDT" in eth_snap["instrument_specs"]
        assert eth_snap["form"]["enabled"] is False  # Protected legacy PAPER core

        # 3. Legacy PAPER ticket.preview on ETHUSDT returns clean disabled preview (no 400 toast)
        prev = overlay("POST", "/v1/query", {
            "action": "ticket.preview", "view": "PAPER", "account_id": "SIM",
            "server_id": "srv1", "engine_epoch": "ep1", "request_id": "r1",
            "ticket": {"symbol": "ETHUSDT", "mode": "crossed", "operation": "open", "type": "limit"},
        })
        assert prev["form"]["symbol"] == "ETHUSDT"
        assert prev["form"]["enabled"] is False

        # 4. Legacy PAPER manual.order on ETHUSDT is rejected safely; BTCUSDT still passes through
        with pytest.raises(HTTPException) as exc_info:
            overlay("POST", "/v1/commands", {
                "action": "manual.order", "view": "PAPER", "account_id": "SIM",
                "ticket": {"symbol": "ETHUSDT"},
            })
        assert exc_info.value.status_code == 400
        btc_ok = overlay("POST", "/v1/commands", {
            "action": "manual.order", "view": "PAPER", "account_id": "SIM",
            "ticket": {"symbol": "BTCUSDT"},
        })
        assert btc_ok["ok"] is True

        # 5. Offline/delisted or malformed symbol is rejected cleanly
        with pytest.raises(HTTPException) as bad_sym:
            overlay("GET", "/v1/snapshot?symbol=INVALID")
        assert bad_sym.value.status_code == 400
        with pytest.raises(HTTPException) as delisted:
            overlay("GET", "/v1/snapshot?symbol=DELISTUSDT")
        assert delisted.value.status_code == 400
    finally:
        feed.close()
