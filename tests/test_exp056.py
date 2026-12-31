"""EXP-056: which bars are precursors, what is measured after them, and the registered thresholds."""
import numpy as np
import pytest

from argus.experiments import exp056 as e

T0 = e._ms("2025-03-10")
CFG = {**e.CONFIG, "lookback_bars": 4, "quiet_bars": 6, "bootstrap_n": 200}


def grid(rows):
    """rows: (open, close, value) or None for a slot without a bar."""
    col = lambda i: np.array([np.nan if r is None else float(r[i]) for r in rows])
    return {"t0": T0, "open": col(0), "close": col(1), "value": col(2)}


def test_config_is_the_registered_one():
    c = e.CONFIG
    assert c["min_value_ratio"] == 2.4 and c["surge_return"] == 0.05 and c["lookback_bars"] == 23 and c["quiet_bars"] == 96 and c["ahead_bars"] == 4
    assert c["segments"] == {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]} and c["cutoff"] == "2026-01-01"
    assert c["min_days"] == 300 and c["seed"] == 20261231 and c["bootstrap_n"] == 5000 and c["block_days"] == 7


def test_a_precursor_needs_the_lift_a_rise_and_no_surge_before_or_in_it():
    flat = (100, 100, 10)
    rows = [flat] * 4 + [(100, 101, 24),        # 4: value 2.4 times the mean of the four before, and up: a precursor
                         (100, 101, 23),        # 5: lift 23 / 13.5: not enough
                         (100, 99, 500),        # 6: a big lift but down
                         (100, 106, 5000),      # 7: a surge bar is neither
                         (100, 101, 90000)]     # 8: a lift and a rise, but a surge within the quiet stretch
    f = e.classify(grid(rows), CFG)
    assert list(np.flatnonzero(f["pre"])) == [4]
    assert list(np.flatnonzero(f["base"])) == [5, 6]                    # slots 0-3 have no full lookback
    assert f["ratio"][4] == pytest.approx(2.4) and f["surge_next"][6] and not f["surge_next"][4]


def test_what_follows_is_measured_from_the_next_open_and_missing_bars_are_not_filled():
    flat = (100, 100, 10)
    rows = [flat] * 4 + [(100, 101, 30), (102, 103, 10), None, (104, 105, 10), None, None, flat]
    f = e.classify(grid(rows), CFG)
    assert f["pre"][4] and f["next"][4]
    assert f["n1"][4] == pytest.approx(103 / 102 - 1)
    assert f["n4"][4] == pytest.approx(105 / 102 - 1)                   # bars 5..8: the last one traded is bar 7
    assert not f["next"][5] and np.isnan(f["n4"][5])                    # nothing traded in the slot after bar 5
    assert f["ratio"][7] == pytest.approx(10 / ((10 + 30 + 10 + 0) / 4))            # an empty slot counts as no traded value


def test_tally_keeps_eligible_days_and_counts_bars_without_a_next_one():
    flat = (100, 100, 10)
    day = [flat] * 96
    day[10] = (100, 101, 40)
    rows = day + day
    rows[-1] = (100, 101, 40)                                           # the last slot: a precursor with nothing after it
    d0 = T0 // e.DAY_MS
    both = e.tally(grid(rows), {d0, d0 + 1}, CFG)
    assert list(both["pre"]["day"]) == [d0, d0 + 1] and both["no_next"]["pre"] == 1
    only = e.tally(grid(rows), {d0 + 1}, CFG)
    assert list(only["pre"]["day"]) == [d0 + 1] and set(only["base"]["day"]) == {d0 + 1}
    assert e.tally(grid(rows), set(), CFG)["pre"]["day"].size == 0


def test_summary_is_the_mean_of_daily_differences_and_the_surge_ratio():
    days = {}
    for d in range(400):
        days[d] = {"pre": [2, 0.02, 0.04, 1], "base": [10, 0.0, 0.10, 1]}           # pre: n4 mean 2%, base 1%; surge 50% against 10%
    days[400] = {"pre": [0, 0.0, 0.0, 0], "base": [5, 0.0, 0.0, 0]}                 # no precursor that day: left out of the difference
    s = e.summarise(days, 0, 500, CFG)
    assert s["days"] == 400 and s["pre_bars"] == 800 and s["base_bars"] == 4005
    assert s["d4"]["mean"] == pytest.approx(0.01) and s["d1"]["mean"] == pytest.approx(0.01)
    assert s["surge_rate_pre"] == pytest.approx(0.5) and s["surge_ratio"] == pytest.approx(0.5 / (400 / 4005))
    assert e.summarise(days, 0, 100, CFG)["days"] == 100 and e.summarise({}, 0, 10, CFG)["days"] == 0


def test_verdict_needs_enough_days_a_small_holm_p_and_the_same_sign_in_development():
    val = {"days": 400, "d4": {"mean": -0.002, "p": 0.001, "p_holm": 0.002}}
    assert e.verdict(val, {"d4": {"mean": -0.001}}) == "패턴 지지"
    assert e.verdict(val, {"d4": {"mean": 0.001}}) == "근거 부족"
    assert e.verdict({**val, "d4": {**val["d4"], "p_holm": 0.2}}, {"d4": {"mean": -0.001}}) == "근거 부족"
    assert e.verdict({**val, "days": 299}, {"d4": {"mean": -0.001}}) == "데이터 부족"


def test_merging_markets_adds_counts_per_day():
    a = {"pre": {"day": np.array([5, 5, 6]), "n1": np.array([0.01, 0.03, 0.0]), "n4": np.array([0.02, 0.02, 0.0]), "surge": np.array([True, False, False])},
         "base": {"day": np.array([5]), "n1": np.array([0.0]), "n4": np.array([0.01]), "surge": np.array([False])}}
    b = {"pre": {"day": np.array([5]), "n1": np.array([0.02]), "n4": np.array([0.05]), "surge": np.array([True])},
         "base": {"day": np.array([], dtype=int), "n1": np.array([]), "n4": np.array([]), "surge": np.array([], dtype=bool)}}
    days = e.by_day([a, b])
    assert days[5]["pre"] == pytest.approx([3, 0.06, 0.09, 2]) and days[5]["base"] == pytest.approx([1, 0.0, 0.01, 0]) and days[6]["pre"][0] == 1
