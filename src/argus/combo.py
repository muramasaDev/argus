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
# What each vote compares, with its settings, for the screen. The votes themselves are computed in votes().
RULE_KO = {
    "sma20": "종가가 20일 평균보다 위면 +1, 아래면 −1",
    "sma50_200": "50일 평균이 200일 평균보다 위면 +1, 아래면 −1",
    "macd": "MACD(12, 26, 9) 히스토그램이 0보다 크면 +1, 작으면 −1",
    "adx": "ADX(14)가 25 이상일 때 +DI가 −DI보다 크면 +1, 작으면 −1. 25 미만이면 0",
    "supertrend": "슈퍼트렌드(10, 3)가 상승 방향이면 +1, 하락 방향이면 −1",
    "ichimoku": "종가가 일목 구름(9, 26, 52) 위면 +1, 아래면 −1, 안이면 0",
    "rsi": "RSI(14)가 50보다 크면 +1, 작으면 −1",
    "ret28": "28일 전 종가 대비 수익률이 0보다 크면 +1, 작으면 −1",
    "cci": "CCI(20)가 +100보다 크면 +1, −100보다 작으면 −1, 그 사이는 0",
    "obv": "OBV가 자신의 20일 평균보다 위면 +1, 아래면 −1",
    "mfi": "MFI(14)가 50보다 크면 +1, 작으면 −1",
    "donchian": "종가가 직전 20일 고가보다 높으면 +1, 직전 20일 저가보다 낮으면 −1, 그 사이는 0",
    "chart": "최근 10일 안에 확정된 차트 패턴 돌파의 방향 합의 부호",
    "candle": "최근 3일 캔들 패턴의 방향 합의 부호",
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


def readings(o, h, l, c, v, i: int = -1) -> dict[str, str]:
    """The figures behind one day's votes, as short text for the screen. Display only: no vote is derived from this."""
    o, h, l, c, v = (np.asarray(x, dtype=float) for x in (o, h, l, c, v))
    macd, adx, ich, don, obv = I.macd(c), I.adx(h, l, c), I.ichimoku(h, l, c), I.donchian(h, l, 20), I.obv(c, v)
    a, b = _shift(ich["senkou_a"], CLOUD_SHIFT), _shift(ich["senkou_b"], CLOUD_SHIFT)
    top, bottom = np.maximum(a, b)[i], np.minimum(a, b)[i]
    s20, s50, s200 = I.sma(c, 20)[i], I.sma(c, 50)[i], I.sma(c, 200)[i]
    back = c[i - 28] if len(c) > 28 else np.nan

    def pct(x: float) -> str:
        return "–" if np.isnan(x) else f"{x * 100:+.1f}%"

    def num(x: float, d: int = 1) -> str:
        return "–" if np.isnan(x) else f"{x:.{d}f}"

    return {
        "sma20": "평균 대비 " + pct(c[i] / s20 - 1),
        "sma50_200": "50일이 200일 대비 " + pct(s50 / s200 - 1),
        "macd": "히스토그램 " + ("–" if np.isnan(macd["hist"][i]) else f"{macd['hist'][i] / c[i] * 100:+.2f}% (종가 대비)"),
        "adx": f"ADX {num(adx['adx'][i])}, +DI {num(adx['plus_di'][i])}, −DI {num(adx['minus_di'][i])}",
        "supertrend": "상승" if I.supertrend(h, l, c)["direction"][i] > 0 else "하락",
        "ichimoku": "–" if np.isnan(top) else "구름 위" if c[i] > top else "구름 아래" if c[i] < bottom else "구름 안",
        "rsi": num(I.rsi(c, 14)[i]),
        "ret28": pct(c[i] / back - 1),
        "cci": num(I.cci(h, l, c, 20)[i], 0),
        "obv": "평균 위" if obv[i] > I.sma(obv, 20)[i] else "평균 아래",
        "mfi": num(I.mfi(h, l, c, v, 14)[i]),
        "donchian": "–" if len(c) < 22 else "고가 대비 " + pct(c[i] / _shift(don["upper"], 1)[i] - 1) + ", 저가 대비 " + pct(c[i] / _shift(don["lower"], 1)[i] - 1),
    }


def score(vs: dict[str, np.ndarray]) -> np.ndarray:
    """Mean of the five group means. NaN on a day where any vote is NaN."""
    groups = [np.mean([vs[k] for k in names], axis=0) for names in GROUPS.values()]
    return np.mean(groups, axis=0)


def explain(vs: dict[str, np.ndarray], i: int = -1) -> dict:
    """One day's votes laid out for display: each group's mean and its components, and the score."""
    groups = []
    for g, names in GROUPS.items():
        items = [{"key": k, "name": NAME_KO[k], "rule": RULE_KO[k], "vote": None if np.isnan(vs[k][i]) else int(vs[k][i])} for k in names]
        known = [x["vote"] for x in items if x["vote"] is not None]
        groups.append({"key": g, "name": GROUP_KO[g], "mean": sum(known) / len(names) if len(known) == len(names) else None, "items": items})
    s = score(vs)[i]
    return {"score": None if np.isnan(s) else float(s), "groups": groups}
