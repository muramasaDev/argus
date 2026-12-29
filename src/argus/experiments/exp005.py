"""EXP-005: two daily trend rules taken from the literature, long-only.

Every value in CONFIG and the decision rule were fixed in
docs/research/EXPERIMENTS.md section 13 before any result was seen.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from argus import indicators as ind
from argus import stats
from argus.experiments import exp001, exp003
from argus.experiments.exp001 import UTC, _bounds, _num, _pct
from argus.sim import metrics

CONFIG = {
    **{k: exp001.CONFIG[k] for k in ("exchange", "markets", "fee", "slip", "cash", "min_order", "segments", "bootstrap", "alpha")},
    "id": "EXP-005",
    "source_unit": 15,
    "unit": 1440,
    "sma_n": 20,
    "mom_lookback": 28,
    "mom_every": 5,
    "min_trades": 20,
}
VARIANTS = ["T1", "T2"]
RULE_KO = {"B0": "매수 후 보유", "T1": "종가 > 20일 이동평균", "T2": "28일 수익률 > 0, 5일마다 판정"}


def signals(d: dict, cfg: dict) -> dict:
    """Entry and exit flags per daily bar. With no valid indicator both are False, so the position is left as it is."""
    c, n = d["close"], len(d["close"])
    ma = ind.sma(c, cfg["sma_n"])
    t1_in = [ma[i] is not None and c[i] > ma[i] for i in range(n)]
    t1_out = [ma[i] is not None and c[i] <= ma[i] for i in range(n)]
    k = cfg["mom_lookback"]
    t2_in, t2_out = [False] * n, [False] * n
    for i in range(k, n):
        day = int(d["ts"][i].timestamp()) // 86400
        if day % cfg["mom_every"] or c[i] is None or c[i - k] is None:
            continue
        t2_in[i], t2_out[i] = c[i] > c[i - k], c[i] <= c[i - k]
    return {"T1": (t1_in, t1_out), "T2": (t2_in, t2_out),
            "hold": [c[i] is not None for i in range(n)], "never": [False] * n}


def run_market(data: Path, market: str, segments: list[str]) -> dict:
    cfg = CONFIG
    d15 = exp001.load(data, market, cfg["source_unit"])
    grid, (o, h, l, c, v) = ind.resample(d15["ts"], cfg["source_unit"], cfg["unit"] // cfg["source_unit"],
                                         d15["open"], d15["high"], d15["low"], d15["close"], d15["volume"], need="ends")
    d = {"ts": grid, "open": o, "high": h, "low": l, "close": c, "volume": v}
    sig = signals(d, cfg)
    out = {"sha256": d15["sha256"], "rows": d15["rows"], "segments": {}}
    bs = cfg["bootstrap"]
    sim = exp003._sim  # same cash, fee handling and minimum order as EXP-003
    for name in segments:
        lo, hi = _bounds(grid, cfg["segments"][name])
        bars = sum(1 for i in range(lo, hi) if c[i] is not None)
        seg = {"bars": bars, "missing_bars": (hi - lo) - bars, "runs": {}}
        hold = sim(d, sig["hold"], sig["never"], lo, hi, cfg["fee"], cfg["slip"])
        m = metrics(hold, cfg["cash"])
        _, r = stats.daily_log_returns(hold["eq_ts"], hold["equity"], cfg["cash"])
        m.update(sharpe=stats.sharpe(r), yearly=exp003._yearly(hold), ann_log=float(r.mean() * 365))
        seg["runs"]["B0"] = m
        for k in VARIANTS:
            ent, ext = sig[k]
            res = sim(d, ent, ext, lo, hi, cfg["fee"], cfg["slip"])
            m = metrics(res, cfg["cash"])
            _, r = stats.daily_log_returns(res["eq_ts"], res["equity"], cfg["cash"])
            boot = stats.block_bootstrap_mean(r, bs["block_days"], bs["n"], bs["seed"])
            twice = sim(d, ent, ext, lo, hi, cfg["fee"] * 2, cfg["slip"] * 2)
            m.update(
                sharpe=stats.sharpe(r), yearly=exp003._yearly(res),
                ann_log=boot["mean"] * 365, ci_low=boot["ci_low"] * 365, ci_high=boot["ci_high"] * 365, p=boot["p"],
                gross_return=metrics(sim(d, ent, ext, lo, hi, 0.0, 0.0), cfg["cash"])["net_return"],
                net_return_2x_cost=metrics(twice, cfg["cash"])["net_return"], ann_log_2x_cost=exp003._ann_log(twice),
                breakeven_cost_per_side=exp003._breakeven(d, ent, ext, lo, hi),
                return_without_best_trade=exp003._without_best(res["trades"]),
            )
            seg["runs"][k] = m
        out["segments"][name] = seg
    return out


def verdicts(results: dict) -> list[dict]:
    """Apply the decision rule fixed in EXPERIMENTS.md section 13."""
    cfg, out = CONFIG, []
    for market, r in results["markets"].items():
        segs = r["segments"]
        if "dev" not in segs or "val" not in segs:
            continue
        b0 = segs["val"]["runs"]["B0"]
        for k in VARIANTS:
            dv, vv = segs["dev"]["runs"][k], segs["val"]["runs"][k]
            if vv["trades"] < cfg["min_trades"]:
                v = "데이터 부족"
            elif dv["ann_log"] <= 0 or vv["ann_log"] <= 0:
                v = "기각"
            elif (vv["p_holm"] < cfg["alpha"] and dv["ann_log_2x_cost"] > 0 and vv["ann_log_2x_cost"] > 0
                  and vv["sharpe"] is not None and b0["sharpe"] is not None and vv["sharpe"] > b0["sharpe"]
                  and vv["max_drawdown"] < b0["max_drawdown"]):
                v = "모의투자 후보"
            else:
                v = "근거 부족"
            out.append({"market": market, "variant": k, "verdict": v})
    return out


def run(data: Path, segments: list[str]) -> dict:
    results = {"config": CONFIG, "segments_run": segments, "markets": {},
               "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in CONFIG["markets"]:
        results["markets"][market] = run_market(data, market, segments)
    for name in segments:  # Holm across the 4 tests of each segment
        runs = [m["segments"][name]["runs"][k] for m in results["markets"].values() for k in VARIANTS]
        for r, adj in zip(runs, stats.holm([r["p"] for r in runs])):
            r["p_holm"] = adj
    results["verdicts"] = verdicts(results)
    return results


def render(results: dict) -> str:
    cfg = results["config"]
    L: list[str] = []
    w = L.append
    w("# EXP-005 결과 | 일봉 추세 규칙\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp005`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 13절에 고정했다. "
      "규칙의 파라미터는 원 논문이 고른 최고값이라 선택 편향이 있고, 개발 구간은 원 논문의 표본과 겹친다. "
      "아래 수치는 과거 데이터의 모의 결과이며 실거래 수익을 보장하지 않는다.\n")
    if "final" not in results["segments_run"]:
        w("**최종 미사용 구간(2026년)은 실행하지 않았다.**\n")
    w("## 판정\n")
    w("| 종목 | 규칙 | 내용 | 개발 연율 로그수익률 | 검증 연율 로그수익률 (95% 구간) | Holm p | 검증 거래 수 | 판정 |\n|---|---|---|---|---|---|---|---|")
    for v in results["verdicts"]:
        segs = results["markets"][v["market"]]["segments"]
        dv, vv = segs["dev"]["runs"][v["variant"]], segs["val"]["runs"][v["variant"]]
        w(f"| {v['market']} | {v['variant']} | {RULE_KO[v['variant']]} | {_pct(dv['ann_log'])} | "
          f"{_pct(vv['ann_log'])} ({_pct(vv['ci_low'])} ~ {_pct(vv['ci_high'])}) | {vv['p_holm']:.3f} | {vv['trades']} | **{v['verdict']}** |")
    w("")
    for name in results["segments_run"]:
        w(f"## {exp001.SEG_KO[name]} ({cfg['segments'][name][0]} ~ {cfg['segments'][name][1]} 직전, UTC)\n")
        for market, mr in results["markets"].items():
            seg = mr["segments"][name]
            w(f"### {market}\n")
            w(f"일봉 {seg['bars']:,}개, 결측 {seg['missing_bars']:,}개.\n")
            w("| 규칙 | 내용 | 순수익률 | 비용 0 | 비용 2배 | 연율 로그수익률 | 최대 낙폭 | Sharpe | 거래 수 | 승률 | 거래당 순수익 | 평균 보유(일) | 시장 노출 | 손익분기 비용(편도) | 최고 거래 제외 누적 |")
            w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
            for k in ["B0"] + VARIANTS:
                m = seg["runs"][k]
                be = m.get("breakeven_cost_per_side")
                be_s = "–" if k == "B0" else ("비용 0에서도 손실" if be is None else f"{be * 100:.2f}%")
                hold = None if m["avg_hold_hours"] is None else m["avg_hold_hours"] / 24
                w(f"| {k} | {RULE_KO[k]} | {_pct(m['net_return'])} | {_pct(m.get('gross_return'))} | {_pct(m.get('net_return_2x_cost'))} | "
                  f"{_pct(m['ann_log'])} | {_pct(-m['max_drawdown'])} | {_num(m['sharpe'])} | {m['trades']:,} | {_pct(m['win_rate']).lstrip('+')} | "
                  f"{_pct(m['avg_trade_return'], 2)} | {_num(hold, 1)} | {m['exposure'] * 100:.1f}% | {be_s} | {_pct(m.get('return_without_best_trade'))} |")
            w("")
            years = sorted(seg["runs"]["B0"]["yearly"])
            w("연도별 순수익률:\n")
            w("| 규칙 | " + " | ".join(years) + " |\n|---|" + "---|" * len(years))
            for k in ["B0"] + VARIANTS:
                w(f"| {k} | " + " | ".join(_pct(seg["runs"][k]["yearly"].get(y)) for y in years) + " |")
            w("")
    w("## 고정 조건\n")
    w(f"- 업비트 {', '.join(cfg['markets'])}. 15분 봉을 UTC 00:00 경계로 합친 일봉(첫 봉과 마지막 봉이 있어야 유효). 매수 전용.")
    w(f"- T1: 종가 > {cfg['sma_n']}일 단순이동평균. T2: {cfg['mom_lookback']}일 수익률 > 0, {cfg['mom_every']}일마다 판정.")
    w(f"- 수수료 편도 {cfg['fee'] * 100:.2f}%(가정), 불리한 가격 조정 편도 {cfg['slip'] * 100:.2f}%. 초기 현금 {cfg['cash']:,.0f}원.")
    w(f"- 블록 부트스트랩: 블록 {cfg['bootstrap']['block_days']}일, {cfg['bootstrap']['n']:,}회, 시드 {cfg['bootstrap']['seed']}. Holm 보정은 구간별 4건.")
    w("")
    w("## 한계\n")
    w("- 파라미터는 원 논문이 탐색해 고른 값이고 개발 구간이 그 표본과 겹친다. 개발 구간 성과는 독립 근거가 아니다.")
    w("- 사후 탐색이며 같은 구간을 다시 썼다. 검증 구간 2년은 일봉 규칙의 거래 수로는 짧다.")
    w("- 두 종목 모두 이 기간에 크게 올랐다. 매수 전용 규칙의 양수 수익은 상승장의 결과와 구분되지 않는다.")
    w("- 일봉 시가 체결을 가정했다. 구간 끝에 열린 포지션은 마지막 종가로 평가했다. 거래소 파산 같은 비체계적 위험은 모형에 없다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path, segments: list[str]) -> dict:
    results = run(data, segments)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
