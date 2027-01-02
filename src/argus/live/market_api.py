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
PERP_RE = re.compile(r"^[A-Z0-9]{1,20}USDT$")      # a Bybit USDT perpetual; only the candle and indicator routes take one
UNITS = {"1": "minutes/1", "3": "minutes/3", "5": "minutes/5", "15": "minutes/15", "30": "minutes/30",
         "60": "minutes/60", "240": "minutes/240", "D": "days", "W": "weeks"}
MAX_COUNT = 600
CANDLE_TTL_S = 2.0
YOUNG_DAYS = 180                 # a market listed this recently is marked in the views (EXP-018, EXP-020)
LISTING_CHECK_PAUSE_S = 1.0      # one daily-candle request a second while the ages are being learned
LISTING_RECHECK_S = 6 * 3600.0
TICKER_POLL_S = 5.0
LISTING_TTL_S = 3600.0
SURGE_PAUSE_S = 1.0              # one daily-candle request a second while the volume marks are being built, once a UTC day
SURGE_MISSING = 0.02      # share of markets that may stay without candles; above it the day's table is not published
SURGE_SETTLE_S = 60.0            # after 00:00 UTC, so that yesterday's candle is closed


def utc_now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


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


class NoContract(Exception):
    """The exchange lists no such contract."""


def fetch_perp_candles(symbol: str, unit: str, count: int, get=None) -> list[dict]:
    """Up to `count` most recent candles of a Bybit USDT perpetual, in the same shape. Shown on the screen only, never saved."""
    if get is None:
        from argus.live import derivs

        get = derivs._get
    out = {}
    try:
        rows = get("kline", {"category": "linear", "symbol": symbol, "interval": unit, "limit": count})["list"]
    except RuntimeError as e:                    # the exchange answered and refused: an unknown contract is told apart from a passing failure
        if "symbol" in str(e).lower():
            raise NoContract(symbol) from None
        raise
    for t, o, h, lo, c, volume, value, *_ in rows:
        out[int(t) // 1000] = {"time": int(t) // 1000, "open": float(o), "high": float(h), "low": float(lo), "close": float(c), "volume": float(volume), "value": float(value)}
    return [out[t] for t in sorted(out)]


class MarketData:
    """Caches the listing, the all-market ticker and recent candle requests."""

    def __init__(self, get=_get, clock=time.monotonic, now=utc_now):
        self._get, self._clock, self._now = get, clock, now
        self.perp_get = None                         # the public Bybit reader; None is the default one
        self._names: dict[str, dict] = {}
        self._names_at = -1e18
        self.tickers: list[dict] = []
        self.tickers_at: float | None = None      # wall-clock ms of the last successful poll
        self.error: str | None = None
        self._candles: dict[tuple, tuple[float, list]] = {}
        self.scans: dict[tuple, tuple[float, dict]] = {}
        self.outcomes: dict | None = None           # EXP-015 result, set by the engine; None hides the past-outcome fields
        self.perp_outcomes: dict | None = None      # the same for perpetuals, EXP-059
        self.scan_lock = asyncio.Lock()
        self.priority: list[str] = []                # markets whose listing age is looked up first
        self._day_candles: dict[str, int] = {}       # market -> daily candles seen, asked for at most YOUNG_DAYS + 1
        self._day_candles_at: dict[str, float] = {}
        self.surge: dict | None = None               # EXP-051's sort on the latest daily candles; None until the first pass ends
        self._lift: dict[tuple, dict] = {}           # (market, quarter-hour slot) -> the mark of the bar that closed last

    def listing(self) -> dict[str, dict]:
        if self._clock() - self._names_at > LISTING_TTL_S:
            rows = self._get("market/all", {"is_details": "true"})
            self._names = {r["market"]: {"name": r.get("korean_name", ""), "warning": (r.get("market_event") or {}).get("warning", False)}
                           for r in rows if r["market"].startswith("KRW-")}
            self._names_at = self._clock()
        return self._names

    def is_listed(self, market: str) -> bool | None:
        """Whether the exchange lists this market, from the cached listing; None before the first listing arrived."""
        return market in self._names if self._names else None

    def poll_tickers(self) -> list[dict]:
        names = self.listing()
        rows = self._get("ticker", {"markets": ",".join(sorted(names))})
        self.tickers = [{"market": r["market"], "name": names[r["market"]]["name"], "warning": names[r["market"]]["warning"],
                         "price": r["trade_price"], "change": r["signed_change_rate"], "value_24h": r["acc_trade_price_24h"],
                         "high": r["high_price"], "low": r["low_price"], "prev_close": r["prev_closing_price"],
                         "young_days": self.young_days(r["market"]), **self.volume_mark(r["market"])} for r in rows]
        self.tickers_at, self.error = time.time() * 1000, None
        return self.tickers

    # ---- listing age: EXP-018 found that new KRW listings lag for at least a month, so the views mark them ----

    def young_days(self, market: str) -> int | None:
        """Days since the first daily candle if that is at most YOUNG_DAYS; None for an older market or one not checked yet."""
        n = self._day_candles.get(market)
        return n - 1 if n is not None and 0 < n <= YOUNG_DAYS else None

    def listing_age(self, market: str) -> tuple[bool, int | None]:
        """(looked up yet, days since listing if recent). Used by the entry check of the risk limits."""
        return self._day_candles.get(market, 0) > 0, self.young_days(market)

    def check_listing_age(self, market: str) -> int:
        n = len(self._get(f"candles/{UNITS['D']}", {"market": market, "count": YOUNG_DAYS + 1}))
        self._day_candles[market], self._day_candles_at[market] = n, self._clock()
        return n

    def next_listing_check(self) -> str | None:
        """A market never checked, or a young one whose count is stale. An old market is never asked again."""
        now = self._clock()
        for m in [*self.priority, *sorted(self._names)]:      # the traded markets first, so their entries are not held up
            n = self._day_candles.get(m)
            if n is None or (n <= YOUNG_DAYS and now - self._day_candles_at[m] > LISTING_RECHECK_S):
                return m
        return None

    async def keep_checking_listings(self) -> None:
        while True:
            m = self.next_listing_check()
            if m is None:
                await asyncio.sleep(60)
                continue
            try:
                await asyncio.to_thread(self.check_listing_age, m)
            except Exception:
                # leave it unchecked for now, but do not ask again at once
                self._day_candles[m], self._day_candles_at[m] = 0, self._clock()
            await asyncio.sleep(LISTING_CHECK_PAUSE_S)

    # ---- unusual volume: EXP-051 found that the fifth with the largest jump in volume was weak the next day ----

    def volume_mark(self, market: str) -> dict:
        """{"vol_surge", "vol_z"}: in today's top fifth or not, and yesterday's volume in the market's own deviations. None when unknown."""
        t = self.surge
        if not t or t["day"] != self._now().strftime("%Y-%m-%d") or market not in t["z"]:
            return {"vol_surge": None, "vol_z": None}
        return {"vol_surge": market in t["top"], "vol_z": t["z"][market]}

    def build_surge(self, pause=time.sleep) -> dict | None:
        """One pass over the listing for the current UTC day, failed markets asked once more. None, and nothing replaced, if the day
        turns before the pass ends or if more than a few markets stay without an answer: the next round builds it again."""
        from argus.live import surge

        today, rows = self._now().strftime("%Y-%m-%d"), {}
        names = sorted(self.listing())
        for _ in range(2):
            for m in [m for m in names if m not in rows]:
                try:
                    rows[m] = self._get(f"candles/{UNITS['D']}", {"market": m, "count": surge.DAYS})
                except Exception:
                    pass                  # asked again in the second round, then left without a mark
                pause(SURGE_PAUSE_S)
                if self._now().strftime("%Y-%m-%d") != today:
                    return None
        if len(names) - len(rows) > max(1, SURGE_MISSING * len(names)):
            return None
        self.surge = surge.table(rows, today)
        return self.surge

    async def keep_checking_surge(self) -> None:
        while True:
            now = self._now()
            fresh = self.surge is not None and self.surge["day"] == now.strftime("%Y-%m-%d")
            if fresh or now.hour * 3600 + now.minute * 60 + now.second < SURGE_SETTLE_S:
                await asyncio.sleep(30)
                continue
            try:
                await asyncio.to_thread(self.build_surge)
            except Exception:
                pass                      # the marks stay empty; the next round tries again
            await asyncio.sleep(60)

    async def keep_polling(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.poll_tickers)
            except Exception as e:      # shown in the overview; the last good snapshot stays with its time
                self.error = f"{type(e).__name__}: {e}"[:200]
            await asyncio.sleep(TICKER_POLL_S)

    def lift(self, market: str) -> dict:
        """The last closed quarter-hour bar against the hours before it (EXP-056), asked once per bar and market."""
        from argus.live import lift

        now_s = int(self._now().timestamp())
        key = (market, now_s // lift.BAR_S)
        if key not in self._lift:
            for k in [k for k in self._lift if k[1] != key[1]]:
                del self._lift[k]
            self._lift[key] = lift.mark(fetch_candles(market, "15", lift.BARS, self._get), now_s)
        t = self.surge
        known = bool(t) and t["day"] == self._now().strftime("%Y-%m-%d")
        return {"market": market, **self._lift[key], "in_universe": market in t["z"] if known else None}

    def candles(self, market: str, unit: str, count: int) -> list[dict]:
        key, now = (market, unit, count), self._clock()
        hit = self._candles.get(key)
        if hit and now - hit[0] < CANDLE_TTL_S:
            return hit[1]
        rows = fetch_candles(market, unit, count, self._get) if MARKET_RE.match(market) else fetch_perp_candles(market, unit, count, self.perp_get)
        self._candles[key] = (now, rows)
        for k in [k for k, v in list(self._candles.items()) if now - v[0] > 60]:
            self._candles.pop(k, None)           # several worker threads share this dict
        return rows


def parse_candle_query(q, perp: bool = False) -> tuple[str, str, int]:
    market, unit = q.get("market", ""), q.get("unit", "1")
    if not MARKET_RE.match(market) and not (perp and PERP_RE.match(market)):
        raise web.HTTPBadRequest(text="market은 KRW-BTC 형식이어야 합니다" + (" (무기한은 BTCUSDT)" if perp else ""))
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
    market, unit, count = parse_candle_query(request.query, perp=True)
    md: MarketData = request.app["market_data"]
    try:
        rows = await asyncio.to_thread(md.candles, market, unit, count)
    except NoContract:
        raise web.HTTPNotFound(text=f"{market} 무기한 계약이 없습니다") from None
    except Exception as e:
        raise web.HTTPBadGateway(text=f"거래소 조회 실패: {type(e).__name__}") from None
    return _json({"market": market, "unit": unit, "candles": rows})


async def lift_handler(request: web.Request) -> web.Response:
    market = request.query.get("market", "")
    if not MARKET_RE.match(market):
        raise web.HTTPBadRequest(text="market은 KRW-BTC 형식이어야 합니다")
    md: MarketData = request.app["market_data"]
    try:
        return _json(await asyncio.to_thread(md.lift, market))
    except Exception as e:
        raise web.HTTPBadGateway(text=f"거래소 조회 실패: {type(e).__name__}") from None


async def logo_handler(request: web.Request) -> web.Response:
    from argus.live import logos

    symbol = request.query.get("symbol", "")
    if not logos.SYMBOL.fullmatch(symbol):
        raise web.HTTPBadRequest(text="symbol은 BTC 형식이어야 합니다")
    store = request.app.get("logos")
    try:
        body = await asyncio.to_thread(store.get, symbol) if store else None
    except Exception as e:
        raise web.HTTPBadGateway(text=f"로고 조회 실패: {type(e).__name__}") from None
    if body is None:
        raise web.HTTPNotFound(text="로고가 없습니다")
    return web.Response(body=body, content_type="image/png", headers={"Cache-Control": "max-age=86400", "X-Content-Type-Options": "nosniff"})


def routes() -> list[tuple[str, str, object]]:
    return [("GET", "/api/v1/market/tickers", markets_handler), ("GET", "/api/v1/market/candles", candles_handler),
            ("GET", "/api/v1/market/logo", logo_handler), ("GET", "/api/v1/market/lift", lift_handler)]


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


async def _analysis(request: web.Request, compute, perp: bool = False) -> web.Response:
    from argus.analysis.indicators import BadInput

    market, unit, count = parse_candle_query(request.query, perp)
    md: MarketData = request.app["market_data"]
    try:
        rows = _closed(await asyncio.to_thread(md.candles, market, unit, count))
    except NoContract:
        raise web.HTTPNotFound(text=f"{market} 무기한 계약이 없습니다") from None
    except Exception as e:
        raise web.HTTPBadGateway(text=f"거래소 조회 실패: {type(e).__name__}") from None
    try:
        body = compute(rows)
    except BadInput as e:
        raise web.HTTPBadRequest(text=str(e)) from None
    return web.json_response({"market": market, "unit": unit, "bars": len(rows), **body},
                             dumps=lambda o: json.dumps(o, ensure_ascii=False, allow_nan=False))


async def patterns_handler(request: web.Request) -> web.Response:
    from argus.analysis import api, outcomes, patterns

    q = request.query
    kinds = [k for k in q.get("kinds", "").split(",") if k] or None
    params = _params(q, ("market", "unit", "count", "kinds"))
    # EXP-015 measured Upbit won markets, EXP-059 perpetuals: each market is shown beside its own
    md = request.app["market_data"]
    table = md.outcomes if MARKET_RE.match(q.get("market", "")) else md.perp_outcomes
    unit = q.get("unit", "")
    threshold = params.get("threshold", patterns.validate_params({})["threshold"])

    def run(rows):
        found = api.detect_patterns(rows, kinds, params)
        at = {r["time"]: i for i, r in enumerate(rows)}

        def reached(x):      # a pattern whose target or stop the later bars have touched is over, as in the pattern watch
            if x["kind"] not in ("harmonic", "classical"):
                return None
            conv, event = x.get("convention") or {}, x.get("breakout_time") or x["confirmed_time"]
            return level_reached(rows[at[event] + 1:], x["direction"], conv.get("target", conv.get("target1")), conv.get("stop"))
        return {"patterns": [{**x, "past": outcomes.lookup(table, x, unit, threshold), "reached": reached(x)} for x in found], "note_ko": patterns.NOTE_KO}
    return await _analysis(request, run, perp=True)


async def indicator_handler(request: web.Request) -> web.Response:
    from argus.analysis import api

    q = request.query
    ind = q.get("id", "")
    params = _params(q, ("market", "unit", "count", "id"))
    compute = (lambda rows: api.volume_profile(rows, params)) if ind == "volume_profile" else (lambda rows: api.indicator_series(rows, ind, params))
    return await _analysis(request, compute, perp=True)


# ---- pattern watch: the same detection over the most traded markets ----

SCAN_UNITS = ("15", "60", "240", "D")
SCAN_BARS = 200          # candles asked per market: one request each
SCAN_RECENT = 12         # a pattern is listed while its confirmation or breakout is at most this many closed bars old
SCAN_TTL_S = 120.0


def level_reached(after: list[dict], direction: str, target: float | None, stop: float | None) -> str | None:
    """Which level the closed bars after the event touched first: "target", "stop" or None. A bar that touches both counts as stop."""
    if direction not in ("bullish", "bearish"):
        return None
    up = direction == "bullish"
    for r in after:
        if stop is not None and (r["low"] <= stop if up else r["high"] >= stop):
            return "stop"
        if target is not None and (r["high"] >= target if up else r["low"] <= target):
            return "target"
    return None


def recent_patterns(rows: list[dict], threshold: float, recent: int = SCAN_RECENT) -> list[dict]:
    """Harmonic and classical patterns on closed candles whose latest event is within `recent` bars and that still stand.

    The latest event is the breakout when there is one, otherwise the confirmation. Invalidated patterns are left out.
    """
    from argus.analysis import api

    index = {r["time"]: i for i, r in enumerate(rows)}
    out = []
    for x in api.detect_patterns(rows, ["harmonic", "classical"], {"threshold": threshold}):
        if x.get("invalidated_time") is not None:
            continue
        event = x.get("breakout_time") or x["confirmed_time"]
        ago = len(rows) - 1 - index[event]
        if ago > recent:
            continue
        conv = x.get("convention") or {}
        target, stop = conv.get("target", conv.get("target1")), conv.get("stop")
        out.append({"kind": x["kind"], "name": x["name"], "name_ko": x["name_ko"], "direction": x["direction"],
                    "status": "breakout" if x.get("breakout_time") else "confirmed", "event_time": event, "bars_ago": ago,
                    "breakout_direction": x.get("breakout_direction"),
                    "target": target, "stop": stop, "reached": level_reached(rows[index[event] + 1:], x["direction"], target, stop)})
    return out


def scan(md: MarketData, unit: str, top: int, threshold: float) -> dict:
    """Run recent_patterns over the `top` markets by 24h traded value. One market failing does not stop the rest."""
    from argus.analysis import outcomes

    ranked = sorted(md.tickers, key=lambda t: -t["value_24h"])[:top]
    rows, failed = [], []
    for t in ranked:
        try:
            candles = _closed(md.candles(t["market"], unit, SCAN_BARS))
            found = recent_patterns(candles, threshold)
        except Exception:
            failed.append(t["market"])
            continue
        last = candles[-1]["close"] if candles else None
        rows += [{"market": t["market"], "name_market": t["name"], "last_close": last, "young_days": t.get("young_days"), **x,
                  "past": outcomes.lookup(md.outcomes, x, unit, threshold)} for x in found]
    rows.sort(key=lambda r: (r["bars_ago"], r["market"]))
    return {"unit": unit, "threshold": threshold, "scanned": len(ranked) - len(failed), "failed": failed, "bars": SCAN_BARS - 1,
            "recent": SCAN_RECENT, "ts": time.time() * 1000, "rows": rows}


def parse_scan_query(q) -> tuple[str, int, float]:
    unit = q.get("unit", "60")
    if unit not in SCAN_UNITS:
        raise web.HTTPBadRequest(text=f"unit은 {', '.join(SCAN_UNITS)} 중 하나여야 합니다")
    try:
        top, threshold = int(q.get("top", "20")), float(q.get("threshold", "0.02"))
    except ValueError:
        raise web.HTTPBadRequest(text="top과 threshold는 숫자여야 합니다") from None
    if not 5 <= top <= 30 or not 0.005 <= threshold <= 0.05:
        raise web.HTTPBadRequest(text="top은 5~30, threshold는 0.005~0.05여야 합니다")
    return unit, top, threshold


async def scan_handler(request: web.Request) -> web.Response:
    from argus.analysis import patterns

    key = parse_scan_query(request.query)
    md: MarketData = request.app["market_data"]
    cache = md.scans
    async with md.scan_lock:                          # one scan at a time: each costs a request per market
        hit = cache.get(key)
        if not hit or time.monotonic() - hit[0] > SCAN_TTL_S:
            if not md.tickers:
                raise web.HTTPServiceUnavailable(text="전 종목 시세를 아직 받지 못했습니다")
            cache[key] = hit = (time.monotonic(), await asyncio.to_thread(scan, md, *key))
    return web.json_response({**hit[1], "note_ko": patterns.NOTE_KO}, dumps=lambda o: json.dumps(o, ensure_ascii=False, allow_nan=False))


def analysis_routes() -> list[tuple[str, str, object]]:
    return [("GET", "/api/v1/analysis/patterns", patterns_handler), ("GET", "/api/v1/analysis/indicator", indicator_handler),
            ("GET", "/api/v1/analysis/scan", scan_handler)]
