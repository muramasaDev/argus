"""Upbit public daily candles (UTC 00:00 boundary) and the market list. Read-only market data."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://api.upbit.com/v1"
UTC = timezone.utc
MIN_INTERVAL_S = 0.13  # stays under 10 requests a second
_last_call = 0.0


def get(path: str, params: dict) -> list[dict]:
    global _last_call
    url = f"{BASE}{path}?{urlencode(params)}"
    for attempt in range(6):
        wait = MIN_INTERVAL_S - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()
        try:
            with urlopen(Request(url, headers={"accept": "application/json", "user-agent": "argus-research"}), timeout=20) as resp:
                return json.load(resp)
        except HTTPError as e:
            if e.code != 429:  # 418 means a temporary ban: stop instead of hammering
                raise
            time.sleep(1 + attempt)
        except (URLError, TimeoutError):
            time.sleep(2**attempt)
    raise RuntimeError(f"Upbit request kept failing: {url}")


def krw_markets() -> list[str]:
    return sorted(m["market"] for m in get("/market/all", {"is_details": "false"}) if m["market"].startswith("KRW-"))


def _fmt(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def listed_before(market: str, day: datetime) -> bool:
    """True if the market has a daily candle that opened before `day`."""
    return bool(get("/candles/days", {"market": market, "count": 1, "to": _fmt(day)}))


def fetch_days(market: str, end: datetime) -> list[dict]:
    """Every daily candle that opened before `end`, oldest first. Days without a trade have no candle."""
    out: dict[str, dict] = {}
    to = end
    while True:
        raw = get("/candles/days", {"market": market, "count": 200, "to": _fmt(to)})
        if not raw:
            break
        for c in raw:
            out[c["candle_date_time_utc"]] = {
                "date": c["candle_date_time_utc"][:10], "open": c["opening_price"], "high": c["high_price"],
                "low": c["low_price"], "close": c["trade_price"], "volume": c["candle_acc_trade_volume"],
            }
        oldest = datetime.fromisoformat(min(c["candle_date_time_utc"] for c in raw)).replace(tzinfo=UTC)
        if len(raw) < 200 or oldest >= to:
            break
        to = oldest
    rows = [out[k] for k in sorted(out)]
    return [r for r in rows if r["date"] < end.astimezone(UTC).strftime("%Y-%m-%d")]


def save(root: Path, market: str, rows: list[dict]) -> str:
    root.mkdir(parents=True, exist_ok=True)
    body = json.dumps(rows, separators=(",", ":")).encode()
    (root / f"{market}.json").write_bytes(body)
    return hashlib.sha256(body).hexdigest()


def load(root: Path, market: str) -> tuple[list[dict], str]:
    body = (root / f"{market}.json").read_bytes()
    return json.loads(body), hashlib.sha256(body).hexdigest()


def to_grid(rows: list[dict]) -> dict:
    """Daily series on a calendar grid; a day without a candle is None."""
    first = datetime.fromisoformat(rows[0]["date"]).replace(tzinfo=UTC)
    last = datetime.fromisoformat(rows[-1]["date"]).replace(tzinfo=UTC)
    n = (last - first).days + 1
    d = {"ts": [first + timedelta(days=i) for i in range(n)], **{k: [None] * n for k in ("open", "high", "low", "close", "volume")}}
    for r in rows:
        i = (datetime.fromisoformat(r["date"]).replace(tzinfo=UTC) - first).days
        for k in ("open", "high", "low", "close", "volume"):
            d[k][i] = r[k]
    return d
