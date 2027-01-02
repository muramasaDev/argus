"""Swing pivots and the chart patterns derived from them.

Timing. Every result carries `confirmed_at`: the index of the bar at whose close the result was
first knowable. It is separate from where the pattern's points lie. A zigzag pivot at bar i is
confirmed only at the later bar j where price has reversed by the threshold; a fractal pivot at
bar i is confirmed at i+k. A pattern is confirmed when its last pivot is. Its points, ratios and
levels are never revised afterwards: running a detector on bars 0..m gives the results of the full
series whose confirmed_at <= m. The only fields that change with more data record a later event
(`breakout_at`, `invalidated_at`, `breakout_direction`, and the head-and-shoulders target that
depends on the breakout bar); they are None until the event and then carry its own bar index.

What does depend on the window: the first zigzag pivots after the start of the data depend on
where the data starts, so a sliding window can differ from an earlier one near its left edge; and
support/resistance levels are re-clustered from all pivots known so far.

Harmonic ratios. The tables in HARMONIC_RATIOS follow Scott M. Carney's published definitions:
"The Harmonic Trader" (1999) for the Gartley and the Butterfly, "Harmonic Trading, Volume One"
(2010) for the Bat, the Crab and the Deep Crab, and "Harmonic Trading, Volume Three" (2016) /
his 2011 publication for the Shark. The Cypher is not Carney's; it is attributed to Darren
Oglesbee and is given here as commonly published. The numbers are the commonly
published ones and were not checked against the books themselves. The defining ratios (the B point and the
D point against XA) are the ones every source agrees on. The BC-projection ranges differ between
sources and editions; the comments beside the table say where.

Candlestick rules are stated for a market without gaps (Upbit trades around the clock, so a bar
opens at about the previous close): where the textbook asks for a gap, "at or beyond" is used.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from argus.analysis.indicators import BadInput, check_params

# The verdict of EXP-015 is stated here, as its registration promised (docs/research/EXPERIMENTS.md section 25).
NOTE_KO = ("여기서 표시되는 패턴과 수준은 모니터링을 위한 기계적 탐지 결과입니다. "
           "업비트 원화 시장 15분·1시간 봉으로 시험한 결과(EXP-015), 상승형 하모닉·이중 바닥·역헤드앤숄더를 따라 산 거래는 "
           "비용 차감 후 건당 평균 −0.5 ~ −0.9%였고 무작위 진입과 유의한 차이가 없어 기각했습니다. "
           "바이낸스 무기한 1시간 봉에서 상승형을 사고 하락형을 판 거래(EXP-059)도 여섯 칸 가운데 다섯이 기각, 하나가 근거 부족입니다. "
           "목표가와 손절가는 관례적 표기일 뿐 예측이 아닙니다.")
CONVENTION_KO = "관례적 수준이며 예측이 아님"

KINDS = ("pivots", "fractals", "harmonic", "classical", "candlestick", "levels")
DEFAULT_KINDS = ("harmonic", "classical", "candlestick", "levels")


def _p(name, default, lo, hi, kind="float", ko=""):
    return {"name": name, "type": kind, "default": default, "min": lo, "max": hi, "desc_ko": ko}


PARAMS: list[dict] = [
    _p("threshold", 0.005, 0.0001, 0.5, ko="지그재그 전환 폭 (가격 대비 비율)"),
    _p("fractal_k", 3, 1, 50, "int", ko="프랙탈 피벗의 좌우 봉 수"),
    _p("harmonic_tol", 0.05, 0.0, 0.3, ko="하모닉 비율 허용 오차 (상대)"),
    _p("peak_tol", 0.15, 0.0, 1.0, ko="이중 천장/바닥: 두 고점 차이 허용치 (패턴 높이 대비)"),
    _p("head_min", 0.15, 0.0, 1.0, ko="헤드앤숄더: 머리가 어깨보다 높아야 하는 최소치 (높이 대비)"),
    _p("shoulder_tol", 0.3, 0.0, 1.0, ko="헤드앤숄더: 두 어깨 차이 허용치 (높이 대비)"),
    _p("neck_tol", 0.3, 0.0, 1.0, ko="헤드앤숄더: 넥라인 두 점 차이 허용치 (높이 대비)"),
    _p("line_pivots", 6, 5, 12, "int", ko="추세선 패턴에 쓰는 연속 피벗 수"),
    _p("fit_tol", 0.15, 0.0, 1.0, ko="추세선에서 피벗이 벗어나도 되는 최대치 (평균 폭 대비)"),
    _p("flat_tol", 0.15, 0.0, 1.0, ko="수평으로 보는 기울기 한계 (구간 이동 / 평균 폭)"),
    _p("parallel_tol", 0.25, 0.0, 2.0, ko="평행으로 보는 폭 변화 한계 (폭 변화 / 평균 폭)"),
    _p("trend_n", 5, 1, 50, "int", ko="캔들 패턴의 직전 추세 판단 봉 수"),
    _p("sr_tol", 0.003, 0.0001, 0.1, ko="지지/저항: 같은 수준으로 묶는 가격 폭 (비율)"),
    _p("sr_min_touches", 2, 1, 20, "int", ko="지지/저항: 최소 터치 수"),
]


def validate_params(params: dict | None = None) -> dict:
    return check_params(PARAMS, params)


# ---- pivots ----

@dataclass(frozen=True)
class Pivot:
    index: int
    price: float
    kind: str  # "H" swing high, "L" swing low
    confirmed_at: int


def zigzag_pivots(high, low, threshold: float) -> list[Pivot]:
    """Alternating swing highs and lows, each reported only once price has reversed by `threshold`.

    While looking for a high, the candidate is the highest high since the last confirmed low. It is
    confirmed at the first later bar j whose low <= candidate * (1 - threshold); confirmed_at = j,
    and the search for a low starts with bar j as its candidate. Lows mirror this with
    high >= candidate * (1 + threshold). A bar first updates the candidate and can never confirm an
    extreme it set itself, because the order of its own high and low is unknown. At most one pivot
    is confirmed per bar.

    At the start both candidates are tracked from bar 0, and the first reversal (the earlier
    candidate if both reverse on one bar) only sets the direction. That first extreme is not
    reported: nothing shows a leg of threshold size leading into it, and on a straight line it
    would be bar 0.

    The unconfirmed last leg is not reported, so nothing here repaints.
    """
    high, low = np.asarray(high, dtype=float).tolist(), np.asarray(low, dtype=float).tolist()
    if threshold <= 0:
        raise ValueError("threshold must be > 0")
    out: list[Pivot] = []
    hi = lo = 0  # candidate indices
    mode = 0     # +1 looking for a high, -1 looking for a low, 0 before the first pivot
    for j in range(1, len(high)):
        if mode >= 0 and high[j] > high[hi]:
            hi = j
        if mode <= 0 and low[j] < low[lo]:
            lo = j
        top = mode >= 0 and hi < j and low[j] <= high[hi] * (1 - threshold)
        bottom = mode <= 0 and lo < j and high[j] >= low[lo] * (1 + threshold)
        if top and bottom:
            top, bottom = hi <= lo, lo < hi
        if top:
            if mode:
                out.append(Pivot(hi, high[hi], "H", j))
            mode, lo = -1, j
        elif bottom:
            if mode:
                out.append(Pivot(lo, low[lo], "L", j))
            mode, hi = 1, j
    return out


def fractal_pivots(high, low, k: int = 3) -> list[Pivot]:
    """Fractal pivots: bar i is a swing high if its high is above the k highs before it and not below
    the k highs after it (so a flat top yields its first bar only). Lows mirror this.

    Confirmed at i + k, when the last of the k following bars has closed. Highs and lows are found
    independently, so they need not alternate; pattern detection uses zigzag_pivots instead.
    """
    high, low = np.asarray(high, dtype=float), np.asarray(low, dtype=float)
    if k < 1:
        raise ValueError("k must be >= 1")
    out: list[Pivot] = []
    for i in range(k, len(high) - k):
        if high[i] > high[i - k:i].max() and high[i] >= high[i + 1:i + k + 1].max():
            out.append(Pivot(i, float(high[i]), "H", i + k))
        if low[i] < low[i - k:i].min() and low[i] <= low[i + 1:i + k + 1].min():
            out.append(Pivot(i, float(low[i]), "L", i + k))
    return out


def _pt(label: str, p: Pivot) -> dict:
    return {"label": label, "index": p.index, "price": p.price}


def pivot_marks(pivots: list[Pivot], kind: str = "pivot") -> list[dict]:
    return [{"kind": kind, "name": "swing_high" if p.kind == "H" else "swing_low",
             "name_ko": "스윙 고점" if p.kind == "H" else "스윙 저점", "direction": "neutral",
             "points": [_pt(p.kind, p)], "confirmed_at": p.confirmed_at} for p in pivots]


# ---- harmonic patterns ----

# Ratio keys, for a pattern X A B C D (lengths are absolute price differences unless noted):
#   XB    AB / XA                 B's retracement of XA
#   AC    BC / AB                 C's retracement (>1: extension) of AB
#   BD    CD / BC                 the "BC projection"
#   XD    (A - D) / (A - X)       D's retracement (>1: extension) of XA, signed: D beyond A fails
#   XC    (C - X) / (A - X)       signed; > 1 means C lies beyond A
#   XCD   CD / XC                 D's retracement of XC
#   ABCD  CD / AB
# (lo, hi) is the published range; lo == hi is a single ratio. `tol` widens each bound relatively.
HARMONIC_RATIOS: dict[str, dict[str, tuple[float, float]]] = {
    # Classic AB=CD. The 1.27 and 1.618 "alternate" AB=CD variants are not included.
    "abcd": {"AC": (0.382, 0.886), "ABCD": (1.0, 1.0)},
    # BC projection: 1.13-1.618 here; The Harmonic Trader names 1.27 and 1.618, both inside this range.
    "gartley": {"XB": (0.618, 0.618), "AC": (0.382, 0.886), "BD": (1.13, 1.618), "XD": (0.786, 0.786)},
    "bat": {"XB": (0.382, 0.50), "AC": (0.382, 0.886), "BD": (1.618, 2.618), "XD": (0.886, 0.886)},
    # D: 1.27 XA is Carney's defining level. Other authors accept up to 1.618; not done here.
    "butterfly": {"XB": (0.786, 0.786), "AC": (0.382, 0.886), "BD": (1.618, 2.24), "XD": (1.27, 1.27)},
    # BC projection lower bound: 2.24 here; many summaries give 2.618. Not certain which Carney edition says which.
    "crab": {"XB": (0.382, 0.618), "AC": (0.382, 0.886), "BD": (2.24, 3.618), "XD": (1.618, 1.618)},
    # BC projection lower bound: 2.0 here (the common summary); 2.24 is also published. Not certain.
    "deep_crab": {"XB": (0.886, 0.886), "AC": (0.382, 0.886), "BD": (2.0, 3.618), "XD": (1.618, 1.618)},
    # Not Carney. C is a 1.272-1.414 extension of XA measured from X; D retraces 0.786 of XC.
    "cypher": {"XB": (0.382, 0.618), "XC": (1.272, 1.414), "XCD": (0.786, 0.786)},
    # Carney labels the Shark 0-X-A-B-C; here the same five points are X-A-B-C-D. He gives no ratio
    # for B against XA: the XB bound below is structural only (B stays inside XA), not a Fibonacci rule.
    "shark": {"XB": (0.0, 1.0), "AC": (1.13, 1.618), "BD": (1.618, 2.24), "XD": (0.886, 1.13)},
}

HARMONIC_NAMES_KO = {"abcd": "AB=CD", "gartley": "가틀리", "bat": "배트", "butterfly": "버터플라이", "crab": "크랩",
                     "deep_crab": "딥 크랩", "cypher": "사이퍼", "shark": "샤크"}


def _ratio_error(r: float, lo: float, hi: float) -> float:
    """0 inside [lo, hi], otherwise the distance to the nearer bound relative to that bound."""
    if not math.isfinite(r):
        return math.inf
    if r < lo:
        return (lo - r) / lo if lo > 0 else math.inf
    if r > hi:
        return (r - hi) / hi
    return 0.0


def _harmonic(x: Pivot | None, a: Pivot, b: Pivot, c: Pivot, d: Pivot, tol: float) -> list[dict]:
    s = 1.0 if d.kind == "L" else -1.0  # D is a low: bullish
    ab, bc, cd = abs(b.price - a.price), abs(c.price - b.price), abs(d.price - c.price)
    if min(ab, bc, cd) <= 0:
        return []
    r = {"AC": bc / ab, "BD": cd / bc, "ABCD": cd / ab}
    proj = {"BD": (c.price, bc), "ABCD": (c.price, ab)}  # ratio key -> (price D is measured from, leg length)
    if x is not None:
        xa, xc = abs(a.price - x.price), s * (c.price - x.price)
        if xa <= 0:
            return []
        r.update({"XB": ab / xa, "XD": s * (a.price - d.price) / xa, "XC": xc / xa, "XCD": cd / xc if xc > 0 else math.nan})
        proj.update({"XD": (a.price, xa), "XCD": (c.price, xc)})
    pts = ([] if x is None else [_pt("X", x)]) + [_pt("A", a), _pt("B", b), _pt("C", c), _pt("D", d)]
    out = []
    for name, rules in HARMONIC_RATIOS.items():
        if (name == "abcd") != (x is None):
            continue
        errors = {k: _ratio_error(r[k], lo, hi) for k, (lo, hi) in rules.items()}
        if max(errors.values()) > tol:
            continue
        levels = [{"ratio": f"{k} {v:g}", "price": proj[k][0] - s * v * proj[k][1]}
                  for k, (lo, hi) in rules.items() if k in proj for v in sorted({lo, hi})]
        prices = [lv["price"] for lv in levels]
        ad = abs(a.price - d.price)
        # Stop: X or the far edge of the PRZ, whichever is further from D. None if D is already past it,
        # and for AB=CD, which has no X and a single-level PRZ.
        far = math.inf if x is None else min([s * p for p in prices] + [s * x.price])
        out.append({
            "kind": "harmonic", "name": name, "name_ko": HARMONIC_NAMES_KO[name],
            "direction": "bullish" if s > 0 else "bearish",
            "points": pts,
            "ratios": {k: v for k, v in r.items() if math.isfinite(v)},
            "errors": errors, "max_error": max(errors.values()),
            "prz": {"low": min(prices), "high": max(prices), "levels": levels},
            "convention": {"note_ko": CONVENTION_KO,
                           "target1": d.price + s * 0.382 * ad, "target2": d.price + s * 0.618 * ad,
                           "stop": s * far if far < s * d.price else None},
            "confirmed_at": d.confirmed_at,
        })
    return out


def harmonic_patterns(pivots: list[Pivot], tol: float = 0.05) -> list[dict]:
    """Harmonic patterns on every run of 5 (ABCD: 4) consecutive alternating pivots.

    A pattern matches when every ratio of its HARMONIC_RATIOS row lies within [lo*(1-tol), hi*(1+tol)].
    One set of points can match several rows; each match is returned, with `max_error` to rank them.

    prz         potential reversal zone: the D prices implied by the row's D ratios (XD, BD, XCD, ABCD)
                at their published bounds, computed from the earlier points only
    convention  target1/target2 = 0.382 and 0.618 retracement of the A-D range from D; stop = X or the
                far PRZ edge, whichever is further (None for AB=CD). Customary levels, not forecasts.
    confirmed_at  when the D pivot was confirmed, i.e. after price already left D by the zigzag threshold
    """
    out = []
    for i in range(len(pivots) - 3):
        w = pivots[i:i + 5]
        if any(p.kind == q.kind for p, q in zip(w, w[1:])):
            continue
        out += _harmonic(None, *w[:4], tol)
        if len(w) == 5:
            out += _harmonic(*w, tol)
    return sorted(out, key=lambda p: p["confirmed_at"])


# ---- classical patterns ----

def _kinds(w: list[Pivot]) -> str:
    return "".join(p.kind for p in w)


def _scan(close, start: int, stop: int, confirmed_at: int, broke, failed) -> tuple[int | None, int | None]:
    """First close after `start` that breaks the pattern or invalidates it: (breakout_at, invalidated_at)."""
    for j in range(start + 1, stop):
        if broke(j, close[j]):
            return max(j, confirmed_at), None
        if failed(j, close[j]):
            return None, max(j, confirmed_at)
    return None, None


def double_patterns(pivots: list[Pivot], close, peak_tol: float = 0.15) -> list[dict]:
    """Double top (and, mirrored, double bottom) on 4 consecutive pivots L0 H1 L1 H2.

    height = max(H1, H2) - L1
    rules:  |H1 - H2| <= peak_tol * height, and L0 < L1 (price rose into the first top)
    breakout_at     first close below the neckline L1 after H2
    invalidated_at  first close above max(H1, H2) before any breakout
    convention      target = neckline - height, stop = max(H1, H2)
    """
    close = np.asarray(close, dtype=float)
    out = []
    for s, want, name, ko in ((1.0, "LHLH", "double_top", "이중 천장 (쌍봉)"), (-1.0, "HLHL", "double_bottom", "이중 바닥 (쌍바닥)")):
        for i in range(len(pivots) - 3):
            w = pivots[i:i + 4]
            if _kinds(w) != want:
                continue
            p0, t1, nk, t2 = (s * p.price for p in w)
            top = max(t1, t2)
            height = top - nk
            if height <= 0 or p0 >= nk or abs(t1 - t2) > peak_tol * height:
                continue
            brk, inv = _scan(close, w[3].index, len(close), w[3].confirmed_at,
                             lambda j, c: s * c < nk, lambda j, c: s * c > top)
            out.append({
                "kind": "classical", "name": name, "name_ko": ko, "direction": "bearish" if s > 0 else "bullish",
                "points": [_pt("P1", w[1]), _pt("N", w[2]), _pt("P2", w[3])],
                "neckline": w[2].price, "height": height,
                "convention": {"note_ko": CONVENTION_KO, "target": s * (nk - height), "stop": s * top},
                "confirmed_at": w[3].confirmed_at, "breakout_at": brk, "invalidated_at": inv,
            })
    return out


def head_shoulders_patterns(pivots: list[Pivot], close, head_min: float = 0.15, shoulder_tol: float = 0.3,
                            neck_tol: float = 0.3) -> list[dict]:
    """Head and shoulders (and, mirrored, the inverse) on 6 consecutive pivots L0 LS N1 HEAD N2 RS.

    neckline = the line through N1 and N2; height = HEAD - neckline at the head's bar
    rules:  HEAD - max(LS, RS) >= head_min * height
            |LS - RS| <= shoulder_tol * height
            |N1 - N2| <= neck_tol * height
            min(LS, RS) > max(N1, N2), and L0 < min(N1, N2) (price rose into the pattern)
    breakout_at     first close below the neckline after RS
    invalidated_at  first close above RS before any breakout
    convention      target = neckline at the breakout bar - height (None until the breakout), stop = RS
    """
    close = np.asarray(close, dtype=float)
    out = []
    for s, want, name, ko in ((1.0, "LHLHLH", "head_and_shoulders", "헤드앤숄더"),
                              (-1.0, "HLHLHL", "inverse_head_and_shoulders", "역헤드앤숄더")):
        for i in range(len(pivots) - 5):
            w = pivots[i:i + 6]
            if _kinds(w) != want:
                continue
            p0, ls, n1, hd, n2, rs = (s * p.price for p in w)
            slope = (n2 - n1) / (w[4].index - w[2].index)

            def neck(j, n1=n1, slope=slope, j0=w[2].index):
                return n1 + slope * (j - j0)

            height = hd - neck(w[3].index)
            if (height <= 0 or hd - max(ls, rs) < head_min * height or abs(ls - rs) > shoulder_tol * height
                    or abs(n1 - n2) > neck_tol * height or min(ls, rs) <= max(n1, n2) or p0 >= min(n1, n2)):
                continue
            brk, inv = _scan(close, w[5].index, len(close), w[5].confirmed_at,
                             lambda j, c: s * c < neck(j), lambda j, c: s * c > rs)
            out.append({
                "kind": "classical", "name": name, "name_ko": ko, "direction": "bearish" if s > 0 else "bullish",
                "points": [_pt("LS", w[1]), _pt("N1", w[2]), _pt("H", w[3]), _pt("N2", w[4]), _pt("RS", w[5])],
                "neckline": {"from": {"index": w[2].index, "price": w[2].price}, "to": {"index": w[4].index, "price": w[4].price}},
                "height": height,
                "convention": {"note_ko": CONVENTION_KO, "target": None if brk is None else s * (neck(brk) - height),
                               "stop": w[5].price},
                "confirmed_at": w[5].confirmed_at, "breakout_at": brk, "invalidated_at": inv,
            })
    return out


_LINE_NAMES = {
    "rectangle": ("박스권 (직사각형)", "neutral"),
    "ascending_triangle": ("상승 삼각형", "bullish"),
    "descending_triangle": ("하락 삼각형", "bearish"),
    "symmetrical_triangle": ("대칭 삼각형", "neutral"),
    "rising_wedge": ("상승 쐐기", "bearish"),
    "falling_wedge": ("하락 쐐기", "bullish"),
    "ascending_channel": ("상승 채널", "neutral"),
    "descending_channel": ("하락 채널", "neutral"),
}


def _classify_lines(su: float, sl: float, flat_tol: float, parallel_tol: float) -> str | None:
    """Name for an upper line with normalised slope su and a lower line with sl; None for broadening shapes."""
    def side(v):
        return 0 if abs(v) <= flat_tol else (1 if v > 0 else -1)

    u, l = side(su), side(sl)
    narrowing = sl - su  # share of the mean width lost over the pattern
    if (u, l) == (0, 0):
        return "rectangle"
    if (u, l) == (0, 1):
        return "ascending_triangle"
    if (u, l) == (-1, 0):
        return "descending_triangle"
    if (u, l) == (-1, 1):
        return "symmetrical_triangle"
    if u == l:
        if narrowing > parallel_tol:
            return "rising_wedge" if u > 0 else "falling_wedge"
        if abs(narrowing) <= parallel_tol:
            return "ascending_channel" if u > 0 else "descending_channel"
    return None


def trendline_patterns(pivots: list[Pivot], close, line_pivots: int = 6, fit_tol: float = 0.15, flat_tol: float = 0.15,
                       parallel_tol: float = 0.25) -> list[dict]:
    """Triangles, wedges, rectangles and channels on every run of `line_pivots` consecutive pivots.

    The upper line is the least-squares line through the run's highs, the lower line through its
    lows (a side with two pivots is fitted exactly). With span = bars from the first to the last
    pivot and W = mean vertical distance between the lines over the span:

    rules:  the lines do not cross inside the span (distance > 0 at both ends)
            every pivot lies within fit_tol * W of its line
    normalised slope  s = line's rise over the span / W;  flat: |s| <= flat_tol;  narrowing = s_lower - s_upper

      upper flat,    lower flat     rectangle
      upper flat,    lower rising   ascending triangle
      upper falling, lower flat     descending triangle
      upper falling, lower rising   symmetrical triangle
      both rising:   narrowing > parallel_tol -> rising wedge;  |narrowing| <= parallel_tol -> ascending channel
      both falling:  narrowing > parallel_tol -> falling wedge; |narrowing| <= parallel_tol -> descending channel
      anything else (the lines diverge) is not reported

    breakout_at: first close outside the extended lines within `span` bars after the last pivot and
    before the lines cross. Runs overlap, so one formation is usually reported by several
    neighbouring runs. `direction` is the textbook bias of the shape, not a forecast.
    """
    close = np.asarray(close, dtype=float)
    out = []
    for i in range(len(pivots) - line_pivots + 1):
        w = pivots[i:i + line_pivots]
        first, span = w[0].index, w[-1].index - w[0].index
        hs, ls = [p for p in w if p.kind == "H"], [p for p in w if p.kind == "L"]
        if len(hs) < 2 or len(ls) < 2 or span <= 0:
            continue
        au, bu = np.polyfit([p.index - first for p in hs], [p.price for p in hs], 1)
        al, bl = np.polyfit([p.index - first for p in ls], [p.price for p in ls], 1)
        w0, w1 = bu - bl, (au - al) * span + bu - bl
        if w0 <= 0 or w1 <= 0:
            continue
        width = (w0 + w1) / 2
        resid = max([abs(p.price - (au * (p.index - first) + bu)) for p in hs]
                    + [abs(p.price - (al * (p.index - first) + bl)) for p in ls])
        if resid > fit_tol * width:
            continue
        name = _classify_lines(au * span / width, al * span / width, flat_tol, parallel_tol)
        if name is None:
            continue
        brk = side = None
        for j in range(w[-1].index + 1, min(len(close), w[-1].index + span + 1)):
            up, lo = au * (j - first) + bu, al * (j - first) + bl
            if up <= lo:
                break
            if close[j] > up or close[j] < lo:
                brk, side = max(j, w[-1].confirmed_at), "up" if close[j] > up else "down"
                break
        nh = nl = 0
        pts = []
        for p in w:
            nh, nl = nh + (p.kind == "H"), nl + (p.kind == "L")
            pts.append(_pt(f"{p.kind}{nh if p.kind == 'H' else nl}", p))
        out.append({
            "kind": "classical", "name": name, "name_ko": _LINE_NAMES[name][0], "direction": _LINE_NAMES[name][1],
            "points": pts,
            "lines": {"upper": {"from": {"index": first, "price": float(bu)}, "to": {"index": w[-1].index, "price": float(au * span + bu)}},
                      "lower": {"from": {"index": first, "price": float(bl)}, "to": {"index": w[-1].index, "price": float(al * span + bl)}}},
            "confirmed_at": w[-1].confirmed_at, "breakout_at": brk, "breakout_direction": side,
        })
    return out


def classical_patterns(pivots: list[Pivot], close, **params) -> list[dict]:
    """All classical patterns. `params` are entries of PARAMS; missing ones take their defaults."""
    p = {s["name"]: s["default"] for s in PARAMS} | params
    out = double_patterns(pivots, close, p["peak_tol"])
    out += head_shoulders_patterns(pivots, close, p["head_min"], p["shoulder_tol"], p["neck_tol"])
    out += trendline_patterns(pivots, close, p["line_pivots"], p["fit_tol"], p["flat_tol"], p["parallel_tol"])
    return sorted(out, key=lambda x: x["confirmed_at"])


# ---- candlestick patterns ----

_CANDLE_NAMES = {
    "doji": ("도지", "neutral"),
    "hammer": ("망치형", "bullish"), "hanging_man": ("교수형", "bearish"),
    "inverted_hammer": ("역망치형", "bullish"), "shooting_star": ("유성형", "bearish"),
    "bullish_engulfing": ("상승 장악형", "bullish"), "bearish_engulfing": ("하락 장악형", "bearish"),
    "bullish_harami": ("상승 잉태형", "bullish"), "bearish_harami": ("하락 잉태형", "bearish"),
    "morning_star": ("샛별형", "bullish"), "evening_star": ("석별형", "bearish"),
    "three_white_soldiers": ("적삼병", "bullish"), "three_black_crows": ("흑삼병", "bearish"),
}
_MIRROR = {"hammer": "shooting_star", "inverted_hammer": "hanging_man", "bullish_engulfing": "bearish_engulfing",
           "bullish_harami": "bearish_harami", "morning_star": "evening_star", "three_white_soldiers": "three_black_crows"}


def _bullish_candles(o, h, l, c, trend_n: int) -> list[tuple[str, int, int]]:
    """(name, first bar, last bar) of the bullish-side patterns. The bearish side is this on the mirrored series."""
    n = len(c)
    body, rng = np.abs(c - o), h - l
    upper, lower = h - np.maximum(o, c), np.minimum(o, c) - l
    out = []

    def falling_into(f):  # the trend_n bars before bar f closed lower than they started
        return f - 1 - trend_n >= 0 and c[f - 1] < c[f - 1 - trend_n]

    for i in range(n):
        if rng[i] <= 0:
            continue
        has_body = body[i] > 0.1 * rng[i]  # anything smaller is a doji
        if falling_into(i) and has_body:
            if lower[i] >= 2 * body[i] and upper[i] <= 0.1 * rng[i]:
                out.append(("hammer", i, i))
            if upper[i] >= 2 * body[i] and lower[i] <= 0.1 * rng[i]:
                out.append(("inverted_hammer", i, i))
        if i >= 1 and rng[i - 1] > 0 and c[i - 1] < o[i - 1] and c[i] > o[i] and falling_into(i - 1):
            if o[i] <= c[i - 1] and c[i] >= o[i - 1] and body[i] > body[i - 1]:
                out.append(("bullish_engulfing", i - 1, i))
            if (body[i - 1] >= 0.5 * rng[i - 1] and o[i] >= c[i - 1] and c[i] <= o[i - 1]
                    and body[i] <= 0.5 * body[i - 1]):
                out.append(("bullish_harami", i - 1, i))
        if i >= 2 and rng[i - 2] > 0 and falling_into(i - 2):
            mid = (o[i - 2] + c[i - 2]) / 2
            if (c[i - 2] < o[i - 2] and body[i - 2] >= 0.6 * rng[i - 2]
                    and body[i - 1] <= 0.3 * body[i - 2] and max(o[i - 1], c[i - 1]) < mid
                    and c[i] > o[i] and c[i] > mid):
                out.append(("morning_star", i - 2, i))
        if i >= 2 and all(
                rng[j] > 0 and c[j] > o[j] and body[j] >= 0.6 * rng[j] and h[j] - c[j] <= 0.25 * rng[j]
                for j in (i - 2, i - 1, i)) and all(
                c[j] > c[j - 1] and o[j - 1] <= o[j] <= c[j - 1] for j in (i - 1, i)):
            out.append(("three_white_soldiers", i - 2, i))
    return out


def candlestick_patterns(open_, high, low, close, trend_n: int = 5) -> list[dict]:
    """Candlestick patterns. Each is confirmed at the close of its last bar.

    body = |C - O|, range = H - L, upper = H - max(O, C), lower = min(O, C) - L. A bar with range 0
    matches nothing. "After a decline" means close[f-1] < close[f-1-trend_n] for the pattern's first
    bar f; "after an advance" is the opposite. Bearish patterns are the exact mirror of the bullish.

    doji                  body <= 0.1 * range
    hammer                after a decline: body > 0.1 * range, lower >= 2 * body, upper <= 0.1 * range
    hanging man           the same shape after an advance
    inverted hammer       after a decline: body > 0.1 * range, upper >= 2 * body, lower <= 0.1 * range
    shooting star         the same shape after an advance
    bullish engulfing     after a decline: a down bar, then an up bar with O <= prev C, C >= prev O, larger body
    bullish harami        after a decline: a down bar with body >= 0.5 * range, then an up bar inside its
                          body (O >= prev C, C <= prev O) with body <= 0.5 * the previous body
    morning star          after a decline: a down bar with body >= 0.6 * range; a bar with body <= 0.3 * the
                          first body lying wholly below the first body's midpoint; an up bar closing above
                          that midpoint
    three white soldiers  three up bars, each with body >= 0.6 * range and H - C <= 0.25 * range, each
                          closing higher and opening inside the previous body (prev O <= O <= prev C)
    bearish engulfing, bearish harami, evening star, three black crows: mirrored
    """
    o, h, l, c = (np.asarray(x, dtype=float) for x in (open_, high, low, close))
    found = [(name, a, b) for name, a, b in _bullish_candles(o, h, l, c, trend_n)]
    found += [(_MIRROR[name], a, b) for name, a, b in _bullish_candles(-o, -l, -h, -c, trend_n)]
    rng = h - l
    found += [("doji", i, i) for i in np.flatnonzero((rng > 0) & (np.abs(c - o) <= 0.1 * rng)).tolist()]
    out = [{"kind": "candlestick", "name": name, "name_ko": _CANDLE_NAMES[name][0], "direction": _CANDLE_NAMES[name][1],
            "start": a, "end": b, "confirmed_at": b} for name, a, b in found]
    return sorted(out, key=lambda p: (p["confirmed_at"], p["name"]))


# ---- support / resistance ----

def support_resistance(pivots: list[Pivot], tol: float = 0.003, min_touches: int = 2) -> list[dict]:
    """Price levels where confirmed pivots cluster.

    Pivots are sorted by price; a pivot joins the current cluster while its price is within
    `tol` (relative) of the cluster's lowest pivot, otherwise it starts a new one. So a cluster is
    never wider than tol. A level is reported for each cluster with at least `min_touches` pivots:
    price = mean of the pivot prices, last_touch = the latest pivot's bar, confirmed_at = the bar
    at which the cluster's last pivot was confirmed. Clusters are rebuilt from all pivots on each
    call, so a level's price can move as pivots are added.
    """
    out = []
    cluster: list[Pivot] = []

    def flush():
        if len(cluster) >= min_touches:
            out.append({
                "kind": "level", "name": "support_resistance", "name_ko": "지지/저항", "direction": "neutral",
                "price": sum(p.price for p in cluster) / len(cluster), "touches": len(cluster),
                "highs": sum(p.kind == "H" for p in cluster), "lows": sum(p.kind == "L" for p in cluster),
                "first_touch": min(p.index for p in cluster), "last_touch": max(p.index for p in cluster),
                "confirmed_at": max(p.confirmed_at for p in cluster),
            })

    for p in sorted(pivots, key=lambda q: (q.price, q.index)):
        if cluster and p.price > cluster[0].price * (1 + tol):
            flush()
            cluster = []
        cluster.append(p)
    flush()
    return sorted(out, key=lambda x: x["confirmed_at"])


# ---- everything ----

def detect(open_, high, low, close, kinds=None, params: dict | None = None) -> list[dict]:
    """Run the detectors named in `kinds` (default DEFAULT_KINDS) and return their results by confirmed_at.

    Harmonic and classical patterns and levels are built on zigzag_pivots(threshold); "pivots" returns
    those pivots themselves, "fractals" the fractal pivots.
    """
    kinds = DEFAULT_KINDS if kinds is None else tuple(kinds)
    unknown = [k for k in kinds if k not in KINDS]
    if unknown:
        raise BadInput(f"알 수 없는 패턴 종류입니다: {', '.join(map(str, unknown))}")
    p = validate_params(params)
    pivots = zigzag_pivots(high, low, p["threshold"])
    out: list[dict] = []
    if "pivots" in kinds:
        out += pivot_marks(pivots)
    if "fractals" in kinds:
        out += pivot_marks(fractal_pivots(high, low, p["fractal_k"]), "fractal")
    if "harmonic" in kinds:
        out += harmonic_patterns(pivots, p["harmonic_tol"])
    if "classical" in kinds:
        out += classical_patterns(pivots, close, **p)
    if "candlestick" in kinds:
        out += candlestick_patterns(open_, high, low, close, p["trend_n"])
    if "levels" in kinds:
        out += support_resistance(pivots, p["sr_tol"], p["sr_min_touches"])
    return sorted(out, key=lambda x: x["confirmed_at"])
