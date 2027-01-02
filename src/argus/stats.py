"""Daily returns, block bootstrap, Holm correction and the deflated Sharpe ratio."""
from __future__ import annotations

import math
from datetime import datetime
from statistics import NormalDist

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


EULER_MASCHERONI = 0.5772156649


def expected_max_sharpe(trial_sharpe_sd: float, trials: int) -> float:
    """The Sharpe ratio the best of `trials` independent zero-skill backtests is expected to show.

    Bailey and Lopez de Prado, "The Deflated Sharpe Ratio" (appendix code): the standard deviation of the Sharpe
    ratios across trials times a blend of two Normal quantiles. Not annualised: same unit as the input.
    """
    if trials < 2 or trial_sharpe_sd <= 0:
        return 0.0
    q = NormalDist().inv_cdf
    return trial_sharpe_sd * ((1 - EULER_MASCHERONI) * q(1 - 1 / trials) + EULER_MASCHERONI * q(1 - 1 / (trials * math.e)))


def deflated_sharpe(returns: np.ndarray, trials: int, trial_sharpe_sd: float) -> dict | None:
    """Probability that the true Sharpe ratio of `returns` is above what the best of `trials` tries shows by luck.

    `returns` are per-period simple returns and `trial_sharpe_sd` is the standard deviation, per period, of the
    Sharpe ratios of all the trials. The estimate is the probabilistic Sharpe ratio with the expected maximum as its
    threshold; it corrects for sample length, skewness and kurtosis. The authors' pass mark is 0.95. None when the
    series is too short or does not move.
    """
    r = np.asarray(returns, dtype=float)
    n = len(r)
    sd = r.std(ddof=1) if n > 3 else 0.0
    if sd <= 0:
        return None
    sr = float(r.mean() / sd)
    z = (r - r.mean()) / r.std(ddof=0)
    skew, kurt = float((z ** 3).mean()), float((z ** 4).mean())
    threshold = expected_max_sharpe(trial_sharpe_sd, trials)
    spread = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if spread <= 0:
        return None
    dsr = NormalDist().cdf((sr - threshold) * math.sqrt(n - 1) / math.sqrt(spread))
    return {"sharpe": sr, "threshold": threshold, "deflated": dsr, "skew": skew, "kurtosis": kurt, "periods": n, "trials": trials}


def t_tail(t: float, df: int) -> float:
    """Two-sided p of Student's t. With t = sqrt(df) tan(a) the density is a power of the cosine, summed here at midpoints."""
    a, n = math.atan(abs(t) / math.sqrt(df)), 20_000
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(math.pi)
    return max(0.0, 1 - 2 * c * float(np.sum(np.cos((np.arange(n) + 0.5) * a / n) ** (df - 1))) * a / n)


def t_quantile(p: float, df: int) -> float:
    """The t whose two-sided tail is p."""
    lo, hi = 0.0, 1000.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if t_tail(mid, df) > p else (lo, mid)
    return hi
