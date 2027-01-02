"""EXP-050: the book of EXP-048 with margin on its short leg, liquidated when the perpetual's high reaches the level set on Monday."""
import io
import zipfile

import numpy as np
import pytest

from argus.data import binance
from argus.experiments import exp030, exp041, exp045, exp046, exp048, exp050
from argus.live import research

CFG = {**exp050.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30,
       "segments": {"oos": ["2024-01-01", "2024-07-18"], "first": ["2024-01-01", "2024-04-09"], "second": ["2024-04-10", "2024-07-18"]}}
MON = 35      # 2024-02-05, the first Monday that forms a book
N, K = 60, 6
COST, MMR = CFG["cost"], CFG["mmr"]


def _side(rates, n_days=200):
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    n = rates.shape[-1]
    c = np.full((n_days, n), 100.0)
    f = np.tile(rates, (n_days, 1)) if rates.ndim == 1 else rates.copy()
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n)], "open": c.copy(), "close": c.copy(),
            "volume": np.full((n_days, n), 5e6), "funding": f, "funding_midnight": f / 3, "first": np.zeros(n, dtype=int)}


def _book():
    p = exp045.stack(_side(np.zeros(N)), _side(0.0001 * (np.arange(N) - 20)))      # the six highest payers, 54 to 59, are held for good
    return {**p, "high": p["close"].copy(), "low": p["close"].copy()}


def _leg(leverage):
    """Size of one leg on the first Monday, as a share of the equity that day."""
    return 1 / (K * (1 + 1 / leverage))


def test_the_config_is_the_rule_of_exp048_with_leverage_and_a_fixed_maintenance_rate():
    extra = ("id", "trials", "leverages", "mmr", "mmr_also")
    assert {k: v for k, v in exp050.CONFIG.items() if k not in extra} == {k: v for k, v in exp048.CONFIG.items() if k not in ("id", "trials")}
    assert exp050.CONFIG["leverages"] == [1, 3, 5, 10] and exp050.CONFIG["mmr"] == 0.025 and exp050.CONFIG["trials"] == 52
    assert exp050.CONFIG["mmr_also"] == [0.01, 0.05] and exp050.CONFIG["former"] == "hold_positive"


def test_one_times_margin_without_liquidation_is_the_book_of_exp048():
    rng = np.random.default_rng(7)
    p = _book()
    walk = np.cumprod(1 + rng.normal(0, 0.03, (200, N)), axis=0)
    for a, b in ((0, N), (N, 2 * N)):                    # spot and perpetual move together, a little apart
        p["close"][:, a:b] = 100 * walk * (1 + rng.normal(0, 0.002, (200, N)))
        p["open"][:, a:b] = 100 * walk * (1 + rng.normal(0, 0.002, (200, N)))
    p["funding"][:, N:] += rng.normal(0, 0.0002, (200, N))
    p["funding_midnight"] = p["funding"] / 3
    p["high"], p["low"] = p["close"] * 1.5, p["close"] * 0.5
    old, new = exp041.simulate(p, CFG), exp050.simulate(p, CFG, 1, liquidate=False)
    for key in ("net", "price", "funding", "cost", "bench", "top_weight"):
        assert np.allclose(old[key], new[key], rtol=0, atol=1e-13), key
    assert np.array_equal(old["active"], new["active"]) and old["weeks"] == new["weeks"] and not new["hits"].any()
    assert np.abs(old["net"]).max() > 0.001                # the comparison is not between two empty books
    twice = exp050.simulate(p, CFG, 1, cost=COST * 2, liquidate=False)
    assert np.allclose(exp041.simulate(p, CFG, cost=COST * 2)["net"], twice["net"], rtol=0, atol=1e-13)


@pytest.mark.parametrize("leverage", [1, 3, 5, 10])
def test_margin_freed_by_leverage_buys_larger_pairs(leverage):
    run = exp050.simulate(_book(), CFG, leverage)
    assert run["cost"][MON] == pytest.approx(COST * 2 * K * _leg(leverage))                 # both legs of six pairs pay the cost once
    one = exp050.simulate(_book(), CFG, 1)
    assert run["funding"][MON] == pytest.approx(one["funding"][MON] * 2 * leverage / (leverage + 1))
    assert run["top_weight"][MON] == pytest.approx(_leg(leverage) / (1 - run["cost"][MON] + run["funding"][MON]))
    assert not run["hits"].any()                                                            # flat prices: nothing reaches a level


def test_the_short_is_liquidated_when_the_high_reaches_the_level_and_loses_its_whole_margin():
    p, d = _book(), MON + 2
    p["high"][d, N + 59] = 117.5                          # 5x: 100 x (1 + 1/5 - 0.025)
    quiet, run = exp050.simulate(_book(), CFG, 5), exp050.simulate(p, CFG, 5)
    assert run["hits"].sum() == 1 and run["hits"][d] == 1
    assert np.array_equal(run["net"][:d], quiet["net"][:d])
    start = np.prod(1 + run["net"][:d])                    # equity at the start of that day, the book began at 1
    size = np.prod(1 + run["net"][:MON]) * _leg(5)        # the leg as it was set on Monday: prices have not moved since
    assert run["liq"][d] * start == pytest.approx(MMR * size)
    assert run["price"][d] * start == pytest.approx(-(1 / 5 - MMR) * size)                  # the spot was sold at its close, which did not move
    assert (run["liq"][d] - run["price"][d]) * start == pytest.approx(size / 5)             # together: the margin
    assert run["cost"][d] * start == pytest.approx(COST * size)                             # the spot sale; a liquidated short pays no fee
    assert run["funding"][d] == pytest.approx(quiet["funding"][d] * (1 - p["funding"][d, N + 59] / p["funding"][d, N + 54:].sum()))      # no funding for it that day
    below = _book()
    below["high"][d, N + 59] = 117.49
    assert not exp050.simulate(below, CFG, 5)["hits"].any()
    assert not exp050.simulate(p, CFG, 3)["hits"].any() and not exp050.simulate(p, CFG, 1)["hits"].any()      # their levels are 130.8 and 197.5
    assert exp050.simulate(p, CFG, 10)["hits"].sum() == 1


def test_a_liquidated_pair_stays_out_until_the_next_monday_and_then_joins_again():
    p, d = _book(), MON + 2
    p["high"][d, N + 59] = 117.5
    run = exp050.simulate(p, CFG, 5)
    weeks = [w for w in run["weeks"] if w["k"]]
    assert weeks[0]["held"] == 12 and weeks[1]["joined"] == 2 and weeks[1]["left"] == 0 and weeks[1]["held"] == 12
    quiet = exp050.simulate(_book(), CFG, 5)
    share = p["funding"][d + 1, N + 59] / p["funding"][d + 1, N + 54:].sum()
    paid = lambda r, day: r["funding"][day] * np.prod(1 + r["net"][:day])      # noqa: E731  funding of a day in units of the first equity
    assert paid(run, d + 1) == pytest.approx(paid(quiet, d + 1) * (1 - share))                           # five pairs earn until Monday
    # Six again on Monday. The settlement at 00:00 belongs to what was held before the open, so the pair that was out missed that part of the day.
    assert quiet["funding"][MON + 7] * (1 - share) < run["funding"][MON + 7] < quiet["funding"][MON + 7]
    assert run["funding"][MON + 8] == pytest.approx(quiet["funding"][MON + 8], rel=2e-3)                 # a whole day at the new size
    assert run["hits"].sum() == 1                                                                         # the level of the new week is not reached


def test_the_spot_leg_is_sold_at_the_lower_of_the_same_rise_and_the_close_or_at_the_low():
    p, d = _book(), MON + 2
    p["high"][d, N + 59] = 130.0                          # through the 5x level of 117.5: the level is the price, not the high
    p["close"][d, 59] = 125.0                             # the spot closed above the proportional 117.5
    p["low"][d, 59] = 90.0
    run = exp050.simulate(p, CFG, 5)
    start, size = np.prod(1 + run["net"][:d]), np.prod(1 + run["net"][:MON]) * _leg(5)
    assert run["price"][d] * start == pytest.approx(0.0, abs=1e-12)                         # +17.5% on the spot against -17.5% on the short
    assert run["cost"][d] * start == pytest.approx(COST * size * 1.175)
    p["close"][d, 59] = 105.0                             # the spot closed lower than that: sold at 105
    run = exp050.simulate(p, CFG, 5)
    assert run["price"][d] * start == pytest.approx((0.05 - 0.175) * size)
    low = exp050.simulate(p, CFG, 5, spot_at="low")
    assert low["price"][d] * start == pytest.approx((-0.10 - 0.175) * size)
    assert exp050.simulate(p, CFG, 5, spot_at="same")["price"][d] * start == pytest.approx(0.0, abs=1e-12)      # whatever the close: the same rise
    p["close"][d, 59] = np.nan                            # no spot close that day: the proportional price stands
    assert exp050.simulate(p, CFG, 5)["price"][d] * start == pytest.approx(0.0, abs=1e-12)


def test_a_day_without_a_high_is_not_checked_and_the_maintenance_rate_moves_the_level():
    p, d = _book(), MON + 2
    p["high"][d, N + 59] = np.nan
    assert not exp050.simulate(p, CFG, 5)["hits"].any()
    p["high"][d, N + 59] = 116.0
    assert not exp050.simulate(p, CFG, 5)["hits"].any()                       # 2.5%: 117.5
    assert exp050.simulate(p, CFG, 5, mmr=0.05)["hits"].sum() == 1            # 5%: 115
    assert not exp050.simulate(p, CFG, 5, mmr=0.01)["hits"].any()             # 1%: 119
    assert not exp050.simulate(p, CFG, 5, liquidate=False)["hits"].any()


def test_the_level_is_set_again_at_each_monday_open():
    p = _book()
    p["open"][MON + 7:, N + 59] = p["close"][MON + 7:, N + 59] = 110.0       # the perpetual is 10% higher from the second Monday on
    p["open"][MON + 7:, 59] = p["close"][MON + 7:, 59] = 110.0
    p["high"][MON + 7:, N + 59] = 110.0
    p["high"][MON + 9, N + 59] = 120.0                                        # above the first week's 117.5, below the second week's 129.25
    assert not exp050.simulate(p, CFG, 5)["hits"].any()
    p["high"][MON + 9, N + 59] = 129.25
    assert exp050.simulate(p, CFG, 5)["hits"][MON + 9] == 1


def test_evaluate_counts_liquidations_and_a_candidate_needs_the_deflated_sharpe(monkeypatch):
    p = _book()
    p["high"][MON + 2, N + 59] = 117.5
    p["high"][MON + 80, N + 58] = 117.5                   # 2024-04-25: the second half
    book = exp050.evaluate(p, CFG, 5)
    seg = book["segments"]
    assert seg["oos"]["liquidations"] == 2 and seg["first"]["liquidations"] == 1 and seg["second"]["liquidations"] == 1
    assert seg["oos"]["liq_ann"] > 0 and book["leverage"] == 5 and book["first_active_day"] == "2024-02-05"
    assert set(book["also"]) == {"mmr_0.01", "mmr_0.05", "spot_at_low"} and book["also"]["mmr_0.01"]["liquidations"] == 0
    assert book["also"]["mmr_0.05"]["liquidations"] == 2 and book["also"]["spot_at_low"]["liquidations"] == 2
    assert exp050.evaluate(_book(), CFG, 5)["segments"]["oos"]["liquidations"] == 0
    monkeypatch.setattr(exp030, "verdict", lambda segments, cfg: "모의투자 후보")
    monkeypatch.setattr(exp050.stats, "deflated_sharpe", lambda r, trials, sd: {"deflated": 0.94, "sharpe": 0.1, "threshold": 0.05, "trials": trials, "periods": len(r)})
    assert exp050.evaluate(_book(), CFG, 3)["verdict"] == "근거 부족"
    monkeypatch.setattr(exp050.stats, "deflated_sharpe", lambda r, trials, sd: {"deflated": 0.96, "sharpe": 0.1, "threshold": 0.05, "trials": trials, "periods": len(r)})
    out = exp050.evaluate(_book(), CFG, 3)
    assert out["verdict"] == "모의투자 후보" and out["deflated"]["trials"] == 52


def _zip(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(path.name[:-4] + ".csv", "open_time,open,high,low,close,volume,close_time,quote_volume\n" + "\n".join(rows))
    path.write_bytes(buf.getvalue())


def _row(day, o, h, l, c):
    ts = int(np.datetime64(day, "ms").astype("int64"))
    return f"{ts},{o},{h},{l},{c},1,{ts + 86_399_999},5000000"


def test_highs_and_lows_come_from_the_same_files_and_2026_is_not_read(tmp_path):
    _zip(binance.um_daily_path(tmp_path, "S00USDT", "2025-12"), [_row("2025-12-30", 100, 111, 95, 105), _row("2025-12-31", 105, 120, 101, 110)])
    _zip(binance.um_daily_path(tmp_path, "S00USDT", "2026-01"), [_row("2026-01-01", 110, 999, 1, 110)])
    _zip(binance.daily_path(tmp_path, "S00USDT", "2025-12"), [_row("2025-12-30", 100, 109, 96, 104)])
    assert exp050.read_range(tmp_path, "S00USDT") == {"2025-12-30": (111.0, 95.0), "2025-12-31": (120.0, 101.0)}
    spot = exp050.read_range(tmp_path, "S00USDT", folder=binance.daily_path(tmp_path, "S00USDT", "2025-12").parent)
    assert spot == {"2025-12-30": (109.0, 96.0)}
    days = ["2025-12-29", "2025-12-30", "2025-12-31"]
    close = np.array([[np.nan, np.nan], [104.0, 105.0], [np.nan, 110.0]])     # column 0 spot, column 1 perpetual
    p = exp050.with_ranges(tmp_path, {"days": days, "symbols": ["S00USDT"], "n": 1, "close": close})
    assert np.array_equal(p["high"], np.array([[np.nan, np.nan], [109.0, 111.0], [np.nan, 120.0]]), equal_nan=True)
    assert np.array_equal(p["low"], np.array([[np.nan, np.nan], [96.0, 95.0], [np.nan, 101.0]]), equal_nan=True)


def test_run_refuses_2026_and_the_report_and_the_summary_list_every_leverage(monkeypatch, tmp_path):
    p = _book()
    p["high"][MON + 2, N + 59] = 117.5
    monkeypatch.setattr(exp046, "load", lambda data, cfg: {k: v for k, v in p.items() if k not in ("high", "low")})
    monkeypatch.setattr(exp050, "with_ranges", lambda data, q: {**q, "high": p["high"], "low": p["low"]})
    res = exp050.run(tmp_path, CFG)
    assert res["experiment"] == "EXP-050" and [b["leverage"] for b in res["books"]] == [1, 3, 5, 10] and res["data"]["pairs"] == N
    assert [b["segments"]["oos"]["liquidations"] for b in res["books"]] == [0, 0, 1, 1]
    assert res["verdict"].count("배") == 4 and res["verdict"].startswith("1배 ")
    text = exp050.render(res)
    assert "EXP-050" in text and "63절" in text and "| 10배 | 전체 |" in text and "시도 52회" in text
    rows = research._rows("EXP-050", res)
    assert len(rows) == 4 and "매도 배율 5배 (강제 청산 1번)" in rows[2]["rule"] and all(r["verdict"] for r in rows)
    late = {**p, "days": p["days"][:-1] + ["2026-01-01"]}
    monkeypatch.setattr(exp050, "with_ranges", lambda data, q: late)
    with pytest.raises(ValueError, match="2026"):
        exp050.run(tmp_path, CFG)
