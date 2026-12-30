"""Combined score: fourteen indicator and pattern votes in five groups, on finished daily bars.

Every component, parameter and the way they are combined were fixed in
docs/research/EXPERIMENTS.md section 40 before any result was seen. Parameters are the textbook
defaults of each indicator. Nothing here is fitted.

A vote is +1 (up), -1 (down) or 0 (neutral); NaN means it cannot be computed yet. The score of a day
is the mean of the five group means, and is NaN while any vote is NaN.
"""
from __future__ import annotations

import numpy as np

from argus.analysis import indicators as I
from argus.analysis import patterns as P

GROUPS = {
    "trend": ["sma20", "sma50_200", "macd", "adx", "supertrend", "ichimoku"],
    "momentum": ["rsi", "ret28", "cci"],
    "volume": ["obv", "mfi"],
    "breakout": ["donchian"],
    "pattern": ["chart", "candle"],
}
GROUP_KO = {"trend": "추세", "momentum": "모멘텀", "volume": "거래량", "breakout": "돌파", "pattern": "패턴"}
NAME_KO = {
    "sma20": "20일 이동평균", "sma50_200": "50·200일 이동평균", "macd": "MACD", "adx": "ADX", "supertrend": "슈퍼트렌드",
    "ichimoku": "일목 구름", "rsi": "RSI", "ret28": "28일 수익률", "cci": "CCI", "obv": "OBV", "mfi": "MFI",
    "donchian": "돈치안 돌파", "chart": "차트 패턴", "candle": "캔들 패턴",
}
WARMUP = 200            # days before the slowest component (SMA200) has a value
PIVOT_THRESHOLD = 0.10  # zigzag reversal on daily bars
CHART_DAYS = 10
CANDLE_DAYS = 3
CLOUD_SHIFT = 26


def _sign(a, b) -> np.ndarray:
    """+1 where a > b, -1 where a <= b, NaN where either is NaN."""
    a, b = np.asarray(a, dtype=float), np.broadcast_to(np.asarray(b, dtype=float), np.shape(a))
    out = np.where(a > b, 1.0, -1.0)
    out[np.isnan(a) | np.isnan(b)] = np.nan
    return out


def _band(x, hi, lo) -> np.ndarray:
    """+1 above hi, -1 below lo, 0 between, NaN where x or a bound is NaN."""
    x = np.asarray(x, dtype=float)
    hi, lo = np.broadcast_to(np.asarray(hi, dtype=float), x.shape), np.broadcast_to(np.asarray(lo, dtype=float), x.shape)
    out = np.where(x > hi, 1.0, np.where(x < lo, -1.0, 0.0))
    out[np.isnan(x) | np.isnan(hi) | np.isnan(lo)] = np.nan
    return out


def _shift(x: np.ndarray, n: int) -> np.ndarray:
    """x moved n bars later: out[i] = x[i - n]."""
    out = np.full(len(x), np.nan)
    if n < len(x):
        out[n:] = x[:len(x) - n]
    return out


def _tally(n: int, events: list[tuple[int, int]], days: int) -> np.ndarray:
    """Sign of the sum of the event signs that fall in the `days` bars ending at i."""
    net = np.zeros(n)
    for at, s in events:
        net[at:min(n, at + days)] += s
    return np.sign(net)


def chart_events(o, h, l, c, done: int = 0) -> list[tuple[int, int]]:
    """(bar, sign) of each classical pattern whose line a close crossed, found using bars up to that bar only.

    The detector is run again for each day from `done` on, over the bars up to that day, and a pattern
    counts only on the day its breakout happens. A later bar therefore cannot change an earlier day.
    """
    out = []
    for t in range(max(done, 20), len(c)):
        for p in P.detect(o[:t + 1], h[:t + 1], l[:t + 1], c[:t + 1], ("classical",), {"threshold": PIVOT_THRESHOLD}):
            if p.get("breakout_at") != t:
                continue
            side = p.get("breakout_direction")
            up = side == "up" if side else p["direction"] == "bullish"
            out.append((t, 1 if up else -1))
    return out


def candle_events(o, h, l, c) -> list[tuple[int, int]]:
    """(bar, sign) of each candlestick pattern at the close of its last bar. A doji is not counted."""
    return [(p["confirmed_at"], 1 if p["direction"] == "bullish" else -1)
            for p in P.candlestick_patterns(o, h, l, c) if p["direction"] != "neutral"]


def votes(o, h, l, c, v, chart: list[tuple[int, int]] | None = None) -> dict[str, np.ndarray]:
    """The fourteen votes for every bar. Bars must be finished days in order, with no missing value.

    `chart` lets a caller that already has the chart-pattern events pass them in; they are slow to find.
    """
    o, h, l, c, v = (np.asarray(x, dtype=float) for x in (o, h, l, c, v))
    n = len(c)
    macd, adx, ich = I.macd(c), I.adx(h, l, c), I.ichimoku(h, l, c)
    a, b = _shift(ich["senkou_a"], CLOUD_SHIFT), _shift(ich["senkou_b"], CLOUD_SHIFT)
    di = np.where(adx["adx"] >= 25, np.sign(adx["plus_di"] - adx["minus_di"]), 0.0)
    di[np.isnan(adx["adx"])] = np.nan
    don = I.donchian(h, l, 20)
    obv = I.obv(c, v)
    ret = np.full(n, np.nan)
    ret[28:] = c[28:] / c[:-28] - 1
    return {
        "sma20": _sign(c, I.sma(c, 20)),
        "sma50_200": _sign(I.sma(c, 50), I.sma(c, 200)),
        "macd": _sign(macd["hist"], 0.0),
        "adx": di,
        "supertrend": np.sign(I.supertrend(h, l, c)["direction"]),
        "ichimoku": _band(c, np.maximum(a, b), np.minimum(a, b)),
        "rsi": _band(I.rsi(c, 14), 50.0, 50.0),
        "ret28": _sign(ret, 0.0),
        "cci": _band(I.cci(h, l, c, 20), 100.0, -100.0),
        "obv": _sign(obv, I.sma(obv, 20)),
        "mfi": _band(I.mfi(h, l, c, v, 14), 50.0, 50.0),
        "donchian": _band(c, _shift(don["upper"], 1), _shift(don["lower"], 1)),
        "chart": _tally(n, chart_events(o, h, l, c) if chart is None else chart, CHART_DAYS),
        "candle": _tally(n, candle_events(o, h, l, c), CANDLE_DAYS),
    }


def score(vs: dict[str, np.ndarray]) -> np.ndarray:
    """Mean of the five group means. NaN on a day where any vote is NaN."""
    groups = [np.mean([vs[k] for k in names], axis=0) for names in GROUPS.values()]
    return np.mean(groups, axis=0)


def explain(vs: dict[str, np.ndarray], i: int = -1) -> dict:
    """One day's votes laid out for display: each group's mean and its components, and the score."""
    groups = []
    for g, names in GROUPS.items():
        items = [{"key": k, "name": NAME_KO[k], "vote": None if np.isnan(vs[k][i]) else int(vs[k][i])} for k in names]
        known = [x["vote"] for x in items if x["vote"] is not None]
        groups.append({"key": g, "name": GROUP_KO[g], "mean": sum(known) / len(names) if len(known) == len(names) else None, "items": items})
    s = score(vs)[i]
    return {"score": None if np.isnan(s) else float(s), "groups": groups}
