"""The deflated Sharpe ratio: the expected maximum of many zero-skill trials and the probability of clearing it."""
import math

import numpy as np

from argus import stats


def test_expected_maximum_grows_with_the_number_of_trials_and_matches_simulation():
    assert stats.expected_max_sharpe(0.1, 1) == 0.0 and stats.expected_max_sharpe(0.0, 50) == 0.0
    few, many = stats.expected_max_sharpe(0.1, 10), stats.expected_max_sharpe(0.1, 100)
    assert 0 < few < many
    rng = np.random.default_rng(7)
    simulated = rng.normal(0, 0.1, size=(20000, 30)).max(axis=1).mean()      # the best of thirty draws, averaged
    assert abs(stats.expected_max_sharpe(0.1, 30) - simulated) < 0.006   # the closed form is an approximation, about 1.5% high here


def test_one_trial_is_the_plain_probability_that_the_sharpe_ratio_is_positive():
    rng = np.random.default_rng(3)
    r = rng.normal(0.001, 0.01, 1000)
    one = stats.deflated_sharpe(r, 1, 0.05)
    sr = r.mean() / r.std(ddof=1)
    assert one["threshold"] == 0.0 and abs(one["sharpe"] - sr) < 1e-12
    assert 0.99 < one["deflated"] <= 1.0 and one["periods"] == 1000


def test_more_trials_and_a_shorter_record_both_lower_the_probability():
    rng = np.random.default_rng(5)
    r = rng.normal(0.0008, 0.01, 1500)
    d1, d30, d300 = (stats.deflated_sharpe(r, n, 0.03)["deflated"] for n in (1, 30, 300))
    assert d1 > d30 > d300
    assert stats.deflated_sharpe(r[:300], 30, 0.03)["deflated"] < d30
    assert d300 < 0.95                                                       # a daily Sharpe of 0.08 does not clear 300 tries


def test_fat_tails_and_negative_skew_lower_it_and_a_flat_series_has_none():
    rng = np.random.default_rng(9)
    calm = rng.normal(0.001, 0.01, 2000)
    crash = calm.copy()
    crash[::200] -= 0.12                                                     # rare large losses
    crash += calm.mean() - crash.mean()                                      # same mean
    a, b = stats.deflated_sharpe(calm, 30, 0.03), stats.deflated_sharpe(crash, 30, 0.03)
    assert b["skew"] < -1 and b["kurtosis"] > a["kurtosis"] and b["deflated"] < a["deflated"]
    assert stats.deflated_sharpe(np.zeros(100), 30, 0.03) is None and stats.deflated_sharpe(np.array([0.01, 0.02]), 30, 0.03) is None
    assert math.isclose(stats.EULER_MASCHERONI, 0.5772156649)
