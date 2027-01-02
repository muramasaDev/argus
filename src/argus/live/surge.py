"""Which markets had an unusual volume yesterday: the sort of EXP-051 on the latest daily candles.

For display only. The candles are kept in memory and never written to disk; nothing here feeds a trading rule.
The eligibility, the signal and the top fifth are the experiment's own functions, so the mark means what was tested.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from argus.experiments import exp051

DAYS = 63      # the day itself and the 62 before it: 31 for the signal, 60 for the listing rule


def panel(candles: dict[str, list[dict]], today: str) -> dict:
    """Day x market arrays ending at `today` from exchange daily rows; a missing day is NaN. Markets in name order."""
    last = date.fromisoformat(today)
    row = {(last - timedelta(days=DAYS - 1 - i)).isoformat(): i for i in range(DAYS)}
    markets = sorted(candles)
    o, c, v = (np.full((DAYS, len(markets)), np.nan) for _ in range(3))
    for j, m in enumerate(markets):
        for r in candles[m]:
            i = row.get(str(r.get("candle_date_time_utc", ""))[:10])
            if i is not None:
                o[i, j], c[i, j], v[i, j] = r["opening_price"], r["trade_price"], r["candle_acc_trade_volume"]
    return {"markets": markets, "open": o, "close": c, "volume": v}


def table(candles: dict[str, list[dict]], today: str, cfg: dict = exp051.CONFIG) -> dict:
    """{"day", "names", "top", "z"}: the markets with a signal today, the top fifth of them, and each one's value.

    A market whose first candle inside the window is under 60 days old counts as too new, as in the experiment; an
    old market that did not trade on the first days of the window is left out the same way.
    """
    p = panel(candles, today)
    d = DAYS - 1
    members, sig = exp051.signal(p, d, exp051.universe(p, d, cfg), cfg)
    z = {p["markets"][j]: round(float(s), 2) for j, s in zip(members, sig)}
    if len(members) < cfg["min_names"]:
        return {"day": today, "names": len(members), "top": [], "z": z}
    return {"day": today, "names": len(members), "top": sorted(p["markets"][j] for j in exp051.fifths(members, sig, cfg)[4]), "z": z}
