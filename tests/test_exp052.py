"""EXP-052: the EXP-051 sort on perpetuals. Only what differs from EXP-051 is checked here."""
from datetime import date, timedelta

import numpy as np
import pytest

from argus.experiments import exp030, exp051, exp052


def _panel(days=70, n=30):
    close = np.full((days, n), 100.0)
    volume = np.full((days, n), 5e6) + (np.arange(days) % 2)[:, None] * 1e4       # quote volume in USDT
    return {"open": close.copy(), "close": close.copy(), "volume": volume, "first": np.zeros(n, dtype=int)}


def test_config_is_exp051_with_another_market_and_the_same_validation_years():
    c, e = exp052.CONFIG, exp051.CONFIG
    same = ("window_days", "min_listed_days", "signal_days", "min_names", "share", "terciles", "block_days", "bootstrap_n", "seed", "min_days", "alpha")
    assert all(c[k] == e[k] for k in same) and "min_value_krw" not in c
    assert c["segments"]["val"] == e["segments"]["val"] and c["segments"]["dev"] == ["2020-01-01", "2024-01-01"]
    assert c["min_value_usdt"] == 1_000_000.0 and c["excluded_bases"] == exp030.CONFIG["excluded_bases"] and c["last_day"] == "2025-12-31"


def test_pool_needs_thirty_bars_sixty_days_of_listing_and_a_million_a_day():
    p = _panel()
    assert exp052.pool(p, 65).tolist() == list(range(30))
    assert len(exp052.pool(p, 59)) == 0
    p["volume"][40, 3] = np.nan                                         # a missing bar in the 30 days before day 65
    p["volume"][:, 7] = 9e5                                             # under a million a day
    p["first"][9] = 6                                                   # first bar 59 days before day 65
    assert not {3, 7, 9} & set(exp052.pool(p, 65).tolist()) and len(exp052.pool(p, 65)) == 27
    assert 9 in exp052.pool(p, 66)


def test_day_row_takes_the_pool_of_another_market():
    p = _panel()
    for j in range(6):
        p["volume"][64, j] = 9e6
        p["open"][66, j] = 98.0
    r = exp051.day_row(p, 65, exp052.CONFIG, exp052.pool)
    assert r["names"] == 30 and r["d1"] == pytest.approx(-0.02)


def test_rows_stay_inside_the_registered_years():
    p = _panel(days=120)
    days = [date(2025, 10, 20) + timedelta(days=i) for i in range(120)]            # runs into 2026
    got, skipped = exp052.rows(p, days, exp052.CONFIG, exp052.pool)
    assert got and max(r["date"] for r in got) <= date(2025, 12, 31)
    assert skipped == 29                                                            # days 31 to 59: nothing is listed for 60 days yet
    assert min(r["date"] for r in got) == days[60]                                  # the first day with 60 days of listing


def test_gap_is_spot_less_perp_on_shared_validation_days():
    cfg = {**exp052.CONFIG, "bootstrap_n": 200}
    d0 = date(2024, 1, 1)
    perp = [{"d": i, "date": d0 + timedelta(days=i), "d1": -0.001} for i in range(30)]
    spot = [{"d": i, "date": d0 + timedelta(days=i), "d1": -0.004} for i in range(10, 40)]
    g = exp052.gap(perp, spot, cfg)
    assert g["days"] == 20 and g["mean"] == pytest.approx(-0.003)
    assert exp052.gap(perp, [], cfg) == {"days": 0}
    old = [{"d": 0, "date": date(2023, 12, 31), "d1": 0.0}]
    assert exp052.gap(old, old, cfg) == {"days": 0}                                 # development days are not compared


def test_report_shows_the_verdict_and_the_gap():
    p = _panel(days=120)
    rows = [r for d in range(61, 118) if (r := exp051.day_row(p, d, exp052.CONFIG, exp052.pool))]
    s = exp051.summarise(rows, {**exp052.CONFIG, "bootstrap_n": 200})
    res = {"config": exp052.CONFIG, "symbols": 30, "last_day": "2025-12-31", "skipped_days": 3, "generated_at": "t",
           "gap": {"days": 20, "mean": -0.003, "ci_low": -0.004, "ci_high": -0.002, "p": 0.0, "blocks": 3},
           "cells": [{"name": "abnormal_volume_perp", "dev": s, "val": {"days": 0}, "verdict": "데이터 부족"}]}
    text = exp052.render(res)
    assert "데이터 부족" in text and "-0.300%" in text and "20일" in text
    assert "값이 없다." in exp052.render({**res, "gap": {"days": 0}})
