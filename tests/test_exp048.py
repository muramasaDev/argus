"""EXP-048: a pair enters as in EXP-046 and stays while its perpetual's funding of the last seven days is above zero."""
import numpy as np
import pytest

from argus.experiments import exp030, exp041, exp045, exp046, exp048

CFG = {**exp048.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30,
       "segments": {"oos": ["2024-01-01", "2024-07-18"], "first": ["2024-01-01", "2024-04-09"], "second": ["2024-04-10", "2024-07-18"]}}
MON = 35      # 2024-02-05, the first Monday whose Sunday is thirty days after the first bar
N = 60


def _side(rates, n_days=200):
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    n = rates.shape[-1]
    c = np.full((n_days, n), 100.0)
    f = np.tile(rates, (n_days, 1)) if rates.ndim == 1 else rates.copy()
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n)], "open": c.copy(), "close": c.copy(),
            "volume": np.full((n_days, n), 5e6), "funding": f, "funding_midnight": f / 3, "first": np.zeros(n, dtype=int)}


def _book(rates=None):
    rates = 0.0001 * (np.arange(N) - 20) if rates is None else rates
    return exp045.stack(_side(np.zeros(N)), _side(rates))


def test_the_config_is_the_rule_of_exp046_with_another_way_of_keeping():
    drop = ("id", "former", "trials")
    assert {k: v for k, v in exp048.CONFIG.items() if k not in drop} == {k: v for k, v in exp046.CONFIG.items() if k not in drop}
    assert exp048.CONFIG["former"] == "hold_positive" and exp048.CONFIG["trials"] == 47


def test_a_pair_enters_in_the_top_tenth_and_stays_while_its_funding_is_above_zero():
    rates = np.tile(0.0001 * (np.arange(N) - 20.0), (200, 1))
    rates[MON:, 59] = 0.00001                            # falls out of the top tenth but still pays: it stays
    rates[MON:, 58] = -0.0001                            # turns negative: it leaves at the next Monday
    rates[MON:, 30] = 0.01                               # jumps into the top tenth: it joins
    p = _book(rates)
    _, first, short = exp048.hold_positive(p, MON - 1, CFG)
    assert sorted(first) == list(range(54, 60)) and sorted(short) == [N + j for j in range(54, 60)]
    _, second, _ = exp048.hold_positive(p, MON + 6, CFG)
    assert 59 in second and 58 not in second and 30 in second
    assert sorted(second) == [30, 53, 54, 55, 56, 57, 59]      # the stayers, the newcomer, and 53, which the top six now reach


def test_a_pass_that_starts_over_begins_with_an_empty_book():
    rates = np.tile(0.0001 * (np.arange(N) - 20.0), (200, 1))
    rates[MON:, 59] = 0.00001
    p = _book(rates)
    exp048.hold_positive(p, MON - 1, CFG)
    assert 59 in exp048.hold_positive(p, MON + 6, CFG)[1]
    assert sorted(exp048.hold_positive(p, MON - 1, CFG)[1]) == list(range(54, 60))      # an earlier day: the book is rebuilt from nothing
    a, b = exp041.simulate(p, CFG), exp041.simulate(p, CFG)
    assert np.array_equal(a["net"], b["net"])                                            # two passes over the same panel agree


def test_a_pair_that_stops_being_eligible_or_has_no_monday_bar_leaves_and_a_thin_week_adds_nothing():
    p = _book()
    exp048.hold_positive(p, MON - 1, CFG)
    p["volume"][MON + 6, 59] = 1e5                       # the spot pair is too thin on the second Sunday
    p["close"][MON + 7, N + 58] = np.nan                 # the perpetual has no bar on the second Monday
    held = exp048.hold_positive(p, MON + 6, CFG)[1]
    assert 59 not in held and 58 not in held and 57 in held
    few = exp045.stack(_side(np.zeros(40)), _side(0.0001 * (np.arange(40) - 20)))
    assert len(exp048.hold_positive(few, MON - 1, CFG)[1]) == 0


def test_staying_pairs_are_not_charged_again_and_the_turnover_is_what_joined():
    rates = np.tile(0.0001 * (np.arange(N) - 20.0), (200, 1))
    p = _book(rates)                                     # nothing changes: the six pairs of the first week stay for good
    run = exp041.simulate(p, CFG)
    assert run["cost"][MON] == pytest.approx(0.0015, rel=1e-6)
    later = [w for w in run["weeks"] if w["day"] > "2024-02-05" and w["k"]]
    assert later and all(w["joined"] == 0 and w["left"] == 0 and w["k"] == 6 for w in later)
    assert 0 < run["cost"][MON + 7:MON + 60].max() < 0.0015 * 0.02      # only the weekly resize, by the funding the week has added to the equity


def test_the_squeeze_count_follows_the_book_that_is_held():
    rates = np.tile(0.0001 * (np.arange(N) - 20.0), (200, 1))
    rates[MON:, 59] = 0.00001                            # out of the top tenth from the second week, but still held here
    p = _book(rates)
    p["close"][MON + 9, N + 59] *= 1.8
    assert [(x["day"], x["symbol"]) for x in exp046.squeezes(p, CFG)] == [("2024-02-14", "S59USDT")]
    assert exp046.squeezes(p, {**CFG, "former": "top_funding"}) == []      # the weekly top tenth of EXP-046 no longer holds it


def test_run_and_render_report_the_table(monkeypatch, tmp_path):
    p = _book()
    monkeypatch.setattr(exp046, "load", lambda data, cfg: p)
    res = exp048.run(tmp_path, CFG)
    assert res["experiment"] == "EXP-048" and res["data"]["first_active_day"] == "2024-02-05"
    text = exp048.render(res)
    assert "EXP-048" in text and "61절" in text and "| 전체 |" in text
