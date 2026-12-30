"""EXP-028: the basis series and the two regressions, on made-up prices."""
import math
from datetime import date, timedelta

import numpy as np

from argus.experiments import exp028


def _days(first: str, n: int) -> list[str]:
    a = date.fromisoformat(first)
    return [(a + timedelta(days=i)).isoformat() for i in range(n)]


def test_front_contract_is_the_nearest_one_with_two_weeks_left_and_the_basis_is_annualised():
    spot = {"2024-03-01": 100.0, "2024-03-20": 100.0}
    futs = {"2024-03-29": {"2024-03-01": 101.0, "2024-03-20": 100.5}, "2024-06-28": {"2024-03-01": 103.0, "2024-03-20": 102.0}}
    s = exp028.basis_series(spot, futs, 14, "2024-03-01", "2024-03-20")
    assert s["contract"][0] == "2024-03-29" and s["days_left"][0] == 28
    assert math.isclose(s["basis"][0], math.log(1.01) * 365 / 28)
    assert s["contract"][-1] == "2024-06-28" and s["days_left"][-1] == 100      # nine days left on the March contract
    assert math.isclose(s["basis"][-1], math.log(1.02) * 365 / 100)
    assert np.isnan(s["basis"][1:-1]).all()                                     # days without prices are not filled


def test_nothing_from_2026_enters_the_series():
    days = _days("2025-12-25", 14)
    spot = {d: 100.0 for d in days}
    futs = {"2026-03-27": {d: 102.0 for d in days}}
    s = exp028.basis_series(spot, futs, 14, days[0], days[-1])
    assert all(np.isnan(b) for d, b in zip(s["days"], s["basis"]) if d >= "2026-01-01")
    assert not np.isnan(s["basis"][0])
    assert exp028.contract("BTC", "2025-12-26") == "BTCUSDT_251226"
    assert all(e < "2026" for e in exp028.CONFIG["expiries"])


def _made_up(n: int, effect: float, seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    b = np.zeros(n)
    for i in range(1, n):
        b[i] = 0.97 * b[i - 1] + rng.normal(0, 0.02)
    r = rng.normal(0, 0.01, n)
    for i in range(1, n):
        r[i] += effect * b[i - 1]
    return {"days": _days("2022-02-01", n), "basis": b, "spot": 100.0 * np.exp(np.cumsum(r)), "days_left": np.full(n, 50.0), "contract": ["x"] * n}


def test_reverse_regression_finds_a_planted_negative_effect_and_none_where_there_is_none():
    lo, hi = "2022-02-01", "2025-12-31"
    hit = exp028.reverse_regression(_made_up(1400, -0.05), 30, lo, hi)
    assert hit["coef"] < 0 and hit["p"] < 0.01 and hit["n"] == 1400 - 30
    flat = exp028.reverse_regression(_made_up(1400, 0.0), 30, lo, hi)
    assert flat["p"] > 0.05
    assert exp028.long_regression(_made_up(1400, -0.05), 30, lo, hi)["beta"] < 0


def test_a_gap_in_the_basis_drops_every_window_that_touches_it():
    s = _made_up(400, 0.0)
    whole = exp028.reverse_regression(s, 30, "2022-02-01", "2023-12-31")["n"]
    s["basis"][200] = np.nan
    assert exp028.reverse_regression(s, 30, "2022-02-01", "2023-12-31")["n"] == whole - 30


def test_verdict_follows_the_registered_order():
    def cell(n, coef, holm, first, second):
        return {"reverse": {"oos": {"n": n, "coef": coef}, "first": {"coef": first}, "second": {"coef": second}}, "holm_p": holm}
    assert exp028.verdict(cell(400, -1.0, 0.001, -1.0, -1.0)) == "데이터 부족"
    assert exp028.verdict(cell(900, -1.0, 0.01, -1.0, -1.0)) == "지지"
    assert exp028.verdict(cell(900, -1.0, 0.01, -1.0, +1.0)) == "근거 부족"       # one half disagrees
    assert exp028.verdict(cell(900, -1.0, 0.20, -1.0, -1.0)) == "근거 부족"
    assert exp028.verdict(cell(900, +1.0, 0.01, +1.0, +1.0)) == "반대"
