"""EXP-054: the one-day long-short built on EXP-053's sort. The money arithmetic, not the result."""
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from argus.experiments import exp030, exp053, exp054


def _panel(days=70, n=30, start=datetime(2024, 1, 1, tzinfo=UTC)):
    close = np.full((days, n), 1000.0)
    volume = np.full((days, n), 5e6) + (np.arange(days) % 2)[:, None] * 1e4
    return {"open": close.copy(), "close": close.copy(), "volume": volume, "markets": [f"KRW-M{j}" for j in range(n)],
            "dates": [start + timedelta(days=i) for i in range(days)]}


def _one_day(d=65):
    """Day d alone is inside the judged years; markets 0-5 spiked on Upbit the day before."""
    p = _panel()
    po, pf = np.full(p["open"].shape, 50.0), np.zeros(p["open"].shape)
    p["volume"][d - 1, :6] = 9e6
    day = p["dates"][d].strftime("%Y-%m-%d")
    cfg = {**exp054.CONFIG, "segments": {k: [day, day] for k in exp054.CONFIG["segments"]}, "bootstrap": {"block_days": 7, "n": 200, "seed": 1}}
    return p, po, pf, cfg, d


def test_config_fixes_the_fee_the_sides_and_the_trial_count():
    c = exp054.CONFIG
    assert c["cost"] == 0.00055 and c["cost_also"] == 0.0015 and c["gross_each_side"] == 0.5 and c["trials"] == 53 and c["min_active_days"] == 500
    assert c["segments"]["oos"] == ["2024-01-01", "2025-12-31"] and c["segments"]["first"][1] == "2024-12-31" and c["segments"]["second"][0] == "2025-01-01"
    assert all(c[k] == exp053.CONFIG[k] for k in ("signal_days", "min_names", "share", "contract_forms", "min_value_krw"))


def test_weights_short_the_top_fifth_and_buy_the_rest_half_and_half():
    p, po, pf, cfg, d = _one_day()
    w = exp054.weights(p, po, pf, d, cfg)
    assert w[:6] == pytest.approx(-0.5 / 6) and w[6:] == pytest.approx(0.5 / 24)
    assert w[w < 0].sum() == pytest.approx(-0.5) and w[w > 0].sum() == pytest.approx(0.5)
    pf[d, 7] = np.nan                                                   # no funding file that day: the name is left out
    w = exp054.weights(p, po, pf, d, cfg)
    assert w[7] == 0 and (w != 0).sum() == 29
    po[d + 1, 10:] = np.nan                                             # under 20 names with both opens
    assert exp054.weights(p, po, pf, d, cfg) is None


def test_one_day_of_price_funding_and_fee_by_hand():
    p, po, pf, cfg, d = _one_day()
    po[d + 1, :6] = 49.0                                                # the shorts fall 2%
    po[d + 1, 6:] = 50.5                                                # the longs rise 1%
    pf[d, :6], pf[d, 6:] = 0.001, 0.0004                                # funding paid by longs, received by shorts
    r = exp054.simulate(p, po, pf, cfg)
    assert r["active"].sum() == 1 and r["active"][d]
    assert r["short"][d] == pytest.approx(0.5 * 0.02) and r["long"][d] == pytest.approx(0.5 * 0.01)
    assert r["funding"][d] == pytest.approx(0.5 * 0.001 - 0.5 * 0.0004)
    assert r["turnover"][d] == pytest.approx(1.0) and r["cost"][d] == pytest.approx(0.00055)
    assert r["turnover"][d + 1] == pytest.approx(1.0) and r["cost"][d + 1] == pytest.approx(0.00055)      # the next day is flat: everything is closed
    assert r["net"][d] == pytest.approx(0.015 + 0.0003 - 0.00055)
    assert r["bench"][d] == pytest.approx((6 * -0.02 + 24 * 0.01) / 30)
    assert exp054.simulate(p, po, pf, cfg, cost=0.0011)["cost"][d] == pytest.approx(0.0011)


def test_turnover_counts_only_what_changes_between_two_days():
    p = _panel(days=80)
    po, pf = np.full(p["open"].shape, 50.0), np.zeros(p["open"].shape)
    p["volume"][64, :6] = 9e6                                           # day 65 shorts markets 0-5
    p["volume"][65, :6] = 9e6                                           # day 66 shorts the same six
    a, b = (p["dates"][i].strftime("%Y-%m-%d") for i in (65, 66))
    cfg = {**exp054.CONFIG, "segments": {k: [a, b] for k in exp054.CONFIG["segments"]}}
    r = exp054.simulate(p, po, pf, cfg)
    assert r["turnover"][65] == pytest.approx(1.0) and r["turnover"][66] == pytest.approx(0.0, abs=1e-12) and r["turnover"][67] == pytest.approx(1.0)


def test_nothing_is_held_outside_the_registered_years():
    p = _panel(days=120, start=datetime(2025, 10, 20, tzinfo=UTC))      # the grid runs into 2026
    po, pf = np.full(p["open"].shape, 50.0), np.zeros(p["open"].shape)
    r = exp054.simulate(p, po, pf)
    held = [d for d, a in zip(r["days"], r["active"]) if a]
    assert held and max(held) == "2025-12-31" and r["turnover"][r["days"].index("2026-01-01")] == pytest.approx(1.0)
    assert not r["active"][r["days"].index("2026-01-01"):].any()


def test_grid_helpers_place_values_by_contract_and_day():
    p = _panel(days=5, n=2)
    p["markets"] = ["KRW-AAA", "KRW-PEPE"]
    f = exp054.funding_by_day({"2024-01-02": 0.0003}, {"2024-01"}, ["2023-12-31", "2024-01-02", "2024-01-03"])
    assert f == {"2024-01-02": 0.0003, "2024-01-03": 0.0}              # a month on disk without a settlement is zero, a month off disk is nothing
    g = exp054.on_grid(p, {"AAAUSDT": f, "1000PEPEUSDT": {"2024-01-05": 0.1}}, {"AAAUSDT", "1000PEPEUSDT"})
    assert g[1, 0] == 0.0003 and g[2, 0] == 0.0 and g[4, 1] == 0.1 and np.isnan(g[0, 0]) and np.isnan(g[0, 1])


def test_evaluate_uses_the_verdict_table_of_exp030_and_the_report_is_written():
    p, po, pf, cfg, d = _one_day()
    res = exp054.evaluate(p, po, pf, cfg)
    assert res["verdict"] == "데이터 부족" and res["segments"]["oos"]["active_days"] == 1 and res["deflated"] is None
    assert res["verdict"] == exp030.verdict(res["segments"], cfg)
    full = {"experiment": "EXP-054", "generated_at": "t", "config": cfg, "data": {"markets": 30, "matched": 30, "last_day": "2025-12-31"}, **res}
    text = exp054.render(full)
    assert "데이터 부족" in text and "0.055%" in text and "계산할 수 없다." in text
