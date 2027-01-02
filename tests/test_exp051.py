"""EXP-051: abnormal own volume and the next day's return. The calculation, not the result."""
import numpy as np
import pytest

from argus.experiments import exp016, exp051


def _panel(days=70, n=30):
    """n markets, flat price 1000, volume 5e6 a day with a small sawtooth so every market has a standard deviation."""
    close = np.full((days, n), 1000.0)
    volume = np.full((days, n), 5e6) + (np.arange(days) % 2)[:, None] * 1e4
    return {"open": close.copy(), "close": close.copy(), "volume": volume, "markets": [f"KRW-M{j}" for j in range(n)]}


def test_config_takes_the_universe_and_segments_of_exp016_and_fixes_the_rest():
    c, e = exp051.CONFIG, exp016.CONFIG
    assert all(c[k] == e[k] for k in ("segments", "window_days", "min_listed_days", "min_value_krw", "share", "block_days", "bootstrap_n", "min_days", "alpha"))
    assert c["signal_days"] == 30 and c["min_names"] == 20 and c["terciles"] == 3 and c["seed"] == 20261231
    assert c["segments"]["val"][1] == "2026-01-01"                      # nothing from 2026


def test_universe_is_one_group_with_the_same_entry_rule():
    p = _panel()
    assert exp051.universe(p, 65).tolist() == list(range(30))
    assert len(exp051.universe(p, 59)) == 0                             # under 60 days of history
    p["volume"][40, 3] = np.nan                                         # a missing day inside the 30 before day 65
    assert 3 not in exp051.universe(p, 65)
    p["volume"][:, 7] = 5e5                                             # 5e8 KRW a day: under the floor
    assert 7 not in exp051.universe(p, 65)


def test_signal_is_yesterday_against_the_thirty_days_before_it():
    p = _panel()
    d, m = 65, np.arange(30)
    ref = p["volume"][d - 31:d - 1, 0].copy()
    p["volume"][d - 1, 0] = ref.mean() + 3 * ref.std(ddof=1)            # day d-1 sits three sample deviations up
    p["volume"][d, 0] = 9e9                                             # day d itself is not known at its open
    kept, sig = exp051.signal(p, d, m)
    assert kept.tolist() == list(range(30)) and sig[0] == pytest.approx(3.0)
    assert sig[1] == pytest.approx((p["volume"][d - 1, 1] - ref.mean()) / ref.std(ddof=1))


def test_signal_drops_a_market_with_a_gap_or_no_variation():
    p = _panel()
    d = 65
    p["volume"][d - 31, 2] = np.nan                                     # the oldest day of the reference window
    p["volume"][d - 31:d - 1, 4] = 5e6                                  # flat: no standard deviation
    p["volume"][d - 1, 6] = np.nan                                      # no volume yesterday
    kept, sig = exp051.signal(p, d, np.arange(30))
    assert not {2, 4, 6} & set(kept.tolist()) and len(kept) == 27 and len(sig) == 27
    assert len(exp051.signal(p, 30, np.arange(30))[0]) == 0             # 31 days are not there yet


def test_fifths_take_the_floor_at_each_end_and_keep_every_name_once():
    m, sig = np.arange(23), np.arange(23, dtype=float)[::-1]            # market 22 has the lowest signal
    g = exp051.fifths(m, sig)
    assert [len(x) for x in g] == [4, 5, 5, 5, 4]
    assert g[0].tolist() == [22, 21, 20, 19] and g[4].tolist() == [3, 2, 1, 0]
    assert sorted(np.concatenate(g).tolist()) == list(range(23))


def test_day_row_measures_the_next_open_to_open_and_the_matched_difference():
    p = _panel()
    d = 65
    for j in range(6):                                                  # six markets spike yesterday and fall 2% today
        p["volume"][d - 1, j] = 9e6
        p["open"][d + 1, j] = 980.0
    r = exp051.day_row(p, d)
    assert r["names"] == 30 and r["fifths"][4] == pytest.approx(-0.02) and r["fifths"][0] == pytest.approx(0.0)
    assert r["d1"] == pytest.approx(-0.02) and r["all"] == pytest.approx(-0.02 * 6 / 30)
    # yesterday's returns are all zero, so the thirds are markets 0-9, 10-19, 20-29: only the first holds spikes
    top2, rest8 = -0.02, -0.02 * 4 / 8
    assert r["d2"] == pytest.approx((top2 - rest8) / 3)
    p["open"][d + 1, 0] = np.nan                                        # a missing open leaves that name out
    r = exp051.day_row(p, d)
    assert r["skipped"] == 1 and r["fifths"][4] == pytest.approx(-0.02)


def test_day_row_needs_twenty_names_with_a_signal():
    p = _panel(n=19)
    assert exp051.day_row(p, 65) is None
    assert exp051.day_row(_panel(n=20), 65) is not None


def test_verdict_needs_both_differences_negative_and_both_holm_p_values():
    t = lambda mean, p: {"mean": mean, "p": p, "p_holm": p}
    dev = {"days": 900, "d1": t(-0.002, 0.01)}
    good = {"days": 700, "d1": t(-0.003, 0.01), "d2": t(-0.002, 0.03)}
    assert exp051.verdict(good, dev) == "패턴 지지"
    assert exp051.verdict({**good, "days": 299}, dev) == "데이터 부족"
    assert exp051.verdict({**good, "d2": t(-0.002, 0.06)}, dev) == "근거 부족"          # the matched difference is not shown
    assert exp051.verdict({**good, "d2": t(0.001, 0.01)}, dev) == "근거 부족"           # it goes the other way
    assert exp051.verdict({**good, "d1": t(0.003, 0.01)}, dev) == "근거 부족"
    assert exp051.verdict(good, {"days": 900, "d1": t(0.001, 0.5)}) == "근거 부족"      # development has the other sign
    assert exp051.verdict(good, {"days": 0}) == "근거 부족"
    assert exp051.verdict({**good, "d2": {"mean": None, "p": None}}, dev) == "근거 부족"


def test_summary_and_report_run_on_a_small_panel():
    p = _panel(days=120)
    rows = [r for d in range(61, 118) if (r := exp051.day_row(p, d))]
    s = exp051.summarise(rows, {**exp051.CONFIG, "bootstrap_n": 200})
    assert s["days"] == len(rows) == 57 and len(s["fifths"]) == 5 and s["d2_days"] == 57
    res = {"config": exp051.CONFIG, "markets": 30, "last_day": "2025-12-31", "skipped_days": 0, "generated_at": "t",
           "cells": [{"name": "abnormal_volume", "dev": s, "val": {"days": 0}, "verdict": "데이터 부족"}]}
    text = exp051.render(res)
    assert "데이터 부족" in text and "| 개발 | 57 |" in text and "| 검증 | 0 |" in text
