from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import requests
from vnpy.trader.object import AccountData
from .margin import optional_number


class PrivateRequestRejected(RuntimeError):
    """An explicit exchange business rejection, safe to distinguish from unknown."""


class PrivateWriteCancelled(RuntimeError):
    """A cooperative STOP was observed before any transport send."""


OPENING_WRITE_GUARD=ContextVar('bitget_opening_write_guard',default=None)


class OrderOutcomeUnknown(RuntimeError):
    """A mutating request may have reached Bitget but no response was received."""


@dataclass(frozen=True)
class CoinAssetSnapshot:
    """Coin quantities from UTA assets[]; never USD collateral substitutes."""
    coin: str
    balance: float | None = None
    available: float | None = None
    equity: float | None = None
    usd_value: float | None = None
    locked: float | None = None


@dataclass(frozen=True)
class ActualAccountSnapshot:
    equity: float
    effective_equity: float | None
    unrealized_pnl: float | None
    maintenance_margin: float | None = None
    initial_margin: float | None = None
    margin_ratio: float | None = None
    position_margin_ratio: float | None = None
    account_leverage: float | None = None
    position_value: float | None = None
    assets: tuple[CoinAssetSnapshot, ...] = ()
    usdt_equity: float | None = None
    usdt_unrealized_pnl: float | None = None
    usdt_equity_raw: str | None = None
    usdt_unrealized_pnl_raw: str | None = None

    def coin_asset(self, coin: str) -> CoinAssetSnapshot | None:
        return next((item for item in self.assets if item.coin == coin), None)


class BitgetPrivateClient:
    """Signed Bitget UTA V3 REST client used by the explicitly enabled live route."""

    def __init__(
        self, key: str, secret: str, passphrase: str, *, demo: bool = False
    ) -> None:
        self.key = key
        self.secret = secret
        self.passphrase = passphrase
        self.demo = bool(demo)
        self.base_url = os.getenv("BITGET_REST_URL", "https://api.bitget.com").rstrip("/")
        self.session = requests.Session()
        self.lock = threading.Lock()
        configured_rate = float(os.getenv("BITGET_PRIVATE_REST_RATE", "15"))
        self.requests_per_second = min(max(configured_rate, 1.0), 15.0)
        self.next_request_at = 0.0
        self.preview_lock = threading.Lock()
        self.next_preview_at = 0.0
        self.session.headers.update({"Content-Type": "application/json", "locale": "zh-CN"})
        if self.demo:
            self.session.headers["paptrading"] = "1"

    @classmethod
    def from_env(cls, *, demo: bool = False) -> "BitgetPrivateClient":
        prefix = "BITGET_DEMO_API_" if demo else "BITGET_API_"
        values = [
            os.getenv(prefix + "KEY", "").strip(),
            os.getenv(prefix + "SECRET", "").strip(),
            os.getenv(prefix + "PASSPHRASE", "").strip(),
        ]
        if not all(values):
            raise RuntimeError(f".env 未配置完整的 {prefix}KEY/SECRET/PASSPHRASE")
        return cls(*values, demo=demo)

    def get_account_assets(self) -> dict:
        return self.request("GET", "/api/v3/account/assets")

    def get_funding_assets(self) -> list:
        return self.request("GET", "/api/v3/account/funding-assets")

    def get_max_transferable(self, coin='USDT') -> dict:
        return self.request('GET','/api/v3/account/max-transferable',params=dict(coin=coin))

    def transfer(self,payload: dict) -> dict:
        return self.request('POST','/api/v3/account/transfer',payload=payload)

    def get_account_info(self) -> dict:
        return self.request("GET", "/api/v3/account/info")

    def get_account_settings(self) -> dict:
        return self.request("GET", "/api/v3/account/settings")

    def get_max_open_available(self, payload: dict[str, Any]) -> dict:
        """Read-only UTA trade endpoint; its 5/s limit is separate from REST."""
        with self.preview_lock:
            delay = self.next_preview_at - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.next_preview_at = time.monotonic() + .25
            return self.request("POST", "/api/v3/account/max-open-available", payload=payload)

    def preview_leverage(self, payload: dict[str, Any]) -> dict:
        return self.request("GET", "/api/v3/account/pre-set-leverage", params=payload)

    def set_leverage(self, payload: dict[str, Any]):
        return self.request("POST", "/api/v3/account/set-leverage", payload=payload)

    def set_margin(self, payload: dict[str, Any]):
        return self.request("POST", "/api/v3/account/set-margin", payload=payload)

    def get_positions(self, category: str, symbol: str | None = None) -> dict:
        params = {"category": category}
        if symbol:
            params["symbol"] = symbol
        return self.request("GET", "/api/v3/position/current-position", params=params)

    def get_position_history(self, category: str, start_time: int, end_time: int,
                             cursor: str | None = None) -> dict:
        params = dict(category=category, startTime=str(start_time), endTime=str(end_time), limit="100")
        if cursor:
            params["cursor"] = cursor
        return self.request("GET", "/api/v3/position/history-position", params=params)

    def place_order(self, payload: dict[str, Any]) -> dict:
        return self.request("POST", "/api/v3/trade/place-order", payload=payload)

    def cancel_order(
        self, *, order_id: str | None = None, client_oid: str | None = None
    ) -> dict:
        payload: dict[str, str] = {"category": "USDT-FUTURES"}
        if order_id:
            payload["orderId"] = order_id
        elif client_oid:
            payload["clientOid"] = client_oid
        else:
            raise ValueError("撤单必须提供 orderId 或 clientOid")
        return self.request("POST", "/api/v3/trade/cancel-order", payload=payload)

    def get_order_info(
        self, *, order_id: str | None = None, client_oid: str | None = None
    ) -> dict:
        params: dict[str, str] = {}
        if order_id:
            params["orderId"] = order_id
        elif client_oid:
            params["clientOid"] = client_oid
        else:
            raise ValueError("查询委托必须提供 orderId 或 clientOid")
        return self.request("GET", "/api/v3/trade/order-info", params=params)

    def get_unfilled_orders(self, category: str) -> dict:
        return self.request(
            "GET", "/api/v3/trade/unfilled-orders",
            params={"category": category, "limit": "100"},
        )

    def get_fills(self, category: str, start_time: int | None = None,
                  end_time: int | None = None, cursor: str | None = None) -> dict:
        params = {"category": category, "limit": "100"}
        if start_time is not None:
            params["startTime"] = str(start_time)
        if end_time is not None:
            params["endTime"] = str(end_time)
        if cursor:
            params["cursor"] = cursor
        return self.request("GET", "/api/v3/trade/fills", params=params)

    def get_order_history(self, category: str) -> dict:
        return self.request('GET','/api/v3/trade/history-orders',params=dict(category=category,limit='100'))

    def get_financial_records(self, category: str, start_time: int, end_time: int,
                              cursor: str | None = None) -> dict:
        params = dict(category=category, startTime=str(start_time), endTime=str(end_time), limit="100")
        if cursor:
            params["cursor"] = cursor
        return self.request("GET", "/api/v3/account/financial-records", params=params)

    def request(
        self, method: str, path: str, *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        method = method.upper()
        reconcile_hint = (
            "必须查询理财资产与赎回结果核对，禁止重复提交"
            if path.startswith("/api/v3/earn/")
            else "必须读取账户设置和仓位核对，禁止重复提交"
            if path.startswith("/api/v3/account/")
            else "必须按 clientOid/orderId 对账"
        )
        query = urlencode(params or {})
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False) if payload is not None else ""
        with self.lock:
            now = time.monotonic()
            if now < self.next_request_at:
                time.sleep(self.next_request_at - now)
            self.next_request_at = time.monotonic() + 1 / self.requests_per_second

            # Sign only after waiting so queued requests never use a stale timestamp.
            timestamp = str(int(time.time() * 1000))
            prehash = f"{timestamp}{method}{path}"
            if query:
                prehash += "?" + query
            prehash += body
            signature = base64.b64encode(
                hmac.new(
                    self.secret.encode("utf-8"), prehash.encode("utf-8"), hashlib.sha256
                ).digest()
            ).decode("ascii")
            guard=OPENING_WRITE_GUARD.get()
            if method=='POST' and path in {'/api/v3/trade/place-order','/api/v3/account/set-leverage','/api/v3/account/set-margin','/api/v3/earn/savings/redeem'} and guard is not None and not guard():
                raise PrivateWriteCancelled('停止信号在发送前到达，请求未发送')
            try:
                response = self.session.request(
                    method,
                    self.base_url + path + ("?" + query if query else ""),
                    headers={
                        "ACCESS-KEY": self.key,
                        "ACCESS-SIGN": signature,
                        "ACCESS-TIMESTAMP": timestamp,
                        "ACCESS-PASSPHRASE": self.passphrase,
                    },
                    data=body.encode("utf-8") if payload is not None else None,
                    timeout=(6, 15),
                )
            except requests.RequestException as exc:
                if method == "POST":
                    raise OrderOutcomeUnknown(
                        f"{path} 网络结果未知，{reconcile_hint}"
                    ) from exc
                raise
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            ambiguous_code = False
            if method == "POST":
                try:
                    error_body = response.json()
                    ambiguous_code = isinstance(error_body, dict) and error_body.get("code") in {"40010", "40725", "45001"}
                except (ValueError, requests.JSONDecodeError):
                    pass
            if method == "POST" and (response.status_code >= 500 or response.status_code in {408, 409} or ambiguous_code):
                raise OrderOutcomeUnknown(
                    f"{path} 返回 HTTP {response.status_code}，结果未知，"
                    f"{reconcile_hint}"
                ) from exc
            try:
                rejected=response.json()
            except (ValueError,requests.JSONDecodeError):rejected=None
            if response.status_code<500 and response.status_code not in {408,409} and isinstance(rejected,dict) and rejected.get('code') not in {None,'00000','40010','40725','45001'}:
                message=f"Bitget {rejected.get('code')}: {rejected.get('msg')}"
                for sensitive in (self.key,self.secret,self.passphrase):
                    if sensitive:message=message.replace(sensitive,'[redacted]')
                raise PrivateRequestRejected(message[:300]) from None
            raise
        try:
            document = response.json()
        except (ValueError, requests.JSONDecodeError) as exc:
            if method == "POST":
                raise OrderOutcomeUnknown(
                    f"{path} 返回内容无法解析，结果未知，{reconcile_hint}"
                ) from exc
            raise
        if not isinstance(document, dict) or "code" not in document:
            if method == "POST":
                raise OrderOutcomeUnknown(f"{path} 返回结构无效，结果未知，{reconcile_hint}")
            raise RuntimeError(f"{path} 返回结构无效")
        if method == "POST" and document.get("code") in {"40010", "40725", "45001"}:
            raise OrderOutcomeUnknown(f"{path} 返回 {document['code']}，结果未知，{reconcile_hint}")
        if document.get("code") != "00000":
            message=f"Bitget {document.get('code')}: {document.get('msg')}"
            for sensitive in (self.key,self.secret,self.passphrase):
                if sensitive:message=message.replace(sensitive,'[redacted]')
            raise PrivateRequestRejected(message[:300])
        return document.get("data")

    def close(self) -> None:
        self.session.close()


def private_list_rows(data: Any, resource: str) -> list[dict[str, Any]]:
    """Accept explicit null collections without hiding an invalid account snapshot."""
    if not isinstance(data, dict) or "list" not in data:
        raise RuntimeError(f"Bitget {resource}响应结构异常：缺少 list，未完成账户对账")
    rows = data["list"]
    if rows is None:
        return []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise RuntimeError(f"Bitget {resource}响应结构异常：list 必须为列表，未完成账户对账")
    return rows


_CLOSING_TRADE_SIDES = frozenset({
    "close", "close_long", "close_short", "reduce_close_long", "reduce_close_short",
    "burst_close_long", "burst_close_short", "offset_close_long", "offset_close_short",
    "delivery_close_long", "delivery_close_short", "dte_sys_adl_close_long", "dte_sys_adl_close_short",
    "dte_migrate_position_close_long", "dte_migrate_position_close_short",
    "dte_rebase_close_long", "dte_rebase_close_short", "reduce_buy_single", "reduce_sell_single",
    "burst_buy_single", "burst_sell_single", "delivery_sell_single", "delivery_buy_single",
    "dte_sys_adl_buy_in_single_side_mode", "dte_sys_adl_sell_in_single_side_mode",
})


def is_closing_trade_side(value):
    side = str(value or "").lower()
    return side in _CLOSING_TRADE_SIDES


def fill_account_amounts(row):
    """Preserve fill costs in their original currencies and close-only P&L."""
    fees = row.get("feeDetail")
    details = []
    if isinstance(fees, list):
        for fee in fees:
            if not isinstance(fee, dict):
                continue
            coin, amount = fee.get("feeCoin"), optional_number(fee.get("fee"))
            if isinstance(coin, str) and coin and amount is not None:
                details.append({"coin": coin, "amount": amount})
    side = str(row.get("tradeSide") or "")
    opening = side in {"open", "open_long", "open_short"}
    closing = is_closing_trade_side(side)
    realized = optional_number(row.get("execPnl")) if closing else None
    return dict(realized=realized, fee_details=details, opening=opening, closing=closing,
                fee_details_complete=isinstance(fees, list) and len(details) == len(fees))


def parse_actual_account(data: dict) -> ActualAccountSnapshot:
    if not isinstance(data, dict) or optional_number(data.get("accountEquity")) is None:
        raise ValueError("账户权益缺失或无效，未应用账户快照")
    equity = float(data["accountEquity"])
    effective = optional_number(data.get("effEquity"))
    rows = data.get("assets", [])
    if not isinstance(rows, list):
        raise ValueError("币种资产列表无效，未应用账户快照")
    assets = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("coin"), str) or not row["coin"]:
            raise ValueError("币种资产身份无效")
        coin = row["coin"]
        if coin in seen:
            raise ValueError("币种资产重复，未应用账户快照")
        seen.add(coin)
        assets.append(CoinAssetSnapshot(coin, optional_number(row.get("balance")),
                     optional_number(row.get("available")), optional_number(row.get("equity")),
                     optional_number(row.get("usdValue")), optional_number(row.get("locked"))))
    return ActualAccountSnapshot(
        equity=equity,
        effective_equity=effective,
        unrealized_pnl=optional_number(data.get("unrealisedPnl")),
        maintenance_margin=optional_number(data.get("mmr")),
        initial_margin=optional_number(data.get("imr")),
        margin_ratio=optional_number(data.get("mgnRatio")),
        position_margin_ratio=optional_number(data.get("positionMgnRatio")),
        account_leverage=optional_number(data.get("leverage")),
        position_value=optional_number(data.get("positionValue")),
        assets=tuple(assets),
        usdt_equity_raw=str(data["usdtEquity"]) if data.get("usdtEquity") is not None else None,
        usdt_unrealized_pnl_raw=str(data["usdtUnrealisedPnl"]) if data.get("usdtUnrealisedPnl") is not None else None,
        usdt_equity=optional_number(data.get("usdtEquity")),
        usdt_unrealized_pnl=optional_number(data.get("usdtUnrealisedPnl")),
    )


def actual_account_data(data: dict, *, environment="REAL") -> AccountData:
    snapshot = parse_actual_account(data)
    account = AccountData(
        gateway_name="BITGET",
        accountid="SIMULATED-USD" if environment == "SIMULATED" else "DEMO-USD" if environment == "DEMO" else "REAL-USD",
        balance=snapshot.equity,
        # Effective collateral is not spendable cash; its difference from equity
        # is not frozen cash either. Native optional fields remain unknown.
        frozen=float("nan"),
    )
    account.extra = {"bitget_risk": snapshot, "environment": environment, "currency": "USD"}
    return account
