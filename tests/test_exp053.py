"""EXP-053: Upbit signal, perpetual price. Only what is new here is checked; the sort itself is EXP-051's."""
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from argus.experiments import exp051, exp052, exp053


def _panel(days=70, n=30, start=datetime(2024, 1, 1, tzinfo=UTC)):
    close = np.full((days, n), 1000.0)
    volume = np.full((days, n), 5e6) + (np.arange(days) % 2)[:, None] * 1e4
    return {"open": close.copy(), "close": close.copy(), "volume": volume, "markets": [f"KRW-M{j}" for j in range(n)],
            "dates": [start + timedelta(days=i) for i in range(days)]}


def test_config_keeps_the_upbit_signal_and_the_years_of_exp052():
    c = exp053.CONFIG
    assert c["segments"] == exp052.CONFIG["segments"] and c["min_value_krw"] == exp051.CONFIG["min_value_krw"]
    assert all(c[k] == exp051.CONFIG[k] for k in ("signal_days", "min_names", "share", "terciles", "block_days", "bootstrap_n", "seed", "min_days", "alpha"))
    assert c["contract_forms"] == ["{}USDT", "1000{}USDT"]


def test_contract_takes_the_plain_name_first_then_the_thousand_and_nothing_else():
    have = {"BTCUSDT", "1000PEPEUSDT", "1000BTCUSDT", "1000000MOGUSDT", "1MBABYDOGEUSDT"}
    assert exp053.contract("KRW-BTC", have) == "BTCUSDT"
    assert exp053.contract("KRW-PEPE", have) == "1000PEPEUSDT"
    assert exp053.contract("KRW-MOG", have) is None and exp053.contract("KRW-BABYDOGE", have) is None and exp053.contract("KRW-XYZ", have) is None


def test_perp_open_lands_on_the_same_day_and_market_and_leaves_the_rest_empty():
    p = _panel(days=5, n=3)
    p["markets"] = ["KRW-AAA", "KRW-BBB", "KRW-CCC"]
    bars = {"AAAUSDT": {"2024-01-02": (10.0, 11.0, 1e6), "2023-12-31": (9.0, 9.0, 1e6), "2024-01-04": (0.0, 1.0, 1e6)},
            "1000CCCUSDT": {"2024-01-05": (3.0, 3.0, 1e6)}}
    po = exp053.perp_open(p, bars)
    assert po[1, 0] == 10.0 and po[4, 2] == 3.0 and np.isfinite(po).sum() == 2          # a zero open and a day off the grid are dropped


def test_groups_come_from_upbit_and_returns_from_each_price():
    p = _panel()
    d = 65
    po = np.full(p["open"].shape, 50.0)
    for j in range(6):                                                  # six markets spike on Upbit yesterday
        p["volume"][d - 1, j] = 9e6
        p["open"][d + 1, j] = 970.0                                     # they fall 3% on Upbit
        po[d + 1, j] = 49.5                                             # and 1% at the perpetual
    po[d, 29] = np.nan                                                  # one market has no perpetual open today
    rs, skipped = exp053.rows(p, po, {**exp053.CONFIG, "segments": {"dev": ["2024-03-06", "2024-03-07"], "val": ["2024-03-07", "2024-03-07"]}})   # day 65 alone
    assert skipped == 0 and len(rs) == 1 and rs[0]["names"] == 29
    r = rs[0]
    assert r["d1"] == pytest.approx(-0.01) and r["u1"] == pytest.approx(-0.03) and r["gap"] == pytest.approx(-0.02)
    assert r["fifths"][4] == pytest.approx(-0.01 * 5 / 5)               # floor(29 / 5) = 5 names at the top, all of them spikes


def test_a_day_with_too_few_matched_names_is_skipped_and_2026_is_never_reached():
    p = _panel(days=120, n=30, start=datetime(2025, 10, 20, tzinfo=UTC))
    po = np.full(p["open"].shape, 50.0)
    po[:, 19:] = np.nan                                                 # 19 markets with a perpetual: under the 20 needed
    rs, skipped = exp053.rows(p, po)
    assert rs == [] and skipped > 0
    rs, _ = exp053.rows(p, np.full(p["open"].shape, 50.0))
    assert rs and max(r["date"] for r in rs).year == 2025


def test_summary_and_report_carry_both_prices():
    p = _panel(days=120)
    po = np.full(p["open"].shape, 50.0)
    cfg = {**exp053.CONFIG, "bootstrap_n": 200}
    rs, _ = exp053.rows(p, po, cfg)
    s = exp053.summarise(rs, cfg)
    assert s["days"] == len(rs) > 0 and s["u1"]["mean"] == pytest.approx(0.0) and s["gap"]["mean"] == pytest.approx(0.0)
    res = {"config": cfg, "markets": 30, "matched": 30, "last_day": "2025-12-31", "skipped_days": 0, "generated_at": "t",
           "cells": [{"name": "upbit_signal_perp_price", "dev": {"days": 0}, "val": s, "verdict": "근거 부족"}]}
    text = exp053.render(res)
    assert "근거 부족" in text and "업비트 − 선물" in text and "| 개발 | 0 |" in text
    assert exp053.summarise([], cfg) == {"days": 0}
