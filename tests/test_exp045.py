"""EXP-045: two venues stacked into one panel, pairs chosen by the funding difference, and a book whose price cancels."""
import numpy as np
import pytest

from argus.experiments import exp030, exp041, exp042, exp044, exp045

CFG = {**exp045.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30,
       "segments": {"oos": ["2024-01-01", "2024-07-18"], "first": ["2024-01-01", "2024-04-09"], "second": ["2024-04-10", "2024-07-18"]}}
MON = 35      # 2024-02-05, the first Monday whose Sunday is thirty days after the first bar
N = 60


def _venue(rates, n_days=200, names=None, seed=None):
    """One venue: every contract follows the same random walk when `seed` is given, else flat; `rates` is funding a day."""
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    n = len(rates)
    if seed is None:
        c = np.full((n_days, n), 100.0)
    else:
        rng = np.random.default_rng(seed)
        c = 100.0 * np.cumprod(1 + rng.normal(0, 0.05, (n_days, n)), axis=0)
    o = np.vstack([c[:1], c[:-1]])                       # a day opens where the last one closed
    f = np.tile(np.asarray(rates, dtype=float), (n_days, 1))
    return {"days": days, "symbols": names or [f"S{j:02d}USDT" for j in range(n)], "open": o, "close": c,
            "volume": np.full((n_days, n), 5e6), "funding": f, "funding_midnight": f / 3, "first": np.zeros(n, dtype=int)}


def _pair(spreads=None, seed=None):
    """Venue a pays nothing; venue b pays (j - 20) hundredths of a percent a day. Both venues share one price path."""
    spreads = 0.0001 * (np.arange(N) - 20) if spreads is None else spreads
    return exp045.stack(_venue(np.zeros(N), seed=seed), _venue(spreads, seed=seed))


def test_the_config_is_the_bybit_carry_rule_with_another_ranking():
    drop = ("id", "former", "trials")
    same = {k: v for k, v in exp045.CONFIG.items() if k not in drop}
    assert same == {k: v for k, v in exp044.CONFIG.items() if k not in (*drop, "fetch_first", "fetch_last", "latest_launch")}
    assert exp045.CONFIG["former"] == "venue_spread" and exp045.CONFIG["trials"] == 44 and exp045.CONFIG["cost"] == 0.0015
    assert exp045.CONFIG["equal_weight"] is True and exp045.CONFIG["midnight_to_holder"] is True


def test_stack_keeps_the_names_both_venues_list_and_refuses_different_calendars():
    a = _venue(np.zeros(3), names=["AUSDT", "BUSDT", "CUSDT"])
    b = _venue(np.full(3, 0.001), names=["BUSDT", "CUSDT", "DUSDT"])
    p = exp045.stack(a, b)
    assert p["symbols"] == ["BUSDT", "CUSDT"] and p["n"] == 2 and p["close"].shape == (200, 4)
    assert np.all(p["funding"][:, :2] == 0) and np.all(p["funding"][:, 2:] == 0.001) and len(p["first"]) == 4
    with pytest.raises(ValueError):
        exp045.stack(a, {**b, "days": b["days"][1:]})


def test_the_largest_difference_is_short_on_the_second_venue_and_long_on_the_first():
    p = _pair()
    el, longs, shorts = exp045.pairs(p, MON - 1, CFG)
    assert len(el) == N and len(longs) == len(shorts) == 12
    assert sorted(longs[:6]) == list(range(54, 60)) and sorted(shorts[:6]) == [N + j for j in range(54, 60)]     # b pays most: short b, long a
    assert sorted(longs[6:]) == [N + j for j in range(6)] and sorted(shorts[6:]) == list(range(6))                # b pays least: long b, short a
    assert set(longs % N) == set(shorts % N)                                                                       # every pair has both of its legs


def test_a_pair_needs_both_venues_to_pass_and_both_to_trade_on_monday():
    p = _pair()
    p["volume"][MON - 1, 59] = 1e5                       # too thin on venue a on the Sunday: the pair is not ranked
    p["close"][MON, N + 58] = np.nan                     # no bar on venue b on the Monday: the pair is ranked but not held
    el, longs, shorts = exp045.pairs(p, MON - 1, CFG)
    assert 59 not in el and 58 in el and len(el) == N - 1
    held = set(longs % N) | set(shorts % N)
    assert 59 not in held and 58 not in held and len(longs) == len(shorts) == 9         # k = 59 // 10 = 5 a side, one of the high five dropped


def test_fewer_than_the_minimum_of_pairs_opens_nothing():
    p = exp045.stack(_venue(np.zeros(40)), _venue(0.0001 * np.arange(40)))
    el, longs, shorts = exp045.pairs(p, MON - 1, CFG)
    assert len(el) == 40 and len(longs) == 0 and len(shorts) == 0
    assert not exp041.simulate(p, CFG)["active"].any()


def test_the_price_cancels_and_what_is_left_is_the_funding_difference_minus_four_fills():
    p = _pair(seed=7)                                    # five percent a day of noise, the same on both venues
    free = exp041.simulate(p, CFG, cost=0.0)
    paid = exp041.simulate(p, CFG)
    week = slice(MON + 1, MON + 7)                       # Tuesday to Sunday of the first week: no trading
    assert free["active"][MON] and not free["active"][:MON].any()
    assert np.allclose(free["price"][week], 0, atol=1e-12)
    # a quarter of the equity in each of four groups of legs; b's legs earn or pay their own rate, a's nothing
    high, low = 0.0001 * (np.arange(54, 60) - 20), 0.0001 * (np.arange(6) - 20)
    expect = 0.25 * high.mean() - 0.25 * low.mean()
    flat = exp041.simulate(_pair(), CFG, cost=0.0)       # on flat prices no leg drifts, so the sizes are exact
    assert flat["funding"][MON + 1] == pytest.approx(expect, rel=1e-3)
    assert 0.8 * expect < free["funding"][MON + 1] < 1.2 * expect
    assert paid["cost"][MON] == pytest.approx(0.0015, rel=1e-6)          # the whole equity is traded once to open: four legs of a quarter
    assert paid["cost"][week].sum() == 0
    assert flat["top_weight"][MON + 1] == pytest.approx(1 / 24, rel=1e-2)     # 24 legs share the equity


def test_one_venue_moving_alone_shows_in_the_price_and_the_books_of_the_older_rules_are_untouched():
    p = _pair()
    p["close"][MON + 2:, N + 59] *= 1.5                  # venue b jumps and venue a does not: the short leg on b loses
    p["open"][MON + 3:, N + 59] *= 1.5
    run = exp041.simulate(p, CFG, cost=0.0)
    assert run["price"][MON + 2] == pytest.approx(-0.5 / 24, rel=2e-2)
    assert exp041.FORMERS["carry"] is exp041.legs and "former" not in exp041.CONFIG and "former" not in exp042.CONFIG


def test_run_reports_the_verdict_table_and_refuses_a_panel_with_2026(monkeypatch, tmp_path):
    p = _pair(seed=3)
    monkeypatch.setattr(exp045, "load", lambda data, cfg: p)
    res = exp045.run(tmp_path, CFG)
    assert res["experiment"] == "EXP-045" and res["data"]["pairs"] == N and res["data"]["first_active_day"] == "2024-02-05"
    assert set(res["segments"]) == {"oos", "first", "second"} and res["verdict"] in ("데이터 부족", "기각", "모의투자 후보", "근거 부족")
    text = exp045.render(res)
    assert "EXP-045" in text and "58절" in text and "| 전체 |" in text
    late = {**p, "days": p["days"][:-1] + ["2026-01-01"]}
    monkeypatch.setattr(exp045, "load", lambda data, cfg: late)
    with pytest.raises(ValueError):
        exp045.run(tmp_path, CFG)
