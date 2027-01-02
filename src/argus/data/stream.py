"""Upbit public WebSocket recorder for trades and order book snapshots.

Read-only market data. Each line of the output is the exchange message plus
`recv_ts` (local receive time, ms). Connection drops are written to
events.jsonl so that gaps in the recording are known, not guessed.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import websockets

from argus import clock

URL = "wss://api.upbit.com/websocket/v1"
UTC = timezone.utc
BOOK_KEYS = ("orderbook_units", "total_ask_size", "total_bid_size")


class HourlyWriter:
    """Write JSON lines to <root>/<kind>/<YYYY-MM-DD>/<HH>.jsonl.gz, by UTC receive hour.

    A file that already exists is never appended to: a run that starts inside an hour another
    run already wrote opens <HH>.1.jsonl.gz, <HH>.2.jsonl.gz and so on. A recorder that was
    killed leaves a gzip stream without its trailer, and appending after one makes the rest
    of the file unreadable to ordinary gzip tools.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self._open: dict[str, tuple[str, object]] = {}

    def write(self, kind: str, recv: datetime, obj: dict) -> None:
        key = recv.strftime("%Y-%m-%d/%H")
        cur = self._open.get(kind)
        if cur is None or cur[0] != key:
            if cur:
                cur[1].close()
            path = self.root / kind / f"{key}.jsonl.gz"
            path.parent.mkdir(parents=True, exist_ok=True)
            part = 0
            while path.exists():
                part += 1
                path = self.root / kind / f"{key}.{part}.jsonl.gz"
            cur = (key, gzip.open(path, "xt", encoding="utf-8"))
            self._open[kind] = cur
        cur[1].write(json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n")

    def flush(self) -> None:
        for _, fh in self._open.values():
            fh.flush()

    def close(self) -> None:
        for _, fh in self._open.values():
            fh.close()
        self._open.clear()


class BookDedup:
    """Upbit resends the full top-N book about every 100 ms even when nothing changed."""

    def __init__(self):
        self._last: dict[str, tuple] = {}

    def is_new(self, msg: dict) -> bool:
        sig = tuple(json.dumps(msg.get(k), sort_keys=True) for k in BOOK_KEYS)
        if self._last.get(msg["code"]) == sig:
            return False
        self._last[msg["code"]] = sig
        return True


def subscription(markets: list[str], depth: int) -> list[dict]:
    return [
        {"ticket": uuid.uuid4().hex},
        {"type": "trade", "codes": markets},
        {"type": "orderbook", "codes": [f"{m}.{depth}" for m in markets]},
        {"format": "DEFAULT"},
    ]


def _event(root: Path, kind: str, detail: str = "") -> None:
    root.mkdir(parents=True, exist_ok=True)
    line = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "event": kind, "detail": detail}
    with open(root / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(line) + "\n")


async def record(markets: list[str], root: Path, depth: int = 15, seconds: float | None = None) -> dict:
    """Record until cancelled, or for `seconds`. Reconnects with backoff."""
    root = Path(root)
    writer, dedup = HourlyWriter(root), BookDedup()
    counts = {"trade": 0, "orderbook": 0, "orderbook_unchanged": 0, "reconnects": 0}
    deadline = time.monotonic() + seconds if seconds else None
    backoff, last_flush = 1.0, time.monotonic()
    _event(root, "start", f"markets={markets} depth={depth}")
    # recv_ts stays the raw PC time. The measured NTP offset is logged beside the data so it can be applied later.
    clock_task = asyncio.create_task(clock.keep_measuring(root.parent / "clock"))
    try:
        while deadline is None or time.monotonic() < deadline:
            try:
                async with websockets.connect(URL, ping_interval=30, ping_timeout=20) as ws:
                    _event(root, "connected")
                    await ws.send(json.dumps(subscription(markets, depth)))
                    backoff = 1.0
                    while deadline is None or time.monotonic() < deadline:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5)
                        except asyncio.TimeoutError:
                            continue
                        recv = datetime.now(UTC)
                        msg = json.loads(raw)
                        kind = msg.get("type")
                        if kind == "trade":
                            counts["trade"] += 1
                        elif kind == "orderbook":
                            if not dedup.is_new(msg):
                                counts["orderbook_unchanged"] += 1
                                continue
                            counts["orderbook"] += 1
                        elif "error" in msg:
                            _event(root, "server_error", json.dumps(msg))
                            continue
                        else:
                            continue  # {"status":"UP"} keepalive
                        msg["recv_ts"] = int(recv.timestamp() * 1000)
                        writer.write(kind, recv, msg)
                        if time.monotonic() - last_flush > 5:
                            writer.flush()
                            last_flush = time.monotonic()
            except (OSError, websockets.WebSocketException) as e:
                counts["reconnects"] += 1
                _event(root, "disconnected", repr(e))
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
    finally:
        clock_task.cancel()
        writer.close()
        _event(root, "stop", json.dumps(counts))
    return counts
