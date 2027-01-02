"""EXP-041: the weekly keep-the-stayers carry book, on made-up prices and funding. 2024-01-01 is a Monday."""
import numpy as np
import pytest

from argus.experiments import exp030, exp039, exp041

CFG = {**exp041.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30,
       "segments": {"oos": ["2024-01-01", "2024-07-18"], "first": ["2024-01-01", "2024-04-09"], "second": ["2024-04-10", "2024-07-18"]}}
MON = 35      # 2024-02-05, the first Monday whose Sunday is thirty days after the first bar


def _panel(n_sym=60, n_days=200):
    """Flat prices; symbol j pays (j - 20) hundredths of a percent a day."""
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    c = np.full((n_days, n_sym), 100.0)
    f = np.tile(0.0001 * (np.arange(n_sym) - 20), (n_days, 1))
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n_sym)], "open": c.copy(), "close": c.copy(),
            "volume": np.full((n_days, n_sym), 5e6), "funding": f, "first": np.zeros(n_sym, dtype=int)}


def test_mondays_are_found_and_the_ranking_uses_the_week_that_ends_on_sunday():
    p = _panel()
    assert exp041.is_monday(p["days"][0]) and exp041.is_monday(p["days"][MON]) and not exp041.is_monday(p["days"][MON - 1])
    el, longs, shorts = exp041.legs(p, MON - 1, CFG)
    assert len(el) == 60 and sorted(longs) == [0, 1, 2, 3, 4, 5] and sorted(shorts) == [54, 55, 56, 57, 58, 59]
    p["funding"][MON, 30] = -1.0                          # Monday's own funding is not known at Monday's open
    assert 30 not in exp041.legs(p, MON - 1, CFG)[1]
    p["funding"][MON - 1, 31] = -1.0                      # Sunday's is
    assert 31 in exp041.legs(p, MON - 1, CFG)[1]


def test_eligibility_needs_age_volume_a_bar_and_a_full_week_of_funding():
    p = _panel()
    p["first"][0] = MON - 10                              # too young
    p["volume"][MON - 1, 1] = 5e5                         # too thin on Sunday
    p["close"][MON - 1, 2] = np.nan                       # no bar on Sunday
    p["funding"][MON - 4, 3] = np.nan                     # a missing funding file inside the week
    assert sorted(set(range(60)) - set(exp041.eligible(p, MON - 1, CFG))) == [0, 1, 2, 3]
    assert len(exp041.legs(_panel(n_sym=49), MON - 1, CFG)[1]) == 0


def test_only_joiners_and_leavers_pay_and_flat_prices_earn_the_funding_spread():
    p = _panel()
    r = exp041.simulate(p, CFG)
    assert not r["active"][MON - 1] and r["active"][MON]
    assert r["cost"][MON] == pytest.approx(0.0015)                                   # twelve positions of 1/12 of the equity each
    assert np.allclose(r["cost"][MON + 1:], 0.0) and np.allclose(r["price"], 0.0)   # the same names every week: nothing is traded again
    spread = 0.5 * 0.0001 * (20 - 2.5) + 0.5 * 0.0001 * (56.5 - 20)
    assert r["funding"][MON] == pytest.approx(spread, rel=1e-3) and r["net"][MON] == pytest.approx(spread - 0.0015, rel=1e-3)
    assert [w["joined"] for w in r["weeks"] if w["k"]][:3] == [12, 0, 0]
    assert exp041.simulate(p, CFG, cost=0.003)["cost"][MON] == pytest.approx(0.003)


def test_a_name_that_leaves_its_leg_is_closed_and_its_replacement_opened():
    p = _panel()
    p["funding"][MON + 3:, 0] = 0.01                      # the cheapest long becomes the dearest contract in the next week
    r = exp041.simulate(p, CFG)
    w = [x for x in r["weeks"] if x["k"]][1]
    assert (w["left"], w["joined"], w["held"]) == (2, 2, 12)   # symbol 0 leaves the longs and joins the shorts; 54 drops out; 6 joins
    assert r["cost"][MON + 7] == pytest.approx(0.0015 * 4 / 12, rel=0.05)


def test_prices_move_the_book_by_side_and_the_overnight_gap_counts():
    p = _panel()
    p["close"][MON + 1:, 0] = 101.0                       # a long gains one percent on Tuesday
    p["open"][MON + 2:, 0] = 101.0
    p["close"][MON + 2:, 59] = 102.0                      # a short loses two percent on Wednesday
    p["open"][MON + 3:, 59] = 102.0
    r = exp041.simulate(p, CFG, cost=0.0)
    assert r["price"][MON + 1] == pytest.approx(0.01 / 12, rel=1e-2) and r["price"][MON + 2] == pytest.approx(-0.02 / 12, rel=1e-2)
    gap = _panel()
    gap["open"][MON + 7, 0] = 110.0                       # Monday's open, before the name is judged again
    gap["close"][MON + 7:, 0] = 110.0
    gap["open"][MON + 8:, 0] = 110.0
    assert exp041.simulate(gap, CFG, cost=0.0)["price"][MON + 7] == pytest.approx(0.10 / 12, rel=3e-2)   # the book has grown by a week of funding


def test_under_fifty_names_the_book_is_closed_and_a_missing_bar_keeps_the_last_price():
    p = _panel()
    p["volume"][MON + 6, 20:] = 0.0                       # the next Sunday only twenty names trade enough
    r = exp041.simulate(p, CFG)
    assert r["active"][MON + 6] and not r["active"][MON + 7] and r["cost"][MON + 7] == pytest.approx(0.0015, rel=3e-2)
    q = _panel()
    q["close"][MON + 2, 0] = q["open"][MON + 2, 0] = np.nan
    assert np.allclose(exp041.simulate(q, CFG, cost=0.0)["price"], 0.0)


def test_evaluation_has_the_shape_the_registered_verdict_reads_and_the_config_is_the_registered_one():
    res = exp041.evaluate(_panel(), {**CFG, "min_active_days": 50, "bootstrap": {"block_days": 7, "n": 300, "seed": 1}})
    o = res["segments"]["oos"]
    assert o["weeks"] >= 20 and o["k_median"] == 6 and o["turnover"] < 0.1 and o["net"]["mean"] > 0 and "p" in o["net"]
    assert res["verdict"] in ("모의투자 후보", "근거 부족") and "주간 교체율" in exp041.render({**res, "generated_at": "x", "config": CFG, "data": {"symbols": 60}})
    c = exp041.CONFIG
    assert (c["funding_days"], c["groups"], c["min_symbols"], c["cost"], c["min_listed_days"], c["min_quote_volume"]) == (7, 10, 50, 0.0015, 180, 1_000_000.0)
    assert c["segments"] == exp039.CONFIG["segments"] and c["bootstrap"] == exp039.CONFIG["bootstrap"] and c["last_day"] < "2026"
