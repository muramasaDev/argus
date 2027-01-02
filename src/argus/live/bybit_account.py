"""Read-only view of the real Bybit unified account for the terminal.

One signed GET to one endpoint, the wallet balance. There is no order, transfer or withdrawal call in
this module and no way to send another path or method through it. Facts below were read from
bybit-exchange.github.io/docs/v5 (guide, account/wallet-balance) on 2026-12-31: the sign string of a GET
is timestamp + api key + recv_window + query string, HMAC-SHA256 as lowercase hex, and the totals of the
answer are in USD. First answered by the real exchange on 2026-12-31 with a read-only key; every test uses a fake transport.

Keys come from the environment only and are never logged, printed or put in an error.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import time
from typing import Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "https://api.bybit.com"
PATH = "/v5/account/wallet-balance"
QUERY = "accountType=UNIFIED"
RECV_WINDOW = "5000"
ENV_KEY, ENV_SECRET = "ARGUS_BYBIT_KEY", "ARGUS_BYBIT_SECRET"
POLL_SECONDS = 15


class BybitError(Exception):
    def __init__(self, status: int, code: int, message: str):
        super().__init__(f"{status} retCode {code}: {message}")
        self.status, self.code = status, code


def sign(secret: str, timestamp_ms: int, api_key: str, recv_window: str, query: str) -> str:
    """Signature of a GET: HMAC-SHA256 over timestamp + api key + recv_window + query string, lowercase hex."""
    return hmac.new(secret.encode(), f"{timestamp_ms}{api_key}{recv_window}{query}".encode(), hashlib.sha256).hexdigest()


def _http(url: str, headers: dict) -> tuple[int, object]:
    req = Request(url, headers=headers, method="GET")
    try:
        with urlopen(req, timeout=10) as r:
            return r.status, json.load(r)
    except HTTPError as e:
        try:
            data = json.load(e)
        except ValueError:
            data = {}
        return e.code, data


Transport = Callable[[str, dict], tuple[int, object]]


class BybitReadOnly:
    """Can ask for the wallet balance and nothing else."""

    def __init__(self, api_key: str, secret: str, transport: Transport = _http, clock: Callable[[], float] = time.time):
        self._key, self._secret, self._send, self._clock = api_key, secret, transport, clock

    def __repr__(self) -> str:
        return "BybitReadOnly(keys hidden)"

    @classmethod
    def from_env(cls, transport: Transport = _http) -> "BybitReadOnly":
        k, s = os.environ.get(ENV_KEY), os.environ.get(ENV_SECRET)
        if not k or not s:
            raise RuntimeError(f"set {ENV_KEY} and {ENV_SECRET} in the environment")
        return cls(k, s, transport)

    def _hide(self, text: str) -> str:
        """A rejected signature is answered with the signed string, which holds the API key: take both keys out."""
        return text.replace(self._key, "***").replace(self._secret, "***")[:200]

    def wallet_balance(self) -> dict:
        """The whole answer of GET /v5/account/wallet-balance for the unified account."""
        ts = int(self._clock() * 1000)
        headers = {"X-BAPI-API-KEY": self._key, "X-BAPI-TIMESTAMP": str(ts), "X-BAPI-RECV-WINDOW": RECV_WINDOW,
                   "X-BAPI-SIGN": sign(self._secret, ts, self._key, RECV_WINDOW, QUERY), "accept": "application/json"}
        status, data = self._send(f"{BASE}{PATH}?{QUERY}", headers)
        if not isinstance(data, dict):
            raise BybitError(status, -1, "응답 형식이 예상과 다릅니다")
        code = data.get("retCode")
        if status >= 400 or code != 0:          # Bybit reports most failures as HTTP 200 with a non-zero retCode
            raise BybitError(status, code if isinstance(code, int) else -1, self._hide(str(data.get("retMsg", ""))))
        return data


def _num(x: object) -> float:
    """Bybit sends numbers as strings, and an empty string where a field does not apply."""
    return float(x) if x not in (None, "") else 0.0


def summary(response: dict, now_ms: int) -> dict:
    """The balance as the terminal shows it: account totals in USD and every coin that holds something."""
    accounts = (response.get("result") or {}).get("list") or []
    if not accounts:
        raise ValueError("응답에 통합거래계좌(UNIFIED) 잔고가 없습니다")
    acct = accounts[0]
    coins = []
    for c in acct.get("coin") or []:
        qty, equity = _num(c.get("walletBalance")), _num(c.get("equity"))
        if qty == 0 and equity == 0:
            continue
        coins.append({"coin": c["coin"], "qty": qty, "equity": equity, "usd_value": _num(c.get("usdValue")),
                      "locked": _num(c.get("locked")), "upl": _num(c.get("unrealisedPnl"))})
    coins.sort(key=lambda c: -c["usd_value"])
    return {"linked": True, "ts": now_ms, "total_equity": _num(acct.get("totalEquity")),
            "wallet_balance": _num(acct.get("totalWalletBalance")), "available": _num(acct.get("totalAvailableBalance")),
            "perp_upl": _num(acct.get("totalPerpUPL")), "coins": coins, "error": None}


class BybitWatch:
    """Keeps the latest summary. `wallet_balance` is the only thing it can call on the exchange account."""

    def __init__(self, wallet_balance: Callable[[], dict]):
        self._balance = wallet_balance
        self.state: dict = {"linked": True, "ts": None, "error": "아직 조회하지 않았습니다"}

    def refresh(self) -> dict:
        try:
            self.state = summary(self._balance(), int(time.time() * 1000))
        except Exception as e:  # shown in the panel; the previous numbers are kept and marked stale by their time
            self.state = {**self.state, "error": f"{type(e).__name__}: {e}"[:200]}
        return self.state

    async def keep_refreshing(self) -> None:
        while True:
            await asyncio.to_thread(self.refresh)
            await asyncio.sleep(POLL_SECONDS)
