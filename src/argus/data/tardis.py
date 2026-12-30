"""Tardis.dev free files: the first day of each month, no API key.

Only what EXP-010 registered is fetched (docs/research/EXPERIMENTS.md section 20):
Upbit trades and 5-level book snapshots. A missing file is recorded as missing;
nothing is filled in.
"""
from __future__ import annotations

import csv
import gzip
import io
import pickle
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://datasets.tardis.dev/v1/upbit"
KINDS = ("trades", "book_snapshot_5")
DEPTH = 5


def first_days(start: tuple[int, int], end: tuple[int, int]) -> list[str]:
    """ISO dates of the first day of each month from start to end, both (year, month) inclusive."""
    out, (y, m) = [], start
    while (y, m) <= end:
        out.append(f"{y:04d}-{m:02d}-01")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def path(root: Path, kind: str, day: str, market: str) -> Path:
    return Path(root) / "external" / "tardis" / "upbit" / kind / day / f"{market}.csv.gz"


def fetch(root: Path, markets: list[str], days: list[str], pause_s: float = 0.3, log=print) -> dict:
    """Download what is not on disk yet. Returns counts; a 404 is written down as a `.missing` marker."""
    got = had = missing = 0
    for day in days:
        if day >= "2026":
            raise ValueError("2026 is the held-out final segment: not fetched")
        for market in markets:
            for kind in KINDS:
                p = path(root, kind, day, market)
                if p.exists():
                    had += 1
                    continue
                if p.with_suffix(".missing").exists():
                    missing += 1
                    continue
                p.parent.mkdir(parents=True, exist_ok=True)
                url = f"{BASE}/{kind}/{day.replace('-', '/')}/{market}.csv.gz"
                try:
                    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "argus-research"}), timeout=120) as r:
                        data = r.read()
                except urllib.error.HTTPError as e:
                    if e.code == 404:
                        p.with_suffix(".missing").write_text(url, encoding="utf-8")
                        missing += 1
                        log(f"missing {kind} {day} {market}")
                        continue
                    raise
                tmp = p.with_suffix(".part")
                tmp.write_bytes(data)
                tmp.replace(p)
                got += 1
                log(f"got {kind} {day} {market} {len(data):,} bytes")
                time.sleep(pause_s)
    return {"downloaded": got, "already_there": had, "missing": missing}


def _rows(p: Path):
    with gzip.open(p, "rb") as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", newline=""))


def load_day(root: Path, market: str, day: str) -> dict | None:
    """One market-day in the shapes EXP-004 and EXP-008 use, or None if either file is absent or empty.

    events: (ts_ms, 0, bids, asks) for a book and (ts_ms, 1, price, volume, taker_buys) for a trade, by exchange time.
    Tardis timestamps are microseconds; `side` is the taker's side.
    """
    bp, tp = path(root, "book_snapshot_5", day, market), path(root, "trades", day, market)
    if not bp.exists() or not tp.exists():
        return None
    cache = Path(root) / "external" / "tardis" / "cache" / f"{market}-{day}.pkl"  # our own parse of the two files above
    if cache.exists() and cache.stat().st_mtime >= max(bp.stat().st_mtime, tp.stat().st_mtime):
        return pickle.loads(cache.read_bytes())
    books: dict[int, tuple] = {}
    for r in _rows(bp):
        try:
            bids = [(float(r[f"bids[{i}].price"]), float(r[f"bids[{i}].amount"])) for i in range(DEPTH) if r[f"bids[{i}].price"]]
            asks = [(float(r[f"asks[{i}].price"]), float(r[f"asks[{i}].amount"])) for i in range(DEPTH) if r[f"asks[{i}].price"]]
        except ValueError:
            continue
        if bids and asks:
            books[int(r["timestamp"]) // 1000] = (bids, asks)  # the last snapshot within a millisecond wins
    trades: dict[tuple, tuple] = {}
    for n, r in enumerate(_rows(tp)):
        ts = int(r["timestamp"]) // 1000
        price, vol = float(r["price"]), float(r["amount"])
        trades[(ts, r.get("id") or n)] = (ts, price, vol, r["side"] == "buy")
    if not books or not trades:
        return None
    bt = sorted(books)
    tr = [trades[k] for k in sorted(trades, key=lambda k: (k[0], str(k[1])))]
    events = [(t, 0, books[t][0], books[t][1]) for t in bt] + [(t, 1, px, v, buy) for t, px, v, buy in tr]
    events.sort(key=lambda e: (e[0], e[1]))
    out = {
        "events": events,
        "book_ts": bt,
        "book": [(books[t][0][0][0], books[t][1][0][0], sum(s for _, s in books[t][0]), sum(s for _, s in books[t][1])) for t in bt],
        "trades": [(t, px, px * v, buy) for t, px, v, buy in tr],
    }
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(out, protocol=pickle.HIGHEST_PROTOCOL))
    return out
