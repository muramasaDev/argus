"""Summary of the experiment results for the terminal's research view. Reads files only."""
from __future__ import annotations

import json
from pathlib import Path

UNIT = {60: "1시간 봉", 240: "4시간 봉"}


def _rows(exp_id: str, res: dict) -> list[dict]:
    out = []
    for v in res.get("verdicts", []):
        m = res["markets"][v["market"]]
        if exp_id == "EXP-001":  # a filter comparison: the number is a difference between two variants
            val = next((c for c in m["segments"]["val"]["comparisons"] if f"{c['a']} - {c['b']}" == v["comparison"]), None)
            out.append({"market": v["market"], "rule": f"15분 봉, {v['comparison']}", "kind": "필터 효과",
                        "val": val and val["annual_log_diff"], "trades": val and val["trades_a"], "verdict": v["verdict"]})
            continue
        if exp_id == "EXP-003":
            run = m["units"][str(v["unit"])]["val"]["runs"][v["variant"]]
            rule = f"{UNIT.get(v['unit'], v['unit'])}, {v['variant']}"
        else:
            run = m["segments"]["val"]["runs"][v["variant"]]
            rule = v["variant"]
        out.append({"market": v["market"], "rule": rule, "kind": "전략 수익",
                    "val": run["ann_log"], "trades": run["trades"], "verdict": v["verdict"]})
    return out


TITLES = {
    "EXP-001": "돌파와 거래량·추세 필터 (15분 봉)",
    "EXP-002": "Strategy001 규칙 재구현 (5분 봉)",
    "EXP-003": "돌파 규칙을 1시간·4시간 봉에",
}


def summary(root: Path) -> list[dict]:
    out = []
    for f in sorted(root.glob("EXP-*/results.json")):
        try:
            res = json.loads(f.read_text(encoding="utf-8"))
            exp_id = res["config"]["id"]
            rows = _rows(exp_id, res)
        except (ValueError, KeyError, TypeError):
            continue  # an unreadable result file is left out rather than shown half-parsed
        counts: dict = {}
        for r in rows:
            counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        out.append({"id": exp_id, "title": TITLES.get(exp_id, ""), "generated_at": res.get("generated_at"),
                    "final_run": "final" in res.get("segments_run", []), "counts": counts, "rows": rows})
    return out
