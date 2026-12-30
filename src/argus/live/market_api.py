"""Market-wide data for the terminal's overview, multi-chart and scanner views.

Everything here is public Upbit data fetched without keys. Candles are passed through as the exchange
returns them: a period without trades has no candle and none is made up.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from aiohttp import web

MARKET_RE = re.compile(r"^KRW-[A-Z0-9]{1,15}$")
UNITS = {"1": "minutes/1", "3": "minutes/3", "5": "minutes/5", "15": "minutes/15", "30": "minutes/30",
         "60": "minutes/60", "240": "minutes/240", "D": "days", "W": "weeks"}
MAX_COUNT = 600
CANDLE_TTL_S = 2.0
TICKER_POLL_S = 5.0
LISTING_TTL_S = 3600.0


def _get(path: str, params: dict) -> list:
    """Public GET through the shared, rate-limited helper (it backs off on HTTP 429 instead of failing)."""
    from argus.data import daily

    return daily.get("/" + path, params)


def normalize_candles(raw: list[dict]) -> list[dict]:
    """Exchange rows (newest first) to chart rows (oldest first, time = bar open in UTC seconds)."""
    out = {}
    for r in raw:
        t = int(r["timestamp"] // 1000) if "candle_date_time_utc" not in r else _utc_seconds(r["candle_date_time_utc"])
        out[t] = {"time": t, "open": r["opening_price"], "high": r["high_price"], "low": r["low_price"],
                  "close": r["trade_price"], "volume": r["candle_acc_trade_volume"], "value": r["candle_acc_trade_price"]}
    return [out[t] for t in sorted(out)]


def _utc_seconds(s: str) -> int:
    from datetime import datetime, timezone

    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


def fetch_candles(market: str, unit: str, count: int, get=_get) -> list[dict]:
    """Up to `count` most recent candles, paging backwards 200 at a time."""
    rows, to = [], None
    while len(rows) < count:
        params = {"market": market, "count": min(200, count - len(rows))}
        if to:
            params["to"] = to
        page = get(f"candles/{UNITS[unit]}", params)
        if not page:
            break
        rows += page
        to = page[-1]["candle_date_time_utc"] + "Z"      # exclusive upper bound for the next page
        if len(page) < params["count"]:
            break
    return normalize_candles(rows)


class MarketData:
    """Caches the listing, the all-market ticker and recent candle requests."""

    def __init__(self, get=_get, clock=time.monotonic):
        self._get, self._clock = get, clock
        self._names: dict[str, dict] = {}
        self._names_at = -1e18
        self.tickers: list[dict] = []
        self.tickers_at: float | None = None      # wall-clock ms of the last successful poll
        self.error: str | None = None
        self._candles: dict[tuple, tuple[float, list]] = {}

    def listing(self) -> dict[str, dict]:
        if self._clock() - self._names_at > LISTING_TTL_S:
            rows = self._get("market/all", {"is_details": "true"})
            self._names = {r["market"]: {"name": r.get("korean_name", ""), "warning": (r.get("market_event") or {}).get("warning", False)}
                           for r in rows if r["market"].startswith("KRW-")}
            self._names_at = self._clock()
        return self._names

    def poll_tickers(self) -> list[dict]:
        names = self.listing()
        rows = self._get("ticker", {"markets": ",".join(sorted(names))})
        self.tickers = [{"market": r["market"], "name": names[r["market"]]["name"], "warning": names[r["market"]]["warning"],
                         "price": r["trade_price"], "change": r["signed_change_rate"], "value_24h": r["acc_trade_price_24h"],
                         "high": r["high_price"], "low": r["low_price"], "prev_close": r["prev_closing_price"]} for r in rows]
        self.tickers_at, self.error = time.time() * 1000, None
        return self.tickers

    async def keep_polling(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.poll_tickers)
            except Exception as e:      # shown in the overview; the last good snapshot stays with its time
                self.error = f"{type(e).__name__}: {e}"[:200]
            await asyncio.sleep(TICKER_POLL_S)

    def candles(self, market: str, unit: str, count: int) -> list[dict]:
        key, now = (market, unit, count), self._clock()
        hit = self._candles.get(key)
        if hit and now - hit[0] < CANDLE_TTL_S:
            return hit[1]
        rows = fetch_candles(market, unit, count, self._get)
        self._candles[key] = (now, rows)
        for k in [k for k, v in self._candles.items() if now - v[0] > 60]:
            del self._candles[k]
        return rows


def parse_candle_query(q) -> tuple[str, str, int]:
    market, unit = q.get("market", ""), q.get("unit", "1")
    if not MARKET_RE.match(market):
        raise web.HTTPBadRequest(text="market은 KRW-BTC 형식이어야 합니다")
    if unit not in UNITS:
        raise web.HTTPBadRequest(text=f"unit은 {', '.join(UNITS)} 중 하나여야 합니다")
    try:
        count = int(q.get("count", "300"))
    except ValueError:
        raise web.HTTPBadRequest(text="count는 정수여야 합니다") from None
    if not 1 <= count <= MAX_COUNT:
        raise web.HTTPBadRequest(text=f"count는 1 이상 {MAX_COUNT} 이하여야 합니다")
    return market, unit, count


def _json(o) -> web.Response:
    return web.json_response(o, dumps=lambda x: json.dumps(x, ensure_ascii=False))


async def markets_handler(request: web.Request) -> web.Response:
    md: MarketData = request.app["market_data"]
    return _json({"ts": md.tickers_at, "error": md.error, "markets": md.tickers})


async def candles_handler(request: web.Request) -> web.Response:
    market, unit, count = parse_candle_query(request.query)
    md: MarketData = request.app["market_data"]
    try:
        rows = await asyncio.to_thread(md.candles, market, unit, count)
    except Exception as e:
        raise web.HTTPBadGateway(text=f"거래소 조회 실패: {type(e).__name__}") from None
    return _json({"market": market, "unit": unit, "candles": rows})


def routes() -> list[tuple[str, str, object]]:
    return [("GET", "/api/markets", markets_handler), ("GET", "/api/candles", candles_handler)]


# ---- indicators and patterns on exchange candles at the requested timeframe ----

def _closed(rows: list[dict]) -> list[dict]:
    """Drop the newest candle: it is still forming, and a pattern or indicator value on it would change."""
    return rows[:-1]


def _params(q, skip: tuple[str, ...]) -> dict:
    from argus.analysis.indicators import BadInput

    out = {}
    for k, v in q.items():
        if k in skip:
            continue
        try:
            f = float(v)
        except ValueError:
            raise BadInput(f"{k} 값은 숫자여야 합니다") from None
        out[k] = int(f) if f.is_integer() else f
    return out


async def _analysis(request: web.Request, compute) -> web.Response:
    from argus.analysis.indicators import BadInput

    market, unit, count = parse_candle_query(request.query)
    md: MarketData = request.app["market_data"]
    try:
        rows = _closed(await asyncio.to_thread(md.candles, market, unit, count))
    except Exception as e:
        raise web.HTTPBadGateway(text=f"거래소 조회 실패: {type(e).__name__}") from None
    try:
        body = compute(rows)
    except BadInput as e:
        raise web.HTTPBadRequest(text=str(e)) from None
    return web.json_response({"market": market, "unit": unit, "bars": len(rows), **body},
                             dumps=lambda o: json.dumps(o, ensure_ascii=False, allow_nan=False))


async def patterns_handler(request: web.Request) -> web.Response:
    from argus.analysis import api, patterns

    q = request.query
    kinds = [k for k in q.get("kinds", "").split(",") if k] or None
    params = _params(q, ("market", "unit", "count", "kinds"))
    return await _analysis(request, lambda rows: {"patterns": api.detect_patterns(rows, kinds, params), "note_ko": patterns.NOTE_KO})


async def indicator_handler(request: web.Request) -> web.Response:
    from argus.analysis import api

    q = request.query
    ind = q.get("id", "")
    params = _params(q, ("market", "unit", "count", "id"))
    compute = (lambda rows: api.volume_profile(rows, params)) if ind == "volume_profile" else (lambda rows: api.indicator_series(rows, ind, params))
    return await _analysis(request, compute)


def analysis_routes() -> list[tuple[str, str, object]]:
    return [("GET", "/api/patterns", patterns_handler), ("GET", "/api/indicator", indicator_handler)]
