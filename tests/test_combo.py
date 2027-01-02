"""The combined score and the weight simulator behind EXP-026 and EXP-027."""
from datetime import datetime, timedelta, timezone

import numpy as np

from argus import combo
from argus.experiments import exp026, exp027

UTC = timezone.utc


def bars(n=320, seed=7):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.03, n)))
    o = np.concatenate(([c[0]], c[:-1])) * (1 + rng.normal(0, 0.002, n))
    h = np.maximum(o, c) * (1 + rng.uniform(0, 0.02, n))
    l = np.minimum(o, c) * (1 - rng.uniform(0, 0.02, n))
    return o, h, l, c, rng.uniform(1, 3, n)


def test_votes_are_minus_one_zero_or_one_and_score_needs_every_vote():
    vs = combo.votes(*bars())
    assert set(vs) == {k for names in combo.GROUPS.values() for k in names}
    for k, x in vs.items():
        assert set(np.unique(x[~np.isnan(x)])) <= {-1.0, 0.0, 1.0}, k
    s = combo.score(vs)
    assert np.isnan(s[:combo.WARMUP - 1]).all() and not np.isnan(s[combo.WARMUP:]).any()
    assert (np.abs(s[combo.WARMUP:]) <= 1).all()


def test_a_later_bar_never_changes_an_earlier_vote():
    o, h, l, c, v = bars()
    full, cut = combo.votes(o, h, l, c, v), 280
    part = combo.votes(o[:cut], h[:cut], l[:cut], c[:cut], v[:cut])
    for k in full:
        np.testing.assert_array_equal(full[k][:cut], part[k], err_msg=k)


def test_score_is_the_mean_of_group_means_not_of_votes():
    n = 3
    vs = {k: np.full(n, -1.0) for names in combo.GROUPS.values() for k in names}
    for k in combo.GROUPS["trend"]:
        vs[k] = np.ones(n)
    assert np.allclose(combo.score(vs), (1 - 4) / 5)     # six trend votes weigh one fifth, not six fourteenths
    e = combo.explain(vs)
    assert e["score"] == -0.6 and [g["mean"] for g in e["groups"]] == [1, -1, -1, -1, -1]


def test_target_keeps_the_position_when_the_signal_is_unknown():
    nan = float("nan")
    on = np.array([nan, 1, nan, 0, 1, 1])
    np.testing.assert_array_equal(exp026.target(on), [nan, 1, nan, 0, 1, 1])
    w = np.array([nan, nan, 0.5, 0.5, 0.4, nan])
    np.testing.assert_array_equal(exp026.target(on, w), [nan, 0, nan, 0, 0.4, 0.4])


def test_vol_weight_uses_only_the_past_and_never_exceeds_one():
    _, _, _, c, _ = bars()
    w = exp026.vol_weight(c, 56)
    assert np.isnan(w[:56]).all() and w[56] == 1.0 and (w[56:] <= 1).all() and (w[56:] > 0).all()
    np.testing.assert_array_equal(w[:200], exp026.vol_weight(c[:200], 56))


def day(i):
    return datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=i)


def test_simulate_trades_at_the_next_open_and_charges_both_sides():
    d = {"ts": [day(i) for i in range(4)], "open": np.array([100.0, 100.0, 110.0, 110.0]), "close": np.array([100.0, 110.0, 110.0, 110.0])}
    r = exp026.simulate(d, np.array([1.0, 1.0, 0.0, 0.0]), 0, 4, 1000.0, 0.001, 0.10, 1.0)
    bought = 1000 / 1.001                       # day 1 open: all cash, cost included
    assert np.isclose(r["equity"][0], 1000) and np.isclose(r["equity"][1], bought * 1.1)
    assert np.isclose(r["equity"][-1], bought * 1.1 * 0.999)    # sold at the day 3 open
    assert r["opens"] == 1 and r["trades"] == 2


def test_simulate_adjusts_only_past_the_band_and_skips_a_day_without_a_bar():
    nan = float("nan")
    d = {"ts": [day(i) for i in range(5)], "open": np.array([100.0, 100.0, nan, 100.0, 100.0]), "close": np.array([100.0, 100.0, nan, 100.0, 100.0])}
    r = exp026.simulate(d, np.array([0.5, 0.55, nan, 0.9, 0.9]), 0, 5, 1000.0, 0.0, 0.10, 1.0)
    assert len(r["equity"]) == 4 and r["trades"] == 2      # 0.5 bought, 0.55 ignored, 0.9 bought
    assert np.isclose(r["exposure"], (0 + 0.5 + 0.5 + 0.9) / 4)


def test_hold_flag_and_bounds():
    nan = float("nan")
    np.testing.assert_array_equal(exp027.hold_flag(np.array([0.2, 0.0, -0.1, nan])), [1, 0, 0, nan])
    ts = [day(i) for i in range(10)]
    assert exp026.bounds(ts, ["2020-01-03", "2020-01-06"]) == (2, 5)


def four_hour_rows(days=260, seed=3, drop=()):
    rng = np.random.default_rng(seed)
    px, rows, t0 = 100.0, [], int(datetime(2027, 1, 1, tzinfo=UTC).timestamp())
    for i in range(days * 6):
        o = px
        px *= float(np.exp(rng.normal(0.0005, 0.012)))
        if i not in drop:
            rows.append({"ts": t0 + i * 14_400, "open": o, "high": max(o, px) * 1.002, "low": min(o, px) * 0.998, "close": px, "volume": 1.0})
    return rows, t0


def test_daily_bars_need_the_first_and_last_bar_of_the_day_and_leave_today_out():
    from argus.live.strategy import daily_bars

    rows, t0 = four_hour_rows(days=4, drop={6, 17})          # day 2 lacks its 00:00 bar, day 3 its 20:00 bar
    days = daily_bars(rows, "2027-01-04")
    assert [d["day"] for d in days] == ["2027-01-01"]
    d = days[0]
    assert d["open"] == rows[0]["open"] and d["close"] == rows[5]["close"] and d["volume"] == 6.0
    assert d["high"] == max(r["high"] for r in rows[:6])
    assert [x["day"] for x in daily_bars(rows[:6] + rows[16:], "2027-01-05")] == ["2027-01-01", "2027-01-04"]


def test_combo_rule_reports_its_votes_and_acts_only_on_yesterdays_score():
    from argus.live.strategy import ComboHold

    rows, t0 = four_hour_rows()
    s = ComboHold()
    now = (t0 + 260 * 86_400 + 3600) * 1000                  # an hour into the day after the last bar
    s.update("KRW-BTC", rows[:6 * 150], now)
    assert "KRW-BTC" not in s.signal                         # 150 days: the score has no value yet
    s.update("KRW-BTC", rows, now)
    g = s.signal["KRW-BTC"]
    assert g["day"] == "2027-09-17" and -1 <= g["score"] <= 1 and g["on"] == (g["score"] > 0)
    assert [x["key"] for x in g["groups"]] == list(combo.GROUPS) and sum(len(x["items"]) for x in g["groups"]) == 14
    book = ([[101.0, 1.0]], [[100.9, 1.0]])
    ok, why, _ = s.entry("KRW-BTC", *book, now, 0.0005)
    assert ok == g["on"] and (not ok or "결합 점수" in why)
    out, why = s.exit("KRW-BTC", *book, now, {})
    assert out == (not g["on"])
    late = now + 2 * 86_400_000                              # two days on, the same signal is stale: nothing happens
    assert s.entry("KRW-BTC", *book, late, 0.0005)[0] is False and s.exit("KRW-BTC", *book, late, {})[0] is False
    assert s.entry("KRW-XRP", *book, now, 0.0005)[0] is False and s.describe()["combo"] is True


def test_readings_describe_the_same_day_the_votes_judge():
    rng = np.random.default_rng(7)
    n = 320
    c = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.02, n)))
    o = np.concatenate([[c[0]], c[:-1]])
    h, l = np.maximum(o, c) * 1.01, np.minimum(o, c) * 0.99
    v = rng.uniform(1, 2, n)
    vs = combo.votes(o, h, l, c, v, chart=[])
    for i in (-1, -40, -90):
        r = combo.readings(o, h, l, c, v, i)
        assert set(r) == set(combo.NAME_KO) - {"chart", "candle"} and all(isinstance(x, str) and x for x in r.values())
        assert (float(r["rsi"]) > 50) == (vs["rsi"][i] > 0)
        assert r["sma20"].startswith("평균 대비 +") == (vs["sma20"][i] > 0)
        assert {"구름 위": 1, "구름 아래": -1, "구름 안": 0}[r["ichimoku"]] == vs["ichimoku"][i]
        assert (r["supertrend"] == "상승") == (vs["supertrend"][i] > 0)
        assert (r["obv"] == "평균 위") == (vs["obv"][i] > 0)
    e = combo.explain(vs)
    assert all(it["rule"] == combo.RULE_KO[it["key"]] for g in e["groups"] for it in g["items"])
    assert set(combo.RULE_KO) == set(combo.NAME_KO)
