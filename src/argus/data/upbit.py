"""Upbit public REST candles. No API key, no order endpoints."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://api.upbit.com/v1"
MAX_COUNT = 200
MIN_INTERVAL_S = 0.13  # candles group allows 10 req/s; stay under it
UTC = timezone.utc

Fetcher = Callable[[str, int, datetime, int], list[dict]]

_last_call = 0.0


def fetch_minute_candles(market: str, unit: int, to: datetime, count: int = MAX_COUNT) -> list[dict]:
    """Return up to `count` raw candles that opened strictly before `to`, newest first."""
    global _last_call
    params = {"market": market, "count": count, "to": to.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    url = f"{BASE}/candles/minutes/{unit}?{urlencode(params)}"
    for attempt in range(6):
        wait = MIN_INTERVAL_S - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()
        try:
            req = Request(url, headers={"accept": "application/json", "user-agent": "argus-research"})
            with urlopen(req, timeout=20) as resp:
                return json.load(resp)
        except HTTPError as e:
            if e.code != 429:  # 418 means a temporary ban: stop instead of hammering
                raise
            time.sleep(1 + attempt)
        except (URLError, TimeoutError):
            time.sleep(2**attempt)
    raise RuntimeError(f"Upbit request kept failing: {url}")


def normalize(raw: list[dict]) -> list[dict]:
    """Map Upbit fields to the ARGUS candle schema. `ts` is the candle OPEN time in UTC."""
    rows = []
    for c in raw:
        rows.append(
            {
                "market": c["market"],
                "unit": int(c["unit"]),
                "ts": datetime.fromisoformat(c["candle_date_time_utc"]).replace(tzinfo=UTC),
                "open": float(c["opening_price"]),
                "high": float(c["high_price"]),
                "low": float(c["low_price"]),
                "close": float(c["trade_price"]),
                "volume": float(c["candle_acc_trade_volume"]),  # base asset
                "value": float(c["candle_acc_trade_price"]),  # quote currency (KRW)
                # Some early candles come back with a null timestamp.
                "last_trade_ts": datetime.fromtimestamp(c["timestamp"] / 1000, UTC) if c.get("timestamp") else None,
            }
        )
    return rows


def backfill(
    market: str,
    unit: int,
    start: datetime | None,
    end: datetime,
    now: datetime,
    fetch: Fetcher = fetch_minute_candles,
    progress: Callable[[datetime, int], None] | None = None,
) -> list[dict]:
    """Collect closed candles with start <= ts < end, oldest first.

    A candle is closed when ts + unit <= now; the still-forming candle is dropped.
    Upbit returns no candle for a period without trades, so gaps are expected
    and are left as gaps.
    """
    step = timedelta(minutes=unit)
    by_ts: dict[datetime, dict] = {}
    to = end
    while True:
        batch = normalize(fetch(market, unit, to, MAX_COUNT))
        if not batch:
            break
        oldest = min(r["ts"] for r in batch)
        for r in batch:
            if r["ts"] < end and r["ts"] + step <= now and (start is None or r["ts"] >= start):
                by_ts[r["ts"]] = r
        if progress:
            progress(oldest, len(by_ts))
        if oldest >= to or (start is not None and oldest <= start):
            break
        to = oldest
    return [by_ts[k] for k in sorted(by_ts)]
