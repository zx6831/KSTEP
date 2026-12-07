"""Unsigned public Bitget multi-symbol market & K-line overlay for the API process.

Zero private credentials, zero trading execution, zero local disk archives required.
Activates lazily only when the upstream core runs against BITGET_PUBLIC (never offline tests).
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
import json
import logging
import math
import os
import re
from threading import Event, RLock, Thread
import time
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException

from ..gateway import REAL_WS_URL, BitgetPublicWebsocket, api_symbol, depth_from_message
from ..history import PublicMarket
from ..realtime_chart import API_PERIODS, RealtimeCandles, make_bar, parse_kline_message_with_symbol, period_start

LOG = logging.getLogger(__name__)
_SYMBOL_RE = re.compile(r"^[A-Z0-9]+USDT$")
PRIORITY_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT")
MAX_CATALOG_SYMBOLS = 120
MAX_CACHED_SYMBOLS = 12
MAX_TICKER_SUBSCRIPTIONS = 40
WS_PRICE_FRESH_SECONDS = 2.0
WS_BOOK_FRESH_SECONDS = 4.0
CORE_CATALOG_FIELDS = {
    "last": "last",
    "open_24h": "open",
    "high_24h": "high",
    "low_24h": "low",
    "volume_24h": "volume",
    "turnover_24h": "turnover",
    "change_percent": "change_percent",
    "mark_price": "mark_price",
    "funding_rate": "funding_rate",
}


def _num(val):
    try:
        n = float(val)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def parse_v3_ticker(row: dict) -> dict | None:
    if not isinstance(row, dict):
        return None
    sym = str(row.get("symbol") or "").upper()
    if not _SYMBOL_RE.fullmatch(sym):
        return None
    last = _num(row.get("lastPrice") or row.get("lastPr") or row.get("last") or row.get("close"))
    open_p = _num(row.get("openPrice24h") or row.get("open24h") or row.get("openUtc"))
    high_p = _num(row.get("highPrice24h") or row.get("high24h"))
    low_p = _num(row.get("lowPrice24h") or row.get("low24h"))
    vol = _num(row.get("volume24h") or row.get("baseVolume") or row.get("baseVol"))
    turnover = _num(row.get("turnover24h") or row.get("usdtVolume") or row.get("quoteVolume") or row.get("quoteVol"))
    chg = _num(row.get("price24hPcnt") or row.get("change24h"))
    if chg is None and last is not None and open_p:
        chg = (last - open_p) / open_p
    ask1 = _num(row.get("ask1Price") or row.get("askPr"))
    bid1 = _num(row.get("bid1Price") or row.get("bidPr"))
    ask1_sz = _num(row.get("ask1Size") or row.get("askSz"))
    bid1_sz = _num(row.get("bid1Size") or row.get("bidSz"))
    return dict(
        symbol=sym,
        last=last,
        open_24h=open_p,
        high_24h=high_p,
        low_24h=low_p,
        volume_24h=vol,
        turnover_24h=turnover,
        change_percent=chg,
        mark_price=_num(row.get("markPrice")),
        index_price=_num(row.get("indexPrice")),
        funding_rate=_num(row.get("fundingRate")),
        ask_price_1=ask1,
        bid_price_1=bid1,
        ask_size_1=ask1_sz,
        bid_size_1=bid1_sz,
    )


class PublicMarketWebsocket(BitgetPublicWebsocket):
    """Multiplex overview tickers and on-demand detail on one V3 socket."""

    def __init__(self, url, on_message, on_log, **kwargs):
        super().__init__(url, on_message, on_log, **kwargs)
        self._ticker_subs: set[str] = set()
        self._detail_subs: set[str] = set()
        self._subscriptions_socket = None
        self._sent_args: set[tuple[str, str, str]] = set()

    def subscribe_tickers(self, symbols: Iterable[str]) -> None:
        desired = set(list(dict.fromkeys(map(api_symbol, symbols)))[:MAX_TICKER_SUBSCRIPTIONS])
        with self.lock:
            if desired != self._ticker_subs:
                self._ticker_subs = desired
                self._refresh_locked()

    def subscribe_detail(self, symbol: str) -> None:
        symbol = api_symbol(symbol)
        with self.lock:
            if symbol not in self._detail_subs:
                self._detail_subs.add(symbol)
                self._refresh_locked()

    def unsubscribe_detail(self, symbol: str) -> None:
        symbol = api_symbol(symbol)
        with self.lock:
            if symbol in self._detail_subs:
                self._detail_subs.remove(symbol)
                self._refresh_locked()

    def _refresh_locked(self) -> None:
        # The transport checks this set before invoking its reconnect hook.
        self.subscriptions = self._ticker_subs | self._detail_subs
        if self.connected.is_set() and not self._sync_locked():
            self.reconnect()

    def _has_active_subscriptions(self) -> bool:
        with self.lock:
            return bool(self._ticker_subs or self._detail_subs)

    def _send_subscriptions(self, symbols: list[str]) -> bool:
        with self.lock:
            # Read the current desired topics after acquiring the lock.
            return self._sync_locked()

    def _sync_locked(self) -> bool:
        socket = self.ws
        if socket is None:
            return False
        if socket is not self._subscriptions_socket:
            self._subscriptions_socket = socket
            self._sent_args.clear()
        desired = {(symbol, "ticker", "") for symbol in self._ticker_subs}
        desired.update((symbol, "books5", "") for symbol in self._detail_subs)
        desired.update(
            (symbol, "kline", interval)
            for symbol in self._detail_subs
            for interval in API_PERIODS.values()
        )
        try:
            for op, delta in (
                ("unsubscribe", self._sent_args - desired),
                ("subscribe", desired - self._sent_args),
            ):
                args = []
                for symbol, topic, interval in sorted(delta):
                    arg = dict(instType="usdt-futures", topic=topic, symbol=symbol)
                    if interval:
                        arg["interval"] = interval
                    args.append(arg)
                for offset in range(0, len(args), 50):
                    self._ws_send(json.dumps(dict(op=op, args=args[offset:offset + 50]), separators=(",", ":")))
        except Exception as exc:
            self.on_log(f"公共行情订阅更新失败：{exc}")
            return False
        self._sent_args = desired
        return True


class PublicMarketFeed:
    """Read-only unsigned Bitget public market data service (overview + on-demand K-line/book)."""

    def __init__(self, market_factory=PublicMarket, *, enable_ws=True):
        self._market_factory = market_factory
        self._enable_ws = enable_ws
        self.lock = RLock()
        self.stop = Event()
        self._started = False
        self._instruments: dict[str, dict] = {}
        self._instruments_at = 0.0
        self._tickers: dict[str, dict] = {}
        self._tickers_at = 0.0
        self._ws_tickers_at: dict[str, float] = {}
        self._kline_prices_at: dict[str, tuple[float, int]] = {}
        self._sparklines: dict[str, list[float]] = {}
        self._sparkline_at: dict[str, float] = {}
        self._catalog_version = 0
        self._catalog_cache: tuple[int, tuple[str, ...], bool, list[dict]] | None = None
        # LRU cache of on-demand watched symbols
        self._candles: OrderedDict[str, RealtimeCandles] = OrderedDict()
        self._history: dict[str, dict[str, list]] = {}
        self._books: dict[str, tuple[list[dict], list[dict], float]] = {}
        self._ws_books_at: dict[str, float] = {}
        self._watched_at: dict[str, float] = {}
        self._fetching_all: set[str] = set()
        self._ws: PublicMarketWebsocket | None = None
        self._threads: list[Thread] = []

    def start(self):
        with self.lock:
            if self._started or self.stop.is_set():
                return
            self._started = True
            if self._enable_ws:
                try:
                    self._ws = PublicMarketWebsocket(REAL_WS_URL, self._on_ws_message, self._log)
                    self._ws.subscribe_tickers(PRIORITY_SYMBOLS)
                    self._ws.start()
                except Exception as exc:
                    self._log(f"公共行情WS初始化失败：{exc}")
                    self._ws = None
            for target, name in (
                (self._overview_loop, "public-market-overview"),
                (self._sparklines_loop, "public-market-sparklines"),
                (self._books_loop, "public-market-books"),
            ):
                t = Thread(target=target, name=name, daemon=True)
                self._threads.append(t)
                t.start()

    def _log(self, msg: str):
        LOG.warning("PublicMarketFeed: %s", msg)

    def _market(self):
        return self._market_factory()

    def _poll_instruments(self, market):
        try:
            rows = market.get("/api/v3/market/instruments", {"category": "USDT-FUTURES"})
        except Exception:
            return False
        if not isinstance(rows, list):
            return False
        specs = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol") or "").upper()
            if not _SYMBOL_RE.fullmatch(sym):
                continue
            status = str(row.get("status") or "online").lower()
            inst_type = str(row.get("type") or "perpetual").lower()
            if status != "online" or inst_type != "perpetual":
                continue
            specs[sym] = dict(row, symbol=sym)
        if specs:
            with self.lock:
                self._instruments = specs
                self._instruments_at = time.monotonic()
                self._catalog_version += 1
            return True
        return False

    def _poll_tickers(self, market):
        try:
            rows = market.get("/api/v3/market/tickers", {"category": "USDT-FUTURES"})
        except Exception:
            return False
        if not isinstance(rows, list):
            return False
        parsed = {}
        for row in rows:
            item = parse_v3_ticker(row)
            if item is not None:
                parsed[item["symbol"]] = item
        if parsed:
            with self.lock:
                now_mono = time.monotonic()
                now = time.time()
                for sym, item in parsed.items():
                    fields = {key: value for key, value in item.items() if value is not None}
                    ws_at = self._ws_tickers_at.get(sym, -math.inf)
                    kline_at, _ = self._kline_prices_at.get(sym, (-math.inf, 0))
                    if now_mono - max(ws_at, kline_at) < WS_PRICE_FRESH_SECONDS:
                        fields.pop("last", None)
                    self._tickers[sym] = {**self._tickers.get(sym, {}), **fields}
                    cbox = self._candles.get(sym)
                    if cbox is not None and fields.get("last"):
                        cbox.update_tick(fields["last"], now)
                self._tickers_at = now_mono
                self._catalog_version += 1
            return True
        return False

    def _top_turnover_symbols_locked(self) -> list[str]:
        return sorted(
            (sym for sym in self._tickers if not self._instruments or sym in self._instruments),
            key=lambda sym: (-(self._tickers[sym].get("turnover_24h") or 0.0), sym),
        )[:30]

    def _refresh_ticker_subscriptions_locked(self) -> None:
        if self._ws is not None:
            self._ws.subscribe_tickers(
                (*PRIORITY_SYMBOLS, *reversed(self._candles), *self._top_turnover_symbols_locked())
            )

    def _overview_loop(self):
        market = self._market()
        try:
            while not self.stop.is_set():
                now_mono = time.monotonic()
                self._poll_tickers(market)
                with self.lock:
                    self._refresh_ticker_subscriptions_locked()
                if not self._instruments or now_mono - self._instruments_at > 300:
                    self._poll_instruments(market)
                if self.stop.wait(3):
                    return
        finally:
            try:
                market.close()
            except Exception:
                pass

    def _sparklines_loop(self):
        market = self._market()
        try:
            while not self.stop.is_set():
                with self.lock:
                    ranked = self._top_turnover_symbols_locked()
                for sym in ranked:
                    if self.stop.is_set():
                        return
                    with self.lock:
                        fresh_at = self._sparkline_at.get(sym, -math.inf)
                    if time.monotonic() - fresh_at < 900:
                        continue
                    try:
                        rows = market.get(
                            "/api/v3/market/candles",
                            {"category": "USDT-FUTURES", "symbol": sym, "interval": "1H", "limit": "24"},
                        )
                        if isinstance(rows, list):
                            closes = []
                            for r in rows:
                                if isinstance(r, (list, tuple)) and len(r) >= 5:
                                    c = _num(r[4])
                                    if c is not None:
                                        closes.append(c)
                            if len(closes) >= 2:
                                with self.lock:
                                    self._sparklines[sym] = closes[-24:]
                                    self._sparkline_at[sym] = time.monotonic()
                                    self._catalog_version += 1
                    except Exception:
                        pass
                    if self.stop.wait(0.25):
                        return
                if self.stop.wait(8 if ranked else 1):
                    return
        finally:
            try:
                market.close()
            except Exception:
                pass

    def _fetch_orderbook(self, market, sym: str):
        try:
            data = market.get(
                "/api/v3/market/orderbook",
                {"category": "USDT-FUTURES", "symbol": sym, "limit": "5"},
            )
        except Exception:
            return False
        if not isinstance(data, dict):
            return False
        asks = []
        for level in data.get("a") or data.get("asks") or []:
            if isinstance(level, (list, tuple)) and len(level) >= 2:
                p, q = _num(level[0]), _num(level[1])
                if p and q is not None:
                    asks.append(dict(price=p, qty=q))
        bids = []
        for level in data.get("b") or data.get("bids") or []:
            if isinstance(level, (list, tuple)) and len(level) >= 2:
                p, q = _num(level[0]), _num(level[1])
                if p and q is not None:
                    bids.append(dict(price=p, qty=q))
        if asks or bids:
            with self.lock:
                if sym not in self._candles or self._has_fresh_ws_book_locked(sym):
                    return False
                self._books[sym] = (asks[:5], bids[:5], time.monotonic())
            return True
        return False

    def _fetch_period_candles(self, market, sym: str, period: str, limit: int = 200):
        api_period = API_PERIODS[period]
        asof = int(time.time() * 1000)
        rows = market.get(
            "/api/v3/market/candles",
            {"category": "USDT-FUTURES", "symbol": sym, "interval": api_period, "limit": str(limit)},
        )
        if not isinstance(rows, list):
            return []
        bars = []
        for row in rows:
            if isinstance(row, (list, tuple)) and len(row) >= 7:
                try:
                    bars.append(make_bar(period, int(row[0]), row[1:7], symbol=sym))
                except ValueError:
                    continue
        if bars:
            with self.lock:
                cbox = self._candles.get(sym)
                if cbox is None:
                    return []
                self._history[sym][period] = bars
                cbox.reconcile(period, bars, asof)
                if period == "1h" and len(bars) >= 2:
                    self._sparklines[sym] = [b.close_price for b in bars[-24:]]
                    self._sparkline_at[sym] = time.monotonic()
                    self._catalog_version += 1
        return bars

    def _fetch_remaining_periods(self, sym: str):
        market = self._market()
        try:
            for period in ("1m", "5m", "1h", "4h", "1d", "30m"):
                if self.stop.is_set():
                    return
                with self.lock:
                    if sym not in self._candles:
                        return
                try:
                    self._fetch_period_candles(market, sym, period, limit=200)
                except Exception:
                    pass
                if self.stop.wait(0.12):
                    return
        finally:
            try:
                market.close()
            except Exception:
                pass
            with self.lock:
                self._fetching_all.discard(sym)

    def _has_fresh_ws_book_locked(self, sym: str) -> bool:
        return time.monotonic() - self._ws_books_at.get(sym, -math.inf) < WS_BOOK_FRESH_SECONDS

    def _books_loop(self):
        market = self._market()
        try:
            while not self.stop.is_set():
                now_mono = time.monotonic()
                with self.lock:
                    active = [
                        sym for sym, ts in self._watched_at.items()
                        if now_mono - ts < 20 and not self._has_fresh_ws_book_locked(sym)
                    ]
                for sym in active[:6]:
                    if self.stop.is_set():
                        return
                    with self.lock:
                        if self._has_fresh_ws_book_locked(sym):
                            continue
                    self._fetch_orderbook(market, sym)
                    if self.stop.wait(0.25):
                        return
                if self.stop.wait(1.8):
                    return
        finally:
            try:
                market.close()
            except Exception:
                pass

    def _on_ws_message(self, message: dict) -> None:
        arg = message.get("arg") or {}
        topic = arg.get("topic")
        if topic == "ticker":
            now = time.time()
            now_mono = time.monotonic()
            changed = False
            with self.lock:
                for row in message.get("data") or []:
                    if not isinstance(row, dict):
                        continue
                    item = parse_v3_ticker(dict(row, symbol=row.get("symbol") or arg.get("symbol")))
                    if item is None:
                        continue
                    sym = item["symbol"]
                    fields = {key: value for key, value in item.items() if value is not None}
                    self._tickers[sym] = {**self._tickers.get(sym, {}), **fields}
                    if item["last"] is not None:
                        self._ws_tickers_at[sym] = now_mono
                        cbox = self._candles.get(sym)
                        if cbox is not None:
                            cbox.update_tick(item["last"], now)
                    changed = True
                if changed:
                    self._tickers_at = now_mono
                    self._catalog_version += 1
        elif topic == "books5":
            try:
                sym, _, asks, bids = depth_from_message(message)
            except (AttributeError, IndexError, KeyError, OSError, OverflowError, TypeError, ValueError):
                return
            with self.lock:
                if sym in self._candles:
                    now_mono = time.monotonic()
                    self._books[sym] = (
                        [dict(price=price, qty=qty) for price, qty in asks],
                        [dict(price=price, qty=qty) for price, qty in bids],
                        now_mono,
                    )
                    self._ws_books_at[sym] = now_mono
        elif topic == "kline":
            self._on_kline_message(message)

    def _on_kline_message(self, message: dict) -> None:
        try:
            parsed = parse_kline_message_with_symbol(message)
        except Exception:
            return
        if not parsed:
            return
        sym, period, bars, asof = parsed
        with self.lock:
            cbox = self._candles.get(sym)
            if cbox is None or not bars or not cbox.reconcile(period, bars, asof):
                return
            now_mono = time.monotonic()
            _, last_revision = self._kline_prices_at.get(sym, (0.0, 0))
            if now_mono - self._ws_tickers_at.get(sym, -math.inf) >= WS_PRICE_FRESH_SECONDS and asof >= last_revision:
                self._tickers[sym] = {**self._tickers.get(sym, {}), "symbol": sym, "last": bars[-1].close_price}
                self._kline_prices_at[sym] = (now_mono, asof)
                self._tickers_at = now_mono
                self._catalog_version += 1

    def _evict_lru_locked(self):
        while len(self._candles) > MAX_CACHED_SYMBOLS:
            old_sym, _ = self._candles.popitem(last=False)
            self._history.pop(old_sym, None)
            self._books.pop(old_sym, None)
            self._ws_books_at.pop(old_sym, None)
            self._kline_prices_at.pop(old_sym, None)
            self._watched_at.pop(old_sym, None)
            if self._ws is not None:
                self._ws.unsubscribe_detail(old_sym)

    def is_known_symbol(self, sym: str) -> bool:
        with self.lock:
            if self._instruments:
                return sym in self._instruments
            if self._tickers:
                return sym in self._tickers
        return bool(_SYMBOL_RE.fullmatch(sym))

    def ensure_symbol(self, symbol: str) -> str:
        sym = api_symbol(symbol)
        self.start()
        with self.lock:
            if self._instruments and sym not in self._instruments:
                raise HTTPException(400, f"合约 {sym} 暂不可用或已下线")
            self._watched_at[sym] = time.monotonic()
            if sym in self._candles:
                self._candles.move_to_end(sym)
                need_initial = not self._history.get(sym, {}).get("15m")
            else:
                self._candles[sym] = RealtimeCandles(sym)
                self._history[sym] = {p: [] for p in API_PERIODS}
                self._evict_lru_locked()
                need_initial = True
            need_book = sym not in self._books
            need_bg = sym not in self._fetching_all and not all(
                bool(self._history.get(sym, {}).get(p)) for p in ("1m", "5m", "1h", "4h", "1d")
            )
            if self._ws is not None:
                self._refresh_ticker_subscriptions_locked()
                self._ws.subscribe_detail(sym)
        if need_initial or need_book:
            market = self._market()
            try:
                if not self._instruments:
                    self._poll_instruments(market)
                    with self.lock:
                        if self._instruments and sym not in self._instruments:
                            raise HTTPException(400, f"合约 {sym} 暂不可用或已下线")
                if not self._tickers:
                    self._poll_tickers(market)
                if need_initial:
                    try:
                        self._fetch_period_candles(market, sym, "15m", limit=200)
                    except Exception:
                        pass
                if need_book:
                    self._fetch_orderbook(market, sym)
            finally:
                try:
                    market.close()
                except Exception:
                    pass
        if need_bg:
            with self.lock:
                if sym in self._candles and sym not in self._fetching_all:
                    self._fetching_all.add(sym)
                    Thread(
                        target=self._fetch_remaining_periods,
                        args=(sym,),
                        name=f"public-kline-{sym}",
                        daemon=True,
                    ).start()
        return sym

    def get_symbol_view(self, sym: str) -> dict:
        with self.lock:
            spec = dict(self._instruments.get(sym, {}))
            ov = dict(self._tickers.get(sym, {}))
            book = self._books.get(sym)
            cbox = self._candles.get(sym)
            hist = dict(self._history.get(sym, {}))
            now_mono = time.monotonic()
            tickers_fresh = self._tickers_at > 0 and now_mono - self._tickers_at < 20
            merged_by_period = {
                period: cbox.merge(period, hist.get(period, []))[-300:] if cbox else []
                for period in API_PERIODS
            }
            live_tick = cbox.last_tick if (
                cbox is not None and now_mono - self._ws_tickers_at.get(sym, -math.inf) < WS_PRICE_FRESH_SECONDS
            ) else None
        asks, bids = (book[0], book[1]) if book else ([], [])
        if not asks and ov.get("ask_price_1"):
            asks = [dict(price=ov["ask_price_1"], qty=ov.get("ask_size_1") or 0.0)]
        if not bids and ov.get("bid_price_1"):
            bids = [dict(price=ov["bid_price_1"], qty=ov.get("bid_size_1") or 0.0)]
        charts = {}
        for period, merged in merged_by_period.items():
            rows = [
                dict(
                    time=b.datetime.timestamp(),
                    open=b.open_price,
                    high=b.high_price,
                    low=b.low_price,
                    close=b.close_price,
                    volume=b.volume,
                )
                for b in merged
            ]
            # A kline snapshot can arrive after a more recent trade price.
            if live_tick and rows and rows[-1]["time"] == period_start(live_tick[0], period):
                price = live_tick[1]
                row = rows[-1]
                row.update(close=price, high=max(row["high"], price), low=min(row["low"], price))
            charts[period] = rows
        ticker = dict(
            last=ov.get("last"),
            open=ov.get("open_24h"),
            high=ov.get("high_24h"),
            low=ov.get("low_24h"),
            volume=ov.get("volume_24h"),
            turnover=ov.get("turnover_24h"),
            mark_price=ov.get("mark_price"),
            funding_rate=ov.get("funding_rate"),
            change_percent=ov.get("change_percent"),
            bid_price_1=bids[0]["price"] if bids else ov.get("bid_price_1"),
            ask_price_1=asks[0]["price"] if asks else ov.get("ask_price_1"),
            fresh=tickers_fresh or bool(charts.get("15m")),
        )
        return dict(
            symbol=sym,
            spec=spec,
            ticker=ticker,
            asks=asks,
            bids=bids,
            charts=charts,
            bars=charts.get("15m", []),
            mini=[b["close"] for b in charts.get("15m", [])],
            fresh=bool(ticker["fresh"]),
        )

    @property
    def active(self) -> bool:
        return self._started and not self.stop.is_set()

    @property
    def catalog_version(self) -> int:
        with self.lock:
            return self._catalog_version

    def build_symbols_catalog(
        self,
        existing: list[dict] | None = None,
        *,
        extra_symbols: set[str] | None = None,
        core_tickers: dict[str, dict] | None = None,
    ) -> list[dict]:
        extra_key = tuple(sorted(extra_symbols or ()))
        cacheable = not existing and not core_tickers
        with self.lock:
            version = self._catalog_version
            now_mono = time.monotonic()
            tickers_fresh = self._tickers_at > 0 and now_mono - self._tickers_at < 25
            if cacheable and self._catalog_cache is not None:
                c_ver, c_extra, c_fresh, c_rows = self._catalog_cache
                if (c_ver, c_extra, c_fresh) == (version, extra_key, tickers_fresh):
                    return c_rows
            instruments = dict(self._instruments)
            tickers = dict(self._tickers)
            sparks = dict(self._sparklines)
            streamed_prices = {
                sym for sym, ts in self._ws_tickers_at.items()
                if now_mono - ts < WS_PRICE_FRESH_SECONDS
            }
            streamed_prices.update(
                sym for sym, (ts, _) in self._kline_prices_at.items()
                if now_mono - ts < WS_PRICE_FRESH_SECONDS
            )
        fresh_core = {
            sym: ticker for sym, ticker in (core_tickers or {}).items()
            if isinstance(ticker, dict) and ticker.get("fresh") and ticker.get("last") is not None
        }
        if not tickers and not instruments and not fresh_core:
            return list(existing or [])
        existing_by_sym = {
            str(item["symbol"]).upper(): dict(item)
            for item in (existing or [])
            if isinstance(item, dict) and item.get("symbol")
        }
        universe = set(instruments or tickers) | set(fresh_core)
        ranked = sorted(
            universe,
            key=lambda s: (-(tickers.get(s, {}).get("turnover_24h") or 0.0), s),
        )
        must_include = set(PRIORITY_SYMBOLS) | set(existing_by_sym) | set(extra_symbols or ()) | set(fresh_core)
        selected = []
        seen = set()
        for sym in list(PRIORITY_SYMBOLS) + sorted(must_include - set(PRIORITY_SYMBOLS)) + ranked:
            if sym in seen:
                continue
            if sym not in universe and sym not in existing_by_sym:
                continue
            seen.add(sym)
            selected.append(sym)
            if len(selected) >= MAX_CATALOG_SYMBOLS and all(m in seen for m in must_include if m in universe or m in existing_by_sym):
                break
        # Keep deterministic symbol ordering so stream_protocol list diffs stay minimal.
        priority_rank = {s: i for i, s in enumerate(PRIORITY_SYMBOLS)}
        selected.sort(key=lambda s: (0, priority_rank[s], s) if s in priority_rank else (1, 0, s))
        catalog = []
        for sym in selected:
            base_row = existing_by_sym.get(sym, {})
            spec = instruments.get(sym, {})
            ov = tickers.get(sym, {})
            core = fresh_core.get(sym, {})
            market_fields = {
                field: base_row[field] if base_row.get(field) is not None else ov.get(field)
                for field in CORE_CATALOG_FIELDS
            }
            public_last = ov.get("last")
            if public_last is not None and (sym in streamed_prices or not base_row.get("fresh")):
                market_fields["last"] = public_last
            for field, core_field in CORE_CATALOG_FIELDS.items():
                value = core.get(core_field)
                if value is None:
                    value = core.get(field)
                if value is not None:
                    market_fields[field] = value
            last_v, open_v, chg_v = (market_fields[key] for key in ("last", "open_24h", "change_percent"))
            if chg_v is None and last_v is not None and open_v:
                market_fields["change_percent"] = (last_v - open_v) / open_v
            spark = base_row.get("sparkline") or sparks.get(sym, [])
            catalog.append(
                dict(
                    symbol=sym,
                    base=sym.removesuffix("USDT"),
                    row_count=base_row.get("row_count", 0),
                    first_ms=base_row.get("first_ms"),
                    last_ms=base_row.get("last_ms"),
                    price_step=base_row.get("price_step") or spec.get("priceMultiplier"),
                    quantity_step=base_row.get("quantity_step") or spec.get("quantityMultiplier"),
                    price_precision=base_row.get("price_precision") or spec.get("pricePrecision"),
                    quantity_precision=base_row.get("quantity_precision") or spec.get("quantityPrecision"),
                    **market_fields,
                    sparkline=spark,
                    fresh=bool(core or base_row.get("fresh") or tickers_fresh),
                )
            )
        if cacheable:
            with self.lock:
                if self._catalog_version == version:
                    self._catalog_cache = (version, extra_key, tickers_fresh, catalog)
        return catalog

    def get_spec(self, sym: str) -> dict | None:
        with self.lock:
            spec = self._instruments.get(sym)
            return dict(spec) if spec else None

    def overlay_snapshot(
        self, snap: dict, requested_symbol: str | None = None, *, include_catalog: bool = True
    ) -> dict:
        if not isinstance(snap, dict):
            return snap
        if snap.get("market_source") != "BITGET_PUBLIC":
            return snap
        if os.environ.get("LOCAL_RESEARCH_OFFLINE") == "1" or os.environ.get("KSTEP_PUBLIC_MARKET_OVERLAY", "1") == "0":
            return snap
        self.start()
        out = dict(snap)
        core_sym = str(out.get("symbol") or "BTCUSDT").upper()
        req_sym = api_symbol(requested_symbol) if requested_symbol else None
        extra = {core_sym}
        if req_sym:
            extra.add(req_sym)
        for p in out.get("positions") or []:
            if isinstance(p, dict) and p.get("symbol"):
                extra.add(str(p["symbol"]).upper())
        for p in (out.get("real_account") or {}).get("positions") or []:
            if isinstance(p, dict) and p.get("symbol"):
                extra.add(str(p["symbol"]).upper())

        if include_catalog:
            core_tickers = dict(out.get("tickers") or {})
            ticker = out.get("ticker")
            if isinstance(ticker, dict) and ticker.get("last") is not None:
                core_tickers[core_sym] = {
                    **(core_tickers.get(core_sym) or {}), **ticker,
                    "fresh": ticker.get("fresh", bool(out.get("market_fresh"))),
                }
            catalog = self.build_symbols_catalog(out.get("symbols"), extra_symbols=extra, core_tickers=core_tickers)
            if catalog:
                out["symbols"] = catalog

        specs = dict(out.get("instrument_specs") or {})
        for s in extra:
            if s not in specs:
                sp = self.get_spec(s)
                if sp:
                    specs[s] = sp
        if specs:
            out["instrument_specs"] = specs

        if req_sym and req_sym != core_sym:
            self.ensure_symbol(req_sym)
            view = self.get_symbol_view(req_sym)
            if view["spec"]:
                out.setdefault("instrument_specs", {})[req_sym] = view["spec"]
            out["symbol"] = req_sym
            out["active_symbol"] = req_sym
            out["ticker"] = view["ticker"]
            out["asks"] = view["asks"]
            out["bids"] = view["bids"]
            out["charts"] = view["charts"]
            out["bars"] = view["bars"]
            out["mini"] = view["mini"]
            out["market_fresh"] = bool(out.get("market_fresh") and view["fresh"])
            tickers_map = dict(out.get("tickers") or {})
            tickers_map[req_sym] = dict(
                view["ticker"], asks=view["asks"], bids=view["bids"]
            )
            out["tickers"] = tickers_map
            # Legacy single-symbol PAPER core cannot place orders for other symbols: lock PAPER form safely.
            form = dict(out.get("form") or {})
            form["symbol"] = req_sym
            form["enabled"] = False
            if view["ticker"].get("last") is not None:
                form["price"] = str(view["ticker"]["last"])
            if view["spec"].get("quantityMultiplier"):
                form["quantityStep"] = view["spec"]["quantityMultiplier"]
            out["form"] = form
            out["_overlay_symbol"] = True
        return out

    def close(self):
        with self.lock:
            self.stop.set()
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
        for t in self._threads:
            t.join(timeout=3)


class PublicMarketOverlay:
    """Transparently wraps an upstream core callable with PublicMarketFeed."""

    def __init__(self, upstream, feed: PublicMarketFeed, *, include_default_catalog: bool = True):
        self.upstream = upstream
        self.feed = feed
        self.include_default_catalog = include_default_catalog
        self._core_is_legacy_single: bool | None = None
        self._core_symbol: str = "BTCUSDT"

    def _detect_legacy(self, snap: dict):
        if isinstance(snap, dict) and snap.get("environment") == "PAPER":
            self._core_symbol = str(snap.get("symbol") or "BTCUSDT").upper()
            if self._core_is_legacy_single is None:
                self._core_is_legacy_single = not isinstance(snap.get("symbols"), list)

    def __call__(self, method: str, path: str, body=None):
        parsed = urlsplit(path)
        query = parse_qs(parsed.query)
        sym_arg = query.get("symbol", [None])[0]

        if method == "GET" and parsed.path == "/v1/snapshot":
            if sym_arg:
                try:
                    clean_sym = api_symbol(sym_arg)
                except ValueError:
                    raise HTTPException(400, "不支持的合约代码") from None
                try:
                    raw = self.upstream(method, path, body)
                except HTTPException:
                    # If upstream rejected an unknown symbol on a public core, fall back to default core snapshot + public overlay.
                    raw = self.upstream("GET", "/v1/snapshot", None)
                    if not isinstance(raw, dict) or raw.get("market_source") != "BITGET_PUBLIC":
                        raise
                self._detect_legacy(raw)
                return self.feed.overlay_snapshot(raw, requested_symbol=clean_sym)
            raw = self.upstream(method, path, body)
            self._detect_legacy(raw)
            return self.feed.overlay_snapshot(raw, include_catalog=self.include_default_catalog)

        # Protect legacy single-symbol PAPER cores from mis-routed non-BTC manual orders / previews.
        if (
            self._core_is_legacy_single
            and method == "POST"
            and isinstance(body, dict)
            and body.get("view", "PAPER") == "PAPER"
            and not str(body.get("action") or "").startswith("real.")
        ):
            action = body.get("action")
            ticket = body.get("ticket") if isinstance(body.get("ticket"), dict) else {}
            req_sym = (ticket.get("symbol") or body.get("symbol") or "").upper()
            if req_sym and req_sym != self._core_symbol:
                if action == "ticket.preview":
                    spec = self.feed.get_spec(req_sym) or {}
                    view = self.feed.get_symbol_view(req_sym)
                    return dict(
                        form=dict(
                            mode=ticket.get("mode", "crossed"),
                            operation=ticket.get("operation", "open"),
                            type=ticket.get("type", "limit"),
                            symbol=req_sym,
                            price=str(view["ticker"].get("last") or ""),
                            quantity=str(ticket.get("quantity") or ""),
                            quantityStep=spec.get("quantityMultiplier", "0.0001"),
                            enabled=False,
                        ),
                        context=dict(
                            server_id=body.get("server_id"),
                            engine_epoch=body.get("engine_epoch"),
                            environment="PAPER",
                            account_id=body.get("account_id", "SIM"),
                            request_id=body.get("request_id"),
                        ),
                    )
                if action in {"manual.order", "manual.cancel_all", "strategy.create"}:
                    raise HTTPException(
                        400,
                        f"当前运行中的模拟账户核心仅支持 {self._core_symbol} 交易；{req_sym} 支持实时行情与 K 线查看",
                    )

        return self.upstream(method, path, body)
