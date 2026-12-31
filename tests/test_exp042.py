"""EXP-042: the weekly carry book with every position traded back to equal weight, on made-up prices and funding."""
import numpy as np
import pytest

from argus.experiments import exp030, exp041, exp042

BASE = {**exp041.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30,
        "segments": {"oos": ["2024-01-01", "2024-07-18"], "first": ["2024-01-01", "2024-04-09"], "second": ["2024-04-10", "2024-07-18"]}}
CFG = {**BASE, "id": "EXP-042", "equal_weight": True}
MON = 35      # 2024-02-05, the first Monday whose Sunday is thirty days after the first bar


def _panel(n_sym=60, n_days=200):
    """Flat prices; symbol j pays (j - 20) hundredths of a percent a day."""
    days = exp030._days(BASE["first_day"], BASE["last_day"])[:n_days]
    c = np.full((n_days, n_sym), 100.0)
    f = np.tile(0.0001 * (np.arange(n_sym) - 20), (n_days, 1))
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n_sym)], "open": c.copy(), "close": c.copy(),
            "volume": np.full((n_days, n_sym), 5e6), "funding": f, "first": np.zeros(n_sym, dtype=int)}


def _jump():
    """One long gains fifty percent in its first week and stays in its leg."""
    p = _panel()
    p["close"][MON + 2:, 0] = 150.0
    p["open"][MON + 3:, 0] = 150.0
    return p


def test_a_position_that_grew_is_traded_back_and_only_the_difference_pays():
    p = _jump()
    kept, reset = exp041.simulate(p, BASE, cost=0.0), exp041.simulate(p, CFG, cost=0.0)
    assert np.allclose(kept["net"][:MON + 7], reset["net"][:MON + 7])              # the same book until the second Monday
    assert kept["top_weight"][MON + 6] == pytest.approx(reset["top_weight"][MON + 6]) and kept["top_weight"][MON + 6] > 0.11
    assert reset["top_weight"][MON + 7] == pytest.approx(1 / 12, rel=5e-3)          # every position is a twelfth again (the day's funding moves the book a little)
    assert kept["top_weight"][MON + 7] > 0.11                                       # left alone it stays large
    paid = exp041.simulate(p, CFG)
    start = 1 + paid["net"][:MON + 7].sum()                                         # close enough for the size of the trades
    grown, size = (1 / 12) * 1.5, start * 0.5 / 6
    others = 11 * abs(size - 1 / 12)
    assert paid["cost"][MON + 7] == pytest.approx(0.0015 * (abs(size - grown) + others) / start, rel=0.05)
    assert exp041.simulate(p, BASE)["cost"][MON + 7] == 0.0


def test_flat_prices_keep_the_exposure_at_one_and_the_config_differs_in_one_key():
    p = _panel()
    a, b = exp041.simulate(p, BASE), exp041.simulate(p, CFG)
    spread = 0.5 * 0.0001 * (20 - 2.5) + 0.5 * 0.0001 * (56.5 - 20)
    assert b["funding"][-1] == pytest.approx(spread, rel=0.02)                      # traded back each week, the exposure stays at one
    assert a["funding"][-1] < 0.8 * spread                                          # left alone, the book outgrows its positions
    assert np.allclose(a["net"][:MON + 7], b["net"][:MON + 7])
    assert {k: v for k, v in exp042.CONFIG.items() if k not in ("id", "equal_weight")} == {k: v for k, v in exp041.CONFIG.items() if k != "id"}
    assert exp042.CONFIG["equal_weight"] is True and "equal_weight" not in exp041.CONFIG


def test_report_shows_the_largest_weight():
    res = exp041.evaluate(_jump(), {**CFG, "min_active_days": 50, "bootstrap": {"block_days": 7, "n": 200, "seed": 1}})
    assert res["segments"]["oos"]["top_weight_max"] < 0.13
    assert "포지션 최대 비중" in exp042.render({**res, "generated_at": "x", "config": CFG, "data": {"symbols": 60}})
