"""EXP-059: sides, costs, funding, liquidation and the pool are checked on numbers worked out by hand."""
from datetime import date, timedelta

import numpy as np
import pytest

from argus.experiments import exp015
from argus.experiments import exp059 as x

T0 = (date(2024, 3, 1) - x.EPOCH).days * 24


def _bars(rows):
    a = np.array(rows, dtype=float)
    return {"open": a[:, 0], "high": a[:, 1], "low": a[:, 2], "close": a[:, 3], "slot": np.arange(T0, T0 + len(a))}


NONE = (np.array([], dtype=np.int64), np.array([]))


def test_a_short_is_the_mirror_of_a_long():
    b = _bars([(100, 101, 99, 100), (100, 102, 97, 98), (98, 99, 89, 90)])
    t = exp015.simulate(x.facing(b, "short"), 1, -90.0, -105.0, 48)
    assert t["reason"] == "target" and t["exit_px"] == -90.0 and t["exit_bar"] == 2
    t = exp015.simulate(x.facing(b, "short"), 1, -80.0, -101.5, 48)
    assert t["reason"] == "stop" and t["exit_px"] == -101.5 and t["exit_bar"] == 1


def test_net_takes_costs_on_both_legs_and_a_short_receives_positive_funding():
    cost = 0.00055 + 0.0003
    assert x.net("short", 100, 90, 0.001, 0.0003) == pytest.approx(0.10 - cost * 1.9 + 0.001)
    assert x.net("long", 100, 90, 0.001, 0.0003) == pytest.approx(-0.10 - cost * 1.9 - 0.001)


def test_funding_counts_settlements_after_entry_up_to_the_exit_bar():
    f = (np.array([8, 16, 24]), np.array([0.1, 0.2, 0.4]))
    assert x.funded(f, 8, 24) == pytest.approx(0.6)
    assert x.funded(f, 8, 8) == 0.0
    assert x.funded(f, 7, 23) == pytest.approx(0.3)


def test_liquidation_needs_a_stop_further_away_than_the_liquidation_price():
    b = _bars([(100, 100, 100, 100), (100, 112, 99, 111), (111, 116, 80, 85)])
    fb = x.facing(b, "short")
    t = exp015.simulate(fb, 1, -82.0, -120.0, 48)                     # rises 16%, then the target
    assert t["reason"] == "target"
    assert x.liquidated(fb, 1, t, -120.0, 0.025) == {1: False, 3: False, 5: False, 10: True, 20: True}
    t = exp015.simulate(fb, 1, -82.0, -105.0, 48)                     # the 5% stop sits inside 10x (7.5%) but not 20x (2.5%)
    assert t["reason"] == "stop" and x.liquidated(fb, 1, t, -105.0, 0.025) == {1: False, 3: False, 5: False, 10: False, 20: True}


def test_an_exit_at_the_open_ignores_the_rest_of_that_bar():
    b = _bars([(100, 100, 100, 100), (100, 101, 99, 100), (100, 190, 99, 100)])
    fb = x.facing(b, "short")
    t = exp015.simulate(fb, 1, -50.0, -200.0, 1)
    assert t["reason"] == "time" and not any(x.liquidated(fb, 1, t, -200.0, 0.025).values())


def test_trades_enter_on_the_next_bar_of_a_pool_day_and_do_not_overlap():
    b = _bars([(100, 100.5, 99.5, 100)] * 60)
    sig = lambda k: {"cell": "D", "bar": k, "target": 95.0, "stop": 103.0, "name": "double_top"}  # noqa: E731
    sigs = {"short": [sig(2), sig(5), sig(59)], "long": []}
    rows, drop = x.trades("AUSDT", b, sigs, lambda d: True, NONE, np.random.default_rng(1))
    assert len(rows) == 1 and rows[0]["reason"] == "time" and rows[0]["bars"] == 48 and rows[0]["day"] == date(2024, 3, 1)
    assert rows[0]["net"] == pytest.approx(-2 * 0.00085) and rows[0]["net2"] == pytest.approx(-2 * 0.00115)
    assert drop["position_open"] == 1 and drop["no_next_bar"] == 1
    _, drop = x.trades("AUSDT", b, sigs, lambda d: False, NONE, np.random.default_rng(1))
    assert drop["not_in_pool"] == 2


def test_the_pool_takes_the_largest_and_uses_nothing_from_the_day_itself():
    n, m = 100, 40
    first = date(2024, 1, 1)
    vol = np.tile(np.arange(1, m + 1) * 1e6, (n, 1))
    p = {"days": [(first + timedelta(days=i)).isoformat() for i in range(n)], "symbols": [f"S{j:02d}USDT" for j in range(m)],
         "close": np.ones((n, m)), "volume": vol, "first": np.zeros(m, dtype=int)}
    day = first + timedelta(days=80)
    got = x.top_by_day(p)
    assert got[day] == {f"S{j:02d}USDT" for j in range(10, 40)} and got[first] == set()
    vol[80, 0] = 1e12                                                 # a jump on the day itself changes only the days after it
    got = x.top_by_day(p)
    assert "S00USDT" not in got[day] and "S00USDT" in got[day + timedelta(days=1)]


def test_months_start_one_before_the_first_pool_day_and_2026_is_refused(tmp_path):
    need = x.months_needed({date(2024, 1, 5): {"A"}, date(2024, 3, 2): {"A", "B"}})
    assert need == {"A": ["2023-12", "2024-01", "2024-02", "2024-03"], "B": ["2024-02", "2024-03"]}
    with pytest.raises(ValueError):
        x.fetch(tmp_path, {"A": ["2026-01"]})
