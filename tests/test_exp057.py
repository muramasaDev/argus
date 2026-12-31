"""EXP-057: the day's decision and the book arithmetic, by hand."""
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from argus.experiments import exp057 as e
from argus.live import tenx

CFG = {**e.CONFIG, "min_listed_days": 5}
T, M = 100, 25


def panel(spikes=()):
    v = np.tile(1e8 + 1e6 * (np.arange(T)[:, None] % 2), (1, M))
    for j in spikes:
        v[T - 2, j] = 1e9
    px = np.full((T, M), 100.0)
    return {"dates": [datetime(2025, 1, 1, tzinfo=UTC) + timedelta(days=i) for i in range(T)], "markets": [f"KRW-M{j:02d}" for j in range(M)],
            "open": px, "close": px.copy(), "volume": v}


def perp(p, score, funding=0.0):
    g = {k: np.full((T, M), 100.0) for k in ("open", "high", "low", "close")}
    g.update(quote=np.tile(1e6 + np.arange(M)[::-1].astype(float), (T, 1)), funding=np.full((T, M), funding), score=np.tile(np.asarray(score, float), (T, 1)))
    return {"days": [d.strftime("%Y-%m-%d") for d in p["dates"]], "markets": p["markets"], "first": np.zeros(M, dtype=int), **g}


def test_the_numbers_are_those_of_the_live_book():
    a, b = e.CONFIG, tenx.CONFIG
    assert all(a[k] == b[k] for k in ("universe", "min_listed_days", "max_positions", "slots", "leverages", "fee", "seed", "contract_forms"))
    assert a["segments"] == {"dev": ["2021-01-01", "2023-12-31"], "val": ["2024-01-01", "2025-12-31"]}


def test_decision_conditions_and_order():
    d = T - 1
    p = panel(spikes=range(5))                                          # M00-M04 are the top fifth of 25
    score = np.zeros(M)
    score[[0, 1, 5, 6, 7]] = [0.9, -0.1, 0.4, -0.8, -0.3]
    g = perp(p, score)
    g["funding"][d - 1, 7] = -0.001                                     # shorts would pay
    assert e.decide(p, g, d, True, CFG) == [(1, -1), (6, -1), (5, 1)]   # the jump short first, then |score|; the jump long and M07 are out
    assert e.decide(p, g, d, False, CFG) == [(0, 1), (6, -1), (5, 1), (7, -1), (1, -1)]
    g["funding"][d - 1, 6] = np.nan
    assert (6, -1) not in e.decide(p, g, d, True, CFG)                  # an unknown funding is not zero or more
    g["first"][5] = d - 4
    assert (5, 1) not in e.decide(p, g, d, True, CFG)                   # too young
    g["score"][d], g["quote"][d], g["funding"][d] = 0.9, 0.0, 0.0      # what day d itself brings is not read
    assert e.decide(p, g, d, True, CFG) == [(1, -1)]
    assert len(e.decide(p, perp(p, np.full(M, -0.5)), d, True, {**CFG, "universe": 7})) == 7


def _g(rows, funding=0.0):
    a = np.array(rows, dtype=float)[:, None, :]
    return {"markets": ["KRW-X"], **{k: a[:, :, i] for i, k in enumerate(("open", "high", "low", "close"))}, "funding": np.full(a.shape[:2], funding)}


def test_book_by_hand_at_ten_times():
    g = _g([(100, 101, 99, 101), (102, 103, 100, 102)], funding=0.001)
    b = e.book(g, {0: [(0, 1)], 1: []}, 0, 1, 10, 0.00055, CFG)
    open_fee, fund = 2000 * 0.00055, 2000 * 0.001
    out = 200 - fund + 20 * 2 - 20 * 102 * 0.00055
    assert b["final"] == pytest.approx(10_000 - 200 - open_fee + out)
    assert b["long_pnl"] == pytest.approx(b["final"] - 10_000) and b["short_pnl"] == 0 and b["opens"] == 1 and b["liquidations"] == 0
    assert b["returns"][0] == pytest.approx((-open_fee - fund + 20) / 10_000)


def test_a_touch_of_the_liquidation_price_costs_the_margin_and_the_day():
    g = _g([(100, 107.5, 100, 100), (100, 100, 100, 100)])              # 10x short: 100 x (1 + 0.1 - 0.025)
    b = e.book(g, {0: [(0, -1)], 1: []}, 0, 1, 10, 0.0, CFG)
    assert b["liquidations"] == 1 and b["final"] == pytest.approx(9_800) and b["short_pnl"] == pytest.approx(-200)
    assert e.book(g, {0: [(0, -1)], 1: []}, 0, 1, 1, 0.0, CFG)["liquidations"] == 0
    assert e.book(_g([(100, 107.4, 100, 100)]), {0: [(0, -1)]}, 0, 0, 10, 0.0, CFG)["liquidations"] == 0


def test_the_mark_price_decides_a_liquidation_where_there_is_one():
    g = {**_g([(100, 108, 100, 100), (100, 108, 100, 100)]), "days": ["2025-01-01", "2025-01-02"]}
    plan = {0: [(0, -1)], 1: [(0, -1)]}
    assert e.book(g, plan, 0, 1, 10, 0.0, CFG)["liquidations"] == 2
    m = e.with_mark(g, {0: {"2025-01-01": (100, 107, 100, 100, 0)}})    # the second day has no mark price: the traded high still counts
    b = e.book(m, plan, 0, 1, 10, 0.0, CFG)
    assert b["liquidations"] == 1 and b["opens"] == 1 and m["mark_seen"][:, 0].tolist() == [True, False]


def test_a_held_side_stays_and_a_contract_without_a_bar_is_closed_at_its_last_close():
    nan = np.nan
    g = _g([(100, 100, 100, 100), (110, 120, 110, 120), (nan, nan, nan, nan)])
    b = e.book(g, {0: [(0, 1)], 1: [(0, 1)], 2: []}, 0, 2, 1, 0.0, CFG)
    assert b["opens"] == 1 and b["final"] == pytest.approx(10_000 + 2 * 20)


def test_verdict_table():
    seg = lambda m, p, dm, d2: {"val": {"tested": {"mean": m, "p": p}, "double_fee": {"mean": d2}}, "dev": {"tested": {"mean": dm}}}
    assert e.verdict(seg(-1e-5, 0.01, 1, 1)) == "기각" and e.verdict(seg(1e-3, 0.01, 1e-3, 1e-4)) == "지지"
    assert {e.verdict(seg(1e-3, 0.2, 1e-3, 1e-4)), e.verdict(seg(1e-3, 0.01, -1e-3, 1e-4)), e.verdict(seg(1e-3, 0.01, 1e-3, -1e-4))} == {"근거 부족"}
