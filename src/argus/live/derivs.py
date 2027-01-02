"""Derivatives context from Bybit USDT perpetuals: funding, open interest, account long/short ratio, liquidations.

Upbit lists spot only, so none of this is Upbit data. It describes leveraged positioning on another venue
in another currency and is shown as context, not as a signal: no rule built on it has been tested here.

Liquidations are the venue's own prints received over its public stream from the moment this process
started. Nothing earlier is available without a paid source, and nothing is estimated.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import aiohttp
from aiohttp import web

REST = "https://api.bybit.com/v5/market"
STREAM = "wss://stream.bybit.com/v5/public/linear"
SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,20}USDT$")
SYMBOLS = ("BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "DOGEUSDT")
WIDE = 200          # contracts beside SYMBOLS whose liquidations are received too, the largest by turnover when the stream connects
KEEP = 5000
WIDE_KEEP = 20000
TTL_S = {"summary": 5.0, "oi": 60.0, "funding": 300.0, "ratio": 60.0, "bars": 60.0, "contracts": 60.0}
LEVERAGES = (10, 25, 50, 100)      # assumed for the estimated map; the real mix is not public


def _get(path: str, params: dict) -> dict:
    req = Request(f"{REST}/{path}?{urlencode(params)}", headers={"accept": "application/json", "user-agent": "argus-research"})
    with urlopen(req, timeout=10) as r:
        body = json.loads(r.read())
    if body.get("retCode") != 0:
        raise RuntimeError(f"Bybit {path}: {body.get('retMsg')}")
    return body["result"]


def parse_summary(result: dict) -> dict:
    t = result["list"][0]
    f = lambda k: float(t[k]) if t.get(k) not in (None, "") else None
    return {"symbol": t["symbol"], "last": f("lastPrice"), "mark": f("markPrice"), "index": f("indexPrice"),
            "change_24h": f("price24hPcnt"), "funding_rate": f("fundingRate"),
            "next_funding_ms": int(t["nextFundingTime"]) if t.get("nextFundingTime") else None,
            "open_interest": f("openInterest"), "open_interest_usd": f("openInterestValue"), "turnover_24h_usd": f("turnover24h")}


def parse_contracts(result: dict) -> list[dict]:
    """Every USDT perpetual in the all-ticker answer, the largest by turnover first. Dated futures carry a dash and are left out."""
    rows = []
    for t in result["list"]:
        if SYMBOL_RE.match(t["symbol"]) and t.get("deliveryTime") in (None, "", "0"):
            x = parse_summary({"list": [t]})
            rows.append({k: x[k] for k in ("symbol", "last", "change_24h", "funding_rate", "open_interest_usd", "turnover_24h_usd")})
    return sorted(rows, key=lambda x: -(x["turnover_24h_usd"] or 0.0))


def parse_series(kind: str, result: dict) -> list[list[float]]:
    """[[time in UTC seconds, value], ...] oldest first. ratio is the share of accounts that are net long."""
    key, ts = {"oi": ("openInterest", "timestamp"), "funding": ("fundingRate", "fundingRateTimestamp"), "ratio": ("buyRatio", "timestamp")}[kind]
    return sorted([int(r[ts]) // 1000, float(r[key])] for r in result["list"])


def parse_liquidations(msg: dict) -> list[dict]:
    """Rows from one allLiquidation push. side is the side of the position that was closed out:
    the stream's S is "Buy" when a long was liquidated."""
    if not str(msg.get("topic", "")).startswith("allLiquidation."):
        return []
    return [{"ts": int(d["T"]), "symbol": d["s"], "side": "long" if d["S"] == "Buy" else "short",
             "qty": float(d["v"]), "price": float(d["p"]), "usd": float(d["v"]) * float(d["p"])} for d in msg.get("data", [])]


def parse_bars(result: dict) -> list[list[float]]:
    """[[start in UTC seconds, open, high, low, close], ...] oldest first, from the kline endpoint."""
    return sorted([int(r[0]) // 1000, float(r[1]), float(r[2]), float(r[3]), float(r[4])] for r in result["list"])


def estimate_liq_map(oi: list[list[float]], bars: list[list[float]], last: float,
                     leverages=LEVERAGES, bins: int = 24, span: float = 0.2) -> dict:
    """Where positions opened in the last days would be liquidated, as an estimate. Not measured data.

    Assumptions, all of them rough: an hour in which open interest rose opened that many contracts at the
    hour's typical price; half were longs and half shorts; they are spread evenly over the leverage tiers;
    a long at leverage L is liquidated at price x (1 - 1/L) and a short at price x (1 + 1/L), with no
    maintenance margin. A level the price has traded through since is dropped. Positions closed later are
    not removed (a fall in open interest cannot be assigned to a level), so the map overstates.
    """
    by_ts = {b[0]: b for b in bars}
    levels = []                                   # (liquidation price, side, usd, hour opened)
    for (t0, a), (t1, b) in zip(oi, oi[1:]):
        bar = by_ts.get(t0)                       # open interest at t1 minus at t0 is what the hour starting at t0 added
        if b <= a or bar is None:
            continue
        price = (bar[2] + bar[3] + bar[4]) / 3
        usd = (b - a) * price / 2 / len(leverages)
        for lev in leverages:
            levels.append((price * (1 - 1 / lev), "long", usd, t0))
            levels.append((price * (1 + 1 / lev), "short", usd, t0))
    lo, hi = last * (1 - span), last * (1 + span)
    width = (hi - lo) / bins
    long_usd, short_usd = [0.0] * bins, [0.0] * bins
    for price, side, usd, t in levels:
        later = [x for x in bars if x[0] > t]
        swept = any(x[3] <= price for x in later) if side == "long" else any(x[2] >= price for x in later)
        if swept or not lo <= price < hi:
            continue
        (long_usd if side == "long" else short_usd)[int((price - lo) / width)] += usd
    return {"edges": [lo + width * i for i in range(bins + 1)], "long_usd": long_usd, "short_usd": short_usd,
            "last": last, "leverages": list(leverages), "hours": len(oi)}


def price_buckets(rows: list[dict], bins: int = 24) -> dict:
    """Liquidated notional by price range, longs and shorts apart. Real prints only."""
    if not rows:
        return {"edges": [], "long_usd": [], "short_usd": []}
    lo, hi = min(r["price"] for r in rows), max(r["price"] for r in rows)
    if hi == lo:
        hi = lo * 1.0001 if lo else 1.0
    width = (hi - lo) / bins
    long_usd, short_usd = [0.0] * bins, [0.0] * bins
    for r in rows:
        i = min(int((r["price"] - lo) / width), bins - 1)
        (long_usd if r["side"] == "long" else short_usd)[i] += r["usd"]
    return {"edges": [lo + width * i for i in range(bins + 1)], "long_usd": long_usd, "short_usd": short_usd}


class Derivs:
    def __init__(self, symbols=SYMBOLS, get=_get, clock=time.monotonic, record_dir: Path | None = None, pick=None, keep: int = KEEP):
        self.symbols, self._get, self._clock = tuple(symbols), get, clock
        self._pick = pick                            # names the symbols at every connection; None keeps the fixed ones
        self._dir = record_dir                       # liquidation prints are appended here; no free source has their history
        self._cache: dict[tuple, tuple[float, object]] = {}
        self.liquidations: deque[dict] = deque(maxlen=keep)
        self.stream_since_ms: int | None = None      # start of the current uninterrupted collection
        self.stream_state = "연결 전"
        self.record_error: str | None = None

    def _cached(self, key: tuple, ttl: float, make):
        hit = self._cache.get(key)
        if hit and self._clock() - hit[0] < ttl:
            return hit[1]
        value = make()
        self._cache[key] = (self._clock(), value)
        return value

    def summary(self, symbol: str) -> dict:
        return self._cached(("summary", symbol), TTL_S["summary"],
                            lambda: parse_summary(self._get("tickers", {"category": "linear", "symbol": symbol})))

    def contracts(self) -> list[dict]:
        return self._cached(("contracts",), TTL_S["contracts"], lambda: parse_contracts(self._get("tickers", {"category": "linear"})))

    def series(self, symbol: str, kind: str) -> list[list[float]]:
        path, params = {
            "oi": ("open-interest", {"intervalTime": "1h", "limit": 200}),
            "funding": ("funding/history", {"limit": 200}),
            "ratio": ("account-ratio", {"period": "1h", "limit": 200}),
        }[kind]
        return self._cached((kind, symbol), TTL_S[kind],
                            lambda: parse_series(kind, self._get(path, {"category": "linear", "symbol": symbol, **params})))

    def bars(self, symbol: str) -> list[list[float]]:
        return self._cached(("bars", symbol), TTL_S["bars"],
                            lambda: parse_bars(self._get("kline", {"category": "linear", "symbol": symbol, "interval": "60", "limit": 200})))

    def record(self, rows: list[dict], now_ms: int | None = None) -> None:
        """Append rows to the day's file (UTC date of arrival). A write error stops recording, not the stream."""
        if self._dir is None or not rows:
            return
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            day = time.strftime("%Y-%m-%d", time.gmtime(now_ms / 1000))
            with open(self._dir / f"{day}.jsonl", "a", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps({**r, "recv_ms": now_ms}, ensure_ascii=False) + "\n")
        except OSError as e:
            self._dir, self.record_error = None, f"{type(e).__name__}: {e}"

    async def keep_streaming(self) -> None:
        """Collect liquidation prints until cancelled; reconnect with a growing pause after a drop."""
        pause = 1.0
        while True:
            try:
                if self._pick:
                    self.symbols = tuple(await asyncio.to_thread(self._pick))
                async with aiohttp.ClientSession() as session, session.ws_connect(STREAM, heartbeat=20) as ws:
                    await ws.send_json({"op": "subscribe", "args": [f"allLiquidation.{s}" for s in self.symbols]})
                    self.stream_since_ms, self.stream_state, pause = int(time.time() * 1000), "수신 중", 1.0
                    self.record([{"type": "connected", **({"symbols": list(self.symbols)} if self._pick else {})}])      # marks where an uninterrupted stretch begins
                    async for m in ws:
                        if m.type != aiohttp.WSMsgType.TEXT:
                            break
                        rows = parse_liquidations(json.loads(m.data))
                        self.liquidations.extend(rows)
                        self.record(rows)
                self.stream_state = "끊김, 재연결 대기"
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.stream_state = f"오류: {type(e).__name__}"
            self.record([{"type": "disconnected"}])
            self.stream_since_ms = None          # a gap: totals before and after it must not be read as one period
            await asyncio.sleep(pause)
            pause = min(pause * 2, 60.0)


def wide_stream(main: Derivs, record_dir: Path | None) -> Derivs:
    """A second connection for the altcoins. EXP-035 reads the folder of the first one, so nothing is added there."""
    def pick() -> list[str]:
        return [x["symbol"] for x in main.contracts() if x["symbol"] not in main.symbols][:WIDE]
    return Derivs(symbols=(), record_dir=record_dir, pick=pick, keep=WIDE_KEEP)


def upbit_unit(symbol: str, listed) -> tuple[str, int]:
    """The won market of a contract and how many coins one contract unit holds: 1000PEPEUSDT is a thousand PEPE."""
    base = symbol.removesuffix("USDT")
    if "KRW-" + base not in listed:
        m = re.match(r"^(10{3,})([A-Z].*)$", base) or re.match(r"^(.*[A-Z])(10{3,})$", base)
        if m:
            a, b = m.groups()
            coin, n = (b, a) if a.isdigit() else (a, b)
            if "KRW-" + coin in listed:
                return "KRW-" + coin, int(n)
    return "KRW-" + base, 1


def tether_gap(symbol: str, summary: dict, tickers: list[dict]) -> dict | None:
    """Upbit's won price against the Bybit index price turned into won at Upbit's own KRW-USDT price.

    This is the coin's gap measured in tether, so it leaves out tether's own premium over the dollar.
    None when Upbit does not list the coin or a price is missing.
    """
    by = {t["market"]: t["price"] for t in tickers}
    market, units = upbit_unit(symbol, by)
    krw, usdt = by.get(market), by.get("KRW-USDT")
    ref = summary.get("index") or summary.get("last")
    if not krw or not usdt or not ref:
        return None
    return {"krw": krw, "usdt_krw": usdt, "gap": krw * units / (ref * usdt) - 1}


def _symbol(request: web.Request) -> str:
    s = request.query.get("symbol", "")
    if not SYMBOL_RE.match(s):
        raise web.HTTPBadRequest(text="symbol은 BTCUSDT 형식이어야 합니다")
    return s


def _json(o) -> web.Response:
    return web.json_response(o, dumps=lambda x: json.dumps(x, ensure_ascii=False))


def _failed(symbol: str, e: Exception) -> web.HTTPException:
    """The exchange refusing the symbol is told apart from a request that failed."""
    if isinstance(e, RuntimeError) and "symbol" in str(e).lower():
        return web.HTTPNotFound(text=f"{symbol} 무기한 계약이 없습니다")
    return web.HTTPBadGateway(text=f"바이비트 조회 실패: {type(e).__name__}")


async def contracts_handler(request: web.Request) -> web.Response:
    d: Derivs = request.app["derivs"]
    try:
        rows = await asyncio.to_thread(d.contracts)
    except Exception as e:
        raise web.HTTPBadGateway(text=f"바이비트 조회 실패: {type(e).__name__}") from None
    return _json({"venue": "Bybit USDT 무기한", "contracts": rows})


async def summary_handler(request: web.Request) -> web.Response:
    d: Derivs = request.app["derivs"]
    symbol = _symbol(request)
    try:
        body = {"summary": await asyncio.to_thread(d.summary, symbol)}
        for kind in ("oi", "funding", "ratio"):
            body[kind] = await asyncio.to_thread(d.series, symbol, kind)
    except Exception as e:
        raise _failed(symbol, e) from None
    md = request.app.get("market_data")
    body["upbit"] = tether_gap(symbol, body["summary"], md.tickers if md else [])
    return _json({"venue": "Bybit USDT 무기한", "symbols": list(d.symbols), **body})


async def liquidations_handler(request: web.Request) -> web.Response:
    d: Derivs = request.app["derivs"]
    symbol = _symbol(request)
    wide = request.app.get("derivs_wide")
    if wide and symbol in wide.symbols:
        d = wide
    rows = [r for r in d.liquidations if r["symbol"] == symbol]
    return _json({"symbol": symbol, "state": d.stream_state, "since_ms": d.stream_since_ms, "tracked": symbol in d.symbols,
                  "count": len(rows), "long_usd": sum(r["usd"] for r in rows if r["side"] == "long"),
                  "short_usd": sum(r["usd"] for r in rows if r["side"] == "short"),
                  "buckets": price_buckets(rows), "recent": rows[-200:]})


async def liqmap_handler(request: web.Request) -> web.Response:
    d: Derivs = request.app["derivs"]
    symbol = _symbol(request)
    try:
        last = (await asyncio.to_thread(d.summary, symbol))["last"]
        oi, bars = await asyncio.to_thread(d.series, symbol, "oi"), await asyncio.to_thread(d.bars, symbol)
    except Exception as e:
        raise _failed(symbol, e) from None
    if not last:
        raise web.HTTPBadGateway(text="바이비트 조회 실패: 가격 없음")
    return _json({"symbol": symbol, "estimate": True, **estimate_liq_map(oi, bars, last)})


def routes() -> list[tuple[str, str, object]]:
    return [("GET", "/api/v1/derivs/summary", summary_handler), ("GET", "/api/v1/derivs/liquidations", liquidations_handler),
            ("GET", "/api/v1/derivs/liqmap", liqmap_handler), ("GET", "/api/v1/derivs/contracts", contracts_handler)]
