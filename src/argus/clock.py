"""Clock offset against public NTP servers, measured in software.

Setting the Windows clock needs administrator rights. This module does not set
it: it measures how far the PC clock is from NTP time, so that code can correct
for the difference and recorded data can be corrected later.
"""
from __future__ import annotations

import json
import socket
import struct
import time
from pathlib import Path
from statistics import median

SERVERS = ("time.google.com", "time.cloudflare.com", "time.windows.com", "pool.ntp.org")
NTP_EPOCH = 2_208_988_800  # seconds between 1900-01-01 and 1970-01-01
offset_ms: float = 0.0     # NTP time minus PC time; 0 until measure() succeeds
measured_at: float | None = None


def _to_unix(sec: int, frac: int) -> float:
    return sec - NTP_EPOCH + frac / 2**32


def parse(reply: bytes, t1: float, t4: float) -> tuple[float, float] | None:
    """Offset and round-trip delay in seconds from one SNTP reply, or None if the reply is unusable."""
    if len(reply) < 48:
        return None
    mode, stratum = reply[0] & 0x7, reply[1]
    if mode != 4 or stratum == 0 or stratum > 15 or (reply[0] >> 6) == 3:  # not a server reply, kiss-of-death, or unsynchronised
        return None
    t2 = _to_unix(*struct.unpack("!II", reply[32:40]))
    t3 = _to_unix(*struct.unpack("!II", reply[40:48]))
    return ((t2 - t1) + (t3 - t4)) / 2, (t4 - t1) - (t3 - t2)


def query(server: str, timeout: float = 2.0) -> tuple[float, float] | None:
    packet = b"\x23" + 47 * b"\0"  # version 4, client mode
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            t1 = time.time()
            s.sendto(packet, (server, 123))
            reply, _ = s.recvfrom(512)
            t4 = time.time()
    except OSError:
        return None
    return parse(reply, t1, t4)


def measure(servers: tuple[str, ...] = SERVERS, max_delay: float = 0.5) -> dict | None:
    """Median offset over the servers that answered quickly. Updates the module's offset_ms."""
    global offset_ms, measured_at
    got = {s: r for s in servers if (r := query(s)) is not None and r[1] <= max_delay}
    if len(got) < 2:
        return None  # one server alone is not trusted
    offs = [r[0] for r in got.values()]
    if max(offs) - min(offs) > 1.0:
        return None  # the servers disagree by more than a second: do not pick a side
    offset_ms, measured_at = median(offs) * 1000, time.time()
    return {"local_ts": int(measured_at * 1000), "offset_ms": round(offset_ms, 1),
            "servers": {s: {"offset_ms": round(r[0] * 1000, 1), "delay_ms": round(r[1] * 1000, 1)} for s, r in got.items()}}


def now_ms() -> int:
    """PC time corrected by the last measured offset."""
    return int(time.time() * 1000 + offset_ms)


def log(root: Path, m: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    day = time.strftime("%Y-%m-%d", time.gmtime(m["local_ts"] / 1000))
    with open(root / f"{day}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(m) + "\n")


async def keep_measuring(log_root: Path | None = None, every_s: float = 600) -> None:
    """Measure now and then again every `every_s` seconds, for as long as the task lives."""
    import asyncio

    while True:
        m = await asyncio.to_thread(measure)
        if m and log_root is not None:
            log(log_root, m)
        await asyncio.sleep(every_s if m else 60)
