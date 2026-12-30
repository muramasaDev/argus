"""Upbit Exchange (private) API client: balances, order information, orders.

This is the only module that can send a real order, and it never decides to:
`place` refuses unless the caller hands it a permit from argus.exec.gate.
Facts below were read from docs.upbit.com on 2026-12-30 (auth, new-order,
get-order, cancel-order, get-balance, available-order-information,
user-request-guide, krw-market-info). On the real exchange only signing, the
read-only calls and one market buy and one market sell have been exercised
(docs/GO_LIVE.md); limit orders and cancel have not. Every test uses a fake transport.

Keys come from the environment only and are never logged or printed.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from typing import Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "https://api.upbit.com"
ENV_ACCESS, ENV_SECRET = "ARGUS_UPBIT_ACCESS_KEY", "ARGUS_UPBIT_SECRET_KEY"

# (lower bound of the price range, tick) from krw-market-info, highest range first.
KRW_TICKS = [(1_000_000, 1000), (500_000, 500), (100_000, 100), (50_000, 50), (10_000, 10), (5_000, 5), (100, 1),
             (10, 0.1), (1, 0.01), (0.1, 0.001), (0.01, 0.0001), (0.001, 0.00001), (0.0001, 0.000001),
             (0.00001, 0.0000001), (0, 0.00000001)]
MIN_ORDER_KRW = 5000


class UpbitError(Exception):
    def __init__(self, status: int, name: str, message: str):
        super().__init__(f"{status} {name}: {message}")
        self.status, self.name = status, name


def krw_tick(price: float) -> float:
    return next(t for lo, t in KRW_TICKS if price >= lo)


def fmt(x: float) -> str:
    """Decimal string without exponent or trailing zeros, at most 8 decimals."""
    return f"{x:.8f}".rstrip("0").rstrip(".")


def query_string(params: dict) -> str:
    """key=value pairs joined with &, in the given order, not URL-encoded (as the auth page specifies)."""
    return "&".join(f"{k}={v}" for k, v in params.items())


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def jwt_token(access: str, secret: str, query: str | None = None, nonce: str | None = None) -> str:
    payload = {"access_key": access, "nonce": nonce or str(uuid.uuid4())}
    if query:
        payload["query_hash"] = hashlib.sha512(query.encode()).hexdigest()
        payload["query_hash_alg"] = "SHA512"
    head = _b64(json.dumps({"alg": "HS512", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha512).digest()
    return f"{head}.{body}.{_b64(sig)}"


def _http(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, dict, object]:
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=10) as r:
            return r.status, dict(r.headers), json.load(r)
    except HTTPError as e:
        try:
            data = json.load(e)
        except ValueError:
            data = {}
        return e.code, dict(e.headers), data


Transport = Callable[[str, str, dict, "bytes | None"], tuple[int, dict, object]]


class UpbitPrivate:
    def __init__(self, access: str, secret: str, transport: Transport = _http):
        self._access, self._secret, self._send = access, secret, transport

    def __repr__(self) -> str:
        return "UpbitPrivate(keys hidden)"

    @classmethod
    def from_env(cls, transport: Transport = _http) -> "UpbitPrivate":
        a, s = os.environ.get(ENV_ACCESS), os.environ.get(ENV_SECRET)
        if not a or not s:
            raise RuntimeError(f"set {ENV_ACCESS} and {ENV_SECRET} in the environment")
        return cls(a, s, transport)

    def _call(self, method: str, path: str, params: dict | None = None):
        q = query_string(params) if params else None
        headers = {"Authorization": f"Bearer {jwt_token(self._access, self._secret, q)}", "accept": "application/json"}
        url, body = BASE + path, None
        if params and method == "POST":
            body = json.dumps(params).encode()
            headers["content-type"] = "application/json; charset=utf-8"
        elif params:
            url += "?" + q
        for attempt in range(3):
            status, _, data = self._send(method, url, headers, body)
            if status == 429 and method != "POST":  # an order is never re-sent automatically
                time.sleep(1 + attempt)
                continue
            break
        if status >= 400:
            err = data.get("error", {}) if isinstance(data, dict) else {}
            raise UpbitError(status, str(err.get("name", "unknown")), str(err.get("message", "")))
        return data

    # ---- read-only ----

    def accounts(self) -> list[dict]:
        return self._call("GET", "/v1/accounts")

    def chance(self, market: str) -> dict:
        return self._call("GET", "/v1/orders/chance", {"market": market})

    def order(self, uuid_: str | None = None, identifier: str | None = None) -> dict:
        return self._call("GET", "/v1/order", {"uuid": uuid_} if uuid_ else {"identifier": identifier})

    # ---- orders ----

    def place(self, permit: object, market: str, side: str, ord_type: str, *, volume: float | None = None,
              price: float | None = None, identifier: str | None = None, time_in_force: str | None = None) -> dict:
        """Send one order. `permit` must be a Permit issued by argus.exec.gate for exactly this order."""
        from argus.exec.gate import Permit

        if not isinstance(permit, Permit) or not permit.covers(market, side, ord_type, volume, price):
            raise PermissionError("no valid permit for this order")
        if (side, ord_type) not in {("bid", "price"), ("ask", "market"), ("bid", "limit"), ("ask", "limit")}:
            raise ValueError(f"unsupported order: {side} {ord_type}")
        p: dict = {"market": market, "side": side, "ord_type": ord_type}
        if volume is not None:
            p["volume"] = fmt(volume)
        if price is not None:
            p["price"] = fmt(price)
        if identifier:
            p["identifier"] = identifier
        if time_in_force:
            p["time_in_force"] = time_in_force
        permit.used = True
        return self._call("POST", "/v1/orders", p)

    def cancel(self, uuid_: str) -> dict:
        """Cancel a resting order. Takes no permit on purpose: a cancel can only remove exposure,
        and it has to keep working when the kill switch or a loss limit blocks new orders."""
        return self._call("DELETE", "/v1/order", {"uuid": uuid_})
