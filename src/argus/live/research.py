"""Summary of the experiment results for the terminal's research view. Reads files only."""
from __future__ import annotations

import json
from pathlib import Path

UNIT = {60: "1시간 봉", 240: "4시간 봉"}


SIGNAL = {"imb": "호가 불균형", "flow": "체결 흐름"}


def _rows_exp004(res: dict) -> list[dict]:
    """A signal study: one row for the S-003 entry rule, one per signal and horizon. There is no annual return."""
    v = res["verdicts"]
    n = min(m["study"]["samples"] for m in res["markets"].values())
    out = [{"market": "BTC·ETH", "rule": "S-003 진입 조건, 테이커 왕복", "kind": "신호 연구", "val": None, "trades": n, "verdict": v["entry_rule"]}]
    for s in v["signals"]:
        out.append({"market": "BTC·ETH", "rule": f"{SIGNAL[s['signal']]}, {s['horizon_s']}초 뒤", "kind": "신호 연구",
                    "val": None, "trades": n, "verdict": s["verdict"]})
    return out


def _rows_exp008(res: dict) -> list[dict]:
    """Passive round trips per market. The number shown is the mean net return per round trip, not an annual figure."""
    return [{"market": code.replace("KRW-", ""), "rule": "지정가 매수 → 지정가 매도", "kind": "왕복당 순수익률",
             "val": m["net"]["mean"], "trades": m["round_trips"], "verdict": m["verdict"]} for code, m in res["markets"].items()]


def _rows(exp_id: str, res: dict) -> list[dict]:
    if exp_id == "EXP-004":
        return _rows_exp004(res)
    if exp_id == "EXP-008":
        return _rows_exp008(res)
    if exp_id == "EXP-009":
        val = res["segments"]["val"]["lookbacks"]
        return [{"market": "KRW 상위 30", "rule": f"{lb}일 모멘텀 상위 20%", "kind": "전체 대비 차이", "val": val[lb]["W"]["diff"],
                 "trades": None, "verdict": v} for lb, v in res["verdicts"].items()]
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
    "EXP-004": "호가 불균형과 체결 흐름의 예측력 (기록 데이터)",
    "EXP-005": "일봉 추세 규칙 (20일 이동평균, 28일 모멘텀)",
    "EXP-008": "지정가 왕복의 실제 손익 (기록 데이터)",
    "EXP-009": "종목 간 모멘텀 (주 단위 재구성)",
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
