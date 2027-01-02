"""Chart analysis: indicators, pivots, patterns and the API layer. No network."""
import asyncio
import json
import math

import numpy as np
import pytest
from aiohttp.test_utils import make_mocked_request

from argus.analysis import api, indicators as ind, patterns as pat
from argus.analysis.indicators import BadInput

NAN = math.nan


def eq(a, b):
    np.testing.assert_allclose(np.asarray(a, dtype=float), np.asarray(b, dtype=float), rtol=1e-12, atol=1e-12, equal_nan=True)


def random_ohlcv(n=300, seed=7):
    rng = np.random.default_rng(seed)
    close = 1000 * np.exp(np.cumsum(rng.normal(0, 0.004, n)))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.003, n))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.003, n))
    return {"time": 1_700_000_040 + 60 * np.arange(n), "open": open_, "high": high, "low": low, "close": close,
            "volume": rng.uniform(0.5, 5, n)}


def path(*waypoints):
    """Piecewise-linear price through (bar, price) waypoints, one value per bar."""
    xs, ys = zip(*waypoints)
    return np.interp(np.arange(xs[-1] + 1), xs, ys)


LEAD = 5


def swing(*waypoints):
    """path() preceded by LEAD bars that run 3% against the first leg, so that the first waypoint is a
    reported pivot (the zigzag does not report the very first extreme). Waypoint bar b is index LEAD + b."""
    (b0, p0), (_, p1) = waypoints[:2]
    assert b0 == 0
    return path((0, p0 * (1.03 if p1 > p0 else 0.97)), *((LEAD + b, p) for b, p in waypoints))


def flat_candles(prices, t0=1_700_000_040, step=60):
    return [{"time": t0 + step * i, "open": float(p), "high": float(p), "low": float(p), "close": float(p), "volume": 1.0}
            for i, p in enumerate(prices)]


# ---- indicators: hand-computed values ----

def test_sma_ema_wma_by_hand():
    eq(ind.sma([1, 2, 3, 4, 5], 3), [NAN, NAN, 2, 3, 4])
    # k = 2/(3+1) = 0.5; seed = mean(2, 4, 6) = 4; then 8*0.5 + 4*0.5 = 6; 7*0.5 + 6*0.5 = 6.5
    eq(ind.ema([2, 4, 6, 8, 7], 3), [NAN, NAN, 4, 6, 6.5])
    # weights 1, 2, 3 over 6: (1 + 4 + 9)/6, (2 + 6 + 12)/6
    eq(ind.wma([1, 2, 3, 4], 3), [NAN, NAN, 14 / 6, 20 / 6])
    # Wilder: seed 4, then 4 + (8 - 4)/3
    eq(ind.rma([2, 4, 6, 8], 3), [NAN, NAN, 4, 4 + 4 / 3])
    eq(ind.sma([1, 2], 3), [NAN, NAN])


def test_rsi_by_hand():
    # changes +1 +1 -1 +2 -1, n = 3
    # i=3: gain 2/3, loss 1/3 -> 66.67
    # i=4: gain (2/3*2 + 2)/3 = 10/9, loss (1/3*2)/3 = 2/9 -> 100*10/12
    # i=5: gain (10/9*2)/3 = 20/27, loss (2/9*2 + 1)/3 = 13/27 -> 100*20/33
    eq(ind.rsi([10, 11, 12, 11, 13, 12], 3), [NAN, NAN, NAN, 200 / 3, 1000 / 12, 2000 / 33])


def test_rsi_extremes():
    up = ind.rsi(np.arange(1.0, 40.0), 14)
    assert np.isnan(up[:14]).all() and (up[14:] == 100).all()
    assert (ind.rsi(np.arange(40.0, 1.0, -1), 14)[14:] == 0).all()
    assert np.isnan(ind.rsi(np.full(30, 5.0), 14)).all()  # no change at all: 0/0, not a number


def test_bollinger():
    b = ind.bollinger(np.full(30, 100.0), 20, 2.0)
    assert np.isnan(b["mid"][:19]).all()
    eq(b["upper"][19:], b["lower"][19:])
    eq(b["mid"][19:], np.full(11, 100.0))
    # population sd of 1, 2, 3 is sqrt(2/3)
    b = ind.bollinger([1, 2, 3], 3, 2.0)
    eq(b["upper"], [NAN, NAN, 2 + 2 * math.sqrt(2 / 3)])
    eq(b["lower"], [NAN, NAN, 2 - 2 * math.sqrt(2 / 3)])


def test_atr_by_hand():
    h, l, c = [10, 12, 13], [9, 10, 11], [9.5, 11, 12]
    # TR1 = max(2, |12 - 9.5|, |10 - 9.5|) = 2.5; TR2 = max(2, |13 - 11|, 0) = 2
    eq(ind.true_range(h, l, c), [NAN, 2.5, 2])
    eq(ind.atr(h, l, c, 2), [NAN, NAN, 2.25])


def test_macd_structure():
    c = random_ohlcv()["close"]
    m = ind.macd(c, 5, 8, 3)
    eq(m["macd"], ind.ema(c, 5) - ind.ema(c, 8))
    assert np.flatnonzero(~np.isnan(m["macd"]))[0] == 7
    assert np.flatnonzero(~np.isnan(m["signal"]))[0] == 9  # slow + signal - 2
    eq(m["signal"][9], m["macd"][7:10].mean())
    eq(m["hist"], m["macd"] - m["signal"])


def test_stochastic_by_hand():
    s = ind.stochastic([5, 6, 7, 7], [1, 2, 3, 4], [3, 4, 6, 4], k=3, smooth=1, d=2)
    # i=2: (6 - 1)/(7 - 1); i=3: (4 - 2)/(7 - 2)
    eq(s["k"], [NAN, NAN, 500 / 6, 40])
    eq(s["d"], [NAN, NAN, NAN, (500 / 6 + 40) / 2])
    assert np.isnan(ind.stochastic([5, 5, 5], [5, 5, 5], [5, 5, 5], 3, 1, 1)["k"]).all()  # zero range


def test_obv_donchian_cci_mfi_by_hand():
    eq(ind.obv([1, 2, 2, 1], [10, 20, 30, 40]), [0, 20, 20, -20])
    d = ind.donchian([1, 3, 2, 5], [0, 1, 1, 2], 2)
    eq(d["upper"], [NAN, 3, 3, 5])
    eq(d["lower"], [NAN, 0, 1, 1])
    eq(d["mid"], [NAN, 1.5, 2, 3])
    # TP 1, 2, 3: mean 2, mean deviation 2/3 -> (3 - 2)/(0.015 * 2/3) = 100
    eq(ind.cci([1, 2, 3], [1, 2, 3], [1, 2, 3], 3), [NAN, NAN, 100])
    # TP 1, 2, 1 with volume 1: flows +2 then -1 -> 100 * 2/3
    eq(ind.mfi([1, 2, 1], [1, 2, 1], [1, 2, 1], [1, 1, 1], 2), [NAN, NAN, 200 / 3])
    x = np.arange(1.0, 30.0)
    assert (ind.mfi(x, x, x, np.ones(29), 14)[14:] == 100).all()


def test_vwap_session_resets_at_utc_midnight_and_rolling():
    t = [86400 - 60, 86400, 86460]
    p = [10.0, 20.0, 30.0]
    eq(ind.vwap_session(t, p, p, p, [1, 1, 3]), [10, 20, (20 + 90) / 4])
    eq(ind.vwap_rolling(p, p, p, [1, 1, 3], 2), [NAN, 15, (20 + 90) / 4])
    assert np.isnan(ind.vwap_rolling(p, p, p, [0, 0, 0], 2)).all()


def test_adx_on_a_steady_rise_is_100():
    i = np.arange(40.0)
    a = ind.adx(i + 1, i, i + 0.5, 5)
    assert np.isnan(a["plus_di"][:5]).all() and np.isnan(a["adx"][:9]).all()
    eq(a["plus_di"][5:], np.full(35, 100 / 1.5))  # +DM = 1, TR = high - previous close = 1.5
    eq(a["minus_di"][5:], np.zeros(35))
    eq(a["adx"][9:], np.full(31, 100.0))


def test_keltner_is_ema_plus_minus_atr():
    d = random_ohlcv()
    k = ind.keltner(d["high"], d["low"], d["close"], 20, 10, 1.5)
    band = 1.5 * ind.atr(d["high"], d["low"], d["close"], 10)
    eq(k["upper"], ind.ema(d["close"], 20) + band)
    eq(k["lower"], ind.ema(d["close"], 20) - band)


def test_supertrend():
    # ATR(2) at i=2 is 1.5 (TR 1.5, 1.5); hl2 = 3.5; k = 1 -> starts on the upper band 5.0
    s = ind.supertrend([2, 3, 4], [1, 2, 3], [1.5, 2.5, 3.5], 2, 1.0)
    eq(s["line"], [NAN, NAN, 5.0])
    eq(s["direction"], [NAN, NAN, -1])
    i = np.arange(60.0)
    up = ind.supertrend(i + 1, i, i + 0.5, 10, 3.0)
    assert up["direction"][-1] == 1 and up["line"][-1] < i[-1]
    down = ind.supertrend(100 - i, 99 - i, 99.5 - i, 10, 3.0)
    assert down["direction"][-1] == -1 and down["line"][-1] > 100 - i[-1]
    # in an uptrend the line never falls
    seg = up["line"][up["direction"] == 1]
    assert (np.diff(seg) >= 0).all()


def test_psar_by_hand():
    # long from the start: SAR = low[0] = 9, EP = high[1] = 11, AF = 0.02
    # i=1: out 9; next = 9 + 0.02*2 = 9.04, capped by the lows 9, 10 -> 9
    # i=2: out 9; new high 12 -> AF 0.04; next = 9 + 0.04*3 = 9.12
    # i=3: out 9.12
    eq(ind.psar([10, 11, 12, 13], [9, 10, 11, 12]), [NAN, 9, 9, 9.12])
    # reversal: the low of bar 4 (9.0) is under the SAR, which becomes the extreme point 13
    out = ind.psar([10, 11, 12, 13, 12], [9, 10, 11, 12, 9.0])
    assert out[4] == 13


def test_ichimoku_is_unshifted_and_reports_shifts():
    h = np.arange(1.0, 61.0)
    l = h - 1
    c = h - 0.5
    k = ind.ichimoku(h, l, c, 9, 26, 52)
    assert k["tenkan"][8] == (9 + 0) / 2 and np.isnan(k["tenkan"][7])
    assert k["kijun"][25] == (26 + 0) / 2
    assert k["senkou_a"][25] == (k["tenkan"][25] + k["kijun"][25]) / 2
    assert k["senkou_b"][51] == (52 + 0) / 2 and np.isnan(k["senkou_b"][50])
    eq(k["chikou"], c)  # the close on its own bar, not moved back
    assert ind.ichimoku_shifts(26) == {"tenkan": 0, "kijun": 0, "senkou_a": 26, "senkou_b": 26, "chikou": -26}


def test_volume_profile_by_hand():
    # bar 1 spreads 8 over 0..4 (2 per unit bin); bar 2 spreads 4 over 2..4
    p = ind.volume_profile([4, 4], [0, 2], [8, 4], bins=4, value_area=0.70)
    assert p["edges"] == [0, 1, 2, 3, 4]
    eq(p["volume"], [2, 2, 4, 4])
    assert p["poc_index"] == 2 and p["poc_price"] == 2.5 and p["total"] == 12
    # 70% of 12 = 8.4: POC 4, + upper 4 = 8, + lower 2 = 10
    assert (p["va_low"], p["va_high"]) == (1, 4)
    one = ind.volume_profile([5, 5], [5, 5], [1, 2], bins=10)
    assert one["edges"] == [5, 5] and one["volume"] == [3]
    assert ind.volume_profile([], [], [])["poc_index"] is None


# ---- indicators: no look-ahead, catalog ----

SERIES_IDS = [e["id"] for e in ind.CATALOG if e["kind"] == "series"]


@pytest.mark.parametrize("indicator_id", SERIES_IDS)
def test_no_look_ahead(indicator_id):
    full = random_ohlcv(300)
    for cut in (1, 2, 37, 120, 299):
        part = {k: v[:cut] for k, v in full.items()}
        a, b = ind.compute(indicator_id, full), ind.compute(indicator_id, part)
        assert a.keys() == b.keys()
        for name in a:
            assert len(a[name]) == 300 and len(b[name]) == cut
            assert np.array_equal(a[name][:cut], b[name], equal_nan=True), (indicator_id, name, cut)


@pytest.mark.parametrize("indicator_id", SERIES_IDS)
def test_future_bars_do_not_change_past_values(indicator_id):
    full = random_ohlcv(200)
    other = {k: v.copy() for k, v in full.items()}
    for k in ("open", "high", "low", "close", "volume"):
        other[k][150:] *= 3.0
    a, b = ind.compute(indicator_id, full), ind.compute(indicator_id, other)
    for name in a:
        assert np.array_equal(a[name][:150], b[name][:150], equal_nan=True)
    assert any(not np.array_equal(a[name], b[name], equal_nan=True) for name in a)  # and the indicator does react


def test_catalog_is_complete_and_consistent():
    ids = [e["id"] for e in ind.CATALOG]
    assert len(ids) == len(set(ids))
    for want in ("sma", "ema", "wma", "bollinger", "rsi", "macd", "stochastic", "atr", "vwap", "vwap_rolling", "obv", "donchian",
                 "ichimoku", "adx", "cci", "mfi", "keltner", "supertrend", "psar", "volume_profile"):
        assert want in ids
    data = random_ohlcv(120)
    for e in ind.CATALOG:
        assert e["group"] in ("추세", "모멘텀", "변동성", "거래량")
        assert e["name_ko"] and e["name_en"]
        for p in e["params"]:
            assert p["type"] in ("int", "float") and p["min"] <= p["default"] <= p["max"]
        for o in e["outputs"]:
            assert o["pane"] in ("price", "separate")
        if e["kind"] == "series":
            assert list(ind.compute(e["id"], data)) == [o["name"] for o in e["outputs"]]
    json.dumps(api.catalog(), allow_nan=False)


def test_param_validation():
    assert ind.validate_params("rsi") == {"n": 14}
    assert ind.validate_params("rsi", {"n": 7.0}) == {"n": 7}
    assert ind.validate_params("bollinger", {"k": 1}) == {"n": 20, "k": 1.0}
    for bad_id, params in (("nope", {}), ("rsi", {"n": 0}), ("rsi", {"n": 2.5}), ("rsi", {"n": "14"}), ("rsi", {"n": True}),
                           ("rsi", {"m": 3}), ("rsi", {"n": NAN}), ("macd", {"fast": 26, "slow": 12}),
                           ("psar", {"step": 0.5, "max_step": 0.2})):
        with pytest.raises(BadInput):
            ind.validate_params(bad_id, params)
    with pytest.raises(BadInput):
        ind.compute("volume_profile", random_ohlcv(10))


# ---- pivots ----

def test_zigzag_confirms_only_after_the_reversal():
    p = path((0, 103), (3, 100), (13, 110), (23, 100), (33, 112))
    piv = pat.zigzag_pivots(p, p, 0.02)
    # 103 -> 100: the high at bar 0 only sets the direction (known at bar 3, 100 <= 100.94) and is not reported
    # 100 -> 110 is +1/bar: the low at bar 3 is known at the first bar >= 102, bar 5
    # 110 -> 100 is -1/bar: the high at bar 13 is known at the first bar <= 107.8, bar 16
    # 100 -> 112 is +1.2/bar: the low at bar 23 is known at the first bar >= 102, bar 25
    assert [(q.index, q.price, q.kind, q.confirmed_at) for q in piv] == [(3, 100, "L", 5), (13, 110, "H", 16), (23, 100, "L", 25)]
    # the last leg is never reported: at bar 15 the high at 13 is not known yet
    assert [q.index for q in pat.zigzag_pivots(p[:16], p[:16], 0.02)] == [3]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_pivots_never_repaint(seed):
    d = random_ohlcv(400, seed)
    for fn in (lambda h, l: pat.zigzag_pivots(h, l, 0.01), lambda h, l: pat.fractal_pivots(h, l, 3)):
        full = fn(d["high"], d["low"])
        assert len(full) > 10
        for m in range(1, 401):
            known = [q for q in full if q.confirmed_at < m]
            assert fn(d["high"][:m], d["low"][:m]) == known  # nothing changed, nothing removed, nothing early
        for q in full:
            assert q.confirmed_at > q.index


def test_zigzag_alternates_and_fractal_rule():
    d = random_ohlcv(400, 5)
    kinds = [q.kind for q in pat.zigzag_pivots(d["high"], d["low"], 0.01)]
    assert all(a != b for a, b in zip(kinds, kinds[1:]))
    h = [1, 2, 5, 5, 2, 1, 1]
    l = [0, 1, 4, 4, 1, 0, 0]
    f = pat.fractal_pivots(h, l, 2)
    assert [(q.index, q.kind, q.confirmed_at) for q in f] == [(2, "H", 4)]  # the first bar of the flat top, known two bars later


@pytest.mark.parametrize("seed", [1, 2])
def test_patterns_do_not_repaint(seed):
    d = random_ohlcv(400, seed)
    late = ("breakout_at", "invalidated_at", "breakout_direction", "convention")

    def run(m):
        found = pat.detect(d["open"][:m], d["high"][:m], d["low"][:m], d["close"][:m],
                           ("pivots", "fractals", "harmonic", "classical", "candlestick"), {"threshold": 0.008, "harmonic_tol": 0.15})
        return [{k: v for k, v in x.items() if k not in late} for x in found]

    full = run(400)
    assert {x["kind"] for x in full} >= {"pivot", "fractal", "classical", "candlestick"}
    for m in (50, 133, 250, 399):
        assert run(m) == [x for x in full if x["confirmed_at"] < m]


# ---- patterns ----

def test_textbook_gartley_is_detected():
    # XA = 10; B retraces 0.618; C retraces 0.618 of AB; D = 0.786 of XA; then a bounce confirms D
    p = swing((0, 100), (20, 110), (32, 103.82), (42, 107.639), (54, 102.14), (70, 109))
    found = pat.harmonic_patterns(pat.zigzag_pivots(p, p, 0.01), tol=0.05)
    assert [x["name"] for x in found] == ["gartley"]
    g = found[0]
    assert g["direction"] == "bullish"
    assert [(q["label"], q["index"], q["price"]) for q in g["points"]] == [
        ("X", LEAD, 100), ("A", LEAD + 20, 110), ("B", LEAD + 32, 103.82), ("C", LEAD + 42, 107.639), ("D", LEAD + 54, 102.14)]
    assert g["ratios"]["XB"] == pytest.approx(0.618) and g["ratios"]["XD"] == pytest.approx(0.786)
    assert g["ratios"]["AC"] == pytest.approx(3.819 / 6.18) and g["ratios"]["BD"] == pytest.approx(5.499 / 3.819)
    assert g["max_error"] == pytest.approx(0, abs=1e-9)
    # PRZ: 0.786 XA = 102.14; BC projections 1.13 and 1.618 of 3.819 below C
    assert g["prz"]["high"] == pytest.approx(107.639 - 1.13 * 3.819)
    assert g["prz"]["low"] == pytest.approx(107.639 - 1.618 * 3.819)
    assert any(lv["price"] == pytest.approx(102.14) for lv in g["prz"]["levels"])
    assert g["convention"]["target1"] == pytest.approx(102.14 + 0.382 * 7.86)
    assert g["convention"]["target2"] == pytest.approx(102.14 + 0.618 * 7.86)
    assert g["convention"]["stop"] == pytest.approx(100)  # X is beyond the PRZ here
    # D at bar 54 is knowable only once price is 1% above it: 102.14 * 1.01 = 103.16, reached at bar 57
    assert g["confirmed_at"] == LEAD + 57 > g["points"][-1]["index"]


def test_bearish_gartley_and_tolerance():
    p = swing((0, 110), (20, 100), (32, 106.18), (42, 102.361), (54, 107.86), (70, 101))
    found = pat.harmonic_patterns(pat.zigzag_pivots(p, p, 0.01))
    assert [(x["name"], x["direction"]) for x in found] == [("gartley", "bearish")]
    assert found[0]["convention"]["stop"] == pytest.approx(110)
    # B at 0.70 of XA is 13% away from 0.618: outside 5%, inside 15%
    q = swing((0, 100), (20, 110), (32, 103.0), (42, 107.3), (54, 102.14), (70, 109))
    piv = pat.zigzag_pivots(q, q, 0.01)
    assert "gartley" not in [x["name"] for x in pat.harmonic_patterns(piv, 0.05)]
    g = [x for x in pat.harmonic_patterns(piv, 0.15) if x["name"] == "gartley"][0]
    assert g["max_error"] == pytest.approx((0.70 - 0.618) / 0.618)


# b, c, d: B as a share of XA, C as a share of AB, D as a share of XA. C is chosen so that CD / BC
# falls inside the row's BC-projection range (bat 2.29, butterfly 2.23, crab 3.57, deep crab 2.65).
@pytest.mark.parametrize("name,b,c,d", [
    ("bat", 0.45, 0.75, 0.886),
    ("butterfly", 0.786, 0.5, 1.27),
    ("crab", 0.5, 0.87, 1.618),
    ("deep_crab", 0.886, 0.5, 1.618),
])
def test_other_xabcd_patterns_from_their_ratios(name, b, c, d):
    xa = 20.0
    pb = 120 - b * xa
    pc = pb + c * (120 - pb)
    pd_ = 120 - d * xa
    p = swing((0, 100), (20, 120), (40, pb), (55, pc), (80, pd_), (100, pd_ * 1.05))
    found = pat.harmonic_patterns(pat.zigzag_pivots(p, p, 0.01))
    assert name in [x["name"] for x in found]
    hit = [x for x in found if x["name"] == name][0]
    assert hit["max_error"] <= 0.05 and hit["direction"] == "bullish"


def test_cypher_shark_and_abcd():
    # Cypher: B = 0.5 XA, C = 1.3 XA from X, D retraces 0.786 of XC
    p = swing((0, 100), (20, 120), (35, 110), (55, 126), (80, 126 - 0.786 * 26), (100, 112))
    assert "cypher" in [x["name"] for x in pat.harmonic_patterns(pat.zigzag_pivots(p, p, 0.01))]
    # Shark: AB = 10, BC = 1.4 AB = 14, CD = 2.0 BC = 28 -> D = 96, (A - D)/XA = 24/20 = 1.2?  use XA = 25
    p = swing((0, 95), (20, 120), (35, 110), (55, 124), (80, 96), (100, 104))
    names = [x["name"] for x in pat.harmonic_patterns(pat.zigzag_pivots(p, p, 0.01))]
    assert "shark" in names  # AC 1.4, BD 2.0, XD 24/25 = 0.96
    # AB=CD: AB = 10 down, BC retraces 0.618, CD = 10 down
    p = swing((0, 120), (20, 110), (30, 116.18), (50, 106.18), (60, 110))
    hits = [x for x in pat.harmonic_patterns(pat.zigzag_pivots(p, p, 0.01)) if x["name"] == "abcd"]
    assert len(hits) == 1 and hits[0]["direction"] == "bullish" and [q["label"] for q in hits[0]["points"]] == list("ABCD")
    assert hits[0]["prz"]["low"] == hits[0]["prz"]["high"] == pytest.approx(106.18)
    assert hits[0]["convention"]["stop"] is None and hits[0]["convention"]["target1"] == pytest.approx(106.18 + 0.382 * 13.82)


def test_harmonic_table_shape():
    assert set(pat.HARMONIC_RATIOS) == {"abcd", "gartley", "bat", "butterfly", "crab", "deep_crab", "cypher", "shark"}
    for rules in pat.HARMONIC_RATIOS.values():
        for lo, hi in rules.values():
            assert 0 <= lo <= hi


def test_double_top_is_detected_with_its_breakout():
    p = swing((0, 100), (20, 110), (30, 105), (40, 110), (55, 98))
    piv = pat.zigzag_pivots(p, p, 0.01)
    found = pat.double_patterns(piv, p)
    assert [x["name"] for x in found] == ["double_top"]
    dt = found[0]
    assert [(q["index"], q["price"]) for q in dt["points"]] == [(LEAD + 20, 110), (LEAD + 30, 105), (LEAD + 40, 110)]
    assert dt["neckline"] == 105 and dt["height"] == 5 and dt["direction"] == "bearish"
    assert dt["convention"]["target"] == 100 and dt["convention"]["stop"] == 110
    # 110 -> 98 falls 0.8/bar: the second top is known at the first bar <= 108.9 (bar 42),
    # the first close under 105 is bar 47
    assert dt["confirmed_at"] == LEAD + 42 and dt["breakout_at"] == LEAD + 47 and dt["invalidated_at"] is None
    # cut before the break: same pattern, no breakout yet
    cut = p[:LEAD + 45]
    early = pat.double_patterns(pat.zigzag_pivots(cut, cut, 0.01), cut)
    assert early[0]["breakout_at"] is None and early[0]["confirmed_at"] == LEAD + 42
    # unequal tops are not a double top: 110 vs 113 differ by 3 > 0.15 * 8
    q = swing((0, 100), (20, 110), (30, 105), (40, 113), (55, 98))
    assert pat.double_patterns(pat.zigzag_pivots(q, q, 0.01), q) == []


def test_double_bottom_and_invalidation():
    p = swing((0, 110), (20, 100), (30, 105), (40, 100), (55, 112))
    found = pat.double_patterns(pat.zigzag_pivots(p, p, 0.01), p)
    assert [(x["name"], x["direction"]) for x in found] == [("double_bottom", "bullish")]
    assert found[0]["convention"]["target"] == 110 and found[0]["breakout_at"] is not None
    # second top, a small dip that confirms it, then a close above both tops before any neckline break
    q = swing((0, 100), (20, 110), (30, 105), (40, 110), (44, 108), (60, 116))
    dt = [x for x in pat.double_patterns(pat.zigzag_pivots(q, q, 0.01), q) if x["name"] == "double_top"][0]
    assert dt["breakout_at"] is None and dt["invalidated_at"] is not None and q[dt["invalidated_at"]] > 110


def test_head_and_shoulders_is_detected():
    p = swing((0, 100), (15, 110), (25, 105), (40, 115), (55, 105), (65, 110), (80, 98))
    piv = pat.zigzag_pivots(p, p, 0.01)
    found = pat.head_shoulders_patterns(piv, p)
    assert [x["name"] for x in found] == ["head_and_shoulders"]
    hs = found[0]
    assert [(q["label"], q["index"], q["price"]) for q in hs["points"]] == [
        ("LS", LEAD + 15, 110), ("N1", LEAD + 25, 105), ("H", LEAD + 40, 115), ("N2", LEAD + 55, 105), ("RS", LEAD + 65, 110)]
    assert hs["height"] == 10 and hs["direction"] == "bearish"
    # 110 -> 98 falls 0.8/bar: RS known at the first bar <= 108.9 (bar 67); first close under 105 is bar 72
    assert hs["confirmed_at"] == LEAD + 67 and hs["breakout_at"] == LEAD + 72
    assert hs["convention"]["target"] == pytest.approx(95) and hs["convention"]["stop"] == 110
    assert pat.double_patterns(piv, p) == []  # 110 / 115 / 110 is not a double top
    names = [x["name"] for x in pat.classical_patterns(piv, p)]
    assert "head_and_shoulders" in names
    # a head no higher than the shoulders is not one
    q = swing((0, 100), (15, 110), (25, 105), (40, 110.5), (55, 105), (65, 110), (80, 98))
    assert pat.head_shoulders_patterns(pat.zigzag_pivots(q, q, 0.01), q) == []


def test_inverse_head_and_shoulders():
    p = swing((0, 120), (15, 110), (25, 115), (40, 105), (55, 115), (65, 110), (80, 122))
    found = pat.head_shoulders_patterns(pat.zigzag_pivots(p, p, 0.01), p)
    assert [(x["name"], x["direction"]) for x in found] == [("inverse_head_and_shoulders", "bullish")]
    assert found[0]["convention"]["target"] == pytest.approx(125)


def line_shapes(*waypoints):
    p = path(*waypoints)
    piv = pat.zigzag_pivots(p, p, 0.01)
    return [x["name"] for x in pat.trendline_patterns(piv, p)], piv, p


def test_trendline_patterns():
    # highs flat at 110, lows flat at 100
    names, piv, p = line_shapes((0, 95), (10, 110), (20, 100), (30, 110), (40, 100), (50, 110), (60, 100), (70, 112))
    assert "rectangle" in names
    rect = [x for x in pat.trendline_patterns(piv, p) if x["name"] == "rectangle"][-1]
    assert rect["breakout_direction"] == "up" and rect["breakout_at"] is not None
    assert rect["lines"]["upper"]["from"]["price"] == pytest.approx(110) and rect["lines"]["lower"]["to"]["price"] == pytest.approx(100)
    # highs flat at 110, lows 100, 103, 106
    names, *_ = line_shapes((0, 95), (10, 110), (20, 100), (30, 110), (40, 103), (50, 110), (60, 106), (70, 109))
    assert "ascending_triangle" in names
    # lows flat at 100, highs 110, 107, 104
    names, *_ = line_shapes((0, 115), (10, 100), (20, 110), (30, 100), (40, 107), (50, 100), (60, 104), (70, 101))
    assert "descending_triangle" in names
    # highs 110, 108, 106; lows 100, 102, 104
    names, *_ = line_shapes((0, 95), (10, 110), (20, 100), (30, 108), (40, 102), (50, 106), (60, 104), (64, 105.5))
    assert "symmetrical_triangle" in names
    # highs 110, 113, 116; lows 100, 106, 112: both rise, the lows faster
    names, *_ = line_shapes((0, 95), (10, 110), (20, 100), (30, 113), (40, 106), (50, 116), (60, 112), (64, 114))
    assert "rising_wedge" in names
    # highs 110, 104, 98; lows 100, 97, 94: both fall, the highs faster
    names, *_ = line_shapes((0, 115), (10, 100), (20, 110), (30, 97), (40, 104), (50, 94), (60, 98), (64, 96.5))
    assert "falling_wedge" in names
    # highs 110, 116, 122; lows 100, 106, 112: parallel and rising
    names, *_ = line_shapes((0, 95), (10, 110), (20, 100), (30, 116), (40, 106), (50, 122), (60, 112), (70, 118))
    assert "ascending_channel" in names
    names, *_ = line_shapes((0, 125), (10, 110), (20, 120), (30, 104), (40, 114), (50, 98), (60, 108), (70, 102))
    assert "descending_channel" in names
    # highs rise and lows fall: broadening, not reported
    names, *_ = line_shapes((0, 99), (10, 110), (20, 100), (30, 114), (40, 96), (50, 118), (60, 92), (70, 100))
    assert names == []


def test_classify_lines_table():
    c = lambda su, sl: pat._classify_lines(su, sl, 0.15, 0.25)
    assert c(0.0, 0.1) == "rectangle" and c(0.1, 0.5) == "ascending_triangle" and c(-0.5, 0.0) == "descending_triangle"
    assert c(-0.5, 0.5) == "symmetrical_triangle"
    assert c(0.5, 1.0) == "rising_wedge" and c(0.5, 0.6) == "ascending_channel" and c(1.0, 0.5) is None
    assert c(-1.0, -0.5) == "falling_wedge" and c(-0.6, -0.5) == "descending_channel" and c(-0.5, -1.0) is None
    assert c(0.5, -0.5) is None and c(0.0, -0.5) is None and c(0.5, 0.0) is None


def candles_of(rows):
    o, h, l, c = (np.array(x, dtype=float) for x in zip(*rows))
    return o, h, l, c


DECLINE = [(21 - i, 21 - i, 20 - i, 20 - i) for i in range(7)]  # seven full-bodied down bars, closes 20 .. 14
ADVANCE = [(10 + i, 11 + i, 10 + i, 11 + i) for i in range(7)]  # seven full-bodied up bars, closes 11 .. 17


def names_at(rows, i):
    found = pat.candlestick_patterns(*candles_of(rows))
    return {x["name"] for x in found if x["end"] == i}


def test_candlestick_single_bar_patterns():
    # body 0.4, range 2.0, lower shadow 1.6, no upper shadow
    assert names_at(DECLINE + [(12.6, 13.0, 11.0, 13.0)], 7) == {"hammer"}
    assert names_at(ADVANCE + [(18.4, 18.4, 16.4, 18.0)], 7) == {"hanging_man"}
    # body 0.4, range 2.0, upper shadow 1.6, no lower shadow
    assert names_at(DECLINE + [(13.0, 15.0, 13.0, 13.4)], 7) == {"inverted_hammer"}
    assert names_at(ADVANCE + [(18.0, 19.6, 17.6, 17.6)], 7) == {"shooting_star"}
    # body 0.01 of a range of 1
    assert names_at(DECLINE + [(13.0, 13.5, 12.5, 13.01)], 7) == {"doji"}
    # the same hammer shape with too little history for a trend is nothing
    assert names_at([(12.6, 13.0, 11.0, 13.0)], 0) == set()
    # lower shadow 1.9 * body only
    assert names_at(DECLINE + [(12.0, 13.0, 10.1, 13.0)], 7) == set()


def test_candlestick_multi_bar_patterns():
    assert names_at(DECLINE, 6) == {"three_black_crows"} and names_at(ADVANCE, 6) == {"three_white_soldiers"}
    assert names_at(DECLINE, 1) == set()
    # down bar 14 -> 13.5, then an up bar 13.4 -> 14.2 that covers it
    assert names_at(DECLINE + [(14, 14, 13.5, 13.5), (13.4, 14.2, 13.4, 14.2)], 8) == {"bullish_engulfing"}
    assert names_at(ADVANCE + [(17, 17.5, 17, 17.5), (17.6, 17.6, 16.8, 16.8)], 8) == {"bearish_engulfing"}
    # down bar 14 -> 12 (body 2), then an up bar 12.2 -> 12.8 inside it
    assert names_at(DECLINE + [(14, 14, 12, 12), (12.2, 12.8, 12.2, 12.8)], 8) == {"bullish_harami"}
    assert names_at(ADVANCE + [(17, 19, 17, 19), (18.8, 18.8, 18.2, 18.2)], 8) == {"bearish_harami"}
    # down 14 -> 12, small bar 12 -> 11.8 under the midpoint 13, up bar closing 13.5
    star = DECLINE + [(14, 14, 12, 12), (12, 12.1, 11.7, 11.8), (11.8, 13.5, 11.8, 13.5)]
    assert "morning_star" in names_at(star, 9)
    assert "morning_star" not in names_at(star[:-1] + [(11.8, 12.9, 11.8, 12.9)], 9)  # closes under the midpoint
    evening = ADVANCE + [(17, 19, 17, 19), (19, 19.3, 18.9, 19.2), (19.2, 19.2, 17.5, 17.5)]
    assert "evening_star" in names_at(evening, 9)
    for x in pat.candlestick_patterns(*candles_of(star)):
        assert x["confirmed_at"] == x["end"] >= x["start"]


def test_support_resistance_levels():
    P = pat.Pivot
    piv = [P(5, 100.0, "L", 7), P(20, 110.0, "H", 23), P(30, 100.2, "L", 33), P(40, 110.1, "H", 44), P(50, 105.0, "L", 52),
           P(60, 100.1, "H", 61)]
    lv = pat.support_resistance(piv, tol=0.003, min_touches=2)
    assert [(x["price"], x["touches"], x["last_touch"], x["confirmed_at"]) for x in lv] == [
        (pytest.approx(110.05), 2, 40, 44), (pytest.approx(100.1), 3, 60, 61)]
    assert lv[1]["highs"] == 1 and lv[1]["lows"] == 2 and lv[1]["first_touch"] == 5
    assert len(pat.support_resistance(piv, tol=0.003, min_touches=1)) == 3
    assert pat.support_resistance(piv, tol=0.0005, min_touches=2) == []  # 100.0 and 100.1 are 0.1% apart


def test_nothing_is_detected_on_a_straight_line():
    for prices in (np.linspace(100, 200, 300), np.linspace(200, 100, 300), np.full(300, 150.0)):
        assert pat.zigzag_pivots(prices, prices, 0.005) == []
        assert pat.fractal_pivots(prices, prices, 3) == []
        assert pat.detect(prices, prices, prices, prices, pat.KINDS) == []
        assert api.detect_patterns(flat_candles(prices), list(pat.KINDS)) == []


def test_note_and_pattern_params():
    assert "EXP-015" in pat.NOTE_KO and "기각" in pat.NOTE_KO and "업비트" in pat.NOTE_KO
    assert pat.validate_params({"threshold": 0.02})["threshold"] == 0.02
    for bad in ({"threshold": 0}, {"fractal_k": 1.5}, {"nope": 1}, {"line_pivots": 4}):
        with pytest.raises(BadInput):
            pat.validate_params(bad)
    with pytest.raises(BadInput):
        pat.detect([1.0], [1.0], [1.0], [1.0], ["nope"])


# ---- api ----

def test_resample_complete_buckets_only():
    t0 = 1_700_000_100  # divisible by 300
    assert t0 % 300 == 0
    rows = [(t0 + 60 * i, 10 + i, 12 + i, 9 + i, 11 + i, 1.0 + i) for i in range(12)]
    cs = [dict(zip(api.FIELDS, r)) for r in rows]
    out = api.resample(cs, 5)
    # two full buckets; the third (minutes 10, 11) is still forming
    assert out == [
        {"time": t0, "open": 10, "high": 16, "low": 9, "close": 15, "volume": 1 + 2 + 3 + 4 + 5},
        {"time": t0 + 300, "open": 15, "high": 21, "low": 14, "close": 20, "volume": 6 + 7 + 8 + 9 + 10},
    ]
    part = api.resample(cs, 5, include_partial=True)
    assert len(part) == 3 and part[2] == {"time": t0 + 600, "open": 20, "high": 23, "low": 19, "close": 22, "volume": 11 + 12}
    # with a clock: the third bucket ends at t0 + 900
    assert len(api.resample(cs, 5, now=t0 + 899)) == 2 and len(api.resample(cs, 5, now=t0 + 900)) == 3
    # history that starts mid-bucket: the first bucket has no true open and is dropped
    out = api.resample(cs[2:], 5, include_partial=True)
    assert [c["time"] for c in out] == [t0 + 300, t0 + 600]
    # a minute without trades is simply absent
    gap = api.resample(cs[:2] + cs[3:], 5)
    assert gap[0]["volume"] == 1 + 2 + 4 + 5 and gap[0]["high"] == 16
    # one-minute "resampling" only drops the last, possibly forming, bar
    assert api.resample(cs, 1) == [{**c, **{k: float(c[k]) for k in api.FIELDS[1:]}} for c in cs[:-1]]
    assert api.resample(cs, 1, now=t0 + 720) == api.resample(cs, 1, include_partial=True)
    assert api.resample([], 5) == [] and api.resample(cs[:3], 5) == []
    assert cs[0]["volume"] == 1.0  # the input is not modified
    for bad in (0, 7, 2.0, "5", True, 2880):
        with pytest.raises(BadInput):
            api.resample(cs, bad)
    with pytest.raises(BadInput):
        api.resample([cs[1], cs[0]], 5)
    with pytest.raises(BadInput):
        api.resample([{"time": t0}], 5)


def test_indicator_series_shape():
    cs = flat_candles([1, 2, 3, 4, 5])
    out = api.indicator_series(cs, "sma", {"n": 3})
    t = [c["time"] for c in cs]
    assert out == {"id": "sma", "params": {"n": 3}, "outputs": {"sma": [[t[2], 2.0], [t[3], 3.0], [t[4], 4.0]]}, "shifts": {}}
    json.dumps(out, allow_nan=False)
    ichi = api.indicator_series(flat_candles(range(1, 80)), "ichimoku", {"displacement": 10})
    assert ichi["shifts"] == {"senkou_a": 10, "senkou_b": 10, "chikou": -10}
    assert len(ichi["outputs"]["chikou"]) == 79 and ichi["outputs"]["chikou"][0] == [t[0], 1.0]
    assert api.indicator_series([], "rsi")["outputs"] == {"rsi": []}
    for bad in (lambda: api.indicator_series(cs, "nope"), lambda: api.indicator_series(cs, "sma", {"n": 0}),
                lambda: api.indicator_series(cs, "volume_profile"), lambda: api.indicator_series([{"time": 1}], "sma"),
                lambda: api.indicator_series(cs[::-1], "sma"), lambda: api.indicator_series("x", "sma"),
                lambda: api.indicator_series([{**cs[0], "close": NAN}], "sma"),
                lambda: api.indicator_series([{**cs[0], "high": 0.5}], "sma")):
        with pytest.raises(BadInput):
            bad()


def test_volume_profile_api():
    cs = [{"time": 60 * i, "open": 1, "high": h, "low": l, "close": 1, "volume": v} for i, (h, l, v) in enumerate([(9, 9, 5), (4, 0, 8), (4, 2, 4)])]
    out = api.volume_profile(cs, {"bins": 4, "window": 2})
    assert out["profile"]["volume"] == pytest.approx([2, 2, 4, 4]) and (out["from_time"], out["to_time"]) == (60, 120)
    assert api.volume_profile(cs, {"bins": 3})["profile"]["total"] == pytest.approx(17)
    json.dumps(out, allow_nan=False)


def test_detect_patterns_uses_times_and_sorts():
    p = swing((0, 100), (20, 110), (32, 103.82), (42, 107.639), (54, 102.14), (70, 109))
    cs = flat_candles(p)
    t0 = cs[0]["time"]
    found = api.detect_patterns(cs, ["harmonic", "pivots", "levels"], {"threshold": 0.01})
    json.dumps(found, allow_nan=False)
    times = [x["confirmed_time"] for x in found]
    assert times == sorted(times)
    g = [x for x in found if x["name"] == "gartley"][0]
    assert g["confirmed_time"] == t0 + (LEAD + 57) * 60
    assert g["points"][0] == {"label": "X", "time": t0 + LEAD * 60, "price": 100.0}
    assert "index" not in json.dumps(found) and "confirmed_at" not in json.dumps(found)
    assert [x["kind"] for x in found].count("pivot") == 5
    assert {x["kind"] for x in api.detect_patterns(cs)} <= {"harmonic", "classical", "candlestick", "level"}
    for bad in (lambda: api.detect_patterns(cs, ["nope"]), lambda: api.detect_patterns(cs, "harmonic"),
                lambda: api.detect_patterns(cs, None, {"threshold": -1})):
        with pytest.raises(BadInput):
            bad()


class FakeMarket:
    def __init__(self, candles):
        self.candles = candles


class FakeEngine:
    def __init__(self, markets):
        self.markets = markets


def call(handler, url, app):
    resp = asyncio.run(handler(make_mocked_request("GET", url, app=app)))
    return resp.status, json.loads(resp.text)


def test_http_handlers(monkeypatch):
    p = swing((0, 100), (20, 110), (30, 105), (40, 110), (55, 98))
    cs = flat_candles(p, t0=1_700_000_100)
    monkeypatch.setattr(api, "_now", lambda: cs[-1]["time"] + 30)  # the last minute is still open
    app = {"engine": FakeEngine({"KRW-BTC": FakeMarket(cs)})}
    table = api.routes()
    assert [(m, path_) for m, path_, _ in table] == [("GET", "/api/v1/analysis/catalog"), ("GET", "/api/v1/analysis/live/indicator"),
                                                    ("GET", "/api/v1/analysis/live/patterns")]
    cat, indicator, patterns_ = (h for _, _, h in table)

    status, body = call(cat, "/api/v1/analysis/catalog", app)
    assert status == 200 and len(body["indicators"]) == len(ind.CATALOG) and body["patterns"]["note_ko"] == pat.NOTE_KO

    status, body = call(indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=sma&n=3", app)
    assert status == 200 and body["id"] == "sma"
    assert len(body["outputs"]["sma"]) == len(cs) - 1 - 2  # forming bar dropped, two bars of warm-up
    status, body = call(indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=sma&n=3&partial=1", app)
    assert len(body["outputs"]["sma"]) == len(cs) - 2
    status, body = call(indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=sma&n=3&tf=5", app)
    assert status == 200 and [t for t, _ in body["outputs"]["sma"]] == [cs[0]["time"] + 300 * i for i in range(2, 12)]
    status, body = call(indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=volume_profile&bins=5", app)
    assert status == 200 and len(body["profile"]["volume"]) == 5

    status, body = call(patterns_, "/api/v1/analysis/live/patterns?market=KRW-BTC&kinds=classical&threshold=0.01", app)
    assert status == 200 and body["note_ko"] == pat.NOTE_KO
    dt = [x for x in body["patterns"] if x["name"] == "double_top"][0]
    assert dt["breakout_time"] == cs[LEAD + 47]["time"] and dt["name_ko"].startswith("이중 천장")

    for h, url in ((indicator, "/api/v1/analysis/live/indicator?id=sma"),
                   (indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC"),
                   (indicator, "/api/v1/analysis/live/indicator?market=KRW-NOPE&id=sma"),
                   (indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=nope"),
                   (indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=sma&n=abc"),
                   (indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=sma&n=0"),
                   (indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=sma&bogus=1"),
                   (indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=sma&tf=7"),
                   (indicator, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=sma&partial=yes"),
                   (patterns_, "/api/v1/analysis/live/patterns?market=KRW-BTC&kinds=nope"),
                   (patterns_, "/api/v1/analysis/live/patterns?market=KRW-BTC&threshold=9"),
                   (patterns_, "/api/v1/analysis/live/patterns")):
        status, body = call(h, url, app)
        assert status == 400, url
        assert any("가" <= ch <= "힣" for ch in body["error"]["message"]), url  # the message is Korean

    # a caller-supplied candle source replaces the engine lookup
    custom = api.routes(lambda request, market: cs if market == "X" else None)[1][2]
    assert call(custom, "/api/v1/analysis/live/indicator?market=X&id=ema&n=2", {})[0] == 200
    assert call(custom, "/api/v1/analysis/live/indicator?market=KRW-BTC&id=ema&n=2", {})[0] == 400


def test_handlers_read_the_real_engine_candle_shape():
    from argus.live.engine import Market

    m = Market("KRW-X")
    for i in range(30):
        m.add_trade(1_700_000_100_000 + 60_000 * i, 100.0 + i, 1.0, True, i)
        m.add_trade(1_700_000_100_000 + 60_000 * i + 1000, 100.5 + i, 2.0, False, 1000 + i)
    assert set(m.candles[0]) == set(api.FIELDS)
    out = api.indicator_series(m.candles, "sma", {"n": 2})
    assert out["outputs"]["sma"][0] == [m.candles[1]["time"], (100.5 + 101.5) / 2]
    assert len(api.resample(m.candles, 5)) == 5  # 30 minutes from a boundary: 6 buckets, the last not known complete
