"""Daily returns, block bootstrap and Holm correction."""
from __future__ import annotations

import math
from datetime import datetime

import numpy as np


def daily_equity(ts: list[datetime], equity: list[float]) -> tuple[list, np.ndarray]:
    """Last equity value of each UTC day that has at least one bar."""
    days, vals = [], []
    for t, v in zip(ts, equity):
        d = t.date()
        if days and days[-1] == d:
            vals[-1] = v
        else:
            days.append(d)
            vals.append(v)
    return days, np.asarray(vals, dtype=float)


def daily_log_returns(ts: list[datetime], equity: list[float], start_value: float) -> tuple[list, np.ndarray]:
    days, vals = daily_equity(ts, equity)
    return days, np.diff(np.log(np.concatenate(([start_value], vals))))


def sharpe(daily_log: np.ndarray, periods: int = 365) -> float | None:
    """Annualised Sharpe from daily simple returns, zero risk-free rate, 365 days a year."""
    r = np.expm1(daily_log)
    sd = r.std(ddof=1) if len(r) > 1 else 0.0
    return float(r.mean() / sd * math.sqrt(periods)) if sd > 0 else None


def block_bootstrap_mean(d: np.ndarray, block: int, n: int, seed: int) -> dict:
    """Circular block bootstrap of the mean of d.

    Returns the observed mean, a 95% percentile interval, and a two-sided
    p-value for mean = 0 (bootstrap distribution centred on the observed mean).
    """
    d = np.asarray(d, dtype=float)
    T = len(d)
    obs = float(d.mean())
    rng = np.random.default_rng(seed)
    n_blocks = math.ceil(T / block)
    starts = rng.integers(0, T, size=(n, n_blocks))
    idx = ((starts[:, :, None] + np.arange(block)) % T).reshape(n, -1)[:, :T]
    means = d[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    p = float((np.abs(means - obs) >= abs(obs) - 1e-18).mean()) if obs != 0 else 1.0
    return {"mean": obs, "ci_low": float(lo), "ci_high": float(hi), "p": p}


def holm(pvals: list[float]) -> list[float]:
    """Holm step-down adjusted p-values, returned in the input order."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, pvals[i] * (m - rank)))
        adj[i] = running
    return adj
