"""EXP-013: volume-surge breakout on altcoins, 15-minute bars, held one or four hours.

Registered in docs/research/EXPERIMENTS.md section 23 before the candles were fetched.
This file holds the pool selection (daily bars only) and, once the data is in, the simulation.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from argus.experiments import exp009

CONFIG = {
    "id": "EXP-013",
    "exclude": ["KRW-BTC", "KRW-ETH"],
    "pool_size": 20,
    "pool_window_days": 30,
    "min_listed_days": 60,
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "lookback_bars": 96,
    "value_multiple": 3.0,
    "hold_bars": [4, 16],
    "stop": 0.03,
    "max_positions": 5,
    "fee": 0.0005,
    "min_slip": 0.0005,
    "bootstrap_n": 5000,
    "seed": 20261229,
    "min_trades": 300,
    "alpha": 0.05,
}


def pools(panel: dict, cfg: dict = CONFIG) -> dict:
    """date -> markets tradable that day: top by mean traded value over the previous 30 days, known the day before."""
    c, v, markets = panel["close"], panel["volume"], panel["markets"]
    value = c * v
    w, need = cfg["pool_window_days"], cfg["min_listed_days"]
    banned = np.array([m in cfg["exclude"] for m in markets])
    seen = np.cumsum(np.isfinite(c), axis=0)          # days with a candle so far
    first = np.argmax(np.isfinite(c), axis=0)         # index of the first candle
    has_any = np.isfinite(c).any(axis=0)
    out = {}
    for d in range(max(w, need), len(panel["dates"])):
        win = value[d - w : d]                        # the 30 days before d
        ok = np.isfinite(win).all(axis=0) & has_any & (d - first >= need) & ~banned & (seen[d - 1] > 0)
        idx = np.flatnonzero(ok)
        if not len(idx):
            continue
        mean = win[:, idx].mean(axis=0)
        top = idx[np.argsort(-mean, kind="stable")[: cfg["pool_size"]]]
        out[panel["dates"][d].date()] = [markets[j] for j in top]
    return out


def fetch_list(data: Path, cfg: dict = CONFIG) -> list[str]:
    """Every market that was in the pool on at least one day of the dev or validation segment."""
    from datetime import date

    p = pools(exp009.load_panel(Path(data) / "raw" / "upbit" / "daily"), cfg)
    lo, hi = date.fromisoformat(cfg["segments"]["dev"][0]), date.fromisoformat(cfg["segments"]["val"][1])
    return sorted({m for d, ms in p.items() if lo <= d < hi for m in ms})
