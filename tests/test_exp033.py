"""EXP-033: the maximum-daily-return ranking on the EXP-030 engine, on made-up prices."""
import numpy as np

from argus.experiments import exp030, exp033

CFG = {**exp033.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30}


def _panel(n_sym=60, n_days=200, spike_day=95):
    """Flat prices; symbol j jumps by j tenths of a percent on the spike day and gives it back the next day."""
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    c = np.full((n_days, n_sym), 100.0)
    c[spike_day] = 100.0 * (1 + 0.001 * np.arange(n_sym))
    o = np.vstack([np.full(n_sym, 100.0), c[:-1]])
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n_sym)], "open": o, "close": c,
            "volume": np.full((n_days, n_sym), 5e6), "funding": np.zeros((n_days, n_sym)), "first": np.zeros(n_sym, dtype=int)}


def test_signal_is_the_largest_single_day_not_the_whole_period_return():
    p = _panel()
    m = exp033.max_return(p, 110, np.arange(60), CFG)
    assert np.allclose(m, 0.001 * np.arange(60))          # the jump, though every price is back at 100
    assert np.allclose(exp033.max_return(p, 130, np.arange(60), CFG), 0.0)   # the jump has left the thirty days


def test_ranking_takes_the_top_and_bottom_tenth_and_needs_fifty():
    p = _panel()
    longs, shorts = exp033.form(p, 110, CFG)
    assert sorted(longs) == [54, 55, 56, 57, 58, 59] and sorted(shorts) == [0, 1, 2, 3, 4, 5]
    assert exp033.form(_panel(n_sym=49), 110, CFG) is None
    p["first"][59] = 100                                  # listed ten days before: too young under the experiment's own 180 days
    assert 59 not in exp030.eligible(p, 110, exp033.CONFIG)


def test_engine_uses_this_ranking_for_this_config_and_momentum_for_exp030():
    assert exp030.FORMERS["max"] is exp033.form and exp030.FORMERS["momentum"] is exp030.form
    assert "signal" not in exp030.CONFIG and exp033.CONFIG["signal"] == "max"
    p = _panel()
    r = exp030.simulate(p, CFG, cost=0.0)
    assert r["active"].any() and np.allclose((r["long"] + r["short"])[105:], 0.0)   # flat prices once the jump is a week behind
    assert abs((r["long"] + r["short"])[95]) > 0          # tranches open on the jump day hold different names


def test_reverse_trade_flips_price_and_funding_and_still_pays_the_cost():
    p = _panel()
    p["funding"][:] = 0.0002
    p["close"][120:, 55:] *= 1.5                          # the high-MAX names gain after they are bought, by more than the costs
    p["open"][121:, 55:] *= 1.5
    fwd = exp030.simulate(p, CFG)
    rev = exp033.reverse(p, CFG)
    s = exp030._slice(p["days"], CFG["segments"]["oos"])
    net = -(fwd["long"] + fwd["short"] + fwd["funding"]) - fwd["cost"]
    assert np.isclose(rev["oos"]["mean"], net[s].mean())
    assert fwd["net"][s].sum() > 0 > net[s].sum() and fwd["cost"][s].sum() > 0


def test_config_is_the_registered_one_and_reads_nothing_from_2026():
    c = exp033.CONFIG
    assert (c["lookback"], c["hold"], c["groups"], c["min_symbols"], c["min_listed_days"], c["cost"]) == (30, 7, 10, 50, 180, 0.0015)
    assert c["segments"]["oos"] == ["2020-07-01", "2025-12-31"] and c["last_day"] < "2026"
    assert all(z < "2026" for _, z in c["segments"].values())
