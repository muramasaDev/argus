"""Indicators over a time grid where a missing bar is None.

Every function returns a list aligned with its input. out[i] uses only bars
up to and including i, so it is usable once bar i has closed. A value is None
when the indicator is invalid at that bar.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta

Series = list  # list[float | None]


def to_grid(ts: list[datetime], unit: int, *columns: list[float]) -> tuple[list[datetime], list[Series]]:
    """Place bars on a fixed `unit`-minute grid from the first to the last ts. Missing slots stay None."""
    step = timedelta(minutes=unit)
    n = int((ts[-1] - ts[0]) / step) + 1
    grid_ts = [ts[0] + step * i for i in range(n)]
    out: list[Series] = [[None] * n for _ in columns]
    for k, t in enumerate(ts):
        i = int((t - ts[0]) / step)
        for col, dst in zip(columns, out):
            dst[i] = col[k]
    return grid_ts, out


def prev_max(x: Series, n: int) -> Series:
    """Max of the n bars before i (bar i excluded). None if any of them is missing."""
    out: Series = [None] * len(x)
    for i in range(n, len(x)):
        w = x[i - n : i]
        if None not in w:
            out[i] = max(w)
    return out


def rvol(volume: Series, n: int) -> Series:
    """volume[i] / mean(volume[i-n..i-1]). None if any bar is missing or the mean is 0."""
    out: Series = [None] * len(volume)
    for i in range(n, len(volume)):
        w = volume[i - n : i + 1]
        if None in w:
            continue
        base = sum(w[:-1]) / n
        if base > 0:
            out[i] = w[-1] / base
    return out


def ema(x: Series, n: int) -> Series:
    """EMA seeded with the SMA of the first n consecutive bars (TA-Lib default, no unstable period).

    A missing bar resets it: the next value appears after n consecutive bars.
    """
    out: Series = [None] * len(x)
    k = 2.0 / (n + 1)
    run: list[float] = []
    cur = None
    for i, v in enumerate(x):
        if v is None:
            run, cur = [], None
            continue
        if cur is None:
            run.append(v)
            if len(run) == n:
                cur = sum(run) / n
                out[i] = cur
        else:
            cur = v * k + cur * (1 - k)
            out[i] = cur
    return out


def prev_min_existing(x: Series, n: int) -> Series:
    """Min of the last n EXISTING bars before i. Gaps are skipped so that an exit rule survives an outage."""
    out: Series = [None] * len(x)
    last: deque = deque(maxlen=n)
    for i, v in enumerate(x):
        if len(last) == n:
            out[i] = min(last)
        if v is not None:
            last.append(v)
    return out


def resample(ts: list[datetime], unit: int, factor: int, open_: Series, high: Series, low: Series,
             close: Series, volume: Series, need: str = "all") -> tuple[list[datetime], list[Series]]:
    """Merge `factor` grid bars into one, on boundaries aligned to the UTC epoch.

    need="all": a merged bar is None unless every one of its source bars exists, so a partly
    observed period is never passed off as a complete bar.
    need="ends": the first and the last source bar must exist, so open and close are real prices;
    high, low and volume then cover only the bars that exist. For rules that use open and close only.
    """
    big = unit * factor * 60
    first = int(ts[0].timestamp()) // big
    n = int(ts[-1].timestamp()) // big - first + 1
    step = timedelta(seconds=big)
    start = datetime.fromtimestamp(first * big, tz=ts[0].tzinfo)
    grid = [start + step * i for i in range(n)]
    o: Series = [None] * n
    h: Series = [None] * n
    l: Series = [None] * n
    c: Series = [None] * n
    v: Series = [None] * n
    offset = int((ts[0] - start).total_seconds()) // (unit * 60)  # slots of the first bucket that precede the data
    for b in range(n):
        lo = b * factor - offset
        if lo < 0 or lo + factor > len(ts):
            continue
        w = close[lo : lo + factor]
        if (None in w) if need == "all" else (w[0] is None or w[-1] is None):
            continue
        o[b], c[b] = open_[lo], close[lo + factor - 1]
        h[b] = max(x for x in high[lo : lo + factor] if x is not None)
        l[b] = min(x for x in low[lo : lo + factor] if x is not None)
        v[b] = sum(x for x in volume[lo : lo + factor] if x is not None)
    return grid, [o, h, l, c, v]


def heikin_ashi(open_: Series, high: Series, low: Series, close: Series) -> tuple[Series, Series]:
    """Heikin-Ashi open and close. A missing bar resets the recursion: the next bar is seeded with (open+close)/2."""
    n = len(close)
    ha_o: Series = [None] * n
    ha_c: Series = [None] * n
    prev_o = prev_c = None
    for i in range(n):
        if close[i] is None:
            prev_o = prev_c = None
            continue
        ha_c[i] = (open_[i] + high[i] + low[i] + close[i]) / 4
        ha_o[i] = (open_[i] + close[i]) / 2 if prev_o is None else (prev_o + prev_c) / 2
        prev_o, prev_c = ha_o[i], ha_c[i]
    return ha_o, ha_c


def crossed_above(a: Series, b: Series) -> list[bool]:
    """True at i when a is above b at i and was at or below it at i-1. Both bars must be valid."""
    out = [False] * len(a)
    for i in range(1, len(a)):
        if None in (a[i], b[i], a[i - 1], b[i - 1]):
            continue
        out[i] = a[i] > b[i] and a[i - 1] <= b[i - 1]
    return out


def sma(x: Series, n: int) -> Series:
    """Mean of the n bars ending at i (bar i included). None if any of them is missing."""
    out: Series = [None] * len(x)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1 : i + 1]
        if None not in w:
            out[i] = sum(w) / n
    return out
