"""EXP-002: Strategy001 (freqtrade-strategies) rules re-implemented on Upbit 5-minute bars.

Every value in CONFIG and the decision rule were fixed in
docs/research/EXPERIMENTS.md section 5 before any result was seen.
The rules are re-written from the published strategy; no GPL code is copied.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from argus import indicators as ind
from argus import sim_roi, stats
from argus.experiments import exp001
from argus.experiments.exp001 import UTC, _bounds, _num, _pct
from argus.sim import metrics, simulate

CONFIG = {
    **{k: exp001.CONFIG[k] for k in ("exchange", "markets", "fee", "slip", "cash", "min_order", "segments", "bootstrap", "alpha")},
    "id": "EXP-002",
    "unit": 5,
    "ema": [20, 50, 100],
    "roi": [[0, 0.05], [20, 0.04], [30, 0.03], [60, 0.01]],
    "stop": -0.10,
    "min_trades": 100,
}
VARIANTS = ["S-002a", "S-002b"]
RULE_KO = {"B0": "매수 후 보유", "S-002a": "EMA 교차만", "S-002b": "EMA 교차 + 하이킨아시 (원본)"}
REASON_KO = {"roi": "ROI", "stop": "손절", "signal": "청산 신호"}


def signals(d: dict, cfg: dict) -> dict:
    c, n = d["close"], len(d["close"])
    e20, e50, e100 = (ind.ema(c, k) for k in cfg["ema"])
    ha_o, ha_c = ind.heikin_ashi(d["open"], d["high"], d["low"], c)
    ready = [e100[i] is not None for i in range(n)]  # EMA100 valid implies EMA20 and EMA50 are too
    up = ind.crossed_above(e20, e50)
    cross = [ready[i] and up[i] for i in range(n)]
    ha_up = [ready[i] and ha_c[i] > e20[i] and ha_o[i] < ha_c[i] for i in range(n)]
    x = ind.crossed_above(e50, e100)
    return {
        "ready": ready,
        "S-002a": cross,
        "S-002b": [cross[i] and ha_up[i] for i in range(n)],
        "exit": [ready[i] and x[i] and ha_c[i] < e20[i] and ha_o[i] > ha_c[i] for i in range(n)],
        "hold": [c[i] is not None for i in range(n)],
        "never": [False] * n,
    }


def _sim(d: dict, entry: list, exit_: list, lo: int, hi: int, cost_mult: float = 1.0, stop_first: bool = True) -> dict:
    cfg = CONFIG
    return sim_roi.simulate(d["ts"], d["open"], d["high"], d["low"], d["close"], entry, exit_, lo, hi, cfg["cash"],
                            cfg["fee"] * cost_mult, cfg["slip"] * cost_mult, [tuple(r) for r in cfg["roi"]], cfg["stop"],
                            stop_first=stop_first, min_order=cfg["min_order"])


def _daily(res: dict):
    return stats.daily_log_returns(res["eq_ts"], res["equity"], CONFIG["cash"])[1]


def _by_reason(trades: list[dict]) -> dict:
    out = {}
    for k in ("roi", "stop", "signal"):
        rs = [t["ret"] for t in trades if t["reason"] == k]
        out[k] = {"n": len(rs), "avg_ret": sum(rs) / len(rs) if rs else None}
    return out


def run_market(data: Path, market: str, segments: list[str]) -> dict:
    cfg = CONFIG
    d = exp001.load(data, market, cfg["unit"])
    sig = signals(d, cfg)
    out = {"sha256": d["sha256"], "rows": d["rows"], "segments": {}}
    bs = cfg["bootstrap"]
    for name in segments:
        lo, hi = _bounds(d["ts"], cfg["segments"][name])
        bars = sum(1 for i in range(lo, hi) if d["close"][i] is not None)
        seg = {"bars": bars, "missing_bars": (hi - lo) - bars, "ready_ratio": sum(sig["ready"][lo:hi]) / bars,
               "exit_signals": sum(sig["exit"][lo:hi]), "runs": {}}
        hold = simulate(d["ts"], d["open"], d["close"], sig["hold"], sig["never"], lo, hi, cfg["cash"], cfg["fee"], cfg["slip"], cfg["min_order"])
        m = metrics(hold, cfg["cash"])
        r = _daily(hold)
        m.update(sharpe=stats.sharpe(r), ann_log=float(r.mean() * 365))
        seg["runs"]["B0"] = m
        daily = {}
        for k in VARIANTS:
            res = _sim(d, sig[k], sig["exit"], lo, hi)
            m = metrics(res, cfg["cash"])
            r = daily[k] = _daily(res)
            boot = stats.block_bootstrap_mean(r, bs["block_days"], bs["n"], bs["seed"])
            m.update(
                sharpe=stats.sharpe(r), signals=sum(sig[k][lo:hi]), reasons=_by_reason(res["trades"]),
                ambiguous_bars=res["ambiguous_bars"],
                ann_log=boot["mean"] * 365, ci_low=boot["ci_low"] * 365, ci_high=boot["ci_high"] * 365, p=boot["p"],
                ann_log_0x_cost=float(_daily(_sim(d, sig[k], sig["exit"], lo, hi, 0.0)).mean() * 365),
                ann_log_2x_cost=float(_daily(_sim(d, sig[k], sig["exit"], lo, hi, 2.0)).mean() * 365),
                ann_log_roi_first=float(_daily(_sim(d, sig[k], sig["exit"], lo, hi, 1.0, stop_first=False)).mean() * 365),
            )
            seg["runs"][k] = m
        boot = stats.block_bootstrap_mean(daily["S-002b"] - daily["S-002a"], bs["block_days"], bs["n"], bs["seed"])
        seg["ha_effect"] = {"ann_log_diff": boot["mean"] * 365, "ci_low": boot["ci_low"] * 365, "ci_high": boot["ci_high"] * 365, "p": boot["p"]}
        out["segments"][name] = seg
    return out


def verdicts(results: dict) -> list[dict]:
    """Apply the decision rule fixed in EXPERIMENTS.md section 5."""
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
    w("# EXP-002 결과 | Strategy001 규칙 재구현\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp002`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 5절에 고정했다. "
      "원본은 교육용 예제이며 성과 주장이 없다. 아래 수치는 과거 데이터의 모의 결과이며 실거래 수익을 보장하지 않는다.\n")
    if "final" not in results["segments_run"]:
        w("**최종 미사용 구간(2026년)은 실행하지 않았다.**\n")

    w("## 판정\n")
    w("| 종목 | 변형 | 규칙 | 개발 연율 로그수익률 | 검증 연율 로그수익률 (95% 구간) | Holm p | 검증 거래 수 | 판정 |\n|---|---|---|---|---|---|---|---|")
    for v in results["verdicts"]:
        segs = results["markets"][v["market"]]["segments"]
        dv, vv = segs["dev"]["runs"][v["variant"]], segs["val"]["runs"][v["variant"]]
        w(f"| {v['market']} | {v['variant']} | {RULE_KO[v['variant']]} | {_pct(dv['ann_log'])} | "
          f"{_pct(vv['ann_log'])} ({_pct(vv['ci_low'])} ~ {_pct(vv['ci_high'])}) | {vv['p_holm']:.3f} | {vv['trades']:,} | **{v['verdict']}** |")
    w("")

    for name in results["segments_run"]:
        w(f"## {exp001.SEG_KO[name]} ({cfg['segments'][name][0]} ~ {cfg['segments'][name][1]} 직전, UTC)\n")
        for market, mr in results["markets"].items():
            seg = mr["segments"][name]
            w(f"### {market}\n")
            w(f"봉 {seg['bars']:,}개, 결측 {seg['missing_bars']:,}개. 지표가 유효한 봉은 {seg['ready_ratio'] * 100:.1f}%다. "
              f"청산 신호 조건이 성립한 봉은 {seg['exit_signals']:,}개다.\n")
            w("| 변형 | 규칙 | 순수익률 | 연율 로그수익률 | 비용 0 | 비용 2배 | ROI 우선 가정 | 최대 낙폭 | Sharpe | 거래 수 | 승률 | 거래당 순수익 | 평균 보유(시간) | 시장 노출 |")
            w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
            for k in ["B0"] + VARIANTS:
                m = seg["runs"][k]
                w(f"| {k} | {RULE_KO[k]} | {_pct(m['net_return'])} | {_pct(m['ann_log'])} | {_pct(m.get('ann_log_0x_cost'))} | "
                  f"{_pct(m.get('ann_log_2x_cost'))} | {_pct(m.get('ann_log_roi_first'))} | {_pct(-m['max_drawdown'])} | {_num(m['sharpe'])} | "
                  f"{m['trades']:,} | {_pct(m['win_rate']).lstrip('+')} | {_pct(m['avg_trade_return'], 3)} | {_num(m['avg_hold_hours'], 1)} | {m['exposure'] * 100:.1f}% |")
            w("")
            w("비용 0, 비용 2배, ROI 우선 가정 열은 연율 로그수익률이다.\n")
            w("청산 사유:\n")
            w("| 변형 | ROI 건수 | ROI 평균 수익률 | 손절 건수 | 손절 평균 수익률 | 청산 신호 건수 | 청산 신호 평균 수익률 | ROI와 손절이 함께 닿은 봉 |\n|---|---|---|---|---|---|---|---|")
            for k in VARIANTS:
                m = seg["runs"][k]
                rs = m["reasons"]
                w(f"| {k} | {rs['roi']['n']:,} | {_pct(rs['roi']['avg_ret'], 2)} | {rs['stop']['n']:,} | {_pct(rs['stop']['avg_ret'], 2)} | "
                  f"{rs['signal']['n']:,} | {_pct(rs['signal']['avg_ret'], 2)} | {m['ambiguous_bars']:,} |")
            w("")
            e = seg["ha_effect"]
            w(f"하이킨아시 조건의 기여(S-002b − S-002a): 연율 로그수익률 차이 {_pct(e['ann_log_diff'])} "
              f"(95% 구간 {_pct(e['ci_low'])} ~ {_pct(e['ci_high'])}, p = {e['p']:.3f}). 판정 대상이 아닌 보조 보고다.\n")

    w("## 고정 조건\n")
    w(f"- 업비트 {', '.join(cfg['markets'])}, {cfg['unit']}분 봉. EMA {cfg['ema']}. ROI {cfg['roi']} (분, 수수료 차감 수익률). 손절 {cfg['stop'] * 100:.0f}%.")
    w(f"- 수수료 편도 {cfg['fee'] * 100:.2f}%(가정). 불리한 가격 조정 {cfg['slip'] * 100:.2f}%는 시가 체결과 손절에만 적용.")
    w(f"- 블록 부트스트랩: 블록 {cfg['bootstrap']['block_days']}일, {cfg['bootstrap']['n']:,}회, 시드 {cfg['bootstrap']['seed']}. Holm 보정은 구간별 4건.")
    w("")
    w("| 종목 | 봉 수 | 데이터 sha256 |\n|---|---|---|")
    for market, r in results["markets"].items():
        w(f"| {market} | {r['rows']:,} | `{r['sha256']}` |")
    w("")
    w("## 한계\n")
    w("- 규칙을 다시 구현한 것이다. freqtrade 백테스터와 체결 처리 세부가 다를 수 있고, 원본의 분산 보유 설정은 재현하지 않았다.")
    w("- 5분 봉 안의 가격 경로를 모른다. ROI와 손절이 같은 봉에 닿으면 손절 우선으로 처리했고 ROI 우선 결과를 함께 냈다.")
    w("- ROI 청산은 목표가에 정확히 체결된다고 가정했다. 실제 지정가 주문은 대기열 때문에 체결되지 않을 수 있다.")
    w("- 수수료와 불리한 가격 조정은 가정값이다. 구간 끝에 열린 포지션은 마지막 종가로 평가했다.")
    w("- 거래소 파산, 입출금 정지 같은 비체계적 위험은 모형에 없다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path, segments: list[str]) -> dict:
    results = run(data, segments)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
