"""The pre-surge measurement: which bars count, which control time is taken, and the arithmetic of each measure."""
from datetime import UTC, datetime, timedelta

import pytest

from argus.experiments import presurge as ps

T0 = datetime(2025, 3, 10, 12, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def _bar(ts, ret):
    return {"ts": ts, "open": 100.0, "close": 100.0 * (1 + ret)}


def test_config_is_the_registered_one():
    c = ps.CONFIG
    assert c["min_bar_return"] == 0.05 and c["bar_minutes"] == 15 and c["quiet_hours"] == 24 and c["before_minutes"] == 360 and c["after_minutes"] == 75
    assert c["control_days"] == [7, 14] and c["max_events"] == 2000 and c["seed"] == 20261231 and c["segments"]["val"] == ["2024-01-01", "2026-01-01"]
    assert ps.CUTOFF == datetime(2026, 1, 1, tzinfo=UTC)


def test_only_the_first_bar_of_a_stretch_counts_and_a_second_bar_restarts_the_wait():
    q = timedelta(minutes=15)
    rows = [_bar(T0, 0.05), _bar(T0 + q, 0.08), _bar(T0 + 2 * q, 0.049), _bar(T0 + timedelta(hours=24, minutes=10), 0.06),
            _bar(T0 + timedelta(hours=49), 0.07), {"ts": T0 + timedelta(hours=80), "open": 0.0, "close": 1.0}]
    assert ps.surge_bars(rows) == [T0, T0 + timedelta(hours=49)]                    # the bar at +24h10m is within a day of the one at +15m
    assert len(ps.all_surge_times(rows)) == 4


def test_control_is_a_week_back_unless_that_day_is_out_or_hot_then_two_weeks():
    week, two = T0 - timedelta(days=7), T0 - timedelta(days=14)
    days = {week.strftime("%Y-%m-%d"), two.strftime("%Y-%m-%d")}
    assert ps.control_time(T0, [T0], days) == week
    assert ps.control_time(T0, [T0, week + timedelta(hours=23)], days) == two       # a surge bar within a day of the first choice
    assert ps.control_time(T0, [T0], {two.strftime("%Y-%m-%d")}) == two             # not eligible that day
    assert ps.control_time(T0, [T0, week, two - timedelta(hours=1)], days) is None


def _minutes(t0, closes, value=1000.0):
    """One candle a minute; closes maps minute offset -> close. Open is the previous close."""
    rows, prev = [], None
    for k in sorted(closes):
        c = closes[k]
        o = prev if prev is not None else c
        rows.append({"ts": (t0 + k * MIN).isoformat(), "open": o, "high": max(o, c), "low": min(o, c), "close": c, "value": value})
        prev = c
    return rows


def test_measures_by_hand_on_a_flat_window_with_a_late_rise():
    closes = {k: 100.0 for k in range(-360, -5)}
    closes.update({-5: 101.0, -4: 102.0, -3: 103.0, -2: 104.0, -1: 105.0})          # five rising minutes
    closes.update({k: 110.0 for k in range(0, 15)})
    closes.update({k: 121.0 for k in range(15, 75)})
    rows = _minutes(T0, closes)
    for r in rows:
        if -5 <= (datetime.fromisoformat(r["ts"]) - T0).total_seconds() // 60 <= -1:
            r["value"] = 4000.0                                                     # four times the usual minute
    f = ps.features(rows, T0)
    assert f["r5"] == pytest.approx(0.05) and f["r15"] == pytest.approx(0.05) and f["r60"] == pytest.approx(0.05) and f["r360"] == pytest.approx(0.05)
    assert f["v5"] == pytest.approx(4.0) and f["v15"] == pytest.approx((5 * 4000 + 10 * 1000) / (15 * 1000))
    assert f["act15"] == 1.0 and f["up15"] == pytest.approx(5 / 15) and f["pos360"] == pytest.approx(1.0)
    assert f["bar"] == pytest.approx(110.0 / 105.0 - 1)                             # the bar opens at the last close before it
    assert f["after60"] == pytest.approx(121.0 / 110.0 - 1)


def test_missing_minutes_are_not_filled():
    closes = {k: 100.0 for k in range(-360, -15)}
    closes.update({-10: 100.0, -3: 102.0})                                          # two candles in the last quarter hour
    f = ps.features(_minutes(T0, closes), T0)
    assert f["act15"] == pytest.approx(2 / 15) and f["up15"] == pytest.approx(1 / 2)
    assert f["r5"] == pytest.approx(0.02) and f["r15"] == pytest.approx(0.02)       # the price before is the last one traded
    assert f["v15"] == pytest.approx(2000.0 / (15 * (345 * 1000.0 / 345)))          # no candle counts as no traded value
    assert f["bar"] is None and f["after60"] is None                                # nothing after t0 in this window
    assert all(v is None for v in ps.features([], T0).values())
    late = ps.features(_minutes(T0, {k: 100.0 for k in range(-100, 0)}), T0)
    assert late["r360"] is None and late["r60"] == pytest.approx(0.0)               # the window starts too late for the six-hour figure


def test_fetch_pages_back_keeps_the_window_and_refuses_2026():
    calls = []

    def fetch(market, unit, to, count):
        calls.append(to)
        rows = [{"candle_date_time_utc": (to - (i + 1) * MIN).strftime("%Y-%m-%dT%H:%M:%S"), "opening_price": 1, "high_price": 1, "low_price": 1,
                 "trade_price": 1, "candle_acc_trade_price": 5} for i in range(count)]
        return rows

    rows = ps.fetch_window("KRW-A", T0, fetch=fetch)
    assert len(rows) == 435 and rows[0]["ts"] == (T0 - 360 * MIN).isoformat() and rows[-1]["ts"] == (T0 + 74 * MIN).isoformat()
    assert calls == [T0 + 75 * MIN, T0 - 125 * MIN, T0 - 325 * MIN]
    with pytest.raises(ValueError):
        ps.fetch_window("KRW-A", datetime(2025, 12, 31, 23, 0, tzinfo=UTC), fetch=fetch)


def test_paired_summary_and_btc_hour():
    ev, ct = [0.03] * 30, [0.01] * 30
    days = [f"2025-01-{i + 1:02d}" for i in range(30)]
    s = ps.paired(ev, ct, days, {**ps.CONFIG, "bootstrap_n": 200})
    assert s["pairs"] == 30 and s["diff"] == pytest.approx(0.02) and s["ci_low"] == pytest.approx(0.02) and s["event_larger"] == 1.0
    few = ps.paired([0.03, None], [0.01, 0.02], ["a", "b"])
    assert few["events"] == 1 and few["pairs"] == 1 and few["diff"] is None
    q = timedelta(minutes=15)
    bars = {T0 - 4 * q: {"open": 100.0, "close": 101.0}, T0 - q: {"open": 103.0, "close": 104.0}}
    assert ps.btc_60(bars, T0) == pytest.approx(0.04) and ps.btc_60({}, T0) is None
