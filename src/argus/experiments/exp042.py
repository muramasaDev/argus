"""EXP-042: the weekly funding-carry rule with every position reset to equal weight each week.

The same book as EXP-041 with one change: on Monday a name that stays in its leg is traded back to this week's size.
EXP-041 let a position grow to 41% of the book; this asks whether the result survives without that. Fixed in
docs/research/EXPERIMENTS.md section 55 before it was computed. Nothing from 2026 is read.
"""
from __future__ import annotations

import json
from pathlib import Path

from argus.experiments import exp030 as base, exp041

CONFIG = {**exp041.CONFIG, "id": "EXP-042", "equal_weight": True}
SEGMENT_KO = exp041.SEGMENT_KO
_pc, _num = exp041._pc, exp041._num


def run(data: Path, cfg: dict = CONFIG) -> dict:
    return exp041.run(data, cfg)


def render(res: dict) -> str:
    cfg, seg = res["config"], res["segments"]
    L = [f"# EXP-042 주 1회 펀딩비 캐리, 매주 동일가중으로 맞춤 — {res['verdict']}", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 55절. 2026년은 쓰지 않았다.",
         f"바이낸스 USDT 무기한 선물 {res['data']['symbols']}종목(상장폐지 포함). EXP-041과 같은 규칙에서 매주 월요일 모든 포지션을 같은 크기로 맞춘다. 거래 금액의 {cfg['cost'] * 1e4:.0f}bp, 펀딩비 반영.", "",
         "| 구간 | 기간 | 포지션 있는 날 | 형성한 주 | 한쪽 종목 수 중앙값 | 주간 교체율 | 연율 (비용·펀딩비 후) | 95% 구간 | p | Sharpe | 비용 두 배 | 가격 | 펀딩비 | 비용 | 포지션 최대 비중 | 최대 낙폭 | 하루 최악 | 보유 Sharpe |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in seg.items():
        n = s["net"]
        ci = f"{_pc(n.get('ci_low'))} ~ {_pc(n.get('ci_high'))}" if "ci_low" in n else "–"
        L.append(f"| {SEGMENT_KO[name]} | {cfg['segments'][name][0]}~{cfg['segments'][name][1]} | {s['active_days']:,} | {s['weeks']} | {s['k_median']} | "
                 f"{'–' if s['turnover'] is None else format(s['turnover'] * 100, '.0f') + '%'} | {_pc(n['ann'])} | {ci} | {_num(n.get('p'), 3)} | {_num(n['sharpe'])} | "
                 f"{_pc(s['net_2x_cost']['ann'])} | {_pc(s['price_ann'])} | {_pc(s['funding_ann'])} | {_pc(-s['cost_ann'] if s['cost_ann'] is not None else None)} | "
                 f"{'–' if s['top_weight_max'] is None else format(s['top_weight_max'] * 100, '.1f') + '%'} | "
                 f"{_pc(-n['max_drawdown'] if n['max_drawdown'] is not None else None)} | {_pc(n['worst_day'])} | {_num(s['bench']['sharpe'])} |")
    L += ["", "주간 교체율은 새로 연 포지션 수 ÷ (한쪽 종목 수 × 2)의 주간 평균이고, 크기를 맞추는 거래는 넣지 않았다(비용에는 들어 있다). 포지션 최대 비중은 날마다 종가 기준 가장 큰 포지션의 자산 대비 비율의 최댓값이다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
