import json
from pathlib import Path

from argus.analysis import outcomes

REAL = Path("docs/experiments/EXP-015/results.json")


def _file(tmp_path, cells, exp="EXP-015"):
    seg = lambda n, net: {"trades": n, "net": {"mean": net}, "win_share": 0.4, "target_share": 0.7, "stop_share": 0.25,
                          "time_share": 0.05, "mean_bars": 3.0}
    d = {"config": {"id": exp, "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
                    "timeframes": {"15m": {"threshold": 0.01}, "60m": {"threshold": 0.02}}},
         "cells": [{"timeframe": tf, "cell": c, "dev": seg(999, 0.5), "val": seg(n, net), "verdict": "기각"} for tf, c, n, net in cells]}
    p = tmp_path / "results.json"
    p.write_text(json.dumps(d), encoding="utf-8")
    return p


HARMONIC = {"kind": "harmonic", "name": "bat", "direction": "bullish"}


def test_lookup_returns_the_later_segment_of_the_matching_cell(tmp_path):
    t = outcomes.load(_file(tmp_path, [("15m", "H", 120, -0.004), ("60m", "H", 50, -0.008)]))
    got = outcomes.lookup(t, HARMONIC, "60", 0.02)
    assert got["trades"] == 50 and got["net"] == -0.008 and got["cell"] == "H" and got["timeframe"] == "60m"
    assert got["target_share"] == 0.7 and got["verdict"] == "기각"
    assert (got["from"], got["before"]) == ("2024-01-01", "2026-01-01")
    assert outcomes.lookup(t, HARMONIC, "15", 0.01)["trades"] == 120


def test_no_row_for_a_bar_size_or_threshold_the_experiment_did_not_use(tmp_path):
    t = outcomes.load(_file(tmp_path, [("15m", "H", 120, -0.004), ("60m", "H", 50, -0.008)]))
    assert outcomes.lookup(t, HARMONIC, "240", 0.02) is None
    assert outcomes.lookup(t, HARMONIC, "D", 0.02) is None
    assert outcomes.lookup(t, HARMONIC, "60", 0.01) is None      # the hourly cell was measured at 2%
    assert outcomes.lookup(t, HARMONIC, "15", 0.02) is None


def test_only_what_the_experiment_traded_gets_a_row(tmp_path):
    t = outcomes.load(_file(tmp_path, [("60m", "H", 50, -0.008), ("60m", "D", 70, -0.006), ("60m", "I", 30, -0.005)]))
    look = lambda p: outcomes.lookup(t, p, "60", 0.02)
    assert look({**HARMONIC, "direction": "bearish"}) is None
    assert look({"kind": "harmonic", "name": "abcd", "direction": "bullish"}) is None
    waiting = {"kind": "classical", "name": "double_bottom", "direction": "bullish", "breakout_time": None}
    assert look(waiting) is None                                   # the trade started only after the neckline broke
    assert look({**waiting, "breakout_time": 1700000000})["cell"] == "D"
    assert look({"kind": "classical", "name": "double_bottom", "direction": "bullish", "status": "breakout"})["cell"] == "D"
    assert look({"kind": "classical", "name": "inverse_head_and_shoulders", "direction": "bullish", "status": "breakout"})["cell"] == "I"
    assert look({"kind": "classical", "name": "double_top", "direction": "bearish", "status": "breakout"}) is None
    assert look({"kind": "classical", "name": "ascending_triangle", "direction": "bullish", "status": "breakout"}) is None
    assert look({"kind": "candlestick", "name": "hammer", "direction": "bullish"}) is None


def test_perpetuals_have_both_directions_on_the_hourly_bar_only():
    t = outcomes.load(Path("docs/experiments/EXP-059/results.json"))
    assert len(t["cells"]) == 6 and t["thresholds"] == {"60m": 0.02}
    top = {"kind": "classical", "name": "double_top", "direction": "bearish", "status": "breakout"}
    row = outcomes.lookup(t, top, "60", 0.02)
    assert (row["exp"], row["cell"], row["trades"], row["verdict"]) == ("EXP-059", "D", 4249, "기각")
    assert outcomes.lookup(t, {**HARMONIC, "direction": "bearish"}, "60", 0.02)["trades"] == 338
    assert outcomes.lookup(t, HARMONIC, "60", 0.02)["trades"] == 418
    assert outcomes.lookup(t, top, "15", 0.01) is None and outcomes.lookup(t, {**top, "status": "confirmed"}, "60", 0.02) is None


def test_a_missing_broken_or_foreign_file_gives_no_table(tmp_path):
    assert outcomes.load(tmp_path / "none.json") is None
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert outcomes.load(tmp_path / "bad.json") is None
    assert outcomes.load(_file(tmp_path, [("15m", "H", 1, 0.0)], exp="EXP-016")) is None
    assert outcomes.lookup(None, HARMONIC, "60", 0.02) is None


def test_the_committed_result_loads_with_its_six_cells():
    t = outcomes.load(REAL)
    assert sorted(t["cells"]) == [(tf, "bullish", c) for tf in ("15m", "60m") for c in ("D", "H", "I")]
    assert t["thresholds"] == {"15m": 0.01, "60m": 0.02} and t["before"] == "2026-01-01"
    row = outcomes.lookup(t, HARMONIC, "15", 0.01)
    assert row["trades"] == 979 and round(row["target_share"], 4) == 0.7855 and round(row["net"], 6) == -0.004632
    assert all(r["net"] < 0 for r in t["cells"].values())          # every cell lost money after costs
