"""Order-book history of the running terminal: one snapshot a second per market, kept in memory.

It feeds the depth heatmap. Nothing here is recorded to disk (the recorder task does that), so the
history starts when the terminal starts and a gap in the feed is a gap here too.
"""
from __future__ import annotations

import json
import re
from collections import deque

from aiohttp import web

KEEP_S = 1800                                   # snapshots kept per market: 30 minutes at one a second
KEEP_TRADES = 20_000                            # and no more trades than this in those 30 minutes
MARKET_RE = re.compile(r"^KRW-[A-Z0-9]{1,15}$")


def sample(hist: deque, ts_ms: int, asks: list, bids: list) -> bool:
    """Append the book for this second unless that second already has one. The lists are stored, not copied:
    the engine replaces them on every message and never edits them in place."""
    sec = ts_ms // 1000
    if hist and hist[-1][0] >= sec:
        return False
    hist.append((sec, asks, bids))
    return True


def keep_trade(hist: deque, t: dict) -> None:
    """Append a trade and drop the ones older than the snapshots, so that the map shows trades over its whole width."""
    hist.append(t)
    while hist[0]["ts"] < t["ts"] - KEEP_S * 1000:
        hist.popleft()


def rows_since(hist, since: int, limit: int) -> list[list]:
    """[t, ask_prices, ask_sizes, bid_prices, bid_sizes] for snapshots after `since`, oldest first, at most `limit` newest."""
    out = [[t, [p for p, _ in a], [s for _, s in a], [p for p, _ in b], [s for _, s in b]] for t, a, b in hist if t > since]
    return out[-limit:]


def walls(asks: list, bids: list, n: int = 8) -> list[dict]:
    """The n largest resting levels by KRW value in the current book, with their distance from the mid price."""
    if not asks or not bids:
        return []
    mid = (asks[0][0] + bids[0][0]) / 2
    levels = [("ask", p, s) for p, s in asks] + [("bid", p, s) for p, s in bids]
    levels.sort(key=lambda x: -x[1] * x[2])
    return [{"side": side, "price": p, "size": s, "krw": p * s, "gap": p / mid - 1} for side, p, s in levels[:n]]


def parse_query(q) -> tuple[str, int, int]:
    market = q.get("market", "")
    if not MARKET_RE.match(market):
        raise web.HTTPBadRequest(text="market은 KRW-BTC 형식이어야 합니다")
    try:
        since, limit = int(q.get("since", "0")), int(q.get("limit", "900"))
    except ValueError:
        raise web.HTTPBadRequest(text="since와 limit은 정수여야 합니다") from None
    if since < 0 or not 1 <= limit <= KEEP_S:
        raise web.HTTPBadRequest(text=f"limit은 1~{KEEP_S}여야 합니다")
    return market, since, limit


async def depth_handler(request: web.Request) -> web.Response:
    market, since, limit = parse_query(request.query)
    m = request.app["engine"].markets.get(market)
    if m is None:
        raise web.HTTPNotFound(text="이 터미널이 구독하지 않는 종목입니다")
    body = {"market": market, "rows": rows_since(m.depth_hist, since, limit), "walls": walls(m.asks, m.bids),
            "trades": [[t["ts"], t["p"], t["v"], t["b"]] for t in m.trade_hist if t["ts"] > since * 1000],
            "markets": list(request.app["engine"].markets)}
    return web.json_response(body, dumps=lambda o: json.dumps(o, ensure_ascii=False, allow_nan=False))


def routes() -> list[tuple[str, str, object]]:
    return [("GET", "/api/v1/market/depth", depth_handler)]
