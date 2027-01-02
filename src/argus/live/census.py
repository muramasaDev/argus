"""A daily record of every KRW market on Upbit: which ones exist, their warning flags and the finished day's close.

A market that is delisted disappears from the exchange's API together with its price history, so a later study of
warning designations or delistings cannot be made free of survivorship bias from history alone. This record keeps what
would be lost. It reads two public endpoints once a day and writes one file; it places no order and uses no key.

The record is not an experiment and is read by none. A study on it is registered before its files are opened.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DAY_MS = 86_400_000
CONFIG = {
    "start": "2027-01-01",      # the first finished day that is recorded; 2026 closes are not written
    "settle_s": 300,            # wait this long after 00:00 UTC, so the exchange has rolled the day
    "every_s": 600,
    "chunk": 100,               # markets per ticker request
}
TICKER_FIELDS = ("trade_date", "trade_price", "prev_closing_price", "opening_price", "high_price", "low_price",
                 "acc_trade_price", "acc_trade_price_24h", "acc_trade_volume_24h", "timestamp")


def _day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")


def snapshot(get, chunk: int = CONFIG["chunk"]) -> list[dict]:
    """Every KRW market with its flags and the ticker fields kept as the exchange sent them."""
    listing = [r for r in get("market/all", {"is_details": "true"}) if r["market"].startswith("KRW-")]
    names = sorted(r["market"] for r in listing)
    ticks: dict[str, dict] = {}
    for i in range(0, len(names), chunk):
        for r in get("ticker", {"markets": ",".join(names[i:i + chunk])}):
            ticks[r["market"]] = r
    out = []
    for r in sorted(listing, key=lambda r: r["market"]):
        event, t = r.get("market_event") or {}, ticks.get(r["market"])
        out.append({"market": r["market"], "name": r.get("korean_name", ""), "warning": bool(event.get("warning", False)),
                    "caution": {k: bool(v) for k, v in (event.get("caution") or {}).items()},
                    "ticker": {k: t.get(k) for k in TICKER_FIELDS} if t else None})
    return out


def close_of(row: dict, day: str) -> float | None:
    """The close of the finished day from a row taken on the next UTC day.

    With a trade since the roll the exchange reports that close as the previous close. Without one the last trade is
    still the close. A row without a ticker, or stamped with some other date, gives nothing.
    """
    t = row.get("ticker")
    if not t or not t.get("trade_date"):
        return None
    traded = f"{t['trade_date'][:4]}-{t['trade_date'][4:6]}-{t['trade_date'][6:]}"
    nxt = (datetime.fromisoformat(day) + timedelta(days=1)).strftime("%Y-%m-%d")
    if traded == nxt:
        return t.get("prev_closing_price")
    return t.get("trade_price") if traded <= day else None


class Census:
    def __init__(self, root: Path, get=None, cfg: dict = CONFIG):
        if get is None:
            from argus.live import market_api

            get = market_api._get
        self.root, self._get, self.cfg = Path(root), get, cfg
        self.note = ""

    def path(self, day: str) -> Path:
        return self.root / f"{day}.json"

    def step(self, now_ms: int) -> bool:
        """Write yesterday's file if it is not there yet and the day has settled. True when a file was written."""
        if now_ms % DAY_MS < self.cfg["settle_s"] * 1000:
            return False
        day = _day(now_ms - DAY_MS)
        if day < self.cfg["start"] or self.path(day).exists():
            return False
        rows = snapshot(self._get, self.cfg["chunk"])
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path(day).with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": day, "taken_at": now_ms, "markets": rows}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path(day))
        self.note = f"{day} 기록, {len(rows)}종목"
        return True

    async def keep_running(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.step, int(time.time() * 1000))
            except Exception as e:      # tried again at the next pass; a day whose every pass fails stays a gap
                self.note = f"오류: {type(e).__name__}"
            await asyncio.sleep(self.cfg["every_s"])


def load(root: Path, day: str) -> dict | None:
    p = Path(root) / f"{day}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def gone(root: Path, day: str, next_day: str) -> list[str] | None:
    """Markets recorded on one day and absent from the next record. None when either file is missing."""
    a, b = load(root, day), load(root, next_day)
    if a is None or b is None:
        return None
    return sorted({r["market"] for r in a["markets"]} - {r["market"] for r in b["markets"]})
