"""The last closed quarter-hour bar of a market by EXP-056's definition: how its traded value compares with the hours before.

For the screen only. EXP-056 found the hour after such a bar lower than after other bars; this is a past frequency, not a forecast.
The candles are the exchange's most recent ones, held in memory and never saved.
"""
from __future__ import annotations

import numpy as np

from argus.experiments import exp056

BAR_S = 900
BARS = 200          # one request; more than the 96 slots of the quiet stretch plus the 23 of the lookback


def mark(rows: list[dict], now_s: int, cfg: dict = exp056.CONFIG) -> dict:
    """{"time", "ratio", "ret", "lift"} of the slot that closed last. No trade in that slot, or too little before it: ratio is None."""
    slot = now_s // BAR_S - 1
    out = {"time": slot * BAR_S, "ratio": None, "ret": None, "lift": False}
    rows = [r for r in rows if r["time"] // BAR_S <= slot]
    if not rows or rows[-1]["time"] // BAR_S != slot:
        return out
    first = rows[0]["time"] // BAR_S
    g = {"t0": first * BAR_S * 1000}
    for k in ("open", "close", "value"):
        a = np.full(slot - first + 1, np.nan)
        for r in rows:
            a[r["time"] // BAR_S - first] = r[k]
        g[k] = a
    f = exp056.classify(g, cfg)
    ratio = f["ratio"][-1]
    if np.isnan(ratio):
        return out
    return {**out, "ratio": round(float(ratio), 2), "ret": float(f["ret"][-1]), "lift": bool(f["pre"][-1])}
