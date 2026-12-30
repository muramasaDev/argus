"""EXP-029: the combined score of EXP-027, unchanged, on the sixteen altcoins EXP-007 selected.

Markets, conditions, the per-market rule and the group rule were fixed in docs/research/EXPERIMENTS.md
section 42 before any result was seen. The daily candles are the files EXP-007 saved; nothing from 2026 is read.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from statistics import median

import numpy as np

from argus.data import daily
from argus.experiments import exp026, exp027
from argus.experiments.exp001 import UTC

CONFIG = {
    **exp027.CONFIG, "id": "EXP-029",
    "markets": ["KRW-" + s for s in "ADA ARDR ARK BCH ETC LSK MTL NEO POWR QTUM SNT STEEM STRAX WAVES XLM XRP".split()],
    "min_markets": 10, "widen": 2 / 3, "refuse": 1 / 3,
}
VARIANT = "C1"


def load(data: Path, market: str) -> dict:
    """Daily bars before 2026 as arrays on the calendar grid; a day without a candle is NaN, never filled."""
    rows, sha = daily.load(data / "raw" / "upbit" / "daily", market)
    g = daily.to_grid([r for r in rows if r["date"] < "2026-01-01"])
    cols = {k: np.array([np.nan if x is None else x for x in g[k]], dtype=float) for k in ("open", "high", "low", "close", "volume")}
    bad = np.isnan(cols["open"]) | np.isnan(cols["close"])
    for x in cols.values():
        x[bad] = np.nan
    return {"ts": g["ts"], **cols, "sha256": sha}


def market_verdicts(results: dict) -> list[dict]:
    """The per-market rule of EXP-027 (section 40), for C1 only."""
    cfg, out = results["config"], []
    for market, r in results["markets"].items():
        d, a, b0 = r["segments"]["dev"]["runs"][VARIANT], r["segments"]["val"]["runs"][VARIANT], r["segments"]["val"]["runs"]["B0"]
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
        out.append({"market": market, "variant": VARIANT, "verdict": v})
    return out


def group_verdict(results: dict) -> dict:
    """The group rule of section 42, on the validation segment."""
    cfg = results["config"]
    judged = [v for v in results["verdicts"] if v["verdict"] != "데이터 부족"]
    val = [results["markets"][v["market"]]["segments"]["val"]["runs"][VARIANT] for v in judged]
    out = {"judged": len(judged), "not_rejected": sum(v["verdict"] != "기각" for v in judged), "candidates": sum(v["verdict"] == "모의투자 후보" for v in judged)}
    if len(judged) < cfg["min_markets"]:
        return {**out, "share": None, "median_ann_log": None, "median_ann_log_2x_cost": None, "verdict": "데이터 부족"}
    share, med, med2 = out["not_rejected"] / len(judged), median(r["ann_log"] for r in val), median(r["ann_log_2x_cost"] for r in val)
    if share >= cfg["widen"] and med > 0 and med2 > 0:
        v = "확장 가능"
    elif share < cfg["refuse"] or med <= 0:
        v = "확장 불가"
    else:
        v = "혼재"
    return {**out, "share": share, "median_ann_log": med, "median_ann_log_2x_cost": med2, "verdict": v}


def run(data: Path) -> dict:
    cfg = CONFIG
    results = {"config": cfg, "markets": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        d = load(data, market)
        score, _ = exp027.score_on_grid(d)
        on, t1 = exp027.hold_flag(score), exp026.trend_on(d["close"], cfg["sma_n"])
        targets = {"B0": np.ones(len(on)), "T1": exp026.target(t1), VARIANT: exp026.target(on)}
        both = ~np.isnan(on) & ~np.isnan(t1)
        results["markets"][market] = {
            "sha256": d["sha256"], "first_day": d["ts"][0].date().isoformat(), "last_day": d["ts"][-1].date().isoformat(),
            "missing_days": int(np.isnan(d["close"]).sum()),
            "first_score_day": next((t.date().isoformat() for t, s in zip(d["ts"], score) if s == s), None),
            "same_state_as_t1": float((on[both] == t1[both]).mean()),
            "segments": exp026.evaluate(d, targets, "T1", cfg),
        }
    exp026.holm_by_segment(results, [VARIANT])
    results["verdicts"] = market_verdicts(results)
    results["group"] = group_verdict(results)
    return exp026.strip(results)


def _p(x, d: int = 1) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(results: dict) -> str:
    cfg, g = results["config"], results["group"]
    L: list[str] = []
    w = L.append
    w("# EXP-029 결과 | 결합 점수를 알트코인 16종목에 적용\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp029`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("종목, 조건, 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 42절에 고정했다. 2026년 자료는 읽지 않았다.\n")
    w("## 묶음 판정\n")
    w(f"**{g['verdict']}.** 판정한 종목 {g['judged']}개 중 기각이 아닌 종목 {g['not_rejected']}개"
      + (f"({g['share'] * 100:.0f}%)" if g["share"] is not None else "") + f", 모의투자 후보 {g['candidates']}개. "
      f"검증 구간 C1 연율 로그수익률의 종목 중앙값 {_p(g['median_ann_log'])}, 비용 두 배에서 {_p(g['median_ann_log_2x_cost'])}.\n")
    w("기준: 기각이 아닌 종목이 2/3 이상이고 두 중앙값이 0보다 크면 확장 가능, 1/3 미만이거나 중앙값이 0 이하이면 확장 불가, 그 밖은 혼재.\n")
    w("## 종목별 (검증 구간 2024~2025)\n")
    w("| 종목 | 개발 연율 | 검증 연율 (95% 구간) | Holm p | 비용 두 배 | Sharpe (보유, S-004) | 최대 낙폭 (보유, S-004) | 새 진입 | S-004와 같은 날 | 판정 |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    sh = lambda x: "–" if x is None else f"{x:.2f}"   # noqa: E731
    for v in results["verdicts"]:
        m = results["markets"][v["market"]]
        dv, vv = m["segments"]["dev"]["runs"], m["segments"]["val"]["runs"]
        a, b0, t1 = vv[VARIANT], vv["B0"], vv["T1"]
        w(f"| {v['market'][4:]} | {_p(dv[VARIANT]['ann_log'])} | {_p(a['ann_log'])} ({_p(a['ci_low'])} ~ {_p(a['ci_high'])}) | {a['p_holm']:.3f} | "
          f"{_p(a['ann_log_2x_cost'])} | {sh(a['sharpe'])} ({sh(b0['sharpe'])}, {sh(t1['sharpe'])}) | "
          f"{_p(-a['max_drawdown'])} ({_p(-b0['max_drawdown'])}, {_p(-t1['max_drawdown'])}) | {a['opens']} | {m['same_state_as_t1'] * 100:.0f}% | {v['verdict']} |")
    for name, label in (("dev", "개발 (2018~2023)"), ("val", "검증 (2024~2025)")):
        runs = [m["segments"][name]["runs"] for m in results["markets"].values()]
        w(f"\n{label} 종목 중앙값: C1 {_p(median(r[VARIANT]['ann_log'] for r in runs))}, S-004 {_p(median(r['T1']['ann_log'] for r in runs))}, "
          f"매수 후 보유 {_p(median(r['B0']['ann_log'] for r in runs))}. C1 연율이 양수인 종목 {sum(r[VARIANT]['ann_log'] > 0 for r in runs)}개, "
          f"매수 후 보유보다 높은 종목 {sum(r[VARIANT]['ann_log'] > r['B0']['ann_log'] for r in runs)}개, S-004보다 높은 종목 {sum(r[VARIANT]['ann_log'] > r['T1']['ann_log'] for r in runs)}개 (전체 {len(runs)}개).")
    w("\n## 자료\n")
    w("| 종목 | 첫 날 | 끝 날 | 일봉 없는 날 | 점수 첫 날 |")
    w("|---|---|---|---|---|")
    for k, m in results["markets"].items():
        w(f"| {k[4:]} | {m['first_day']} | {m['last_day']} | {m['missing_days']} | {m['first_score_day']} |")
    w(f"\n편도 비용 {(cfg['fee'] + cfg['slip']) * 100:.2f}%. 연율은 일 로그수익률 평균 × 365다.\n")
    w("## 읽는 법과 한계\n")
    w("- 지금 상장된 종목만 있어 상장폐지된 종목이 빠진다(생존 편향). 규칙과 매수 후 보유 모두 실제보다 좋게 나온다.")
    w("- 16종목은 함께 움직인다. 종목 수는 독립 표본 수가 아니다.")
    w("- 소형 종목의 실제 호가 차이는 가정한 비용보다 클 수 있다.")
    w("- 같은 구간을 EXP-007에서 이미 봤다(사후 탐색).")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path) -> dict:
    results = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
