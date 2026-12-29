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
