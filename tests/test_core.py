"""Hand-checked tests for indicators, simulator and statistics. No network, no real data."""
from datetime import datetime, timedelta, timezone

import math

import numpy as np
import pytest

from argus import indicators as ind
from argus import stats
from argus.sim import metrics, simulate

UTC = timezone.utc
T0 = datetime(2024, 1, 1, tzinfo=UTC)


def times(n, unit=15):
    return [T0 + timedelta(minutes=unit * i) for i in range(n)]


# ---- indicators ----

def test_to_grid_leaves_missing_slots_empty():
    ts = [T0, T0 + timedelta(minutes=15), T0 + timedelta(minutes=60)]  # 00:30 and 00:45 missing
    grid, (c,) = ind.to_grid(ts, 15, [1.0, 2.0, 5.0])
    assert len(grid) == 5 and c == [1.0, 2.0, None, None, 5.0]


def test_prev_max_excludes_current_bar_and_is_invalid_across_gaps():
    assert ind.prev_max([1, 2, 3, 2, 5], 3) == [None, None, None, 3, 3]
    assert ind.prev_max([1, None, 3, 2, 5], 3) == [None, None, None, None, None]


def test_rvol_uses_previous_bars_only():
    v = [10.0] * 20 + [15.0]
    assert ind.rvol(v, 20)[20] == 1.5  # 15 / mean(twenty 10s)
    assert ind.rvol(v, 20)[19] is None  # not enough history
    assert ind.rvol([0.0] * 20 + [5.0], 20)[20] is None  # zero denominator
    assert ind.rvol([10.0] * 10 + [None] + [10.0] * 9 + [15.0], 20)[20] is None  # gap in window


def test_ema_seeds_with_sma_and_resets_after_gap():
    # n=3 -> k=0.5. seed at idx2 = (1+2+3)/3 = 2; idx3 = 4*.5 + 2*.5 = 3; idx4 = 5*.5 + 3*.5 = 4
    assert ind.ema([1, 2, 3, 4, 5], 3) == [None, None, 2.0, 3.0, 4.0]
    # after the gap three new bars are needed: seed at idx6 = (5+6+7)/3 = 6
    assert ind.ema([1, 2, 3, None, 5, 6, 7], 3) == [None, None, 2.0, None, None, None, 6.0]


def test_prev_min_existing_skips_gaps():
    assert ind.prev_min_existing([5, 4, None, 6, 3], 2) == [None, None, 4, 4, 4]


def test_indicators_do_not_look_ahead():
    rng = np.random.default_rng(1)
    x = list(rng.uniform(90, 110, 300))
    x[120] = None
    k = 200
    changed = x[:k] + [v * 3 if v else v for v in x[k:]]  # rewrite the future
    for f, n in ((ind.prev_max, 20), (ind.rvol, 20), (ind.ema, 50), (ind.prev_min_existing, 10)):
        full = f(x, n)
        assert f(changed, n)[:k] == full[:k]  # past values unchanged
        assert f(x[:k], n) == full[:k]  # bar-by-bar prefix equals batch


# ---- simulator ----

def run(open_, close, entry, exit_, fee=0.0, slip=0.0, cash=1_000_000.0):
    n = len(open_)
    return simulate(times(n), open_, close, entry, exit_, 0, n, cash, fee, slip)


def test_signal_fills_at_next_bar_open_without_costs():
    # entry signal at bar 0 close -> buy at bar 1 open 100 -> 10,000 units
    # exit signal at bar 2 close -> sell at bar 3 open 110 -> 1,100,000
    r = run([99, 100, 105, 110], [100, 104, 108, 111], [True, False, False, False], [False, False, True, False])
    assert len(r["trades"]) == 1
    t = r["trades"][0]
    assert t["entry_ts"] == T0 + timedelta(minutes=15) and t["exit_ts"] == T0 + timedelta(minutes=45)
    assert t["qty"] == 10_000 and r["cash"] == pytest.approx(1_100_000)
    assert r["equity"] == pytest.approx([1_000_000, 1_040_000, 1_080_000, 1_100_000])  # marked at closes
    assert r["bars_in"] == 2  # held during bars 1 and 2


def test_fee_and_slippage_are_charged_on_both_sides():
    # fee 1%, no slip: qty = floor8(1e6 / 101) = 9900.99009900, sell at 100 -> qty*100*0.99
    r = run([100, 100, 100, 100], [100] * 4, [True, False, False, False], [False, True, False, False], fee=0.01)
    assert r["trades"][0]["qty"] == 9900.990099
    assert r["cash"] == pytest.approx(1e6 - 9900.990099 * 101 + 9900.990099 * 99, abs=1e-6)
    # slip 1%, no fee: buy at 101, sell at 99 -> 1e6 * 99/101
    r = run([100, 100, 100, 100], [100] * 4, [True, False, False, False], [False, True, False, False], slip=0.01)
    assert r["trades"][0]["entry_px"] == pytest.approx(101) and r["trades"][0]["exit_px"] == pytest.approx(99)
    assert r["cash"] == pytest.approx(1e6 * 99 / 101, rel=1e-9)
    assert r["cost_paid"] == pytest.approx(2 * r["trades"][0]["qty"] * 100 * 0.01)


def test_cash_and_holdings_reconcile():
    rng = np.random.default_rng(7)
    px = list(np.cumprod(1 + rng.normal(0, 0.01, 500)) * 100)
    entry = [bool(b) for b in rng.random(500) < 0.1]
    exit_ = [bool(b) for b in rng.random(500) < 0.1]
    r = run(px, px, entry, exit_, fee=0.0005, slip=0.0005)
    spent = sum(t["spent"] for t in r["trades"]) + (r["open_trade"]["spent"] if r["open_trade"] else 0)
    got = sum(t["got"] for t in r["trades"])
    assert r["cash"] == pytest.approx(1_000_000 - spent + got, abs=1e-3)
    assert r["cash"] >= -1e-6 and r["qty"] >= 0
    assert r["equity"][-1] == pytest.approx(r["cash"] + r["qty"] * px[-1])


def test_no_fill_during_missing_bars_and_no_entry_while_long():
    # signal at bar 0; bars 1-2 missing; fills at bar 3 open. Entry signals while long are ignored.
    r = run([100, None, None, 120, 130], [100, None, None, 125, 130], [True, False, False, True, True], [False] * 5)
    assert r["open_trade"]["entry_ts"] == T0 + timedelta(minutes=45)
    assert r["open_trade"]["entry_px"] == 120 and len(r["trades"]) == 0
    assert r["bars"] == 3


def test_signal_on_last_bar_is_not_filled_and_small_orders_are_skipped():
    r = run([100, 100], [100, 100], [False, True], [False, False])
    assert r["qty"] == 0 and r["cash"] == 1_000_000
    r = run([100, 100], [100, 100], [True, False], [False, False], cash=4_000.0)  # below 5,000 KRW minimum
    assert r["qty"] == 0 and r["cash"] == 4_000


def test_metrics_drawdown_and_exposure():
    r = run([100, 100, 100, 100, 100], [100, 120, 90, 100, 100], [True, False, False, False, False], [False] * 5)
    m = metrics(r, 1_000_000)
    assert m["max_drawdown"] == pytest.approx(0.25)  # 1.2M -> 0.9M
    assert m["underwater_at_end"] and m["exposure"] == pytest.approx(4 / 5)
    assert m["net_return"] == pytest.approx(0.0) and m["trades"] == 0 and m["open_at_end"]


# ---- statistics ----

def test_holm_adjustment():
    assert stats.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert stats.holm([0.5, 0.9]) == pytest.approx([1.0, 1.0])


def test_bootstrap_detects_constant_edge_and_not_pure_noise():
    b = stats.block_bootstrap_mean(np.full(400, 0.001), 7, 500, 1)
    assert b["mean"] == pytest.approx(0.001) and b["ci_low"] == pytest.approx(0.001) and b["p"] == 0.0
    assert stats.block_bootstrap_mean(np.zeros(400), 7, 500, 1)["p"] == 1.0
    noise = np.random.default_rng(3).normal(0, 0.01, 2000)
    b = stats.block_bootstrap_mean(noise, 7, 2000, 1)
    assert b["ci_low"] < 0 < b["ci_high"] and b["p"] > 0.05
    assert stats.block_bootstrap_mean(noise, 7, 2000, 1) == b  # same seed, same result


def test_daily_log_returns_use_last_value_of_each_day():
    ts = [T0, T0 + timedelta(hours=12), T0 + timedelta(days=1), T0 + timedelta(days=1, hours=1)]
    days, r = stats.daily_log_returns(ts, [100, 110, 121, 132], 100)
    assert len(days) == 2 and r == pytest.approx(np.log([1.1, 1.2]))


def test_resample_needs_every_source_bar():
    from datetime import datetime, timedelta, timezone

    from argus import indicators as ind

    t0 = datetime(2024, 1, 1, 0, 15, tzinfo=timezone.utc)  # data starts mid-hour
    ts = [t0 + timedelta(minutes=15 * i) for i in range(11)]  # 00:15 .. 02:45
    o = [float(i) for i in range(11)]
    c = [i + 0.5 for i in range(11)]
    h = [i + 1.0 for i in range(11)]
    l = [i - 1.0 for i in range(11)]
    v = [1.0] * 11
    o[5] = h[5] = l[5] = c[5] = v[5] = None  # 01:30 is missing
    grid, (O, H, L, C, V) = ind.resample(ts, 15, 4, o, h, l, c, v)
    assert [g.hour for g in grid] == [0, 1, 2]
    assert C[0] is None  # 00:00 bar lacks its first 15 minutes
    assert C[1] is None  # 01:00 bar has a hole
    assert (O[2], H[2], L[2], C[2], V[2]) == (7.0, 11.0, 6.0, 10.5, 4.0)


def _roi_run(o, h, l, c, entry, exit_=None, **kw):
    from datetime import datetime, timedelta, timezone

    from argus import sim_roi

    n = len(o)
    ts = [datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=5 * i) for i in range(n)]
    args = dict(fee=0.0, slip=0.0, roi=[(0, 0.05), (20, 0.04), (30, 0.03), (60, 0.01)], stop=-0.10)
    args.update(kw)
    return sim_roi.simulate(ts, o, h, l, c, entry, exit_ or [False] * n, 0, n, 1_000_000.0, **args)


def test_roi_target_decays_with_holding_time():
    # Enter at bar 1 open (100). Price sits at +2%: below every target until 60 minutes pass (bar 13), then 1% applies.
    n = 16
    o = [100.0] + [100.0] + [102.0] * (n - 2)
    h = [100.0] + [102.0] * (n - 1)
    l = [100.0] * 2 + [102.0] * (n - 2)
    c = [100.0] + [102.0] * (n - 1)
    r = _roi_run(o, h, l, c, [True] + [False] * (n - 1))
    (t,) = r["trades"]
    assert t["reason"] == "roi"
    assert (t["exit_ts"] - t["entry_ts"]).total_seconds() == 60 * 60
    assert t["exit_px"] == 102.0  # the bar opens above the 1% target, so it fills at the open
    assert abs(t["ret"] - 0.02) < 1e-9


def test_roi_and_stop_in_one_bar_follow_the_stated_assumption():
    o, h, l, c = [100.0, 100.0], [100.0, 106.0], [100.0, 89.0], [100.0, 100.0]
    worst = _roi_run(o, h, l, c, [True, False])
    best = _roi_run(o, h, l, c, [True, False], stop_first=False)
    assert worst["ambiguous_bars"] == best["ambiguous_bars"] == 1
    assert worst["trades"][0]["reason"] == "stop" and abs(worst["trades"][0]["ret"] + 0.10) < 1e-9
    assert best["trades"][0]["reason"] == "roi" and abs(best["trades"][0]["ret"] - 0.05) < 1e-9


def test_stop_fills_at_open_on_a_gap_and_fees_count_toward_the_target():
    r = _roi_run([100.0, 100.0, 80.0], [100.0, 100.0, 80.0], [100.0, 100.0, 80.0], [100.0, 100.0, 80.0], [True, False, False])
    assert r["trades"][0]["reason"] == "stop" and r["trades"][0]["exit_px"] == 80.0
    # With a 1% fee per side, +5% after fees needs a price above 107.
    r = _roi_run([100.0, 100.0], [100.0, 106.9], [100.0, 100.0], [100.0, 100.0], [True, False], fee=0.01)
    assert r["trades"] == []
    r = _roi_run([100.0, 100.0], [100.0, 107.2], [100.0, 100.0], [100.0, 100.0], [True, False], fee=0.01)
    assert abs(r["trades"][0]["ret"] - 0.05) < 1e-9


def test_exit_signal_only_acts_in_profit():
    o = [100.0, 100.0, 99.0, 99.0, 101.0, 101.0]
    exit_ = [False, False, True, False, True, False]
    r = _roi_run(o, o, o, o, [True] + [False] * 5, exit_)
    (t,) = r["trades"]
    assert t["reason"] == "signal" and t["exit_px"] == 101.0  # the losing signal at bar 2 was ignored


def test_heikin_ashi_and_cross_reset_on_gaps():
    from argus import indicators as ind

    ha_o, ha_c = ind.heikin_ashi([10.0, 12.0, None, 20.0], [14.0, 14.0, None, 24.0], [8.0, 10.0, None, 18.0], [12.0, 13.0, None, 22.0])
    assert (ha_o[0], ha_c[0]) == (11.0, 11.0)
    assert (ha_o[1], ha_c[1]) == (11.0, 12.25)
    assert ha_o[2] is None and ha_o[3] == 21.0  # reseeded after the gap
    assert ind.crossed_above([1.0, 3.0, None, 5.0], [2.0, 2.0, 2.0, 2.0]) == [False, True, False, False]


def _book(ts, bid, ask, bsz, asz):
    return (ts, (bid, ask, bsz, asz))


def test_exp004_samples_features_and_taker_round_trip():
    import numpy as np

    from argus.experiments import exp004

    # One book per second for 400 s. Bid-heavy books are followed by a 100 KRW rise one second later, ask-heavy by a fall.
    rng = np.random.default_rng(1)
    heavy = rng.random(400) < 0.5
    px, books = 100_000.0, []
    for i in range(400):
        if i >= 1:
            px += 100.0 if heavy[i - 1] else -100.0
        books.append(_book(1_000_000 + i * 1000, px, px + 50, 9.0 if heavy[i] else 1.0, 1.0 if heavy[i] else 9.0))
    trades = [(1_000_000 + i * 1000 - 1, px, 5_000_000.0, True) for i in range(400)]  # constant buy flow
    d = {"book_ts": [b[0] for b in books], "book": [b[1] for b in books], "trades": trades}
    s = exp004.samples(d)
    assert len(s["t"]) == 400 and set(np.round(s["imb"], 6)) == {0.8, -0.8}
    assert np.all(s["flow"] == 1.0) and np.all(s["flow_krw"] >= 5_000_000)
    st = exp004.study(s)
    assert st["horizons"]["1"]["ic"]["imb"]["mean"] > 0.8  # below 1 only because the binary signal is all ties
    assert st["horizons"]["1"]["ic"]["flow"]["mean"] is None  # a constant signal has no rank correlation
    t = st["horizons"]["1"]["taker"]  # entries are the bid-heavy seconds: bid rises 100, minus the 50 spread and two fees
    i = int(np.nonzero(s["imb"] > 0)[0][0])
    assert t["n"] > 100 and abs(t["mean"] - ((s["bid"][i] + 100) / s["ask"][i] - 1 - 0.001)) < 2e-5
    bins = st["horizons"]["1"]["bins"]
    assert bins[0]["mean_fwd"] < 0 < bins[-1]["mean_fwd"] and bins[2]["n"] == 0


def test_exp004_skips_stale_books_and_checks_trade_side():
    from argus.experiments import exp004

    books = [_book(1000 * k, 100.0, 101.0, 1.0, 1.0) for k in (1, 2, 3, 20, 21)]  # nothing between 3 s and 20 s
    d = {"book_ts": [b[0] for b in books], "book": [b[1] for b in books],
         "trades": [(1500, 101.0, 10.0, True), (2500, 100.0, 10.0, False), (2600, 100.0, 10.0, True), (9000, 101.0, 10.0, True)]}
    s = exp004.samples(d)
    assert [int(x) // 1000 for x in s["t"]] == [1, 2, 3, 4, 5, 6, 20, 21]  # a book stays usable for 3 s, then the gap is skipped
    sc = exp004.side_check(d)
    assert sc["trades_at_quote"] == 3 and abs(sc["bid_label_is_taker_buy"] - 2 / 3) < 1e-9  # the 9 s trade has no fresh book


def test_hurdle_moves_skip_periods_with_a_missing_end():
    import math

    from argus.experiments import hurdle

    r = hurdle.moves([100.0, 101.0, 110.0, 111.0, None, 50.0, 121.0], 2)  # pairs (0,2), (2,4), (4,6)
    assert len(r) == 1 and abs(r[0] - math.log(1.1)) < 1e-12


def test_daily_rules_only_use_the_past_and_keep_state_without_a_signal():
    from datetime import datetime, timedelta, timezone

    from argus import indicators as ind
    from argus.experiments import exp005

    assert ind.sma([1.0, 2.0, 3.0, None, 5.0, 6.0], 2) == [None, 1.5, 2.5, None, None, 5.5]
    t0 = datetime(2024, 1, 1, tzinfo=timezone.utc)
    n = 80
    ts = [t0 + timedelta(days=i) for i in range(n)]
    close = [100.0 + i for i in range(40)] + [140.0 - 2 * i for i in range(40)]  # up for 40 days, then down
    cfg = exp005.CONFIG
    sig = exp005.signals({"ts": ts, "close": close}, cfg)
    t1_in, t1_out = sig["T1"]
    assert not any(t1_in[:19]) and all(t1_in[19:40]) and all(t1_out[45:])
    t2_in, t2_out = sig["T2"]
    days = [i for i in range(n) if t2_in[i] or t2_out[i]]
    assert days and all((int(ts[i].timestamp()) // 86400) % 5 == 0 for i in days) and min(days) >= 28
    changed = close[:60] + [x * 3 for x in close[60:]]  # changing the future must not change earlier signals
    again = exp005.signals({"ts": ts, "close": changed}, cfg)
    assert again["T1"][0][:60] == t1_in[:60] and again["T2"][0][:60] == t2_in[:60] and again["T2"][1][:60] == t2_out[:60]
    gap = list(close)
    gap[30] = None
    g_in, g_out = exp005.signals({"ts": ts, "close": gap}, cfg)["T1"]
    assert not any(g_in[30:50]) and not any(g_out[30:50])  # no signal while the average is invalid


def test_resample_ends_mode_needs_only_first_and_last_bar():
    from datetime import datetime, timedelta, timezone

    from argus import indicators as ind

    ts = [datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=15 * i) for i in range(8)]
    o = [1.0, 2.0, None, 4.0, None, 6.0, 7.0, 8.0]
    args = (ts, 15, 4, o, o, o, o, [1.0 if x else None for x in o])
    assert ind.resample(*args)[1][3] == [None, None]
    _, (O, H, L, C, V) = ind.resample(*args, need="ends")
    assert (O[0], H[0], L[0], C[0], V[0]) == (1.0, 4.0, 1.0, 4.0, 3.0) and C[1] is None  # second bar lacks its first slot


def test_spread_survey_row_and_candidate_rule():
    from argus.experiments import spreads

    book = {"orderbook_units": [{"ask_price": 1002.0, "bid_price": 1000.0, "ask_size": 5.0, "bid_size": 3.0},
                                {"ask_price": 1003.0, "bid_price": 999.0, "ask_size": 1.0, "bid_size": 1.0}]}
    s = spreads.one_book(book)
    assert abs(s["spread"] - 2 / 1001) < 1e-12 and s["ticks"] == 2.0 and s["top_value"] == 3000.0
    assert spreads.one_book({"orderbook_units": []}) is None
    rows = spreads.summarise({"A": [s], "B": [dict(s, spread=0.0005)], "C": [s], "D": []}, {"A": 5e9, "B": 9e9, "C": 5e8})
    assert [r["market"] for r in rows] == ["B", "A", "C"]
    assert spreads.candidates(rows) == ["A"]  # B is too tight, C trades too little


def _bk(ts, bid, bsz, ask, asz):
    return (ts, 0, [(bid, bsz), (bid - 1, 50.0)], [(ask, asz), (ask + 1, 50.0)])


def _tr(ts, px, vol, taker_buys):
    return (ts, 1, px, vol, taker_buys)


def test_passive_round_trip_waits_for_the_queue_on_both_sides():
    from argus.experiments import exp008

    ev = [
        _bk(10_000, 100.0, 5.0, 101.0, 4.0),   # buy order joins behind 5 at the bid
        _tr(11_000, 100.0, 3.0, False),        # queue 5 -> 2
        _tr(12_000, 100.0, 2.0, False),        # queue 2 -> 0: the queue is gone, nothing reached us yet
        _tr(13_000, 100.0, 1.0, True),         # a buy-side trade never fills a resting buy
        _tr(14_000, 100.0, 0.5, False),        # now we are filled; sell order joins behind 4 at the ask
        _bk(15_000, 100.0, 9.0, 101.0, 1.5),   # the ask shrank to 1.5: at most 1.5 can be ahead of us
        _tr(16_000, 101.0, 1.5, True),         # queue 1.5 -> 0
        _tr(17_000, 101.0, 0.1, True),         # filled at the ask
    ]
    r = exp008.replay(ev)
    (t,) = r["trips"]
    assert (t["entry_ts"], t["entry_px"], t["exit_ts"], t["exit_px"], t["how"]) == (14_000, 100.0, 17_000, 101.0, "limit")
    assert abs(t["net"] - (0.01 - 0.001)) < 1e-12 and r["attempts"] == 1 and r["entry_fills"] == 1


def test_passive_entry_cancels_and_exit_times_out_at_the_bid():
    from argus.experiments import exp008

    ev = [_bk(10_000, 100.0, 5.0, 101.0, 4.0), _bk(75_000, 100.0, 5.0, 101.0, 4.0)]  # 65 s without a fill: cancelled, then a gap
    r = exp008.replay(ev)
    assert r["trips"] == [] and r["entry_fills"] == 0
    ev = [_bk(10_000, 100.0, 5.0, 101.0, 4.0), _tr(11_000, 99.0, 1.0, False)]  # traded through our price: filled at 100
    ev += [_bk(11_000 + 20_000 * k, 97.0, 5.0, 98.0, 4.0) for k in range(1, 17)]  # price drops and stays; the ask at 101 never trades
    r = exp008.replay(ev)
    (t,) = r["trips"][:1]
    assert t["how"] == "timeout" and t["exit_px"] == 97.0 and t["entry_px"] == 100.0
    assert abs(t["net"] - (0.97 - 1 - 0.001)) < 1e-12
    assert t["mid_move_to_fill"] == 0.0  # no new book between the order and the fill


def test_passive_attempt_is_dropped_when_the_recording_has_a_hole():
    from argus.experiments import exp008

    ev = [_bk(10_000, 100.0, 5.0, 101.0, 4.0), _tr(50_000, 99.0, 1.0, False)]  # 40 s of nothing while the order rests
    r = exp008.replay(ev)
    assert r["aborted"] == 1 and r["entry_fills"] == 0 and r["trips"] == []


def _panel(drifts, days=80, flat=False):
    import numpy as np
    from datetime import datetime, timedelta, timezone

    m = len(drifts)
    wiggle = np.where(np.arange(days) % 2 == 0, 1.0, 1.01)[:, None]  # keeps daily volatility above the stablecoin filter
    trend = np.ones((days, m)) if flat else np.exp(np.outer(np.arange(days), np.array(drifts)))
    c = 100.0 * trend * wiggle
    d0 = datetime(2020, 1, 1, tzinfo=timezone.utc)
    return {"dates": [d0 + timedelta(days=i) for i in range(days)], "markets": [f"M{i}" for i in range(m)],
            "open": c.copy(), "close": c, "volume": np.full((days, m), 1000.0) + np.arange(m)}


def test_momentum_picks_past_winners_and_trades_only_after_the_signal():
    import numpy as np
    from argus.experiments import exp009

    p = _panel([0.001 * i for i in range(12)])
    assert sorted(exp009.targets(p, 40, 28, "W")) == [10, 11] and sorted(exp009.targets(p, 40, 28, "L")) == [0, 1]
    assert len(exp009.targets(p, 40, 28, "U")) == 12 and len(exp009.targets(p, 20, 28, "U")) == 0  # 30 full days needed
    w, u, l = (exp009.simulate(p, 40, 80, 28, k, 0.0) for k in "WUL")
    assert w["final"] > u["final"] > l["final"]
    assert w["daily_log"][0] == 0.0 and w["mean_holdings"] < 2.01  # still in cash on the signal day
    q = {**p, "close": p["close"].copy()}
    q["close"][60:, :] *= 5  # changing the future must not change earlier days
    assert np.array_equal(exp009.simulate(q, 40, 80, 28, "W", 0.0)["daily_log"][:19], w["daily_log"][:19])


def test_momentum_costs_and_small_universe():
    from argus.experiments import exp009

    p = _panel([0.0] * 12, flat=True)
    r = exp009.simulate(p, 40, 80, 28, "U", 0.001)
    assert abs(r["final"] / 10_000_000 - 1 / 1.001) < 1e-9  # one purchase, then nothing left to rebalance
    small = _panel([0.001 * i for i in range(9)])
    assert exp009.simulate(small, 40, 80, 28, "W", 0.001)["final"] == 10_000_000


def test_ntp_reply_parsing_and_rejections():
    import struct
    from argus import clock

    def reply(t2, t3, mode=4, stratum=2, leap=0):
        b = bytearray(48)
        b[0], b[1] = (leap << 6) | (4 << 3) | mode, stratum
        for off, t in ((32, t2), (40, t3)):
            sec = int(t)
            b[off:off + 8] = struct.pack("!II", sec + clock.NTP_EPOCH, int((t - sec) * 2**32))
        return bytes(b)

    off, delay = clock.parse(reply(1002.25, 1002.26), 1000.0, 1000.05)  # server 2.235 s ahead, 40 ms round trip
    assert abs(off - 2.23) < 1e-6 and abs(delay - 0.04) < 1e-6
    assert clock.parse(reply(1, 1, mode=3), 0, 0) is None       # not a server reply
    assert clock.parse(reply(1, 1, stratum=0), 0, 0) is None    # kiss-of-death
    assert clock.parse(reply(1, 1, leap=3), 0, 0) is None       # server not synchronised
    assert clock.parse(b"short", 0, 0) is None


def test_ntp_measure_needs_agreeing_servers(monkeypatch):
    from argus import clock

    monkeypatch.setattr(clock, "offset_ms", 0.0)
    monkeypatch.setattr(clock, "query", lambda s, timeout=2.0: {"a": (2.0, 0.01), "b": (2.1, 0.02), "c": None, "d": (2.05, 0.9)}[s])
    m = clock.measure(("a", "b", "c", "d"))
    assert m["offset_ms"] == 2050.0 and set(m["servers"]) == {"a", "b"}  # c did not answer, d was too slow
    monkeypatch.setattr(clock, "query", lambda s, timeout=2.0: {"a": (2.0, 0.01), "b": (5.0, 0.01)}[s])
    assert clock.measure(("a", "b")) is None and clock.offset_ms == 2050.0  # disagreement: keep the last value
    monkeypatch.setattr(clock, "query", lambda s, timeout=2.0: (1.0, 0.01) if s == "a" else None)
    assert clock.measure(("a", "b")) is None


def test_exp011_measures_use_new_york_time_and_never_fill_a_missing_bar():
    from datetime import date, datetime, timedelta, timezone

    from argus.experiments import exp011

    utc = timezone.utc
    assert exp011.at(date(2024, 1, 31), "14:00") == datetime(2024, 1, 31, 19, 0, tzinfo=utc)   # winter: UTC-5
    assert exp011.at(date(2024, 6, 12), "08:30") == datetime(2024, 6, 12, 12, 30, tzinfo=utc)  # summer: UTC-4
    t = datetime(2024, 1, 31, 19, 0, tzinfo=utc)
    px = {t - timedelta(hours=24): 100.0, t: 110.0, t + timedelta(minutes=30): 99.0, t + timedelta(hours=1): 121.0,
          t + timedelta(hours=4, minutes=30): 90.0}
    m = exp011.measures(px, t)
    assert m["abs1h"] == pytest.approx(math.log(1.1)) and m["pre24"] == pytest.approx(math.log(1.1))
    assert m["cont"] == pytest.approx(-math.log(90 / 99))   # first move was down, so the rule is short the next 4 hours
    del px[t + timedelta(hours=1)]
    assert exp011.measures(px, t) is None
    b = exp011.boot(np.array([0.01, 0.02, 0.03, 0.04]))
    assert b["mean"] == pytest.approx(0.025) and b["p"] < 0.05 and exp011.boot(np.array([]))["mean"] is None


def test_exp012_ridge_from_moments_matches_a_direct_fit_and_features_do_not_look_ahead():
    from argus.experiments import exp012

    rng = np.random.default_rng(0)
    X = rng.normal(size=(400, 3)) * [1.0, 5.0, 0.2] + [0.0, 10.0, -1.0]
    y = 0.5 + X @ [0.3, -0.1, 2.0] + rng.normal(scale=0.01, size=400)
    m = exp012.Ridge(3, 1.0, 1.0)
    m.add_day(X[:150], y[:150]); m.add_day(X[150:], y[150:])          # two days give the same fit as all rows at once
    Z = (X - X.mean(0)) / X.std(0)
    beta = np.linalg.solve(Z.T @ Z + np.eye(3), Z.T @ (y - y.mean()))
    assert m.beta == pytest.approx(beta, rel=1e-6) and m.predict(X[7]) == pytest.approx(y.mean() + Z[7] @ beta, rel=1e-6)
    old = exp012.Ridge(3, 1.0, 0.5)
    old.add_day(X[:150], y[:150]); old.add_day(X[150:], y[150:])
    assert old.n == pytest.approx(150 * 0.5 + 250)                      # the past is down-weighted

    t = np.arange(0, 200_000, 1000, dtype=np.int64)
    bid = 100.0 + np.arange(200) * 0.01
    s = {"t": t, "bid": bid, "ask": bid + 0.1, "imb": np.zeros(200), "flow": np.full(200, np.nan), "flow_krw": np.zeros(200)}
    sec, F = exp012.features(s)
    assert np.isnan(F[59, 4]) and not np.isnan(F[60, 4]) and F[0, 1] == 0.0
    s2 = {k: v.copy() for k, v in s.items()}
    s2["bid"][150:] += 5.0; s2["ask"][150:] += 5.0                      # a change after second 150 ...
    assert np.array_equal(exp012.features(s2)[1][:150], F[:150], equal_nan=True)   # ... leaves every earlier row unchanged


def test_exp013_signal_needs_a_full_lookback_and_trades_exit_by_time_or_stop():
    from datetime import date

    from argus.experiments import exp013 as x

    cfg = {**x.CONFIG, "lookback_bars": 4, "value_multiple": 3.0}
    g = {k: np.full(x.SLOTS, np.nan) for k in ("open", "high", "low", "close", "value")}
    for i in range(12):
        g["open"][i], g["high"][i], g["low"][i], g["close"][i], g["value"][i] = 100, 101, 99, 100, 10
    g["close"][6], g["value"][6] = 102, 30          # breaks the 4-bar high on 3x value
    g["close"][7], g["value"][7] = 103, 29          # breaks the high, but value is below 3x the mean
    assert list(x.signals(g, cfg)) == [6]
    g["high"][3] = np.nan                           # one missing bar inside the lookback of bar 6
    assert list(x.signals(g, cfg)) == []
    g["high"][3] = 101

    c = x.candidate(g, 6, 3, cfg)                   # buy at bar 7's open, sell at bar 10's open
    assert (c["entry_slot"], c["exit_slot"], c["how"], c["exit_px"]) == (7, 10, "time", 100.0)
    g["low"][8] = 96.0                              # the low touches the 3% stop at 97
    c = x.candidate(g, 6, 3, cfg)
    assert (c["exit_slot"], c["how"]) == (8, "stop") and c["exit_px"] == pytest.approx(97.0)
    g["open"][8] = 95.0                             # it opens below the stop: filled at the open
    assert x.candidate(g, 6, 3, cfg)["exit_px"] == 95.0
    g["open"][7] = np.nan
    assert x.candidate(g, 6, 3, cfg) is None        # no bar to buy at

    # At 100 KRW one tick is 1 KRW, so slippage is 1% a side, not the 0.05% floor.
    assert x.net_return(100.0, 100.0, cfg) == pytest.approx((1 - 0.0105) / (1 + 0.0105) - 1)
    # At 10,000 KRW one tick is 10 KRW (0.1%); at 2,000,000 KRW it is 1,000 KRW (0.05%), the floor.
    assert x.net_return(10_000.0, 10_000.0, cfg) == pytest.approx((1 - 0.0015) / (1 + 0.0015) - 1)
    assert x.net_return(2_000_000.0, 2_000_000.0, cfg) == pytest.approx((1 - 0.001) / (1 + 0.001) - 1)
    assert x.net_return(100.0, 100.0, cfg, 2.0) == pytest.approx((1 - 0.0205) / (1 + 0.0205) - 1)
    d = date(2018, 1, 1)
    mk = lambda m, e, xs, r: {"market": m, "entry_slot": e, "exit_slot": xs, "ratio": r}
    cands = [mk(m, 0, 50, r) for m, r in zip("ABCDEF", [1, 2, 3, 4, 5, 6])] + [mk("F", 10, 20, 9), mk("A", 60, 70, 1), mk("Z", 60, 70, 9)]
    took = x.portfolio(cands, {d: list("ABCDEF")}, cfg)
    assert [t["market"] for t in took] == ["F", "E", "D", "C", "B", "A"]   # five slots by value multiple; F is not doubled; A re-enters later; Z is not in the pool
    b = x.day_boot(np.array([0.01, 0.03, -0.02, 0.02]), np.array([1, 1, 2, 3]), cfg)
    assert b["mean"] == pytest.approx(0.01) and b["days"] == 3


def test_exp013_load_grid_places_bars_by_time_and_leaves_gaps_empty(tmp_path):
    from datetime import datetime, timedelta, timezone

    from argus.data import store
    from argus.experiments import exp013 as x

    t0 = datetime(2018, 1, 1, tzinfo=timezone.utc)
    bar = lambda ts, c: {"market": "KRW-AAA", "unit": 15, "ts": ts, "open": c, "high": c + 1, "low": c - 1, "close": c,
                         "volume": 1.0, "value": c * 2.0, "last_trade_ts": ts}
    rows = [bar(t0 - timedelta(minutes=15), 9.0),              # before the grid: ignored
            bar(t0, 10.0), bar(t0 + timedelta(minutes=45), 13.0),   # slots 0 and 3; 1 and 2 had no trades
            bar(datetime(2026, 1, 1, tzinfo=timezone.utc), 99.0)]   # 2026 is never read
    store.write_candles(store.candle_path(tmp_path, "upbit", "KRW-AAA", 15), rows)
    g = x.load_grid(tmp_path, "KRW-AAA")
    assert g["close"][0] == 10.0 and g["close"][3] == 13.0 and g["value"][3] == 26.0
    assert np.isnan(g["close"][1]) and np.isnan(g["close"][2])
    assert int(np.isfinite(g["close"]).sum()) == 2
    assert x.load_grid(tmp_path, "KRW-NONE") is None


def test_exp014_gap_uses_only_binance_bars_that_ended_a_second_ago_and_trades_do_not_overlap():
    from argus.experiments import exp014 as x

    cfg = x.CONFIG
    n = x.DAY_S
    bid, ask = np.full(n, 100.0), np.full(n, 100.1)
    b = np.full(n, 50.0)
    b[1000:] = 50.5                               # Binance jumps 1% in the bar that starts at second 1000 (it ends at 1001)
    g = x.gap(bid, ask, b, cfg)
    assert abs(g[1001]) < 1e-12                   # at 1001 that bar has only just ended: not usable yet
    assert g[1002] == pytest.approx(np.log(50.5 / 50.0))   # usable one second after it ended
    assert g[1006] == pytest.approx(np.log(50.5 / 50.0)) and abs(g[1007]) < 1e-12   # the 5 s window has passed
    assert np.isnan(g[3])                         # not enough history at the start of the day
    b2 = b.copy(); b2[995] = np.nan               # the earlier Binance bar is missing: no signal, nothing filled in
    assert np.isnan(x.gap(bid, ask, b2, cfg)[1002])

    bid[1012:] = 100.6                            # Upbit follows ten seconds later
    net, dropped = x.trades(g, bid, ask, 0.0015, 10, cfg)
    assert len(net) == 1 and dropped == 0         # signals at 1002..1006 make one trade, not five
    assert net[0] == pytest.approx(100.6 * (1 - 0.0005) / (100.1 * (1 + 0.0005)) - 1)
    bid[1012:1100] = np.nan                       # no quote at the exit second nor within 30 s after it
    net, dropped = x.trades(g, bid, ask, 0.0015, 10, cfg)
    assert net == [] and dropped == 1


def test_binance_closes_reads_ms_and_us_timestamps_and_leaves_gaps(tmp_path):
    import zipfile

    from argus.data import binance

    def put(day, rows):
        p = binance.path(tmp_path, "BTCUSDT", day)
        p.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("x.csv", "\n".join(rows))

    put("2021-04-01", ["open_time,open,high,low,close", "1617235200000,1,2,0.5,1.5,9", "1617235202000,1,2,0.5,1.7,9"])
    c = binance.closes(tmp_path, "BTCUSDT", "2021-04-01")
    assert c[0] == 1.5 and np.isnan(c[1]) and c[2] == 1.7 and np.isfinite(c).sum() == 2
    put("2025-01-01", ["1735689600000000,1,2,0.5,3.5,9", "1735776000000000,1,2,0.5,9.9,9"])   # the second row is the next day
    c = binance.closes(tmp_path, "BTCUSDT", "2025-01-01")
    assert c[0] == 3.5 and np.isfinite(c).sum() == 1
    assert binance.closes(tmp_path, "BTCUSDT", "2022-01-01") is None
    with pytest.raises(ValueError):
        binance.fetch(tmp_path, ["BTCUSDT"], ["2026-01-01"])


# ---- EXP-015 ----

def _b(o, h, l, slot=None):
    o, h, l = (np.array(x, dtype=float) for x in (o, h, l))
    return {"open": o, "high": h, "low": l, "close": o.copy(), "slot": np.arange(len(o)) if slot is None else np.array(slot)}


def test_exp015_hourly_bars_need_all_four_quarters_and_keep_their_grid_position():
    from argus.experiments import exp015

    nan = np.nan
    g = {"open": np.array([1, 2, 3, 4, 5, nan, 7, 8, 9, 10, 11, 12.0]), "high": np.array([2, 3, 4, 9, 6, nan, 8, 9, 10, 11, 12, 20.0]),
         "low": np.array([0.5, 1, 2, 3, 4, nan, 6, 7, 8, 9, 10, 11.0]), "close": np.array([2, 3, 4, 5, 6, nan, 8, 9, 10, 11, 12, 13.0])}
    h = exp015.bars(g, 4)
    assert h["slot"].tolist() == [0, 2]                     # the middle hour lacks a quarter: no bar, not a filled one
    assert (h["open"].tolist(), h["high"].tolist(), h["low"].tolist(), h["close"].tolist()) == ([1, 9], [9, 20], [0.5, 8], [5, 13])
    q = exp015.bars(g, 1)
    assert q["slot"].tolist() == [0, 1, 2, 3, 4, 6, 7, 8, 9, 10, 11]
    assert exp015.next_bar(q, 3) == 4 and exp015.next_bar(q, 4) is None and exp015.next_bar(q, 10) is None


def test_exp015_exit_rules_stop_first_gaps_at_the_open_and_time_limit():
    from argus.experiments.exp015 import simulate

    both = simulate(_b([100, 100], [106, 100], [94, 100]), 0, 105, 95, 10)
    assert (both["reason"], both["exit_px"], both["bars"]) == ("stop", 95.0, 0)          # one bar touches both: counted as stopped
    assert simulate(_b([100, 101], [101, 106], [99, 100]), 0, 105, 95, 10)["exit_px"] == 105.0
    gap = simulate(_b([100, 90], [101, 91], [99, 89]), 0, 105, 95, 10)
    assert (gap["reason"], gap["exit_px"]) == ("stop", 90.0)                             # opened below the stop: sold at the open
    up = simulate(_b([100, 110], [101, 111], [99, 109]), 0, 105, 95, 10)
    assert (up["reason"], up["exit_px"]) == ("target", 110.0)
    late = simulate(_b([100, 101, 102, 103], [101] * 4, [99] * 4), 0, 200, 50, 2)
    assert (late["reason"], late["exit_px"], late["bars"]) == ("time", 102.0, 2)
    assert simulate(_b([100, 101], [101, 102], [99, 100]), 0, 200, 50, 10) is None        # data ended before any exit
    gappy = simulate(_b([100, 101, 102, 103], [101] * 4, [99] * 4, slot=[0, 1, 5, 6]), 0, 200, 50, 3)
    assert (gappy["reason"], gappy["exit_px"], gappy["bars"]) == ("time", 102.0, 2)       # the limit is time on the grid, not a count of existing bars


def test_exp015_signals_use_confirmation_for_harmonics_and_breakout_for_necklines():
    from argus.experiments.exp015 import signals

    found = [
        {"kind": "harmonic", "name": "bat", "direction": "bullish", "confirmed_at": 10, "convention": {"target1": 5, "stop": 1}},
        {"kind": "harmonic", "name": "abcd", "direction": "bullish", "confirmed_at": 11, "convention": {"target1": 5, "stop": None}},
        {"kind": "classical", "name": "double_bottom", "direction": "bullish", "confirmed_at": 12, "breakout_at": 15, "convention": {"target": 9, "stop": 2}},
        {"kind": "classical", "name": "double_bottom", "direction": "bullish", "confirmed_at": 13, "breakout_at": None, "convention": {"target": 9, "stop": 2}},
        {"kind": "classical", "name": "head_and_shoulders", "direction": "bearish", "confirmed_at": 14, "breakout_at": 20, "convention": {"target": 1, "stop": 9}},
        {"kind": "classical", "name": "rectangle", "direction": "neutral", "confirmed_at": 14},
    ]
    bull, bear = signals(found)
    assert [(s["cell"], s["bar"], s["target"], s["stop"]) for s in bull] == [("H", 10, 5, 1), ("D", 15, 9, 2)]
    assert [(s["cell"], s["bar"]) for s in bear] == [("I", 20)]


def test_exp015_trades_skip_gaps_pool_days_passed_levels_and_overlaps():
    from datetime import date

    from argus.experiments import exp015

    n = 40
    b = _b([100.0] * n, [100.5] * n, [99.5] * n)
    b["high"][8] = 106.0                                                    # the first trade reaches its target at bar 8
    sig = lambda bar, target=105.0, stop=95.0: {"cell": "D", "bar": bar, "target": target, "stop": stop, "name": "double_bottom"}
    rng = np.random.default_rng(1)
    got, drop = exp015.market_trades(b, 1, 20, [sig(2), sig(5), sig(9), sig(12, target=100.0), sig(14, target=None)], lambda d: True, rng)
    assert [(t["entry_px"], t["reason"], t["exit_bar"]) for t in got] == [(100.0, "target", 8), (100.0, "time", 30)]
    assert drop["position_open"] == 1 and drop["already_past_level"] == 1 and drop["no_levels"] == 1
    # near 100 KRW one tick is 1 KRW, so slippage is the tick (1%), not the 0.05% floor
    assert got[0]["net"] == pytest.approx(105 * (1 - 0.0005 - 1 / 105) / (100 * (1 + 0.0005 + 1 / 100)) - 1) and got[0]["net2"] < got[0]["net"]
    assert got[0]["day"] == date(2018, 1, 1) and got[0]["control"] is not None
    gap = _b([100.0] * 6, [100.5] * 6, [99.5] * 6, slot=[0, 1, 2, 4, 5, 6])
    got, drop = exp015.market_trades(gap, 1, 20, [sig(2)], lambda d: True, rng)
    assert got == [] and drop["no_next_bar"] == 1                           # the bar after the signal is missing: no trade
    got, drop = exp015.market_trades(b, 1, 20, [sig(2)], lambda d: False, rng)
    assert got == [] and drop["not_in_pool"] == 1


def test_exp015_verdict_needs_count_sign_significance_and_an_edge_over_the_control():
    from argus.experiments.exp015 import verdict

    net = lambda mean, p=0.01: {"mean": mean, "p": 0.01, "p_holm": p}
    good = {"trades": 400, "net": net(0.002), "net_2x_slip": 0.001, "vs_control": {"mean": 0.001, "p": 0.01}}
    dev = {"trades": 900, "net": net(0.001)}
    assert verdict(good, dev) == "모의투자 후보"
    assert verdict({**good, "trades": 299}, dev) == "데이터 부족"
    assert verdict({**good, "net": net(-0.001)}, dev) == "기각"
    assert verdict({**good, "net": net(0.002, 0.2)}, dev) == "근거 부족"
    assert verdict({**good, "vs_control": {"mean": -0.001, "p": 0.01}}, dev) == "근거 부족"      # no better than a random entry with the same levels
    assert verdict({**good, "net_2x_slip": -0.0001}, dev) == "근거 부족"
    assert verdict(good, {"trades": 900, "net": net(-0.001)}) == "근거 부족"


# ---- EXP-016 ----

def _panel16(days=70, n=30):
    """n markets with flat price 1000 and traded value falling with the market index (market 0 is the most traded)."""
    close = np.full((days, n), 1000.0)
    volume = np.tile(np.linspace(5e6, 2e6, n), (days, 1))          # value = 5e9 .. 2e9 KRW a day
    return {"open": close.copy(), "close": close, "volume": volume, "markets": [f"KRW-M{j}" for j in range(n)]}


def test_exp016_groups_rank_by_prior_value_and_need_history_value_and_size():
    from argus.experiments import exp016

    p = _panel16()
    g = exp016.groups(p, 65)
    assert g["top"].tolist() == list(range(20)) and g["lower"].tolist() == list(range(20, 30))
    assert exp016.groups(p, 59) == {}                                 # fewer than 60 days of history
    p["volume"][64, 0] *= 1000                                        # day 64 is inside the window of day 65
    p["volume"][65, 29] *= 1000                                       # day 65 itself must not count
    assert exp016.groups(p, 65)["top"][0] == 0 and exp016.groups(p, 65)["lower"][-1] == 29
    p["volume"][40, 5] = np.nan                                       # a missing day in the window drops the market
    p["volume"][:, 28] = 500.0                                        # 0.5e6 KRW a day: below the value floor
    p["close"][:30, 27] = np.nan                                      # first candle on day 30: listed only 35 days
    g = exp016.groups(p, 65)
    assert 5 not in g["top"] and "lower" not in g                     # 6 markets left for the lower group: below the minimum of 10
    assert len(g["top"]) == 20 and not {27, 28} & set(g["top"].tolist())


def test_exp016_picks_take_the_extreme_fifth_of_yesterdays_return():
    from argus.experiments import exp016

    p = _panel16(days=10, n=10)
    p["close"][8] = 1000 * (1 + np.array([0.05, -0.04, 0.01, -0.09, 0.02, 0.07, -0.01, 0.0, 0.03, -0.02]))
    members = np.arange(10)
    assert exp016.picks(p, 9, members, "reversal").tolist() == [3, 1]
    assert exp016.picks(p, 9, members, "momentum").tolist() == [5, 0]
    p["close"][7, 3] = np.nan                                         # no signal for market 3: 9 left, a fifth is one name
    assert exp016.picks(p, 9, members, "reversal").tolist() == [1]


def test_exp016_day_return_charges_both_sides_and_skips_missing_opens():
    from argus.experiments import exp016

    p = _panel16(days=5, n=3)
    p["open"][2] = [1000.0, 2000.0, 1000.0]
    p["open"][3] = [1100.0, 1900.0, np.nan]
    r = exp016.day_returns(p, 2, np.array([0, 1, 2]))
    assert r["names"] == 2 and r["skipped"] == 1 and r["gross"] == pytest.approx((0.10 - 0.05) / 2)
    side = 0.0005 + 0.001                                             # 1 KRW tick at these prices is 0.05~0.1%: use each exactly
    a = 1100 * (1 - (0.0005 + 1 / 1100)) / (1000 * (1 + side)) - 1
    b = 1900 * (1 - (0.0005 + 1 / 1900)) / (2000 * (1 + (0.0005 + 1 / 2000))) - 1
    assert r["net"] == pytest.approx((a + b) / 2) and r["net2"] < r["net"] < r["gross"]
    assert exp016.day_returns(p, 2, np.array([2])) is None


def test_exp016_verdict_rules():
    from argus.experiments.exp016 import verdict

    net = lambda mean, p=0.01: {"mean": mean, "p": 0.01, "p_holm": p}
    good = {"days": 700, "net": net(0.002), "net_2x_slip": 0.001, "excess": {"mean": 0.001, "p": 0.01}}
    dev = {"days": 2000, "net": net(0.001)}
    assert verdict(good, dev) == "모의투자 후보"
    assert verdict({**good, "days": 299}, dev) == "데이터 부족"
    assert verdict({**good, "net": net(0.0)}, dev) == "기각"
    assert verdict({**good, "excess": {"mean": 0.001, "p": 0.3}}, dev) == "근거 부족"      # no better than holding the whole group
    assert verdict({**good, "net": net(0.002, 0.06)}, dev) == "근거 부족"
    assert verdict(good, {"days": 2000, "net": net(-0.001)}) == "근거 부족"


def test_exp015_control_enters_only_on_days_that_pass_the_same_filter():
    from datetime import date

    from argus.experiments import exp015

    n = 96 * 3                                                              # three days of 15-minute bars from 2018-01-01
    b = _b([100.0] * n, [100.5] * n, [99.5] * n)
    b["low"][98:192] = 90.0                                                 # almost any entry on the second day is stopped out
    sig = {"cell": "D", "bar": 2, "target": 105.0, "stop": 95.0, "name": "double_bottom"}
    for seed in range(8):
        got, _ = exp015.market_trades(b, 1, 2, [sig], lambda d: d != date(2018, 1, 2), np.random.default_rng(seed))
        assert got[0]["control"] == pytest.approx(got[0]["net"])            # flat prices on allowed days: control ends like the trade, by time


# ---- EXP-017 ----

def test_exp017_signal_uses_only_settlements_up_to_midnight_and_needs_all_nine():
    from datetime import date

    from argus.experiments import exp017

    day = date(2021, 3, 10)
    last = (day - exp017.EPOCH).days * 3                                   # the 00:00 UTC slot of that day
    rows = [((last - k) * exp017.SLOT_MS + (3 if k % 2 else 0), 0.0001 * (k + 1)) for k in range(9)]    # a few ms of jitter
    rows.append(((last + 1) * exp017.SLOT_MS, 9.9))                        # the 08:00 settlement of the same day: not yet known
    f = exp017.signal(rows, [day, date(2021, 3, 11)], 9)
    assert f[0] == pytest.approx(0.0001 * 5) and np.isnan(f[1])            # the next day lacks two of its nine
    assert np.isnan(exp017.signal(rows[1:], [day], 9)[0])                  # the midnight settlement itself is missing
    assert exp017.months("2020-11", "2021-02") == ["2020-11", "2020-12", "2021-01", "2021-02"]


def test_exp017_flags_compare_with_the_past_year_only():
    from argus.experiments import exp017

    cfg = {**exp017.CONFIG, "window_days": 20, "min_window": 10}
    f = np.concatenate([np.linspace(0.0, 1.0, 20), [5.0, 0.5, -3.0, 1.2]])
    fl = exp017.flags(f, cfg)
    assert not fl["high"][:10].any() and not fl["low"][:10].any()          # too little history
    assert fl["high"][20] and not fl["low"][20]
    assert not fl["high"][21] and not fl["low"][21]
    assert fl["low"][22] and not fl["high"][22]
    assert fl["high"][23]                                                  # 1.2 is above the 90th percentile of the 20 values before it
    later = f.copy(); later[23] = 100.0                                    # a future value does not change an earlier flag
    assert (exp017.flags(later, cfg)["high"][:23] == fl["high"][:23]).all()


def test_exp017_forward_return_difference_runs_and_verdict():
    from argus.experiments import exp017

    assert exp017.forward(np.array([100.0, 110.0, 121.0, 133.1]), 2).tolist()[:2] == pytest.approx([0.21, 0.21])
    assert np.isnan(exp017.forward(np.array([100.0, 110.0, 121.0]), 2)[1:]).all()
    days = np.arange(400)
    flag = np.zeros(400, bool); flag[[10, 11, 12, 50, 200, 201]] = True
    assert exp017.runs(flag, days) == 3
    rng = np.random.default_rng(0)
    ret = rng.normal(0, 0.01, 400)
    big = np.zeros(400, bool); big[::4] = True
    ret[big] -= 0.03
    s = exp017.summarise(ret, big, days)
    assert s["flagged"] == 100 and s["diff"] == pytest.approx(-0.03, abs=0.004) and s["p"] < 0.01 and s["ci_high"] < 0
    assert s["p5_flagged"] < s["p5_other"]
    none = exp017.summarise(ret, np.zeros(400, bool), days)
    assert "diff" not in none and exp017.verdict(none, s) == "데이터 부족"
    good = {**s, "p_holm": 0.01}
    assert exp017.verdict(good, s) == "패턴 지지"
    assert exp017.verdict(good, {**s, "diff": 0.01}) == "근거 부족"          # the sign flipped between the two segments
    assert exp017.verdict({**good, "p_holm": 0.2}, s) == "근거 부족"
    assert exp017.verdict({**good, "flagged": 59}, s) == "데이터 부족"


# ---- EXP-018 ----

def test_exp018_listings_excess_returns_and_dropped_events():
    from datetime import UTC, datetime, timedelta

    from argus.experiments import exp018

    days = 80
    d0 = datetime(2023, 12, 1, tzinfo=UTC)
    o = np.full((days, 4), np.nan)
    o[:, 0] = 100.0 * 1.01 ** np.arange(days)                 # the benchmark rises 1% a day
    o[10:, 1] = 50.0                                           # listed on day 10, flat afterwards
    o[40:, 2] = 10.0 * 1.01 ** np.arange(days - 40)            # listed on day 40 (2024-01-10), moves with the benchmark
    o[:, 3] = 7.0                                              # has a candle from the first day of the panel: listed before the range
    p = {"dates": [d0 + timedelta(days=i) for i in range(days)], "markets": ["KRW-BTC", "KRW-NEW", "KRW-LATE", "KRW-OLD"], "open": o}
    cfg = {**exp018.CONFIG, "listed": ["2023-12-05", "2025-12-01"]}
    assert exp018.listings(p, cfg) == [(1, 10), (2, 40)]       # the benchmark and the market seen before the range are left out
    e = exp018.excess(p, 1, 10, 1, 8, 0)
    assert e == pytest.approx(1.0 - 1.01 ** 7)                 # flat coin against a rising benchmark, days 11 to 18
    assert exp018.excess(p, 2, 40, 1, 31, 0) == pytest.approx(0.0)
    assert exp018.excess(p, 2, 40, 31, 61, 0) is None          # would need day 101: past the data
    o[45, 2] = np.nan
    assert exp018.excess(p, 2, 40, 5, 31, 0) is None           # a missing open is not bridged


def test_exp018_month_blocks_and_verdict():
    from argus.experiments import exp018

    rng = np.random.default_rng(1)
    x = rng.normal(-0.10, 0.2, 120)
    month = np.repeat(np.arange(24), 5)
    s = exp018.summarise(list(zip(x.tolist(), month.tolist())), dropped=3)
    assert s["events"] == 120 and s["dropped"] == 3 and s["months"] == 24 and s["ci_high"] < 0 and s["p"] < 0.01
    assert s["q25"] < s["median"] < s["q75"] and 0.5 < s["negative_share"] < 0.9
    one = exp018.summarise([(0.1, 5), (0.2, 5)], 0)
    assert one["p"] is None and exp018.verdict({**one, "events": 40}, s) == "데이터 부족"   # one month only: no interval
    good = {**s, "p_holm": 0.01}
    assert exp018.verdict(good, s) == "패턴 지지"
    assert exp018.verdict(good, {**s, "mean": 0.05}) == "근거 부족"
    assert exp018.verdict({**good, "p_holm": 0.06}, s) == "근거 부족"
    assert exp018.verdict({**good, "events": 29}, s) == "데이터 부족"
    assert exp018.summarise([], 2) == {"events": 0, "dropped": 2}


def test_exp018_peer_excess_uses_only_markets_seasoned_by_the_event_day():
    from argus.experiments import exp018

    days = 300
    o = np.full((days, 4), np.nan)
    o[:, 0] = 100.0                                            # benchmark, flat
    o[:, 1] = 10.0 * 1.001 ** np.arange(days)                  # seasoned peer, rises 0.1% a day
    o[150:, 2] = 5.0 * 0.99 ** np.arange(150)                  # listed on day 150: too young to be a peer on day 200
    o[200:, 3] = 1.0                                           # the event
    seen = np.isfinite(o)
    firsts = np.where(seen.any(axis=0), seen.argmax(axis=0), -1)
    got = exp018.peer_excess({"open": o}, 200, 1, 31, 0, firsts)
    assert got == pytest.approx(1.001 ** 30 - 1)               # only market 1 counts; the benchmark is not its own peer
    assert exp018.peer_excess({"open": o}, 200, 31, 161, 0, firsts) is None      # past the data
    assert exp018.peer_excess({"open": o}, 100, 1, 31, 0, firsts) is None        # no market had 180 days of history by day 100


# ---- EXP-019 ----

def test_exp019_rate_is_the_last_one_dated_before_the_day_and_expires():
    from datetime import date

    from argus.experiments import exp019

    rows = [("2024-03-01", 1300.0), ("2024-03-04", 1310.0), ("2024-03-05", 1320.0)]
    days = [date(2024, 3, 1), date(2024, 3, 2), date(2024, 3, 4), date(2024, 3, 5), date(2024, 3, 15), date(2024, 3, 16)]
    fx = exp019.fx_before(rows, days, 10)
    assert np.isnan(fx[0])                                    # nothing is dated before the first day
    assert fx[1] == 1300.0 and fx[2] == 1300.0                # the rate of the 4th is not known at 00:00 UTC on the 4th
    assert fx[3] == 1310.0 and fx[4] == 1320.0                # ten days old: still used
    assert np.isnan(fx[5])                                    # eleven days old: dropped
    p = exp019.premium(np.array([1.05e8, np.nan]), np.array([70_000.0, 70_000.0]), np.array([1400.0, 1400.0]))
    assert p[0] == pytest.approx(1.05e8 / (70_000 * 1400) - 1) and np.isnan(p[1])


def test_binance_daily_files_and_fred_rows_are_parsed_and_2026_is_refused(tmp_path):
    from argus.data import binance, fred

    text = "open_time,open,high,low,close\n1704067200000,42283.58,1,1,1\n1735689600000000,93576.00,1,1,1\n"
    assert binance.parse_daily(text) == [("2024-01-01", 42283.58), ("2025-01-01", 93576.0)]      # ms and microseconds, header skipped
    with pytest.raises(ValueError):
        binance.fetch_daily(tmp_path, ["BTCUSDT"], ["2026-01"])
    with pytest.raises(ValueError):
        fred.fetch(tmp_path, "DEXKOUS", "2025-01-01", "2026-01-31")
    csv = "observation_date,DEXKOUS\n2025-12-30,1440.1\n2025-12-25,.\n2025-12-24,\n2025-12-23,1450.5\n2026-01-02,1460.0\n"
    assert fred.parse(csv) == [("2025-12-23", 1450.5), ("2025-12-30", 1440.1)]                  # holidays skipped, 2026 dropped, sorted


# ---- EXP-020 ----

def test_exp020_measures_the_new_market_against_seasoned_ones(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from argus.experiments import exp009, exp020

    days = 460
    d0 = datetime(2023, 6, 1, tzinfo=UTC)
    o = np.full((days, 3), np.nan)
    o[:, 0] = 100.0                                            # benchmark, flat
    o[:, 1] = 10.0 * 1.001 ** np.arange(days)                  # seasoned market, +0.1% a day
    o[250:, 2] = 5.0 * 0.999 ** np.arange(days - 250)          # listed on day 250 (2024-02-06), -0.1% a day
    panel = {"dates": [d0 + timedelta(days=i) for i in range(days)], "markets": ["KRW-BTC", "KRW-OLD", "KRW-NEW"], "open": o}
    monkeypatch.setattr(exp009, "load_panel", lambda path: panel)
    res = exp020.run(tmp_path)
    assert res["listings"] == 2 and [c["window"] for c in res["cells"]] == ["d61_91", "d91_121", "d121_181"]     # the panel starts inside the range, so the old market counts too
    first = res["cells"][0]["val"]
    assert first["events"] == 1 and first["mean"] == pytest.approx(0.999 ** 30 - 1.001 ** 30)      # new minus seasoned over 30 days
    assert first["peer_excess_mean"] == pytest.approx(1.001 ** 30 - 1) and first["btc_excess_mean"] == pytest.approx(0.999 ** 30 - 1)
    last = res["cells"][2]["val"]
    assert last["events"] == 1 and last["mean"] == pytest.approx(0.999 ** 60 - 1.001 ** 60)        # day 431 is still inside the data
    assert res["cells"][0]["dev"] == {"events": 0, "dropped": 1}      # the old market has no seasoned market to compare with
    assert all(c["verdict"] == "데이터 부족" for c in res["cells"])


# ---- EXP-021 ----

def test_exp021_daily_sums_and_description():
    from argus.experiments import exp021

    H8 = 8 * 3600 * 1000
    day0 = 1704067200000                                      # 2024-01-01 00:00 UTC
    rows = [(day0 + k * H8, 0.0001) for k in range(3)] + [(day0 + 3 * H8, -0.0002), (day0 + 4 * H8, -0.0002)]
    rows.append((1767225600000, 0.5))                          # 2026-01-01: never used
    days, x, n = exp021.daily_sums(rows)
    assert days == ["2024-01-01", "2024-01-02"] and x == pytest.approx([0.0003, -0.0004]) and list(n) == [3, 2]
    assert exp021.longest_negative_run(np.array([1, -1, -1, 2, -1.0])) == 2
    d = exp021.describe(np.full(365, 0.0003))
    assert d["annual"] == pytest.approx(0.1095) and d["annual_on_capital"] == pytest.approx(0.073) and d["positive_share"] == 1.0
    assert d["annual_after_one_entry"] == pytest.approx(0.1095 - 0.0041) and d["annual_after_monthly"] == pytest.approx(0.1095 - 12 * 0.0041)
    assert d["worst_30d"] == pytest.approx(0.009) and d["longest_negative_run"] == 0
    assert exp021.describe(np.array([])) == {"days": 0}


# ---- EXP-022 ----

def test_exp022_picks_by_last_month_and_charges_turnover():
    from argus.experiments import exp022

    cfg = {**exp022.CONFIG, "top": 1, "min_pool": 2, "bootstrap": 200}
    assert exp022.prev_month("2024-01") == "2023-12" and exp022.prev_month("2024-03") == "2024-02"
    def month(m, v):                                         # two days with the same rate
        return {m: {f"{m}-01": v, f"{m}-02": v}}
    daily = {"AUSDT": {**month("2023-12", 0.002), **month("2024-01", 0.001), **month("2024-02", 0.003)},
             "BUSDT": {**month("2023-12", 0.001), **month("2024-01", 0.004), **month("2024-02", -0.001)},
             "CUSDT": {**month("2024-02", 0.009)}}           # no earlier month: never in the pool
    elig = {"2024-01": {"AUSDT", "BUSDT"}, "2024-02": {"AUSDT", "BUSDT", "CUSDT"}}
    rows = exp022.simulate(daily, elig, ["2024-01", "2024-02"], cfg)
    assert [r["picks"] for r in rows] == [["AUSDT"], ["BUSDT"]] and [r["pool"] for r in rows] == [2, 2]
    assert rows[0]["gross"] == pytest.approx(0.002) and rows[0]["turnover"] == 1.0
    assert rows[0]["net"] == pytest.approx(0.002 - 0.0061) and rows[0]["pool_mean"] == pytest.approx(0.005)
    assert rows[1]["gross"] == pytest.approx(-0.002) and rows[1]["day_ret"] == pytest.approx([-0.001, -0.001])
    s = exp022.summarise(rows, cfg)
    assert s["months"] == 2 and s["verdict"] == "근거 부족" and s["negative_months"] == 2 and s["mean_turnover"] == 1.0
    assert exp022.summarise([], cfg)["verdict"] == "데이터 부족"
    assert exp022.spearman([1, 2, 3], [10, 20, 30]) == pytest.approx(1.0) and exp022.spearman([1, 2], [2, 1]) is None


# ---- EXP-023 ----

def test_exp023_event_hedge_funding_stop_and_drops():
    from argus.experiments import exp023

    cfg = exp023.CONFIG
    days = exp023._days("2024-01-10", 9)                       # listing day, then entry .. exit for a 7-day hold
    alt = {d: (100.0, 101.0, 99.0, 100.0) for d in days}
    alt[days[8]] = (80.0, 81.0, 79.0, 80.0)                     # exit day opens 20% lower
    btc = {d: (50_000.0, 50_500.0, 49_500.0, 50_000.0) for d in days}
    btc[days[8]] = (51_000.0, 51_000.0, 51_000.0, 51_000.0)     # the hedge gains 2%
    af, bf = {d: 0.001 for d in days}, {d: 0.0003 for d in days}
    r, why = exp023.event(alt, btc, af, bf, days[0], 7, None)
    assert why == "" and r["days_held"] == 7 and not r["stopped"]
    assert r["funding"] == pytest.approx(7 * 0.0007) and r["gross"] == pytest.approx(0.20 + 0.02 + 0.0049)
    assert r["pnl"] == pytest.approx(r["gross"] - exp023.cost()) and exp023.cost() == pytest.approx(0.0046) and exp023.cost(cfg, 2.0) == pytest.approx(0.0070)
    assert r["mae"] == pytest.approx(0.01)
    spike = dict(alt)
    spike[days[3]] = (100.0, 160.0, 99.0, 150.0)                # third day of the hold: the high passes 1.5x
    s, _ = exp023.event(spike, btc, af, bf, days[0], 7, 1.5)
    assert s["stopped"] and s["days_held"] == 3 and s["gross"] == pytest.approx(-(1.5 * 1.02 - 1) + 0.0 + 3 * 0.0007)
    assert exp023.event(spike, btc, af, bf, days[0], 7, None)[0]["mae"] == pytest.approx(0.60)
    gap = dict(alt)
    gap[days[2]] = (170.0, 180.0, 165.0, 170.0)                 # opens above the stop: closed at the open
    assert exp023.event(gap, btc, af, bf, days[0], 7, 1.5)[0]["gross"] == pytest.approx(-0.70 + 2 * 0.0007)
    assert exp023.event({d: v for d, v in alt.items() if d != days[4]}, btc, af, bf, days[0], 7, None) == (None, "bar missing")
    assert exp023.event(alt, btc, {d: v for d, v in af.items() if d != days[4]}, bf, days[0], 7, None) == (None, "funding missing")
    assert exp023.eligible("ADAUSDT") and not exp023.eligible("BTCUSDT") and not exp023.eligible("ETHUSDT_240329") and not exp023.eligible("ADAUSDC")
    assert exp023.next_months("2025-11", 3) == ["2025-11", "2025-12"] and exp023.holm([0.01, None, 0.04, 0.03]) == [pytest.approx(0.03), None, pytest.approx(0.06), pytest.approx(0.06)]


def test_exp023_verdict_and_summary():
    from argus.experiments import exp023

    cfg = {**exp023.CONFIG, "bootstrap_n": 300}
    rows = [{"first_day": f"2024-{1 + i % 6:02d}-05", "pnl": 0.05 if i % 4 else -0.02, "gross": 0.0, "funding": 0.001, "unhedged": 0.0, "mae": 0.1 * (i % 5), "stopped": False}
            for i in range(120)]
    s = exp023.summarise(rows, cfg)
    assert s["events"] == 120 and s["mean"] == pytest.approx(0.0325) and s["win"] == 0.75 and s["worst"] == -0.02 and s["months"] == 6
    assert s["mean_slip2"] == pytest.approx(0.0325 - 0.0024) and s["p"] < 0.05 and s["by_year"] == {"2024": [120, pytest.approx(0.0325)]}
    assert exp023.verdict({"events": 50, "mean": 0.01}, s, 0.01, cfg) == "모의투자 후보"
    assert exp023.verdict({"events": 50, "mean": -0.01}, s, 0.01, cfg) == "근거 부족"
    assert exp023.verdict({"events": 50, "mean": 0.01}, {**s, "mean": -0.001}, 0.01, cfg) == "기각"
    assert exp023.verdict({"events": 50, "mean": 0.01}, {**s, "events": 99}, 0.01, cfg) == "데이터 부족"
    assert exp023.summarise([], cfg) == {"events": 0}


# ---- EXP-024 ----

def test_bybit_book_trades_and_tick():
    from argus.data import bybit

    msgs = [{"type": "snapshot", "ts": 1000, "data": {"b": [["9.98", "5"], ["9.99", "2"]], "a": [["10.01", "3"], ["10.00", "4"]]}},
            {"type": "delta", "ts": 1100, "data": {"b": [["9.99", "0"], ["9.97", "1"]], "a": [["10.00", "6"]]}},
            {"type": "snapshot", "ts": 1200, "data": {"b": [["9.90", "1"]], "a": [["10.10", "1"]]}}]
    ev = list(bybit.book_events(msgs, depth=2))
    assert ev[0] == (1000, 0, [(9.99, 2.0), (9.98, 5.0)], [(10.0, 4.0), (10.01, 3.0)])
    assert ev[1] == (1100, 0, [(9.98, 5.0), (9.97, 1.0)], [(10.0, 6.0), (10.01, 3.0)])
    assert ev[2] == (1200, 0, [(9.9, 1.0)], [(10.1, 1.0)])                    # a snapshot replaces the book
    deep = msgs[:1] + [{"type": "delta", "ts": 1050, "data": {"b": [["9.00", "7"]], "a": []}}]
    assert len(list(bybit.book_events(deep, depth=2))) == 1                     # a change below the shown levels emits nothing
    assert bybit.min_gap(msgs) == pytest.approx(0.01)
    text = "timestamp,symbol,side,size,price,tickDirection\n1748736077.3014,X,Sell,168,0.04575,MinusTick\n1748736069.1294,X,Buy,845,0.04578,PlusTick\n"
    assert bybit.parse_trades(text) == [(1748736069129, 1, 0.04578, 845.0, True), (1748736077301, 1, 0.04575, 168.0, False)]
    with pytest.raises(ValueError):
        bybit.fetch_day(".", "TRXUSDT", "2026-01-01")
    with pytest.raises(ValueError):
        bybit.daily("TRXUSDT", "2025-12-01", "2026-01-05")


def test_exp024_pick_fees_strict_fill_and_verdict():
    from argus.experiments import exp008, exp024

    cfg = exp024.CONFIG
    assert exp024.days("dev")[0] == "2024-01-01" and exp024.days("val")[-1] == "2025-12-01" and len(exp024.days("val")) == 12
    census = {"WIDE": {"tick": 0.0001, "days": {"2024-12-31": [0.1, 5e6]}}, "THIN": {"tick": 0.0001, "days": {"2024-12-31": [0.1, 5e5]}},
              "FINE": {"tick": 0.0001, "days": {"2024-12-31": [1.0, 9e7]}}, "WIDE2": {"tick": 0.001, "days": {"2024-12-31": [1.0, 9e6]}},
              "NEW": {"tick": 0.001, "days": {"2025-01-01": [1.0, 9e9]}}}
    assert exp024.pick(census, "2025-01-01") == ["WIDE2", "WIDE"]                  # turnover and tick floors, yesterday's bar only
    assert exp024.net({"entry_px": 100.0, "exit_px": 100.1, "how": "limit"}) == pytest.approx(0.001 - 0.0004)
    assert exp024.net({"entry_px": 100.0, "exit_px": 100.0, "how": "timeout"}) == pytest.approx(-0.00075)
    book = lambda ts, bid, ask: (ts, 0, [(bid, 10.0)], [(ask, 10.0)])
    ev = [book(0, 100.0, 100.1), (1000, 1, 100.0, 11.0, False),                     # sells at my bid use the queue up
          book(2000, 100.0, 100.1), (3000, 1, 100.1, 11.0, True), book(4000, 100.0, 100.1)]
    assert len(exp008.replay(ev)["trips"]) == 1 and exp008.replay(ev, strict=True)["trips"] == []
    through = [book(0, 100.0, 100.1), (1000, 1, 99.9, 1.0, False), book(2000, 100.0, 100.1), (3000, 1, 100.2, 1.0, True), book(4000, 100.0, 100.1)]
    assert len(exp008.replay(through, strict=True)["trips"]) == 1                  # a trade through the price fills in both
    day = exp024.replay_day(ev)
    assert day["nets"] == [pytest.approx(0.001 - 0.0004)] and day["limit"] == [True] and day["attempts"] >= 1
    small = {**cfg, "bootstrap_n": 300}
    cells = [{"normal": {"attempts": 40, "entry_fills": 25, "nets": [0.0004] * 15 + [-0.0001] * 5, "limit": [True] * 15 + [False] * 5},
              "strict": {"attempts": 40, "entry_fills": 10, "nets": [0.0002] * 8, "limit": [True] * 8}} for _ in range(16)]
    s = exp024.summarise(cells, small)
    assert s["n"] == 320 and s["symbol_days"] == 16 and s["mean"] == pytest.approx(0.000275) and s["entry_fill_rate"] == 0.625 and s["limit_share"] == 0.75
    assert s["net_timeout"] == pytest.approx(-0.0001) and s["strict_n"] == 128 and s["p"] < 0.05
    assert exp024.verdict({"mean": 0.0001}, s, small) == "모의투자 후보" and exp024.verdict({"mean": -0.0001}, s, small) == "근거 부족"
    assert exp024.verdict({"mean": 0.0001}, {**s, "strict_mean": -0.0001}, small) == "근거 부족"
    assert exp024.verdict({"mean": 0.0001}, {**s, "mean": -0.0001}, small) == "기각"
    assert exp024.verdict({"mean": 0.0001}, {**s, "symbol_days": 14}, small) == "데이터 부족" and exp024.verdict({"mean": 0.0001}, {**s, "n": 299}, small) == "데이터 부족"
    assert exp024.boot([[], []], small)["n"] == 0


# ---- EXP-025 ----

def test_exp025_forward_listing_status_and_no_interim_look(tmp_path):
    from argus.experiments import exp023, exp025

    assert exp025.is_forward(["2027-01", "2027-02"]) and not exp025.is_forward(["2026-12", "2027-01"]) and not exp025.is_forward([])
    assert exp025.status("2026-12-30", "2027-06-30") == "early"
    assert exp025.status("2027-01-10", "2027-02-09") == "pending" and exp025.status("2027-01-10", "2027-02-10") == "ready"   # exit bar is 31 days after the first bar
    assert exp025.status("2027-01-10", None) == "pending"
    assert exp025.months_from("2027-01-01", "2027-03-15") == ["2027-01", "2027-02", "2027-03"]
    good = {"events": 100, "mean": 0.03, "p": 0.01, "mean_slip2": 0.027}
    assert exp025.verdict(good) == "모의투자 후보" and exp025.verdict({**good, "events": 99}) == "데이터 부족"
    assert exp025.verdict({**good, "mean": -0.01}) == "기각" and exp025.verdict({**good, "p": 0.2}) == "근거 부족"
    res = exp025.run(tmp_path, today="2027-03-15")                       # nothing on disk yet
    assert res["events"] == 0 and res["verdict"] == "데이터 부족" and "summary" not in res
    text = exp025.render(res)
    assert "100건이 되기 전에는 손익을 계산하지 않는다" in text and "평균" not in text
    assert exp023.next_months("2025-11", 4) == ["2025-11", "2025-12"] and exp023.next_months("2026-12", 3) == ["2027-01", "2027-02"]


def test_binance_refuses_2026_and_allows_later(tmp_path):
    from argus.data import binance

    with pytest.raises(ValueError):
        binance.fetch_um_daily(tmp_path, "ADAUSDT", ["2026-06"])
    p = binance.um_daily_path(tmp_path, "ADAUSDT", "2027-01")
    p.parent.mkdir(parents=True)
    p.with_suffix(".missing").write_text("404", encoding="utf-8")
    assert binance.fetch_um_daily(tmp_path, "ADAUSDT", ["2027-01"]) == {"downloaded": 0, "already_there": 1, "missing": 0}   # reaches the cache, no refusal


def test_exp025_counts_a_2027_listing_end_to_end(tmp_path):
    """Bars and funding of 2027 on disk must reach the event: a year filter once dropped everything after 2025."""
    import io, json, zipfile
    from datetime import UTC
    from argus.data import binance
    from argus.experiments import exp021, exp025

    def put(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("x.csv", text)
        path.write_bytes(buf.getvalue())

    ms = lambda day, hour=0: int(datetime.fromisoformat(day).replace(tzinfo=UTC, hour=hour).timestamp() * 1000)
    days = lambda month, n: [f"{month}-{d:02d}" for d in range(1, n + 1)]
    for month, n in (("2027-01", 31), ("2027-02", 28)):
        put(binance.um_daily_path(tmp_path, "BTCUSDT", month), "\n".join(f"{ms(d)},100,101,99,100" for d in days(month, n)))
        put(binance.funding_path(tmp_path, "BTCUSDT", month), "\n".join(f"{ms(d, 8)},8,0.0001" for d in days(month, n)))
        put(binance.um_daily_path(tmp_path, "NEWUSDT", month), "\n".join(f"{ms(d)},10,10.5,9.5,10" for d in days(month, n) if d >= "2027-01-05"))
        put(binance.funding_path(tmp_path, "NEWUSDT", month), "\n".join(f"{ms(d, 8)},8,0.0005" for d in days(month, n) if d >= "2027-01-05"))
    manifest = tmp_path / "external" / "binance" / "um_daily" / "_listing_forward.json"
    manifest.write_text(json.dumps({"NEWUSDT": ["2027-01", "2027-02"], "OLDUSDT": ["2026-12", "2027-01"]}), encoding="utf-8")
    assert exp021.daily_sums([(ms("2027-01-05", 8), 0.001), (ms("2026-06-01", 8), 0.001)])[0] == ["2027-01-05"]
    res = exp025.run(tmp_path, today="2027-03-02")
    assert (res["events"], res["pending"], res["dropped"]) == (1, 0, 0) and "summary" not in res and res["last_data_day"] == "2027-02-28"
    early = exp025.run(tmp_path, today="2027-01-20")                      # asked before the 30 days exist: pending, never dropped
    assert (early["events"], early["dropped"]) in {(1, 0), (0, 0)}
    mark = binance.um_daily_path(tmp_path, "NEWUSDT", "2027-03").with_suffix(".missing")
    mark.write_text("404", encoding="utf-8")
    exp025.ask_again(tmp_path, "NEWUSDT", ["2027-03"])
    assert not mark.exists()
