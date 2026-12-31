"""EXP-038: the lag of the signal, costs, funding, the leverage books and the verdict, on made-up prices."""
import io
import zipfile

import numpy as np
import pytest

from argus.data import binance
from argus.experiments import exp030, exp038

CFG = {**exp038.CONFIG, "symbols": ["AAAUSDT", "BBBUSDT"], "first_day": "2024-01-01", "last_day": "2024-01-10",
       "segments": {"dev": ["2024-01-01", "2024-01-05"], "val": ["2024-01-06", "2024-01-10"]}, "mmr": {"AAAUSDT": 0.005, "BBBUSDT": 0.005}}


def _grid(side, open_, close, high=None, low=None, funding=0.0):
    """A grid with the positions given directly. Rows are days, columns the two symbols."""
    side, o, c = (np.asarray(x, dtype=float) for x in (side, open_, close))
    return {"days": exp030._days(CFG["first_day"], CFG["last_day"])[:len(side)], "symbols": CFG["symbols"], "side": side, "open": o, "close": c,
            "high": np.maximum(o, c) if high is None else np.asarray(high, dtype=float), "low": np.minimum(o, c) if low is None else np.asarray(low, dtype=float),
            "funding": np.full(side.shape, funding)}


def test_position_follows_the_score_of_the_day_before():
    s = exp038.sides(np.array([np.nan, 0.4, -0.2, 0.0, np.nan, 0.3]))
    assert list(s) == [0, 0, 1, -1, 0, 0]


def test_2026_is_never_read(tmp_path):
    for month, t in (("2025-12", 1767139200000), ("2026-01", 1767225600000)):       # 2025-12-31 and 2026-01-01, UTC
        p = binance.um_daily_path(tmp_path, "AAAUSDT", month)
        p.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("x.csv", f"open_time,open,high,low,close,volume\n{t},1,2,0.5,1.5,10,0,0,0,0,0,0\n")
        p.write_bytes(buf.getvalue())
    assert exp038.read_ohlcv(tmp_path, "AAAUSDT") == {"2025-12-31": (1.0, 2.0, 0.5, 1.5, 10.0)}


def test_portfolio_pays_for_every_unit_of_side_that_changes_and_longs_pay_funding():
    side = [[1, 0], [1, -1], [-1, -1], [0, -1]]
    g = _grid(side, [[100, 50]] * 4, [[101, 50], [101, 49], [99, 51], [100, 50]], funding=0.0001)
    p = exp038.portfolio(g, g["side"], 0.001)
    assert p["price"] == pytest.approx([0.01 / 2, (0.01 + 0.02) / 2, (0.01 - 0.02) / 2, 0.0])
    assert p["cost"] == pytest.approx([0.001 / 2, 0.001 / 2, 0.002 / 2, 0.001 / 2])   # open, open, a flip is two units, close
    assert p["funding"] == pytest.approx([-0.0001 / 2, 0.0, 0.0001, 0.0001 / 2])
    assert p["net"] == pytest.approx(p["price"] - p["cost"] + p["funding"])
    long_only = exp038.portfolio(g, np.maximum(g["side"], 0), 0.001)
    assert long_only["price"] == pytest.approx([0.005, 0.005, 0.0, 0.0])


def test_book_sizes_by_leverage_and_a_gain_scales_with_it():
    g = _grid([[1, 0], [1, 0], [0, 0]], [[100, 50], [102, 50], [104, 50]], [[102, 50], [104, 50], [104, 50]])
    cfg = {**CFG, "fee": 0.0}
    one, ten = exp038.book(g, 0, 2, 1, cfg), exp038.book(g, 0, 2, 10, cfg)
    assert one["final"] == pytest.approx(10_000 + 2000 * 0.04) and ten["final"] == pytest.approx(10_000 + 20_000 * 0.04)
    assert one["liquidations"] == ten["liquidations"] == 0 and one["opens"] == 1
    paid = exp038.book(g, 0, 2, 10, CFG)                                              # fees are on the notional, at the open and at the close
    m = 10_000 / 5
    assert paid["fees"] == pytest.approx(m * 10 * 0.00055 + (m * 10 / 100) * 104 * 0.00055)


def test_a_low_through_the_liquidation_price_takes_the_margin_and_the_book_reopens_the_next_day():
    side = [[1, 0], [1, 0], [1, 0]]
    g = _grid(side, [[100, 50], [95, 50], [96, 50]], [[95, 50], [96, 50], [97, 50]], low=[[90.4, 50], [95, 50], [96, 50]])
    cfg = {**CFG, "fee": 0.0}
    ten, five = exp038.book(g, 0, 2, 10, cfg), exp038.book(g, 0, 2, 5, cfg)
    assert ten["liquidations"] == 1 and ten["opens"] == 2                             # dies at 90.5 on day one, reopens at 95
    assert ten["final"] == pytest.approx(8000 + 1600 * 10 * (97 / 95 - 1))
    assert five["liquidations"] == 0 and five["final"] == pytest.approx(10_000 + 2000 * 5 * -0.03)
    short = _grid([[-1, 0]], [[100, 50]], [[100, 50]], high=[[109.6, 50]])
    assert exp038.book(short, 0, 0, 10, cfg)["liquidations"] == 1                     # a short dies at 109.5
    assert exp038.liquidation_price(1, 100, 10, 0.005) == pytest.approx(90.5)


def test_a_close_beyond_the_margin_returns_nothing_and_funding_is_charged_on_the_notional():
    gap = _grid([[1, 0], [0, 0]], [[100, 50], [80, 50]], [[100, 50], [80, 50]])       # no low touched it; the next open gaps far below
    assert exp038.book(gap, 0, 1, 10, {**CFG, "fee": 0.0})["final"] == pytest.approx(8000.0)
    held = _grid([[1, -1]], [[100, 50]], [[100, 50]], funding=0.0001)
    b = exp038.book(held, 0, 0, 10, {**CFG, "fee": 0.0})
    assert b["funding"] == pytest.approx(0.0) and b["final"] == pytest.approx(10_000)  # the long pays what the short receives
    drained = _grid([[1, 1]] * 3, [[100, 50]] * 3, [[100, 50]] * 3, funding=0.2)      # absurd funding: every position is eaten whole
    d = exp038.book(drained, 0, 2, 10, {**CFG, "slots": 2})
    assert d["low"] >= 0 and d["final"] >= 0                                          # the book cannot go below zero


def test_verdict_follows_the_registered_table():
    seg = lambda mean, p=0.01, double=0.001: {"both": {"mean": mean, "p": p}, "both_double_fee": {"mean": double}}   # noqa: E731
    assert exp038.verdict({"val": seg(-0.001), "dev": seg(0.001)}) == "기각"
    assert exp038.verdict({"val": seg(0.001), "dev": seg(0.001)}) == "지지"
    assert exp038.verdict({"val": seg(0.001, p=0.05), "dev": seg(0.001)}) == "근거 부족"
    assert exp038.verdict({"val": seg(0.001), "dev": seg(-0.001)}) == "근거 부족"
    assert exp038.verdict({"val": seg(0.001, double=-0.0001), "dev": seg(0.001)}) == "근거 부족"


def test_full_evaluation_runs_on_a_small_grid():
    rng = np.random.default_rng(1)
    c = 100 * np.cumprod(1 + rng.normal(0, 0.01, (10, 2)), axis=0)
    o = np.vstack([[100.0, 100.0], c[:-1]])
    g = _grid(np.sign(rng.normal(size=(10, 2))), o, c)
    res = exp038.evaluate(g, {**CFG, "bootstrap": {"block_days": 2, "n": 200, "seed": 1}})
    assert set(res["segments"]) == {"dev", "val"} and [b["leverage"] for b in res["books"]["val"]] == [1, 3, 5, 10]
    assert res["verdict"] in ("기각", "지지", "근거 부족") and "p" in res["segments"]["val"]["both"] and "p" not in res["segments"]["val"]["long"]
    text = exp038.render({**res, "generated_at": "x", "config": CFG, "data": {"bars": {s: 10 for s in CFG["symbols"]}, "first_score_day": {s: None for s in CFG["symbols"]}}})
    assert "판정" in text and "10배" in text
