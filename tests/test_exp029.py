"""EXP-029: the group rule and the loader, on made-up figures."""
import json

import numpy as np

from argus.experiments import exp029


def _results(val, opens=30):
    """val: list of (dev ann_log, val ann_log, val ann_log at twice the cost)."""
    run = lambda d, a, a2: {"dev": {"runs": {"C1": {"ann_log": d, "ann_log_2x_cost": d}}},        # noqa: E731
                            "val": {"runs": {"C1": {"ann_log": a, "ann_log_2x_cost": a2, "opens": opens, "p_holm": 0.5, "sharpe": 1.0, "max_drawdown": 0.2},
                                             "B0": {"sharpe": 0.5, "max_drawdown": 0.5}}}}
    res = {"config": exp029.CONFIG, "markets": {f"KRW-M{i}": {"segments": run(*v)} for i, v in enumerate(val)}}
    res["verdicts"] = exp029.market_verdicts(res)
    return res


def test_group_rule_widens_only_when_most_markets_hold_up_and_the_median_is_positive():
    good, bad = (0.3, 0.2, 0.1), (0.3, -0.2, -0.3)
    assert exp029.group_verdict(_results([good] * 12 + [bad] * 4))["verdict"] == "확장 가능"
    assert exp029.group_verdict(_results([good] * 4 + [bad] * 12))["verdict"] == "확장 불가"          # under a third hold up
    assert exp029.group_verdict(_results([good] * 9 + [bad] * 7))["verdict"] == "혼재"
    thin = (0.3, 0.2, -0.1)                                                                       # positive, but not at twice the cost
    assert exp029.group_verdict(_results([thin] * 12 + [bad] * 4))["verdict"] == "혼재"
    assert exp029.group_verdict(_results([good] * 9))["verdict"] == "데이터 부족"
    assert exp029.group_verdict(_results([good] * 16, opens=5))["verdict"] == "데이터 부족"


def test_a_market_that_loses_in_either_segment_is_rejected():
    res = _results([(0.3, 0.2, 0.1), (-0.1, 0.2, 0.1), (0.3, -0.1, -0.2)])
    assert [v["verdict"] for v in res["verdicts"]] == ["근거 부족", "기각", "기각"]


def test_loader_leaves_gaps_empty_and_reads_nothing_from_2026(tmp_path):
    root = tmp_path / "raw" / "upbit" / "daily"
    root.mkdir(parents=True)
    row = lambda d, c: {"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1.0}     # noqa: E731
    rows = [row("2025-12-28", 1.0), row("2025-12-30", 3.0), row("2025-12-31", 4.0), row("2026-01-01", 9.0)]
    from argus.data import daily
    daily.save(root, "KRW-X", rows)
    d = exp029.load(tmp_path, "KRW-X")
    assert [t.date().isoformat() for t in d["ts"]] == ["2025-12-28", "2025-12-29", "2025-12-30", "2025-12-31"]
    assert np.isnan(d["close"][1]) and d["close"][-1] == 4.0
    assert len(exp029.CONFIG["markets"]) == 16 and "KRW-BTC" not in exp029.CONFIG["markets"]
    json.dumps(exp029.CONFIG)
