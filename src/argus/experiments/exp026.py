"""EXP-026: the daily trend rule with its weight scaled down when volatility is high.

Every value in CONFIG and the decision rule were fixed in
docs/research/EXPERIMENTS.md section 39 before any result was seen. Bars from 2026 on are
dropped before anything is computed: the final segment is not touched.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np

from argus import indicators as ind
from argus import stats
from argus.analysis import indicators as I
from argus.experiments import exp001
from argus.experiments.exp001 import UTC, _num, _pct

CONFIG = {
    **{k: exp001.CONFIG[k] for k in ("exchange", "markets", "fee", "slip", "cash", "min_order", "bootstrap", "alpha")},
    "segments": {k: exp001.CONFIG["segments"][k] for k in ("dev", "val")},
    "id": "EXP-026",
    "source_unit": 15,
    "sma_n": 20,
    "vol_n": 56,
    "band": 0.10,
    "check_btc_dev_net": 30.902,    # EXP-005 T1, KRW-BTC, development segment
    "check_tolerance": 0.005,
}
CUTOFF = datetime(2026, 1, 1, tzinfo=UTC)
RULE_KO = {"B0": "매수 후 보유", "T1": "S-004 (비중 1)", "V1": "S-004 × 변동성 비중"}


def daily(data: Path, market: str) -> dict:
    """Daily bars before 2026 as arrays on the calendar grid. A day without a real open and close is NaN: nothing is filled."""
    d15 = exp001.load(data, market, CONFIG["source_unit"])
    grid, cols = ind.resample(d15["ts"], CONFIG["source_unit"], 1440 // CONFIG["source_unit"],
                              d15["open"], d15["high"], d15["low"], d15["close"], d15["volume"], need="ends")
    keep = [i for i, t in enumerate(grid) if t < CUTOFF]
    o, h, l, c, v = (np.array([np.nan if col[i] is None else col[i] for i in keep], dtype=float) for col in cols)
    bad = np.isnan(o) | np.isnan(c)
    for x in (o, h, l, c, v):
        x[bad] = np.nan
    return {"ts": [grid[i] for i in keep], "open": o, "high": h, "low": l, "close": c, "volume": v, "sha256": d15["sha256"]}


def trend_on(c: np.ndarray, n: int) -> np.ndarray:
    """1 where close > SMA(n), 0 where not, NaN where any of the n days is missing."""
    ma = I.sma(c, n)
    on = np.where(c > ma, 1.0, 0.0)
    on[np.isnan(ma)] = np.nan
    return on


def vol_weight(c: np.ndarray, n: int) -> np.ndarray:
    """min(1, expanding median of sigma / sigma), sigma the standard deviation of the last n daily log returns. NaN before the first sigma."""
    r = np.diff(np.log(c), prepend=np.nan)
    sig = I._rolling(r, n, np.std) * math.sqrt(n / (n - 1))    # sample standard deviation
    w = np.full(len(c), np.nan)
    seen: list[float] = []
    for i, s in enumerate(sig.tolist()):
        if s == s and s > 0:
            seen.append(s)
            w[i] = min(1.0, float(np.median(seen)) / s)
    return w


def target(on: np.ndarray, weight: np.ndarray | None = None) -> np.ndarray:
    """Target weight for each day. NaN means the signal is unknown and the position is left alone.

    With a weight series: the weight while on; while on and the weight is unknown, the last target (0 if none).
    """
    out = np.full(len(on), np.nan)
    last = 0.0
    for i, s in enumerate(on.tolist()):
        if s != s:
            continue
        if s == 0:
            last = 0.0
        elif weight is None:
            last = 1.0
        elif weight[i] == weight[i]:
            last = float(weight[i])
        out[i] = last
    return out


def simulate(d: dict, tgt: np.ndarray, lo: int, hi: int, cash0: float, cost: float, band: float, min_order: float) -> dict:
    """Run days lo..hi-1 flat at the start. The target decided at a close is traded at the next open.

    cost: fraction of the traded value, both sides. A sale to zero and a first purchase always trade;
    otherwise the weight is adjusted only when it is off the target by `band` or more.
    """
    cash, qty, pending = cash0, 0.0, None
    eq, eq_ts, traded, opens, adjusts, expo = [], [], 0.0, 0, 0, []
    for i in range(lo, hi):
        o, c = float(d["open"][i]), float(d["close"][i])
        if o != o:
            continue      # no bar that day: nothing trades and nothing is valued
        if pending is not None:
            equity = cash + qty * o
            cur = qty * o / equity
            if pending == 0.0:
                move = -qty * o
            elif qty == 0.0 or abs(pending - cur) >= band:
                move = pending * equity - qty * o
                if move > 0:
                    move = min(move, cash / (1 + cost))
            else:
                move = 0.0
            if abs(move) >= min_order:
                opens += qty == 0.0
                adjusts += 1
                cash -= move + abs(move) * cost
                qty = 0.0 if pending == 0.0 else qty + move / o
                traded += abs(move) / equity
            pending = None
        equity = cash + qty * c
        eq.append(equity)
        eq_ts.append(d["ts"][i])
        expo.append(qty * c / equity)
        t = tgt[i]
        if t == t and not (t == 0.0 and qty == 0.0):
            pending = float(t)
    return {"equity": eq, "eq_ts": eq_ts, "turnover": traded, "opens": opens, "trades": adjusts, "exposure": float(np.mean(expo)) if expo else 0.0}


def bounds(ts: list, seg: list[str]) -> tuple[int, int]:
    a, b = (datetime.fromisoformat(x).replace(tzinfo=UTC) for x in seg)
    return next((i for i, t in enumerate(ts) if t >= a), len(ts)), next((i for i, t in enumerate(ts) if t >= b), len(ts))


def measure(res: dict, cash: float) -> dict:
    """Return, drawdown, Sharpe and the daily log returns of one run."""
    eq = np.array(res["equity"])
    _, r = stats.daily_log_returns(res["eq_ts"], res["equity"], cash)
    peak = np.maximum.accumulate(np.concatenate(([cash], eq)))[1:]
    years = (res["eq_ts"][-1] - res["eq_ts"][0]).days / 365 or 1.0
    yearly, prev = {}, cash
    for y in sorted({t.year for t in res["eq_ts"]}):
        last = [e for t, e in zip(res["eq_ts"], res["equity"]) if t.year == y][-1]
        yearly[str(y)], prev = last / prev - 1, last
    return {"net_return": float(eq[-1] / cash - 1), "ann_log": float(r.mean() * 365), "sharpe": stats.sharpe(r),
            "max_drawdown": float((1 - eq / peak).max()), "opens": int(res["opens"]), "trades": int(res["trades"]),
            "turnover_per_year": res["turnover"] / years, "exposure": res["exposure"], "yearly": yearly, "_r": r}


def sharpe_diff(a: np.ndarray, b: np.ndarray, block: int, n: int, seed: int) -> dict:
    """Sharpe(a) - Sharpe(b) with a 95% interval from a circular block bootstrap that draws the same days for both."""
    T = len(a)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, T, size=(n, math.ceil(T / block)))
    idx = ((starts[:, :, None] + np.arange(block)) % T).reshape(n, -1)[:, :T]

    def sh(x):
        x = np.expm1(x)
        sd = x.std(axis=-1, ddof=1)
        return np.where(sd > 0, x.mean(axis=-1) / np.where(sd > 0, sd, 1) * math.sqrt(365), np.nan)

    diff = sh(a[idx]) - sh(b[idx])
    lo, hi = np.nanpercentile(diff, [2.5, 97.5])
    return {"diff": float(sh(a) - sh(b)), "ci_low": float(lo), "ci_high": float(hi)}


def evaluate(d: dict, targets: dict[str, np.ndarray], base: str, cfg: dict) -> dict:
    """Every rule in `targets` over both segments, with the tests against zero and against `base`."""
    cost, bs, out = cfg["fee"] + cfg["slip"], cfg["bootstrap"], {}
    for name, seg in cfg["segments"].items():
        lo, hi = bounds(d["ts"], seg)
        runs = {}
        for k, tgt in targets.items():
            run = lambda c: simulate(d, tgt, lo, hi, cfg["cash"], c, cfg["band"], cfg["min_order"])   # noqa: E731
            m = measure(run(cost), cfg["cash"])
            m["gross_return"] = measure(run(0.0), cfg["cash"])["net_return"]
            m["ann_log_2x_cost"] = measure(run(cost * 2), cfg["cash"])["ann_log"]
            boot = stats.block_bootstrap_mean(m["_r"], bs["block_days"], bs["n"], bs["seed"])
            m.update(ci_low=boot["ci_low"] * 365, ci_high=boot["ci_high"] * 365, p=boot["p"])
            runs[k] = m
        for k, m in runs.items():
            if k not in ("B0", base):
                m["vs_base"] = sharpe_diff(m["_r"], runs[base]["_r"], bs["block_days"], bs["n"], bs["seed"])
        out[name] = {"days": hi - lo, "runs": runs}
    return out


def strip(results: dict) -> dict:
    for m in results["markets"].values():
        for seg in m["segments"].values():
            for r in seg["runs"].values():
                r.pop("_r", None)
    return results


def holm_by_segment(results: dict, variants: list[str]) -> None:
    for name in results["config"]["segments"]:
        runs = [m["segments"][name]["runs"][k] for m in results["markets"].values() for k in variants]
        for r, adj in zip(runs, stats.holm([r["p"] for r in runs])):
            r["p_holm"] = adj


def verdicts(results: dict) -> list[dict]:
    """Apply the decision rule fixed in EXPERIMENTS.md section 39."""
    out = []
    for market, r in results["markets"].items():
        dv, vv = r["segments"]["dev"]["runs"], r["segments"]["val"]["runs"]
        a, b = vv["V1"], vv["T1"]
        if dv["V1"]["ann_log"] <= 0 or a["ann_log"] <= 0 or a["sharpe"] is None or b["sharpe"] is None or a["sharpe"] <= b["sharpe"]:
            v = "기각"
        elif (a["vs_base"]["ci_low"] > 0 and a["max_drawdown"] < b["max_drawdown"] and dv["V1"]["sharpe"] > dv["T1"]["sharpe"]
              and dv["V1"]["ann_log_2x_cost"] > 0 and a["ann_log_2x_cost"] > 0):
            v = "채택 후보"
        else:
            v = "근거 부족"
        out.append({"market": market, "variant": "V1", "verdict": v})
    return out


def run(data: Path) -> dict:
    cfg = CONFIG
    results = {"config": cfg, "markets": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        d = daily(data, market)
        on = trend_on(d["close"], cfg["sma_n"])
        targets = {"B0": np.ones(len(on)), "T1": target(on), "V1": target(on, vol_weight(d["close"], cfg["vol_n"]))}
        results["markets"][market] = {"sha256": d["sha256"], "days": int((~np.isnan(d["close"])).sum()), "last_day": d["ts"][-1].date().isoformat(),
                                      "segments": evaluate(d, targets, "T1", cfg)}
    got = results["markets"]["KRW-BTC"]["segments"]["dev"]["runs"]["T1"]["net_return"]
    results["check"] = {"expected": cfg["check_btc_dev_net"], "got": got, "ok": abs(got / cfg["check_btc_dev_net"] - 1) <= cfg["check_tolerance"]}
    holm_by_segment(results, ["V1"])
    results["verdicts"] = verdicts(results) if results["check"]["ok"] else []
    return strip(results)


def table(L: list[str], results: dict, rules: list[str], names: dict) -> None:
    w = L.append
    for name, seg in results["config"]["segments"].items():
        w(f"## {exp001.SEG_KO[name]} ({seg[0]} ~ {seg[1]} 직전, UTC)\n")
        for market, mr in results["markets"].items():
            runs = mr["segments"][name]["runs"]
            w(f"### {market}\n")
            w("| 규칙 | 내용 | 순수익률 | 비용 0 | 연율 로그수익률 (95% 구간) | 비용 2배 연율 | 최대 낙폭 | Sharpe | 새 진입 | 조정 포함 체결 | 평균 비중 | 연 회전율 |")
            w("|---|---|---|---|---|---|---|---|---|---|---|---|")
            for k in rules:
                m = runs[k]
                w(f"| {k} | {names[k]} | {_pct(m['net_return'])} | {_pct(m['gross_return'])} | {_pct(m['ann_log'])} ({_pct(m['ci_low'])} ~ {_pct(m['ci_high'])}) | "
                  f"{_pct(m['ann_log_2x_cost'])} | {_pct(-m['max_drawdown'])} | {_num(m['sharpe'])} | {m['opens']} | {m['trades']} | "
                  f"{m['exposure'] * 100:.1f}% | {m['turnover_per_year']:.1f}배 |")
            w("")
            years = sorted(runs["B0"]["yearly"])
            w("연도별 순수익률:\n")
            w("| 규칙 | " + " | ".join(years) + " |\n|---|" + "---|" * len(years))
            for k in rules:
                w(f"| {k} | " + " | ".join(_pct(runs[k]["yearly"].get(y)) for y in years) + " |")
            w("")


def render(results: dict) -> str:
    cfg = results["config"]
    L: list[str] = []
    w = L.append
    w("# EXP-026 결과 | 변동성으로 비중을 조절한 일봉 추세\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp026`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 39절에 고정했다. "
      "아래 수치는 과거 데이터의 모의 결과이며 실거래 수익을 보장하지 않는다.\n")
    w("**최종 미사용 구간(2026년)은 실행하지 않았다.** 2026년 이후의 봉은 계산 전에 버린다.\n")
    ck = results["check"]
    w(f"검산: 비중 1로 계산한 KRW-BTC 개발 구간 순수익률 {_pct(ck['got'])}, EXP-005의 값 {_pct(ck['expected'])}. "
      + ("허용 범위 안이다.\n" if ck["ok"] else "**허용 범위를 벗어났다. 아래 판정은 내지 않는다.**\n"))
    w("## 판정\n")
    w("| 종목 | 검증 Sharpe (S-004) | Sharpe 차이 (95% 구간) | 검증 최대 낙폭 (S-004) | 개발 Sharpe (S-004) | 판정 |\n|---|---|---|---|---|---|")
    for v in results["verdicts"]:
        segs = results["markets"][v["market"]]["segments"]
        a, b, da, db = segs["val"]["runs"]["V1"], segs["val"]["runs"]["T1"], segs["dev"]["runs"]["V1"], segs["dev"]["runs"]["T1"]
        w(f"| {v['market']} | {_num(a['sharpe'])} ({_num(b['sharpe'])}) | {a['vs_base']['diff']:+.2f} ({a['vs_base']['ci_low']:+.2f} ~ {a['vs_base']['ci_high']:+.2f}) | "
          f"{_pct(-a['max_drawdown'])} ({_pct(-b['max_drawdown'])}) | {_num(da['sharpe'])} ({_num(db['sharpe'])}) | **{v['verdict']}** |")
    w("")
    table(L, results, ["B0", "T1", "V1"], RULE_KO)
    w("## 고정 조건\n")
    w(f"- 업비트 {', '.join(cfg['markets'])}. 15분 봉을 UTC 00:00 경계로 합친 일봉. 시가나 종가가 없는 날은 뺀다. 매수 전용, 레버리지 없음.")
    w(f"- 신호: 종가 > {cfg['sma_n']}일 단순이동평균. 비중: min(1, 확장 창 중앙값 / 최근 {cfg['vol_n']}일 변동성). 조정 폭 {cfg['band']:.2f}.")
    w(f"- 비용: 거래 금액의 {(cfg['fee'] + cfg['slip']) * 100:.2f}%(수수료 {cfg['fee'] * 100:.2f}% + 불리한 가격 조정 {cfg['slip'] * 100:.2f}%). 초기 현금 {cfg['cash']:,.0f}원.")
    w(f"- 블록 부트스트랩: 블록 {cfg['bootstrap']['block_days']}일, {cfg['bootstrap']['n']:,}회, 시드 {cfg['bootstrap']['seed']}. Sharpe 차이는 같은 날을 함께 뽑는다.")
    w("")
    w("## 한계\n")
    w("- 사후 탐색이며 같은 구간을 다시 썼다. 레버리지가 없어 이 규칙은 노출을 줄이기만 한다.")
    w("- 확장 창 중앙값은 자료 초반에 불안정하다. 2년 검증 구간은 Sharpe 차이를 0과 구분하기에 짧다.")
    w("- 구간 끝에 열린 포지션은 마지막 종가로 평가했다. 거래소 파산 같은 비체계적 위험은 모형에 없다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path) -> dict:
    results = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
