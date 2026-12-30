"""Read-only view of the real Upbit account for the terminal.

It is given one function that lists balances and nothing else, so no code path here can place,
change or cancel an order. Keys never reach this module.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TICKER_URL = "https://api.upbit.com/v1/ticker"
POLL_SECONDS = 15


def public_prices(markets: list[str]) -> dict[str, float]:
    """Last trade price of each market from the public ticker. A market that does not exist fails the whole call."""
    if not markets:
        return {}
    req = Request(f"{TICKER_URL}?{urlencode({'markets': ','.join(markets)})}", headers={"accept": "application/json"})
    with urlopen(req, timeout=10) as r:
        return {x["market"]: float(x["trade_price"]) for x in json.loads(r.read())}


def snapshot(rows: list[dict], prices: dict[str, float], now_ms: int) -> dict:
    """Balances as the terminal shows them. A coin without a KRW price keeps value None and is left out of the total."""
    krw, coins = 0.0, []
    for r in rows:
        qty = float(r.get("balance") or 0) + float(r.get("locked") or 0)
        if r.get("currency") == "KRW":
            krw = qty
            continue
        if qty <= 0:
            continue
        px = prices.get(f"KRW-{r['currency']}")
        avg = float(r.get("avg_buy_price") or 0)
        coins.append({"currency": r["currency"], "qty": qty, "avg_px": avg or None, "px": px,
                      "value": qty * px if px is not None else None,
                      "ret": px / avg - 1 if px is not None and avg > 0 else None})
    coins.sort(key=lambda c: -(c["value"] or 0))
    return {"linked": True, "ts": now_ms, "krw": krw, "coins": coins,
            "coin_value": sum(c["value"] for c in coins if c["value"] is not None),
            "total": krw + sum(c["value"] for c in coins if c["value"] is not None),
            "unpriced": [c["currency"] for c in coins if c["value"] is None], "error": None}


class AccountWatch:
    """Keeps the latest snapshot. `list_balances` is the only thing it can call on the exchange account."""

    def __init__(self, list_balances: Callable[[], list[dict]], prices: Callable[[list[str]], dict[str, float]] = public_prices,
                 listed: Callable[[], set[str]] | None = None):
        self._list, self._prices, self._listed = list_balances, prices, listed
        self.state: dict = {"linked": True, "ts": None, "error": "아직 조회하지 않았습니다"}

    def refresh(self) -> dict:
        try:
            rows = self._list()
            want = [f"KRW-{r['currency']}" for r in rows if r.get("currency") != "KRW"
                    and float(r.get("balance") or 0) + float(r.get("locked") or 0) > 0]
            if self._listed is not None:               # asking for an unlisted market fails the whole ticker call
                ok = self._listed()
                want = [m for m in want if m in ok]
            self.state = snapshot(rows, self._prices(want), int(time.time() * 1000))
        except Exception as e:  # shown in the panel; the previous numbers are kept and marked stale by their time
            self.state = {**self.state, "error": f"{type(e).__name__}: {e}"[:200]}
        return self.state

    async def keep_refreshing(self) -> None:
        while True:
            await asyncio.to_thread(self.refresh)
            await asyncio.sleep(POLL_SECONDS)
