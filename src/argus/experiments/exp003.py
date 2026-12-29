"""EXP-003: the EXP-001 breakout rules on 1-hour and 4-hour bars.

Every value in CONFIG and the decision rule were fixed in
docs/research/EXPERIMENTS.md section 10 before any result was seen.
This is a post-hoc follow-up to EXP-001 and reuses its dev and val segments.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

from argus import indicators as ind
from argus import stats
from argus.experiments import exp001
from argus.experiments.exp001 import UTC, _bounds, _num, _pct
from argus.sim import metrics, simulate

CONFIG = {
    **{k: exp001.CONFIG[k] for k in ("exchange", "markets", "entry_n", "exit_n", "rvol_n", "rvol_min", "ema_n",
                                     "fee", "slip", "cash", "min_order", "segments", "bootstrap", "alpha")},
    "id": "EXP-003",
    "source_unit": 15,
    "units": [60, 240],
    "min_trades": 30,
}
VARIANTS = ["B1", "B2", "B3", "B4"]


def signals(d: dict, cfg: dict) -> dict:
    """Same rules as EXP-001: one shared `ready` mask, variants differ only by the filter."""
    c, n = d["close"], len(d["close"])
    hi = ind.prev_max(d["high"], cfg["entry_n"])
    rv = ind.rvol(d["volume"], cfg["rvol_n"])
    em = ind.ema(c, cfg["ema_n"])
    xl = ind.prev_min_existing(d["low"], cfg["exit_n"])
    ready = [c[i] is not None and hi[i] is not None and rv[i] is not None and em[i] is not None for i in range(n)]
    brk = [ready[i] and c[i] > hi[i] for i in range(n)]
    vol = [ready[i] and rv[i] >= cfg["rvol_min"] for i in range(n)]
    trd = [ready[i] and c[i] > em[i] for i in range(n)]
    return {
        "ready": ready, "B1": brk,
        "B2": [brk[i] and vol[i] for i in range(n)],
        "B3": [brk[i] and trd[i] for i in range(n)],
        "B4": [brk[i] and vol[i] and trd[i] for i in range(n)],
        "exit": [c[i] is not None and xl[i] is not None and c[i] < xl[i] for i in range(n)],
        "hold": [c[i] is not None for i in range(n)],
        "never": [False] * n,
    }


def _sim(d: dict, entry: list, exit_: list, lo: int, hi: int, fee: float, slip: float) -> dict:
    return simulate(d["ts"], d["open"], d["close"], entry, exit_, lo, hi, CONFIG["cash"], fee, slip, CONFIG["min_order"])


def _ann_log(res: dict) -> float:
    _, r = stats.daily_log_returns(res["eq_ts"], res["equity"], CONFIG["cash"])
    return float(r.mean() * 365)


def _breakeven(d: dict, entry: list, exit_: list, lo: int, hi: int) -> float | None:
    """Per-side cost at which the net return is zero. None if it loses at zero cost."""
    cash = CONFIG["cash"]

    def final(cost: float) -> float:
        r = _sim(d, entry, exit_, lo, hi, cost, 0.0)
        return r["equity"][-1] if r["equity"] else cash

    if final(0.0) <= cash:
        return None
    a, b = 0.0, 0.05
    if final(b) > cash:
        return b
    for _ in range(18):
        m = (a + b) / 2
        a, b = (m, b) if final(m) > cash else (a, m)
    return (a + b) / 2


def _yearly(res: dict) -> dict:
    out, prev, last = {}, CONFIG["cash"], {}
    days, vals = stats.daily_equity(res["eq_ts"], res["equity"])
    for d_, v in zip(days, vals):
        last[d_.year] = v
    for y in sorted(last):
        out[str(y)] = last[y] / prev - 1
        prev = last[y]
    return out


def _without_best(trades: list[dict]) -> float | None:
    """Compounded return of the closed trades with the single most profitable one removed."""
    if len(trades) < 2:
        return None
    rets = sorted(t["ret"] for t in trades)[:-1]
    return math.exp(sum(math.log1p(r) for r in rets)) - 1


def run_unit(d15: dict, unit: int, segments: list[str]) -> dict:
    cfg = CONFIG
    grid, (o, h, l, c, v) = ind.resample(d15["ts"], cfg["source_unit"], unit // cfg["source_unit"],
                                         d15["open"], d15["high"], d15["low"], d15["close"], d15["volume"])
    d = {"ts": grid, "open": o, "high": h, "low": l, "close": c, "volume": v}
    sig = signals(d, cfg)
    out = {}
    for name in segments:
        lo, hi = _bounds(grid, cfg["segments"][name])
        bars = sum(1 for i in range(lo, hi) if c[i] is not None)
        seg = {"bars": bars, "missing_bars": (hi - lo) - bars, "ready_ratio": sum(sig["ready"][lo:hi]) / bars, "runs": {}}
        hold = _sim(d, sig["hold"], sig["never"], lo, hi, cfg["fee"], cfg["slip"])
        m = metrics(hold, cfg["cash"])
        _, r = stats.daily_log_returns(hold["eq_ts"], hold["equity"], cfg["cash"])
        m.update(sharpe=stats.sharpe(r), yearly=_yearly(hold), ann_log=float(r.mean() * 365))
        seg["runs"]["B0"] = m
        bs = cfg["bootstrap"]
        for k in VARIANTS:
            res = _sim(d, sig[k], sig["exit"], lo, hi, cfg["fee"], cfg["slip"])
            m = metrics(res, cfg["cash"])
            _, r = stats.daily_log_returns(res["eq_ts"], res["equity"], cfg["cash"])
            boot = stats.block_bootstrap_mean(r, bs["block_days"], bs["n"], bs["seed"])
            gross = _sim(d, sig[k], sig["exit"], lo, hi, 0.0, 0.0)
            twice = _sim(d, sig[k], sig["exit"], lo, hi, cfg["fee"] * 2, cfg["slip"] * 2)
            m.update(
                sharpe=stats.sharpe(r), yearly=_yearly(res), signals=sum(sig[k][lo:hi]),
                ann_log=boot["mean"] * 365, ci_low=boot["ci_low"] * 365, ci_high=boot["ci_high"] * 365, p=boot["p"],
                gross_return=metrics(gross, cfg["cash"])["net_return"],
                net_return_2x_cost=metrics(twice, cfg["cash"])["net_return"], ann_log_2x_cost=_ann_log(twice),
                breakeven_cost_per_side=_breakeven(d, sig[k], sig["exit"], lo, hi),
                return_without_best_trade=_without_best(res["trades"]),
                best_trade_return=max((t["ret"] for t in res["trades"]), default=None),
            )
            seg["runs"][k] = m
        out[name] = seg
    return out


def verdicts(results: dict) -> list[dict]:
    """Apply the decision rule fixed in EXPERIMENTS.md section 10."""
    cfg, out = CONFIG, []
    for market, units in results["markets"].items():
        for unit, segs in units["units"].items():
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
                out.append({"market": market, "unit": int(unit), "variant": k, "verdict": v})
    return out


def run(data: Path, segments: list[str]) -> dict:
    cfg = CONFIG
    results = {"config": cfg, "segments_run": segments, "markets": {},
               "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        d15 = exp001.load(data, market, cfg["source_unit"])
        results["markets"][market] = {
            "sha256": d15["sha256"], "rows": d15["rows"],
            "units": {str(u): run_unit(d15, u, segments) for u in cfg["units"]},
        }
    for name in segments:  # Holm across the 16 tests of each segment
        runs = [u[name]["runs"][k] for m in results["markets"].values() for u in m["units"].values() for k in VARIANTS]
        for r, adj in zip(runs, stats.holm([r["p"] for r in runs])):
            r["p_holm"] = adj
    results["verdicts"] = verdicts(results)
    return results


SEG_KO = exp001.SEG_KO
RULE_KO = exp001.RULE_KO
UNIT_KO = {60: "1시간 봉", 240: "4시간 봉"}


def render(results: dict) -> str:
    cfg = results["config"]
    L: list[str] = []
    w = L.append
    w("# EXP-003 결과 | 긴 봉 주기의 돌파\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp003`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 10절에 고정했다. "
      "EXP-001 결과를 본 뒤 봉 주기만 바꾼 사후 탐색이며 같은 구간을 다시 썼다. "
      "아래 수치는 과거 데이터의 모의 결과이며 실거래 수익을 보장하지 않는다.\n")
    if "final" not in results["segments_run"]:
        w("**최종 미사용 구간(2026년)은 실행하지 않았다.**\n")

    w("## 판정\n")
    w("| 종목 | 봉 | 실험 | 규칙 | 개발 연율 로그수익률 | 검증 연율 로그수익률 (95% 구간) | Holm p | 검증 거래 수 | 판정 |\n|---|---|---|---|---|---|---|---|---|")
    for v in results["verdicts"]:
        segs = results["markets"][v["market"]]["units"][str(v["unit"])]
        dv, vv = segs["dev"]["runs"][v["variant"]], segs["val"]["runs"][v["variant"]]
        w(f"| {v['market']} | {UNIT_KO[v['unit']]} | {v['variant']} | {RULE_KO[v['variant']]} | {_pct(dv['ann_log'])} | "
          f"{_pct(vv['ann_log'])} ({_pct(vv['ci_low'])} ~ {_pct(vv['ci_high'])}) | {vv['p_holm']:.3f} | {vv['trades']} | **{v['verdict']}** |")
    w("")

    for name in results["segments_run"]:
        w(f"## {SEG_KO[name]} ({cfg['segments'][name][0]} ~ {cfg['segments'][name][1]} 직전, UTC)\n")
        for market, mr in results["markets"].items():
            for unit, segs in mr["units"].items():
                seg = segs[name]
                w(f"### {market}, {UNIT_KO[int(unit)]}\n")
                w(f"봉 {seg['bars']:,}개, 결측 {seg['missing_bars']:,}개. 진입이 허용된 봉은 {seg['ready_ratio'] * 100:.1f}%다.\n")
                w("| 실험 | 규칙 | 순수익률 | 비용 0 | 비용 2배 | 연율 로그수익률 | 최대 낙폭 | Sharpe | 거래 수 | 승률 | 거래당 순수익 | 평균 보유(시간) | 시장 노출 | 손익분기 비용(편도) | 최고 거래 제외 누적 |")
                w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
                for k in ["B0"] + VARIANTS:
                    m = seg["runs"][k]
                    be = m.get("breakeven_cost_per_side")
                    be_s = "–" if k == "B0" else ("비용 0에서도 손실" if be is None else f"{be * 100:.3f}%")
                    w(f"| {k} | {RULE_KO[k]} | {_pct(m['net_return'])} | {_pct(m.get('gross_return'))} | {_pct(m.get('net_return_2x_cost'))} | "
                      f"{_pct(m['ann_log'])} | {_pct(-m['max_drawdown'])} | {_num(m['sharpe'])} | {m['trades']:,} | {_pct(m['win_rate']).lstrip('+')} | "
                      f"{_pct(m['avg_trade_return'], 3)} | {_num(m['avg_hold_hours'], 1)} | {m['exposure'] * 100:.1f}% | {be_s} | "
                      f"{_pct(m.get('return_without_best_trade'))} |")
                w("")
                years = sorted(seg["runs"]["B0"]["yearly"])
                w("연도별 순수익률:\n")
                w("| 실험 | " + " | ".join(years) + " |\n|---|" + "---|" * len(years))
                for k in ["B0"] + VARIANTS:
                    w(f"| {k} | " + " | ".join(_pct(seg["runs"][k]["yearly"].get(y)) for y in years) + " |")
                w("")

    w("## 고정 조건\n")
    w(f"- 업비트 {', '.join(cfg['markets'])}. 15분 봉을 UTC 경계로 합친 60분, 240분 봉. 합칠 봉이 하나라도 없으면 결측.")
    w(f"- 진입은 직전 {cfg['entry_n']}봉 고가 돌파, 청산은 직전 {cfg['exit_n']}봉 저가 이탈. RVOL ≥ {cfg['rvol_min']}, EMA({cfg['ema_n']}).")
    w(f"- 수수료 편도 {cfg['fee'] * 100:.2f}%(가정), 불리한 가격 조정 편도 {cfg['slip'] * 100:.2f}%. 초기 현금 {cfg['cash']:,.0f}원.")
    w(f"- 블록 부트스트랩: 블록 {cfg['bootstrap']['block_days']}일, {cfg['bootstrap']['n']:,}회, 시드 {cfg['bootstrap']['seed']}. Holm 보정은 구간별 16건.")
    w("")
    w("| 종목 | 15분 봉 수 | 데이터 sha256 |\n|---|---|---|")
    for market, r in results["markets"].items():
        w(f"| {market} | {r['rows']:,} | `{r['sha256']}` |")
    w("")
    w("## 한계\n")
    w("- 사후 탐색이다. EXP-001과 같은 구간을 다시 써서 검증 구간이 깨끗한 표본이 아니다.")
    w("- 수수료와 불리한 가격 조정은 가정값이다. 봉 시가 체결을 가정했고 호가 잔량과 주문 지연은 반영하지 않았다.")
    w("- 두 종목, 한 거래소의 결과다. 두 종목 모두 이 기간에 크게 올랐다. 상승장에서 매수 전용 추세 규칙이 양수인 것은 규칙의 예측력을 뜻하지 않는다.")
    w("- 구간 끝에 열린 포지션은 마지막 종가로 평가했고 청산 비용은 빼지 않았다.")
    w("- 거래소 파산, 입출금 정지 같은 비체계적 위험은 모형에 없다.")
    w("- p값은 '일별 로그수익률 평균이 0'이라는 가설에 대한 것이다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path, segments: list[str]) -> dict:
    results = run(data, segments)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
