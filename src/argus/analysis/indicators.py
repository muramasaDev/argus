"""Technical indicators over numpy OHLCV arrays.

Every series function returns arrays as long as its input. out[i] uses bars 0..i only, and is NaN
while the value is not defined (warm-up, or a division by zero such as a zero-range window).
Nothing is filled or carried forward. Inputs are expected without NaN; a NaN inside an input
propagates, and restarts the warm-up of the recursive averages.

Recursive averages are seeded with the plain mean of their first n values (the TA-Lib convention,
same as argus.indicators.ema), so a value does not depend on how much history precedes the window
by more than the usual exponential tail.
"""
from __future__ import annotations

import math
from numbers import Real

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


class BadInput(ValueError):
    """Input a caller can fix. The message is Korean and may be shown to the user."""


def _f(x) -> np.ndarray:
    return np.asarray(x, dtype=float)


def _period(n: int) -> int:
    if n < 1:
        raise ValueError("period must be >= 1")
    return int(n)


def _rolling(x, n: int, fn) -> np.ndarray:
    """fn over the n bars ending at i."""
    x = _f(x)
    out = np.full(len(x), np.nan)
    if _period(n) <= len(x):
        out[n - 1:] = fn(sliding_window_view(x, n), axis=1)
    return out


def _div(a, b) -> np.ndarray:
    """a / b, NaN where b is 0."""
    a, b = _f(a), _f(b)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = a / b
    out[b == 0] = np.nan
    return out


def _smooth(x, n: int, alpha: float) -> np.ndarray:
    """y[i] = y[i-1] + alpha * (x[i] - y[i-1]), seeded with the mean of the first n consecutive values."""
    x = _f(x)
    _period(n)
    out = np.full(len(x), np.nan)
    run, acc, cur = 0, 0.0, math.nan
    for i, v in enumerate(x.tolist()):
        if v != v:
            run, acc, cur = 0, 0.0, math.nan
        elif cur != cur:
            run += 1
            acc += v
            if run == n:
                cur = acc / n
                out[i] = cur
        else:
            cur += alpha * (v - cur)
            out[i] = cur
    return out


def rolling_max(x, n: int) -> np.ndarray:
    return _rolling(x, n, np.max)


def rolling_min(x, n: int) -> np.ndarray:
    return _rolling(x, n, np.min)


# ---- moving averages ----

def sma(x, n: int) -> np.ndarray:
    """Mean of the n bars ending at i. First value at n-1."""
    return _rolling(x, n, np.mean)


def ema(x, n: int) -> np.ndarray:
    """Exponential average, alpha = 2 / (n + 1). First value at n-1 (the SMA seed)."""
    return _smooth(x, n, 2.0 / (n + 1))


def rma(x, n: int) -> np.ndarray:
    """Wilder's average, alpha = 1 / n. First value at n-1 (the SMA seed)."""
    return _smooth(x, n, 1.0 / n)


def wma(x, n: int) -> np.ndarray:
    """Linearly weighted average: weight 1 on the oldest bar of the window, n on the newest."""
    w = np.arange(1, _period(n) + 1, dtype=float)
    return _rolling(x, n, lambda win, axis: win @ w / w.sum())


# ---- volatility ----

def bollinger(close, n: int = 20, k: float = 2.0) -> dict[str, np.ndarray]:
    """SMA(n) +/- k population standard deviations (ddof=0, as Bollinger defines it)."""
    mid = sma(close, n)
    sd = _rolling(close, n, np.std)
    return {"mid": mid, "upper": mid + k * sd, "lower": mid - k * sd}


def true_range(high, low, close) -> np.ndarray:
    """max(H-L, |H-prevC|, |L-prevC|). NaN at index 0, where there is no previous close."""
    high, low, close = _f(high), _f(low), _f(close)
    out = np.full(len(close), np.nan)
    if len(close) > 1:
        pc = close[:-1]
        out[1:] = np.maximum(high[1:] - low[1:], np.maximum(np.abs(high[1:] - pc), np.abs(low[1:] - pc)))
    return out


def atr(high, low, close, n: int = 14) -> np.ndarray:
    """Wilder's ATR. First value at index n: the mean of TR[1..n]."""
    return rma(true_range(high, low, close), n)


def donchian(high, low, n: int = 20) -> dict[str, np.ndarray]:
    """Highest high and lowest low of the n bars ending at i (bar i included), and their midpoint."""
    upper, lower = rolling_max(high, n), rolling_min(low, n)
    return {"upper": upper, "lower": lower, "mid": (upper + lower) / 2}


def keltner(high, low, close, n: int = 20, atr_n: int = 10, k: float = 2.0) -> dict[str, np.ndarray]:
    """EMA(close, n) +/- k * ATR(atr_n): the EMA/ATR form, not Keltner's original SMA of typical price."""
    mid = ema(close, n)
    band = k * atr(high, low, close, atr_n)
    return {"mid": mid, "upper": mid + band, "lower": mid - band}


# ---- momentum ----

def rsi(close, n: int = 14) -> np.ndarray:
    """Wilder's RSI = 100 * avg_gain / (avg_gain + avg_loss). First value at index n.

    NaN while both averages are 0 (no price change in the whole history so far): RS is 0/0 there.
    """
    close = _f(close)
    d = np.full(len(close), np.nan)
    d[1:] = np.diff(close)
    gain = rma(np.where(d > 0, d, np.where(d != d, np.nan, 0.0)), n)
    loss = rma(np.where(d < 0, -d, np.where(d != d, np.nan, 0.0)), n)
    return 100.0 * _div(gain, gain + loss)


def macd(close, fast: int = 12, slow: int = 26, signal: int = 9) -> dict[str, np.ndarray]:
    """EMA(fast) - EMA(slow); signal = EMA(signal) of that line; histogram = line - signal.

    The line starts at slow-1, the signal and histogram at slow+signal-2.
    """
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return {"macd": line, "signal": sig, "hist": line - sig}


def stochastic(high, low, close, k: int = 14, smooth: int = 3, d: int = 3) -> dict[str, np.ndarray]:
    """%K = SMA(smooth) of 100 * (C - LL(k)) / (HH(k) - LL(k)); %D = SMA(d) of %K.

    smooth=1 gives the fast stochastic. NaN where the k-bar range is 0.
    """
    hh, ll = rolling_max(high, k), rolling_min(low, k)
    pk = sma(100.0 * _div(_f(close) - ll, hh - ll), smooth)
    return {"k": pk, "d": sma(pk, d)}


def cci(high, low, close, n: int = 20) -> np.ndarray:
    """(TP - SMA(TP, n)) / (0.015 * mean absolute deviation of TP over the window). NaN where the deviation is 0."""
    tp = (_f(high) + _f(low) + _f(close)) / 3
    mad = _rolling(tp, n, lambda w, axis: np.mean(np.abs(w - w.mean(axis=1, keepdims=True)), axis=1))
    return _div(tp - sma(tp, n), 0.015 * mad)


def mfi(high, low, close, volume, n: int = 14) -> np.ndarray:
    """Money Flow Index = 100 * positive flow / (positive + negative flow) over n bars. First value at index n.

    A bar's flow TP * volume is positive when TP rose from the previous bar, negative when it fell,
    and ignored when unchanged. NaN where both sums are 0.
    """
    tp = (_f(high) + _f(low) + _f(close)) / 3
    flow = tp * _f(volume)
    d = np.full(len(tp), np.nan)
    d[1:] = np.diff(tp)
    pos = _rolling(np.where(d > 0, flow, np.where(d != d, np.nan, 0.0)), n, np.sum)
    neg = _rolling(np.where(d < 0, flow, np.where(d != d, np.nan, 0.0)), n, np.sum)
    return 100.0 * _div(pos, pos + neg)


# ---- trend ----

def adx(high, low, close, n: int = 14) -> dict[str, np.ndarray]:
    """Wilder's directional movement. +DI and -DI start at index n, ADX at 2n-1.

    +DI = 100 * RMA(+DM) / RMA(TR), DX = 100 * |+DI - -DI| / (+DI + -DI), ADX = RMA(DX).
    DX is NaN while there has been no directional movement at all, which restarts the ADX warm-up.
    """
    high, low = _f(high), _f(low)
    plus = np.full(len(high), np.nan)
    minus = np.full(len(high), np.nan)
    if len(high) > 1:
        up, dn = high[1:] - high[:-1], low[:-1] - low[1:]
        plus[1:] = np.where((up > dn) & (up > 0), up, 0.0)
        minus[1:] = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = rma(true_range(high, low, close), n)
    pdi = 100.0 * _div(rma(plus, n), tr)
    mdi = 100.0 * _div(rma(minus, n), tr)
    dx = 100.0 * _div(np.abs(pdi - mdi), pdi + mdi)
    return {"adx": rma(dx, n), "plus_di": pdi, "minus_di": mdi}


def ichimoku_shifts(displacement: int = 26) -> dict[str, int]:
    """Bars by which each Ichimoku line is drawn away from the bar it was computed on (+ = to the right)."""
    return {"tenkan": 0, "kijun": 0, "senkou_a": displacement, "senkou_b": displacement, "chikou": -displacement}


def ichimoku(high, low, close, tenkan: int = 9, kijun: int = 26, senkou_b: int = 52) -> dict[str, np.ndarray]:
    """Ichimoku lines, all UNSHIFTED: index i holds the value computed from bars 0..i.

    tenkan    (HH + LL) / 2 over `tenkan` bars
    kijun     the same over `kijun` bars
    senkou_a  (tenkan + kijun) / 2
    senkou_b  (HH + LL) / 2 over `senkou_b` bars
    chikou    the close itself

    On a chart senkou A/B are drawn `displacement` bars to the right (the cloud ahead of price) and
    chikou `displacement` bars to the left; see ichimoku_shifts. The shift is a drawing offset only.
    Do not apply it to the arrays and then read them at bar i as if known at bar i: a chikou shifted
    left puts a later close on an earlier bar.
    Some platforms draw with displacement-1 because they count the current bar as the first.
    """
    def mid(n):
        return (rolling_max(high, n) + rolling_min(low, n)) / 2

    t, k = mid(tenkan), mid(kijun)
    return {"tenkan": t, "kijun": k, "senkou_a": (t + k) / 2, "senkou_b": mid(senkou_b), "chikou": _f(close).copy()}


def supertrend(high, low, close, n: int = 10, k: float = 3.0) -> dict[str, np.ndarray]:
    """Supertrend line and direction (+1 while the line is below price, -1 while it is above).

    Bands are hl2 +/- k * ATR(n). The upper band may only move down unless the previous close was
    above it; the lower band only up unless the previous close was below it. The direction flips
    when the close crosses the active band. The first defined bar starts as -1 (upper band), which
    is a convention; it corrects itself at the first close above that band.
    """
    high, low, close = _f(high), _f(low), _f(close)
    a = atr(high, low, close, n)
    line = np.full(len(close), np.nan)
    direction = np.full(len(close), np.nan)
    fu = fl = math.nan
    trend = 0
    for i in range(len(close)):
        if a[i] != a[i]:
            trend = 0
            continue
        mid = (high[i] + low[i]) / 2
        bu, bl = mid + k * a[i], mid - k * a[i]
        if trend == 0:
            fu, fl, trend = bu, bl, -1
        else:
            fu = bu if bu < fu or close[i - 1] > fu else fu
            fl = bl if bl > fl or close[i - 1] < fl else fl
            if trend == -1 and close[i] > fu:
                trend = 1
            elif trend == 1 and close[i] < fl:
                trend = -1
        line[i] = fl if trend == 1 else fu
        direction[i] = trend
    return {"line": line, "direction": direction}


def psar(high, low, step: float = 0.02, max_step: float = 0.2) -> np.ndarray:
    """Wilder's Parabolic SAR. NaN at index 0.

    Start, as in TA-Lib: short if the first bar-to-bar move has -DM > +DM, otherwise long; the
    first SAR is the first bar's low (long) or high (short), the first extreme point the second
    bar's high or low. The SAR never enters the range of the current or the previous bar. On a
    reversal bar the SAR is the old extreme point.
    """
    high, low = _f(high), _f(low)
    n = len(high)
    out = np.full(n, np.nan)
    if n < 2:
        return out
    up, dn = high[1] - high[0], low[0] - low[1]
    long = not (dn > up and dn > 0)
    af = step
    ep, sar = (high[1], low[0]) if long else (low[1], high[0])
    for i in range(1, n):
        if long:
            if low[i] <= sar:
                long = False
                sar = max(ep, high[i - 1], high[i])
                out[i] = sar
                af, ep = step, low[i]
                sar = max(sar + af * (ep - sar), high[i - 1], high[i])
            else:
                out[i] = sar
                if high[i] > ep:
                    ep, af = high[i], min(af + step, max_step)
                sar = min(sar + af * (ep - sar), low[i - 1], low[i])
        else:
            if high[i] >= sar:
                long = True
                sar = min(ep, low[i - 1], low[i])
                out[i] = sar
                af, ep = step, high[i]
                sar = min(sar + af * (ep - sar), low[i - 1], low[i])
            else:
                out[i] = sar
                if low[i] < ep:
                    ep, af = low[i], min(af + step, max_step)
                sar = max(sar + af * (ep - sar), high[i - 1], high[i])
    return out


# ---- volume ----

def obv(close, volume) -> np.ndarray:
    """On-balance volume from 0 at the first bar: +volume on a higher close, -volume on a lower one."""
    close, volume = _f(close), _f(volume)
    out = np.zeros(len(close))
    if len(close) > 1:
        out[1:] = np.cumsum(np.sign(np.diff(close)) * volume[1:])
    return out


def vwap_session(time, high, low, close, volume) -> np.ndarray:
    """Volume-weighted average of the typical price (H+L+C)/3 since 00:00 UTC of the bar's day.

    `time` is the bar's open time in epoch seconds. 00:00 UTC is 09:00 KST, the boundary of Upbit's
    daily candle. NaN until the session has traded volume.
    """
    day = np.asarray(time, dtype=np.int64) // 86400
    pv = (_f(high) + _f(low) + _f(close)) / 3 * _f(volume)
    vol = _f(volume)
    out = np.full(len(vol), np.nan)
    starts = np.flatnonzero(np.r_[True, day[1:] != day[:-1]]) if len(day) else []
    for a, b in zip(starts, list(starts[1:]) + [len(day)]):
        out[a:b] = _div(np.cumsum(pv[a:b]), np.cumsum(vol[a:b]))
    return out


def vwap_rolling(high, low, close, volume, n: int = 60) -> np.ndarray:
    """Volume-weighted average of the typical price over the n bars ending at i. NaN where they traded nothing."""
    vol = _f(volume)
    pv = (_f(high) + _f(low) + _f(close)) / 3 * vol
    return _div(_rolling(pv, n, np.sum), _rolling(vol, n, np.sum))


def volume_profile(high, low, volume, bins: int = 24, value_area: float = 0.70) -> dict:
    """Histogram of traded volume by price over exactly the bars passed in.

    Candles do not say at which prices inside the bar the volume traded, so each bar's volume is
    spread evenly over its low..high range. This is an approximation of a tick-level profile.

    edges      bins+1 ascending prices from the lowest low to the highest high
    volume     volume per bin
    poc_index  bin with the most volume (the lowest such bin on a tie); poc_price is its centre
    va_low, va_high  the value area: starting at the POC bin, the neighbouring bin with more volume
                     is added (the upper one on a tie) until at least `value_area` of the total is
                     inside. One bin is added at a time, not the two-row steps of the CBOT method.
    If every price is the same there is a single bin with edges [p, p].
    """
    high, low, volume = _f(high), _f(low), _f(volume)
    if len(high) == 0:
        return {"edges": [], "volume": [], "total": 0.0, "poc_index": None, "poc_price": None, "va_low": None, "va_high": None}
    lo, hi = float(low.min()), float(high.max())
    if hi == lo:
        bins = 1
    edges = np.linspace(lo, hi, bins + 1)
    vol = np.zeros(bins)
    for h, l, v in zip(high.tolist(), low.tolist(), volume.tolist()):
        if h > l:
            vol += np.clip(np.minimum(h, edges[1:]) - np.maximum(l, edges[:-1]), 0.0, None) / (h - l) * v
        else:
            vol[min(max(int(np.searchsorted(edges, l, side="right")) - 1, 0), bins - 1)] += v
    total = float(vol.sum())
    poc = int(np.argmax(vol))
    a = b = poc
    inside = vol[poc]
    while inside < value_area * total and (a > 0 or b < bins - 1):
        below = vol[a - 1] if a > 0 else -1.0
        above = vol[b + 1] if b < bins - 1 else -1.0
        if above >= below:
            b += 1
            inside += above
        else:
            a -= 1
            inside += below
    return {"edges": edges.tolist(), "volume": vol.tolist(), "total": total, "poc_index": poc,
            "poc_price": float((edges[poc] + edges[poc + 1]) / 2), "va_low": float(edges[a]), "va_high": float(edges[b + 1])}


# ---- catalog ----

def _p(name: str, default, lo, hi, kind: str = "int") -> dict:
    return {"name": name, "type": kind, "default": default, "min": lo, "max": hi}


def _o(name: str, pane: str = "price", **extra) -> dict:
    return {"name": name, "pane": pane, **extra}


def _entry(id_: str, ko: str, en: str, group: str, params: list, outputs: list, kind: str = "series") -> dict:
    return {"id": id_, "name_ko": ko, "name_en": en, "group": group, "kind": kind, "params": params, "outputs": outputs}


# kind "series": one value per bar, served by compute(). kind "profile": one result for a window.
# pane "price" is drawn over the candles, "separate" needs its own pane. "shift" names the parameter
# that gives how many bars the output is drawn to the right (+) or left (-) of the bar it was
# computed on; output_shifts() resolves it to a number. "hidden" marks a state series not meant as a line.
CATALOG: list[dict] = [
    _entry("sma", "단순 이동평균", "Simple Moving Average", "추세", [_p("n", 20, 1, 500)], [_o("sma")]),
    _entry("ema", "지수 이동평균", "Exponential Moving Average", "추세", [_p("n", 20, 1, 500)], [_o("ema")]),
    _entry("wma", "가중 이동평균", "Weighted Moving Average", "추세", [_p("n", 20, 1, 500)], [_o("wma")]),
    _entry("ichimoku", "일목균형표", "Ichimoku Cloud", "추세",
           [_p("tenkan", 9, 1, 200), _p("kijun", 26, 1, 300), _p("senkou_b", 52, 1, 500), _p("displacement", 26, 0, 200)],
           [_o("tenkan"), _o("kijun"), _o("senkou_a", shift="+displacement"), _o("senkou_b", shift="+displacement"),
            _o("chikou", shift="-displacement")]),
    _entry("adx", "ADX (방향성 지수)", "Average Directional Index", "추세", [_p("n", 14, 1, 200)],
           [_o("adx", "separate"), _o("plus_di", "separate"), _o("minus_di", "separate")]),
    _entry("supertrend", "슈퍼트렌드", "Supertrend", "추세", [_p("n", 10, 1, 200), _p("k", 3.0, 0.1, 20.0, "float")],
           [_o("line"), _o("direction", "separate", hidden=True)]),
    _entry("psar", "파라볼릭 SAR", "Parabolic SAR", "추세",
           [_p("step", 0.02, 0.001, 1.0, "float"), _p("max_step", 0.2, 0.001, 1.0, "float")], [_o("sar")]),
    _entry("rsi", "RSI (상대강도지수)", "Relative Strength Index", "모멘텀", [_p("n", 14, 1, 200)], [_o("rsi", "separate")]),
    _entry("macd", "MACD", "MACD", "모멘텀", [_p("fast", 12, 1, 200), _p("slow", 26, 2, 400), _p("signal", 9, 1, 200)],
           [_o("macd", "separate"), _o("signal", "separate"), _o("hist", "separate")]),
    _entry("stochastic", "스토캐스틱", "Stochastic Oscillator", "모멘텀",
           [_p("k", 14, 1, 200), _p("smooth", 3, 1, 50), _p("d", 3, 1, 50)], [_o("k", "separate"), _o("d", "separate")]),
    _entry("cci", "CCI (상품채널지수)", "Commodity Channel Index", "모멘텀", [_p("n", 20, 2, 200)], [_o("cci", "separate")]),
    _entry("mfi", "MFI (자금흐름지수)", "Money Flow Index", "모멘텀", [_p("n", 14, 1, 200)], [_o("mfi", "separate")]),
    _entry("bollinger", "볼린저 밴드", "Bollinger Bands", "변동성", [_p("n", 20, 2, 500), _p("k", 2.0, 0.1, 10.0, "float")],
           [_o("mid"), _o("upper"), _o("lower")]),
    _entry("atr", "ATR (평균 실제 범위)", "Average True Range", "변동성", [_p("n", 14, 1, 200)], [_o("atr", "separate")]),
    _entry("donchian", "돈치안 채널", "Donchian Channel", "변동성", [_p("n", 20, 1, 500)], [_o("upper"), _o("lower"), _o("mid")]),
    _entry("keltner", "켈트너 채널", "Keltner Channel", "변동성",
           [_p("n", 20, 1, 500), _p("atr_n", 10, 1, 200), _p("k", 2.0, 0.1, 10.0, "float")], [_o("mid"), _o("upper"), _o("lower")]),
    _entry("vwap", "VWAP (UTC 일 단위)", "VWAP (UTC-day session)", "거래량", [], [_o("vwap")]),
    _entry("vwap_rolling", "이동 VWAP", "Rolling VWAP", "거래량", [_p("n", 60, 1, 500)], [_o("vwap")]),
    _entry("obv", "OBV (누적 거래량)", "On-Balance Volume", "거래량", [], [_o("obv", "separate")]),
    _entry("volume_profile", "매물대 (볼륨 프로파일)", "Volume Profile", "거래량",
           [_p("bins", 24, 1, 200), _p("value_area", 0.70, 0.05, 1.0, "float"), _p("window", 0, 0, 100000)], [], kind="profile"),
]
_BY_ID = {e["id"]: e for e in CATALOG}

_COMPUTE = {
    "sma": lambda d, p: {"sma": sma(d["close"], p["n"])},
    "ema": lambda d, p: {"ema": ema(d["close"], p["n"])},
    "wma": lambda d, p: {"wma": wma(d["close"], p["n"])},
    "ichimoku": lambda d, p: ichimoku(d["high"], d["low"], d["close"], p["tenkan"], p["kijun"], p["senkou_b"]),
    "adx": lambda d, p: adx(d["high"], d["low"], d["close"], p["n"]),
    "supertrend": lambda d, p: supertrend(d["high"], d["low"], d["close"], p["n"], p["k"]),
    "psar": lambda d, p: {"sar": psar(d["high"], d["low"], p["step"], p["max_step"])},
    "rsi": lambda d, p: {"rsi": rsi(d["close"], p["n"])},
    "macd": lambda d, p: macd(d["close"], p["fast"], p["slow"], p["signal"]),
    "stochastic": lambda d, p: stochastic(d["high"], d["low"], d["close"], p["k"], p["smooth"], p["d"]),
    "cci": lambda d, p: {"cci": cci(d["high"], d["low"], d["close"], p["n"])},
    "mfi": lambda d, p: {"mfi": mfi(d["high"], d["low"], d["close"], d["volume"], p["n"])},
    "bollinger": lambda d, p: bollinger(d["close"], p["n"], p["k"]),
    "atr": lambda d, p: {"atr": atr(d["high"], d["low"], d["close"], p["n"])},
    "donchian": lambda d, p: donchian(d["high"], d["low"], p["n"]),
    "keltner": lambda d, p: keltner(d["high"], d["low"], d["close"], p["n"], p["atr_n"], p["k"]),
    "vwap": lambda d, p: {"vwap": vwap_session(d["time"], d["high"], d["low"], d["close"], d["volume"])},
    "vwap_rolling": lambda d, p: {"vwap": vwap_rolling(d["high"], d["low"], d["close"], d["volume"], p["n"])},
    "obv": lambda d, p: {"obv": obv(d["close"], d["volume"])},
}


def check_params(specs: list[dict], params: dict | None) -> dict:
    """Fill defaults and enforce type and range for a list of {name, type, default, min, max}."""
    given = dict(params or {})
    out = {}
    for s in specs:
        name = s["name"]
        v = given.pop(name, s["default"])
        if isinstance(v, bool) or not isinstance(v, Real) or not math.isfinite(v):
            raise BadInput(f"{name} 값은 숫자여야 합니다")
        if s["type"] == "int":
            if float(v) != int(v):
                raise BadInput(f"{name} 값은 정수여야 합니다")
            v = int(v)
        else:
            v = float(v)
        if not s["min"] <= v <= s["max"]:
            raise BadInput(f"{name} 값은 {s['min']} 이상 {s['max']} 이하여야 합니다")
        out[name] = v
    if given:
        raise BadInput(f"알 수 없는 매개변수입니다: {', '.join(sorted(map(str, given)))}")
    return out


def validate_params(indicator_id: str, params: dict | None = None) -> dict:
    """Parameters of one CATALOG entry with defaults filled in. Raises BadInput."""
    entry = _BY_ID.get(indicator_id)
    if entry is None:
        raise BadInput(f"알 수 없는 지표입니다: {indicator_id}")
    p = check_params(entry["params"], params)
    if indicator_id == "macd" and p["fast"] >= p["slow"]:
        raise BadInput("fast 값은 slow 값보다 작아야 합니다")
    if indicator_id == "psar" and p["step"] > p["max_step"]:
        raise BadInput("step 값은 max_step 값 이하여야 합니다")
    return p


def output_shifts(indicator_id: str, params: dict) -> dict[str, int]:
    """Non-zero drawing shifts per output, in bars. Empty for everything but Ichimoku."""
    if indicator_id != "ichimoku":
        return {}
    return {k: v for k, v in ichimoku_shifts(params["displacement"]).items() if v}


def compute(indicator_id: str, data: dict, params: dict | None = None) -> dict[str, np.ndarray]:
    """Run one series indicator of the CATALOG.

    data: arrays under time (epoch seconds), open, high, low, close, volume. Returns one array per
    catalog output, unshifted.
    """
    p = validate_params(indicator_id, params)
    fn = _COMPUTE.get(indicator_id)
    if fn is None:
        raise BadInput(f"{indicator_id} 지표는 시계열이 아닙니다")
    return fn(data, p)
