"""EXP-039: the funding ranking on the EXP-030 engine, on made-up prices and funding."""
import numpy as np

from argus.experiments import exp030, exp033, exp039

CFG = {**exp039.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30}


def _panel(n_sym=60, n_days=200):
    """Flat prices; symbol j pays j hundredths of a percent a day, less a constant, so the low numbers are paid to hold."""
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    c = np.full((n_days, n_sym), 100.0)
    f = np.tile(0.0001 * (np.arange(n_sym) - 20), (n_days, 1))
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n_sym)], "open": c.copy(), "close": c,
            "volume": np.full((n_days, n_sym), 5e6), "funding": f, "first": np.zeros(n_sym, dtype=int)}


def test_signal_is_the_funding_of_the_last_seven_days_including_the_formation_day():
    p = _panel()
    p["funding"][110, 3] = 0.01                           # the formation day counts
    p["funding"][103, 4] = 0.01                           # eight days back does not
    s = exp039.funding_sum(p, 110, np.arange(60), CFG)
    assert np.isclose(s[5], 7 * 0.0001 * (5 - 20)) and np.isclose(s[3], 6 * 0.0001 * (3 - 20) + 0.01) and np.isclose(s[4], 7 * 0.0001 * (4 - 20))


def test_longs_are_the_lowest_funding_and_shorts_the_highest_and_fifty_are_needed():
    p = _panel()
    longs, shorts = exp039.form(p, 110, CFG)
    assert sorted(longs) == [0, 1, 2, 3, 4, 5] and sorted(shorts) == [54, 55, 56, 57, 58, 59]
    assert exp039.form(_panel(n_sym=49), 110, CFG) is None
    p["funding"][106, :11] = np.nan                       # a missing file inside the week: those names cannot be ranked
    assert exp039.form(p, 110, CFG) is None               # 49 left
    p["funding"][106, 10] = 0.0
    longs, _ = exp039.form(p, 110, CFG)
    assert sorted(longs) == [10, 11, 12, 13, 14]          # fifty names, five a tenth


def test_engine_uses_this_ranking_and_the_trade_collects_the_funding_spread():
    assert exp030.FORMERS["carry"] is exp039.form and exp030.FORMERS["max"] is exp033.form and exp030.FORMERS["momentum"] is exp030.form
    p = _panel()
    r = exp030.simulate(p, CFG, cost=0.0)
    assert r["active"].any() and np.allclose(r["long"] + r["short"], 0.0)            # flat prices
    day = 150                                                                         # seven tranches fully on
    longs, shorts = 0.0001 * (np.arange(6) - 20), 0.0001 * (np.arange(54, 60) - 20)
    assert np.isclose(r["funding"][day], 0.5 * (-longs.mean()) + 0.5 * shorts.mean())  # a long receives negative funding, a short receives positive
    assert r["funding"][day] > 0 and np.isclose(r["net"][day], r["funding"][day])


def test_reverse_trade_flips_price_and_funding_and_still_pays_the_cost():
    p = _panel()
    fwd = exp030.simulate(p, CFG)
    rev = exp039.reverse(p, CFG)["oos"]
    sl = exp030._slice(p["days"], CFG["segments"]["oos"])
    assert np.isclose(rev["mean"], (-(fwd["long"] + fwd["short"] + fwd["funding"]) - fwd["cost"])[sl].mean()) and rev["mean"] < 0


def test_config_is_the_registered_one_and_reads_nothing_from_2026():
    c = exp039.CONFIG
    assert (c["funding_days"], c["hold"], c["groups"], c["min_symbols"], c["cost"], c["min_listed_days"]) == (7, 7, 10, 50, 0.0015, 180)
    assert c["segments"]["oos"] == ["2020-07-01", "2025-12-31"] and c["last_day"] < "2026" and c["bootstrap"]["seed"] == 20261231
    assert {k: v for k, v in c.items() if k not in ("id", "signal", "funding_days")} == {k: v for k, v in exp033.CONFIG.items() if k not in ("id", "signal")}
