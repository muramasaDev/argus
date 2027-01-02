"""EXP-032: the 2026 cut of the index, the one-day delay, and the verdict, on made-up prices."""
from datetime import date, datetime, timedelta, timezone

import numpy as np

from argus.data import altme
from argus.experiments import exp032


def _ts(day: str) -> str:
    return str(int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()))


def test_rows_from_2026_are_dropped_and_days_come_out_oldest_first():
    payload = {"data": [{"value": "70", "value_classification": "Greed", "timestamp": _ts("2026-01-01")},
                        {"value": "20", "value_classification": "Extreme Fear", "timestamp": _ts("2025-12-31")},
                        {"value": "55", "value_classification": "Greed", "timestamp": _ts("2018-02-01")}]}
    rows = altme.parse(payload)
    assert [r["date"] for r in rows] == ["2018-02-01", "2025-12-31"]
    assert rows[1] == {"date": "2025-12-31", "value": 20, "label": "Extreme Fear"}
    assert altme.CUTOFF == "2026-01-01" and all(z <= "2026-01-01" for _, z in exp032.CONFIG["segments"].values())


def test_entry_is_the_open_one_day_after_the_signal_day():
    open_ = np.array([100.0, 110.0, 121.0, 133.1, np.nan, 150.0])
    r = exp032.delayed_forward(open_, 2, 1)
    assert np.isclose(r[0], 133.1 / 110.0 - 1)            # signal on day 0: in at the open of day 1, out at the open of day 3
    assert np.isnan(r[1])                                # out at the open of day 4, which is missing: not filled
    assert np.isclose(r[2], 150.0 / 133.1 - 1)
    assert np.isnan(r[3:]).all()                         # no price that far ahead


def test_index_is_put_on_the_price_calendar_and_a_missing_day_has_no_signal():
    days = [date(2024, 1, 1) + timedelta(days=i) for i in range(3)]
    value, label = exp032.align([{"date": "2024-01-01", "value": 10, "label": "Extreme Fear"}, {"date": "2024-01-03", "value": 80, "label": "Extreme Greed"}], days)
    assert value[0] == 10 and np.isnan(value[1]) and value[2] == 80 and label == ["Extreme Fear", None, "Extreme Greed"]


def _world(effect: float, seed: int = 4):
    """Daily prices from 2018 to the end of 2025; a week of extreme fear every 45 days, followed by `effect` a day for a week."""
    rng = np.random.default_rng(seed)
    days = [date(2018, 1, 1) + timedelta(days=i) for i in range((date(2025, 12, 31) - date(2018, 1, 1)).days + 1)]
    step = rng.normal(0, 0.01, len(days))
    rows = []
    for i, d in enumerate(days):
        fear = i % 45 < 7
        rows.append({"date": d.isoformat(), "value": 15 if fear else 50, "label": "Extreme Fear" if fear else "Neutral"})
        if fear:
            step[i + 1:i + 9] += effect / 8
    open_ = 100 * np.cumprod(1 + step)
    return rows, {"KRW-BTC": (days, open_), "KRW-ETH": (days, open_.copy())}


def test_a_real_effect_is_supported_and_no_effect_is_not():
    cfg = {**exp032.CONFIG, "bootstrap_n": 800}
    strong = exp032.evaluate(*_world(0.25), cfg)
    cell = next(c for c in strong["cells"] if c["market"] == "KRW-BTC" and c["state"] == "fear" and c["horizon_days"] == 7)
    assert cell["val"]["flagged"] >= 60 and cell["val"]["runs"] >= 6 and cell["val"]["diff"] > 0 and cell["verdict"] == "패턴 지지"
    none = exp032.evaluate(*_world(0.0), cfg)
    assert all(c["verdict"] != "패턴 지지" for c in none["cells"])
    greed = next(c for c in none["cells"] if c["state"] == "greed")
    assert greed["val"]["flagged"] == 0 and greed["verdict"] == "데이터 부족"
    assert len(strong["cells"]) == 8 and len(strong["slopes"]) == 4


def test_few_separate_stretches_are_too_little_even_with_many_days():
    val = {"flagged": 200, "runs": 3, "diff": 0.05, "p_holm": 0.001}
    assert exp032.verdict(val, {"diff": 0.02}) == "데이터 부족"
    assert exp032.verdict({**val, "runs": 9}, {"diff": 0.02}) == "패턴 지지"
    assert exp032.verdict({**val, "runs": 9}, {"diff": -0.02}) == "근거 부족"


def test_slope_goes_to_zero_when_the_index_only_repeats_the_past_return():
    rng = np.random.default_rng(2)
    past = rng.normal(0, 0.1, 2000)
    value = 50 + 200 * past + rng.normal(0, 3, 2000)      # the index is the past return and noise
    ret = 0.3 * past + rng.normal(0, 0.01, 2000)
    s = exp032.slopes(ret, value, past)
    assert s["per_sd"] > 0.02 and abs(s["per_sd_controlled"]) < 0.005 and s["corr_with_past"] > 0.95
