"""Bybit public history for USDT perpetuals: instrument list, daily bars, order-book files and trade files.

Read-only public endpoints, no key. Nothing from 2026 is fetched: that year is the untouched final segment.
"""
from __future__ import annotations

import csv
import gzip
import heapq
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

API = "https://api.bybit.com/v5/market"
OB = "https://quote-saver.bycsi.com/orderbook/linear"
TRADES = "https://public.bybit.com/trading"
AGENT = {"User-Agent": "argus-research"}
DEPTH = 5


def _read(url: str, timeout: float = 120, tries: int = 5) -> bytes:
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            if attempt == tries - 1:
                raise
            time.sleep(2.0 * (attempt + 1))
    raise AssertionError("unreachable")


def _ms(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def _no_2026(day: str) -> None:
    if day >= "2026":
        raise ValueError("2026 is the untouched final segment; it is not fetched")


def tick_sizes() -> dict[str, float]:
    """Current tick size of every USDT linear perpetual the exchange lists now. Delisted contracts are not in it."""
    out, cursor = {}, ""
    while True:
        res = json.loads(_read(f"{API}/instruments-info?category=linear&limit=1000" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")))["result"]
        for i in res["list"]:
            if i["symbol"].endswith("USDT") and i.get("contractType") == "LinearPerpetual":
                out[i["symbol"]] = float(i["priceFilter"]["tickSize"])
        cursor = res.get("nextPageCursor") or ""
        if not cursor:
            return out


def daily(symbol: str, first: str, last: str) -> dict[str, tuple[float, float]]:
    """(close, turnover in USDT) by UTC day, at most 1000 days per call."""
    _no_2026(last)
    url = f"{API}/kline?category=linear&symbol={urllib.parse.quote(symbol)}&interval=D&start={_ms(first)}&end={_ms(last)}&limit=1000"
    rows = json.loads(_read(url))["result"].get("list", [])
    return {datetime.fromtimestamp(int(r[0]) / 1000, timezone.utc).strftime("%Y-%m-%d"): (float(r[4]), float(r[6])) for r in rows}


def ob_path(root: Path, symbol: str, day: str) -> Path:
    return Path(root) / "external" / "bybit" / "ob" / symbol / f"{day}.zip"


def trades_path(root: Path, symbol: str, day: str) -> Path:
    return Path(root) / "external" / "bybit" / "trades" / symbol / f"{day}.csv.gz"


def _fetch(path: Path, urls: list[str]) -> bool:
    """Save the first URL that exists. A file the site does not have is marked and not asked again."""
    if path.exists():
        return True
    if path.with_suffix(".missing").exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    for url in urls:
        try:
            path.write_bytes(_read(url))
            return True
        except urllib.error.HTTPError as e:
            if e.code not in (403, 404):
                raise
    path.with_suffix(".missing").write_text("not on the site", encoding="utf-8")
    return False


def fetch_day(root: Path, symbol: str, day: str) -> bool:
    """Order-book file (500 levels, or 200 where that is what exists) and trade file of one UTC day. True when both are on disk."""
    _no_2026(day)
    q = urllib.parse.quote(symbol)
    book = _fetch(ob_path(root, symbol, day), [f"{OB}/{q}/{day}_{q}_ob500.data.zip", f"{OB}/{q}/{day}_{q}_ob200.data.zip"])
    trades = _fetch(trades_path(root, symbol, day), [f"{TRADES}/{q}/{q}{day}.csv.gz"])
    return book and trades


def book_lines(path: Path) -> Iterator[dict]:
    with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def book_events(messages, depth: int = DEPTH) -> Iterator[tuple]:
    """(ts, 0, bids, asks) after every message that changes the best `depth` levels, best first. A snapshot replaces the book; size 0 removes a level."""
    bids: dict[float, float] = {}
    asks: dict[float, float] = {}
    top_b: list[tuple] = []
    top_a: list[tuple] = []
    for m in messages:
        d = m["data"]
        stale_b = stale_a = False
        if m["type"] == "snapshot":
            bids, asks, stale_b, stale_a = {}, {}, True, True
        for price, size in d["b"]:
            p, s = float(price), float(size)
            stale_b = stale_b or len(top_b) < depth or p >= top_b[-1][0]     # only a change inside the shown levels matters
            if s == 0:
                bids.pop(p, None)
            else:
                bids[p] = s
        for price, size in d["a"]:
            p, s = float(price), float(size)
            stale_a = stale_a or len(top_a) < depth or p <= top_a[-1][0]
            if s == 0:
                asks.pop(p, None)
            else:
                asks[p] = s
        if stale_b:
            top_b = [(p, bids[p]) for p in heapq.nlargest(depth, bids)]
        if stale_a:
            top_a = [(p, asks[p]) for p in heapq.nsmallest(depth, asks)]
        if stale_b or stale_a:
            yield (int(m["ts"]), 0, top_b, top_a)


def min_gap(messages) -> float | None:
    """Smallest distance between two prices of the first snapshot: the tick size actually in use that day."""
    for m in messages:
        if m["type"] == "snapshot":
            prices = sorted({float(p) for side in ("b", "a") for p, _ in m["data"][side]})
            gaps = [b - a for a, b in zip(prices, prices[1:])]
            return min(gaps) if gaps else None
    return None


def parse_trades(text: str) -> list[tuple]:
    """(ts in ms, 1, price, size, taker_buys) sorted by time. The file's timestamp is in seconds with a fraction."""
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        out.append((int(float(row["timestamp"]) * 1000), 1, float(row["price"]), float(row["size"]), row["side"] == "Buy"))
    return sorted(out)


def trade_events(path: Path) -> list[tuple]:
    return parse_trades(gzip.decompress(Path(path).read_bytes()).decode("ascii", "replace"))


def events(root: Path, symbol: str, day: str) -> Iterator[tuple]:
    """Books and trades of one day merged by time; at the same millisecond a book comes first. A stream: a day is not held in memory."""
    return heapq.merge(book_events(book_lines(ob_path(root, symbol, day))), trade_events(trades_path(root, symbol, day)), key=lambda e: (e[0], e[1]))
