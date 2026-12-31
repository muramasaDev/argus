"""What followed the chart patterns EXP-015 measured, shown beside a live detection of the same kind.

The numbers are read from the committed result of that experiment and nothing is recomputed here. A row is
returned only for a detection made the way the experiment made them: a bullish pattern, on the bar size and the
swing threshold of its cell, and for the two neckline patterns only after the close has crossed the neckline.
"""
from __future__ import annotations

import json
from pathlib import Path

HARMONIC = ("gartley", "bat", "butterfly", "crab", "deep_crab", "shark", "cypher")
NECKLINE = {"double_bottom": "D", "inverse_head_and_shoulders": "I"}
UNITS = {"15": "15m", "60": "60m"}          # terminal candle unit -> timeframe key of the experiment
SEGMENT = "val"                              # the later segment, which no rule was chosen on
KEYS = ("trades", "target_share", "stop_share", "time_share", "win_share", "mean_bars")


def load(path: Path) -> dict | None:
    """{(timeframe, cell): row} plus the thresholds and the segment's dates, or None when the file is absent or not EXP-015's."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        cfg = d["config"]
        if cfg["id"] != "EXP-015":
            return None
        first, before = cfg["segments"][SEGMENT]
        cells = {}
        for c in d["cells"]:
            s = c[SEGMENT]
            cells[(c["timeframe"], c["cell"])] = {**{k: s[k] for k in KEYS}, "net": s["net"]["mean"], "verdict": c["verdict"]}
        return {"cells": cells, "thresholds": {tf: v["threshold"] for tf, v in cfg["timeframes"].items()},
                "from": first, "before": before}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def cell_of(pattern: dict) -> str | None:
    """The experiment's cell a detection belongs to, or None when the experiment did not trade it."""
    if pattern.get("direction") != "bullish":
        return None
    if pattern.get("kind") == "harmonic" and pattern.get("name") in HARMONIC:
        return "H"
    if pattern.get("name") in NECKLINE and (pattern.get("breakout_time") is not None or pattern.get("status") == "breakout"):
        return NECKLINE[pattern["name"]]
    return None


def lookup(table: dict | None, pattern: dict, unit: str, threshold: float) -> dict | None:
    """The measured outcome for this detection, or None when it was not measured under these settings."""
    tf = UNITS.get(str(unit))
    if table is None or tf is None or abs(table["thresholds"].get(tf, -1.0) - threshold) > 1e-9:
        return None
    cell = cell_of(pattern)
    row = table["cells"].get((tf, cell)) if cell else None
    if row is None:
        return None
    return {**row, "cell": cell, "timeframe": tf, "from": table["from"], "before": table["before"]}
