"""Binance public data files (data.binance.vision): spot 1-second klines, one zip per symbol and day, no key.

Only what EXP-014 registered is fetched (docs/research/EXPERIMENTS.md section 24). 2026 is refused.
A day without a file is recorded as missing; a second without trades has no bar and stays empty.
"""
from __future__ import annotations

import io
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

BASE = "https://data.binance.vision/data/spot/daily/klines"
DAY_S = 86_400


def path(root: Path, symbol: str, day: str) -> Path:
    return Path(root) / "external" / "binance" / "klines_1s" / symbol / f"{symbol}-1s-{day}.zip"


def fetch(root: Path, symbols: list[str], days: list[str], pause_s: float = 0.2, log=print) -> dict:
    got = had = missing = 0
    for day in days:
        if day >= "2026":
            raise ValueError("2026 is the untouched final segment; it is not fetched")
        for sym in symbols:
            p = path(root, sym, day)
            if p.exists() or p.with_suffix(".missing").exists():
                had += 1
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            try:
                with urllib.request.urlopen(f"{BASE}/{sym}/1s/{p.name}", timeout=60) as r:
                    body = r.read()
                p.write_bytes(body)
                got += 1
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                p.with_suffix(".missing").write_text("404", encoding="utf-8")
                missing += 1
                log(f"missing {sym} {day}")
            time.sleep(pause_s)
    return {"downloaded": got, "already_there": had, "missing": missing}


def closes(root: Path, symbol: str, day: str) -> np.ndarray | None:
    """Close of each 1-second bar of the UTC day, indexed by the second the bar starts; NaN where there is no bar."""
    p = path(root, symbol, day)
    if not p.exists():
        return None
    day0 = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())
    out = np.full(DAY_S, np.nan)
    with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
        text = z.read(z.namelist()[0]).decode("ascii", "replace")
    for line in text.splitlines():
        f = line.split(",")
        if len(f) < 5 or not f[0].isdigit():
            continue                                  # a header line in some files
        t = int(f[0])
        sec = t // 1_000_000 if t > 10**14 else t // 1000   # microseconds from 2025, milliseconds before
        i = sec - day0
        if 0 <= i < DAY_S:
            out[i] = float(f[4])
    return out
