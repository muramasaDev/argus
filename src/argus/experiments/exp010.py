"""EXP-010: the EXP-004 and EXP-008 rules, unchanged, on Tardis free first-of-month days (2021-04 to 2025-12).

Registered in docs/research/EXPERIMENTS.md section 20 before any file was fetched.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import tardis
from argus.experiments import exp004, exp008

UTC = timezone.utc
CONFIG = {
    "id": "EXP-010",
    "markets": ["KRW-BTC", "KRW-ETH", "KRW-ZRX"],
    "signal_markets": ["KRW-BTC", "KRW-ETH"],
    "dev": [(2021, 4), (2023, 12)],
    "val": [(2024, 1), (2025, 12)],
    "min_round_trips": 300,
    "min_days": 12,
    "alpha": 0.05,
}
SEGMENTS = ("dev", "val")
KEYS = ("t", "bid", "ask", "imb", "flow", "flow_krw")


def days(seg: str) -> list[str]:
    return tardis.first_days(*CONFIG[seg])


def run(root: Path, log=print) -> dict:
    cfg = CONFIG
    res = {"config": {**cfg, "exp008": exp008.CONFIG, "exp004": exp004.CONFIG}, "passive": {}, "signal": {},
           "missing_days": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        res["passive"][market], res["missing_days"][market] = {}, []
        parts = {seg: [] for seg in SEGMENTS}
        for seg in SEGMENTS:
            agg = {"attempts": 0, "entry_fills": 0, "aborted": 0, "trips": []}
            used = 0
            for day in days(seg):
                d = tardis.load_day(root, market, day)
                if d is None:
                    res["missing_days"][market].append(day)
                    continue
                used += 1
                r = exp008.replay(d["events"])  # each day on its own: no order is carried across days
                for k in ("attempts", "entry_fills", "aborted"):
                    agg[k] += r[k]
                agg["trips"] += r["trips"]
                if market in cfg["signal_markets"]:
                    parts[seg].append(exp004.samples(d))
                log(f"{market} {day}: {len(r['trips'])} round trips")
            s = exp008.summarise(agg)
            s["days_used"] = used
            res["passive"][market][seg] = s
        if market in cfg["signal_markets"]:
            res["signal"][market] = {}
            for seg in SEGMENTS:
                got = [p for p in parts[seg] if len(p["t"])]
                joined = {k: np.concatenate([p[k] for p in got]) for k in KEYS} if got else {"t": np.array([], dtype=np.int64)}
                res["signal"][market][seg] = exp004.study(joined)

    # passive round trips: Holm over the validation cells, then the registered rule
    cells = [m["val"]["net"] for m in res["passive"].values() if m["val"]["net"]["p"] is not None]
    for c, adj in zip(cells, stats.holm([c["p"] for c in cells])):
        c["p_holm"] = adj
    for m in res["passive"].values():
        v, d = m["val"], m["dev"]
        n = v["net"]
        if v["round_trips"] < cfg["min_round_trips"] or v["days_used"] < cfg["min_days"]:
            m["verdict"] = "데이터 부족"
        elif n["mean"] <= 0:
            m["verdict"] = "기각"
        elif n.get("p_holm") is not None and n["p_holm"] < cfg["alpha"] and d["net"]["mean"] is not None and d["net"]["mean"] > 0:
            m["verdict"] = "모의투자 후보"
        else:
            m["verdict"] = "근거 부족"

    # signal study: the EXP-004 rule on the validation samples, with the day threshold registered for this experiment
    val = {"markets": {mk: {"study": s["val"]} for mk, s in res["signal"].items()}}
    for group in ("ic", "taker"):
        cs = []
        for m in val["markets"].values():
            for h in m["study"].get("horizons", {}).values():
                cs += [c for c in (h["ic"].values() if group == "ic" else [h["taker"]]) if c["p"] is not None]
        for c, adj in zip(cs, stats.holm([c["p"] for c in cs])):
            c["p_holm"] = adj
    old = exp004.CONFIG["min_days"]
    exp004.CONFIG["min_days"] = cfg["min_days"]
    try:
        res["signal_verdicts"] = exp004.verdicts(val)
    finally:
        exp004.CONFIG["min_days"] = old
    return res


def _bp(x, d=1):
    return "–" if x is None else f"{x * 1e4:+.{d}f}bp"


def _f(x, d=3):
    return "–" if x is None else f"{x:+.{d}f}"


def render(res: dict) -> str:
    L = ["# EXP-010 과거 호가로 EXP-004·EXP-008 규칙 재검증 (Tardis 무료일)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 20절. 매월 1일(UTC) 하루치, 2021-04 ~ 2025-12. 2026년은 받지 않았다.",
         "", "**수집 방식 미대조**: Tardis의 5단계 재구성 호가가 직접 기록과 같은 결과를 내는지는 2027-01-01분으로 대조할 때까지 확인되지 않았다.", "",
         "## 지정가 왕복 (EXP-008 규칙 그대로)", "",
         "| 종목 | 구간 | 날 | 왕복 | 진입 체결률 | 평균 순수익 | 95% 구간 | p (Holm) | 지정가 청산 비중 | 지정가 청산 평균 | 시간 초과 평균 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for mk, m in res["passive"].items():
        for seg in SEGMENTS:
            s, n = m[seg], m[seg]["net"]
            p = "–" if n["p"] is None else f"{n['p']:.3f}" + (f" ({n['p_holm']:.3f})" if "p_holm" in n else "")
            L.append(f"| {mk} | {'개발' if seg == 'dev' else '검증'} | {s['days_used']} | {s['round_trips']:,} | "
                     f"{'–' if s['entry_fill_rate'] is None else format(s['entry_fill_rate'], '.1%')} | {_bp(n['mean'])} | "
                     f"{_bp(n['ci_low'])} ~ {_bp(n['ci_high'])} | {p} | {'–' if s.get('limit_share') is None else format(s['limit_share'], '.0%')} | "
                     f"{_bp(s.get('net_limit'))} | {_bp(s.get('net_timeout'))} | {m['verdict'] if seg == 'val' else ''} |")
    L += ["", "## 호가 신호 (EXP-004 규칙 그대로)", "",
          "순위 상관(IC)은 신호와 이후 중간가 수익률의 관계다. '진입 규칙'은 조건이 맞을 때 매도호가에 사서 h초 뒤 매수호가에 판 순수익이다.", "",
          "| 종목 | 구간 | 표본 | 날 | 보는 시간 | 불균형 IC | 체결 흐름 IC | 진입 규칙 건수 | 진입 규칙 평균 순수익 | p (Holm) |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for mk, m in res["signal"].items():
        for seg in SEGMENTS:
            st = m[seg]
            for h, r in st.get("horizons", {}).items():
                t = r["taker"]
                p = "–" if t["p"] is None else f"{t['p']:.3f}" + (f" ({t['p_holm']:.3f})" if "p_holm" in t else "")
                L.append(f"| {mk} | {'개발' if seg == 'dev' else '검증'} | {st['samples']:,} | {st['days']} | {h}초 | {_f(r['ic']['imb']['mean'])} | "
                         f"{_f(r['ic']['flow']['mean'])} | {t['n']:,} | {_bp(t['mean'])} | {p} |")
    v = res["signal_verdicts"]
    L += ["", f"검증 구간 판정: 진입 규칙 **{v['entry_rule']}** (데이터 충분: {'예' if v['data_sufficient'] else '아니오'})", "",
          "| 신호 | 보는 시간 | 판정 |", "|---|---|---|"]
    L += [f"| {'호가 불균형' if s['signal'] == 'imb' else '체결 흐름'} | {s['horizon_s']}초 | {s['verdict']} |" for s in v["signals"]]
    miss = {k: d for k, d in res["missing_days"].items() if d}
    L += ["", "## 빠진 날", "", "없음." if not miss else "\n".join(f"- {k}: {', '.join(d)}" for k, d in miss.items()), ""]
    return "\n".join(L)


def main(root: Path, out_dir: Path) -> dict:
    res = run(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
