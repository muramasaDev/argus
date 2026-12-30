"""EXP-027: a combined score of fourteen indicator and pattern votes, long-only, daily.

Every value in CONFIG, every component and the decision rule were fixed in
docs/research/EXPERIMENTS.md section 40 before any result was seen. Bars from 2026 on are
dropped before anything is computed: the final segment is not touched.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np

from argus import combo
from argus.experiments import exp026
from argus.experiments.exp001 import UTC, _num, _pct

CONFIG = {**exp026.CONFIG, "id": "EXP-027", "min_opens": 20}
VARIANTS = ["C1", "C2"]
RULE_KO = {"B0": "매수 후 보유", "T1": "S-004 (20일 이동평균)", "C1": "결합 점수 > 0", "C2": "결합 점수 > 0 × 변동성 비중"}


def score_on_grid(d: dict) -> tuple[np.ndarray, dict]:
    """The combined score for every calendar day (NaN where it is unknown) and the votes on the days that have a bar.

    The votes are computed over the days that have a bar, in order; a day without one is skipped, not filled.
    """
    ok = ~np.isnan(d["close"])
    vs = combo.votes(*(d[k][ok] for k in ("open", "high", "low", "close", "volume")))
    s = np.full(len(ok), np.nan)
    s[ok] = combo.score(vs)
    return s, vs


def hold_flag(score: np.ndarray) -> np.ndarray:
    """1 where the score is above zero, 0 where it is not, NaN where it is unknown."""
    on = np.where(score > 0, 1.0, 0.0)
    on[np.isnan(score)] = np.nan
    return on


def verdicts(results: dict) -> list[dict]:
    """Apply the decision rule fixed in EXPERIMENTS.md section 40."""
    cfg, out = results["config"], []
    for market, r in results["markets"].items():
        dv, vv = r["segments"]["dev"]["runs"], r["segments"]["val"]["runs"]
        b0 = vv["B0"]
        for k in VARIANTS:
            a, d = vv[k], dv[k]
            if a["opens"] < cfg["min_opens"]:
                v = "데이터 부족"
            elif d["ann_log"] <= 0 or a["ann_log"] <= 0:
                v = "기각"
            elif (a["p_holm"] < cfg["alpha"] and d["ann_log_2x_cost"] > 0 and a["ann_log_2x_cost"] > 0
                  and a["sharpe"] is not None and b0["sharpe"] is not None and a["sharpe"] > b0["sharpe"]
                  and a["max_drawdown"] < b0["max_drawdown"]):
                v = "모의투자 후보"
            else:
                v = "근거 부족"
            out.append({"market": market, "variant": k, "verdict": v})
    return out


def run(data: Path) -> dict:
    cfg = CONFIG
    results = {"config": cfg, "markets": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        d = exp026.daily(data, market)
        score, vs = score_on_grid(d)
        on, t1 = hold_flag(score), exp026.trend_on(d["close"], cfg["sma_n"])
        targets = {"B0": np.ones(len(on)), "T1": exp026.target(t1), "C1": exp026.target(on),
                   "C2": exp026.target(on, exp026.vol_weight(d["close"], cfg["vol_n"]))}
        both = ~np.isnan(on) & ~np.isnan(t1)
        results["markets"][market] = {
            "sha256": d["sha256"], "last_day": d["ts"][-1].date().isoformat(),
            "first_score_day": next((t.date().isoformat() for t, s in zip(d["ts"], score) if s == s), None),
            "same_state_as_t1": float((on[both] == t1[both]).mean()),
            "share_on": float(on[~np.isnan(on)].mean()),
            "group_mean": {g: float(np.nanmean(np.mean([vs[k] for k in names], axis=0))) for g, names in combo.GROUPS.items()},
            "segments": exp026.evaluate(d, targets, "T1", cfg),
        }
    exp026.holm_by_segment(results, VARIANTS)
    results["verdicts"] = verdicts(results)
    return exp026.strip(results)


def render(results: dict) -> str:
    cfg = results["config"]
    L: list[str] = []
    w = L.append
    w("# EXP-027 결과 | 결합 점수: 여러 지표와 패턴의 투표\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp027`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("구성 요소, 파라미터, 결합 방식, 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 40절에 고정했다. "
      "가중치는 학습하지 않았다. 아래 수치는 과거 데이터의 모의 결과이며 실거래 수익을 보장하지 않는다.\n")
    w("**최종 미사용 구간(2026년)은 실행하지 않았다.** 2026년 이후의 봉은 계산 전에 버린다.\n")
    w("## 판정\n")
    w("| 종목 | 규칙 | 내용 | 개발 연율 | 검증 연율 (95% 구간) | Holm p | 검증 Sharpe (보유, S-004) | 검증 최대 낙폭 (보유, S-004) | 검증 새 진입 | 판정 |\n|---|---|---|---|---|---|---|---|---|---|")
    for v in results["verdicts"]:
        segs = results["markets"][v["market"]]["segments"]
        dv, vv = segs["dev"]["runs"], segs["val"]["runs"]
        a = vv[v["variant"]]
        w(f"| {v['market']} | {v['variant']} | {RULE_KO[v['variant']]} | {_pct(dv[v['variant']]['ann_log'])} | "
          f"{_pct(a['ann_log'])} ({_pct(a['ci_low'])} ~ {_pct(a['ci_high'])}) | {a['p_holm']:.3f} | "
          f"{_num(a['sharpe'])} ({_num(vv['B0']['sharpe'])}, {_num(vv['T1']['sharpe'])}) | "
          f"{_pct(-a['max_drawdown'])} ({_pct(-vv['B0']['max_drawdown'])}, {_pct(-vv['T1']['max_drawdown'])}) | {a['opens']} | **{v['verdict']}** |")
    w("")
    w("## S-004와의 비교 (보조)\n")
    w("| 종목 | 규칙 | 구간 | Sharpe 차이 (95% 구간) |\n|---|---|---|---|")
    for market, mr in results["markets"].items():
        for name in cfg["segments"]:
            for k in VARIANTS:
                x = mr["segments"][name]["runs"][k]["vs_base"]
                w(f"| {market} | {k} | {name} | {x['diff']:+.2f} ({x['ci_low']:+.2f} ~ {x['ci_high']:+.2f}) |")
    w("")
    w("## 점수의 성격\n")
    w("| 종목 | 점수가 처음 나온 날 | 보유 상태인 날의 비율 | S-004와 상태가 같은 날 | " + " | ".join(combo.GROUP_KO[g] for g in combo.GROUPS) + " |\n|---|---|---|---|" + "---|" * len(combo.GROUPS))
    for market, mr in results["markets"].items():
        w(f"| {market} | {mr['first_score_day']} | {mr['share_on'] * 100:.1f}% | {mr['same_state_as_t1'] * 100:.1f}% | "
          + " | ".join(f"{mr['group_mean'][g]:+.2f}" for g in combo.GROUPS) + " |")
    w("\n묶음 열은 전 기간에 걸친 그 묶음의 평균 투표다(−1 ~ +1).\n")
    exp026.table(L, results, ["B0", "T1"] + VARIANTS, RULE_KO)
    w("## 고정 조건\n")
    w(f"- 업비트 {', '.join(cfg['markets'])}. 15분 봉을 UTC 00:00 경계로 합친 일봉. 매수 전용, 레버리지 없음.")
    w("- 요소 14개: " + ", ".join(combo.NAME_KO.values()) + ". 묶음 5개의 평균을 다시 평균한다.")
    w("- 결측일 처리: 지표와 패턴은 봉이 있는 날만 이어서 계산한다(채우지 않는다). S-004와 변동성 비중은 EXP-005, EXP-026과 같이 달력 기준으로 계산한다. 이 처리는 결과를 보기 전에 정했다.")
    w(f"- C2의 비중: min(1, 확장 창 중앙값 / 최근 {cfg['vol_n']}일 변동성), 조정 폭 {cfg['band']:.2f}.")
    w(f"- 비용: 거래 금액의 {(cfg['fee'] + cfg['slip']) * 100:.2f}%. 초기 현금 {cfg['cash']:,.0f}원. 블록 부트스트랩 {cfg['bootstrap']['block_days']}일, {cfg['bootstrap']['n']:,}회, 시드 {cfg['bootstrap']['seed']}. Holm 보정은 구간별 4건.")
    w("")
    w("## 한계\n")
    w("- 사후 탐색이며 같은 구간을 다시 썼다. 요소 대부분이 같은 가격에서 나와 서로 상관이 높다.")
    w("- 두 종목 모두 이 기간에 크게 올랐다. 매수 전용 규칙의 양수 수익은 상승장의 결과와 구분되지 않는다.")
    w("- 구간 끝에 열린 포지션은 마지막 종가로 평가했다. 거래소 파산 같은 비체계적 위험은 모형에 없다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path) -> dict:
    results = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
