"""EXP-009: cross-sectional momentum on Upbit KRW daily bars, rebalanced weekly.

Every value in CONFIG and the decision rule were fixed in
docs/research/EXPERIMENTS.md section 19 before the data was fetched.
Nothing from 2026 is fetched or read. Only currently listed markets exist in
the data, so every number carries survivorship bias.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import daily

UTC = timezone.utc

CONFIG = {
    "id": "EXP-009",
    "fetch_end": "2026-01-01",
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "rebalance_days": 7,
    "window": 30,
    "min_vol": 0.005,
    "universe": 30,
    "min_universe": 10,
    "share": 0.2,
    "lookbacks": [28, 7],
    "cost": 0.001,
    "cash": 10_000_000,
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261229},
    "alpha": 0.05,
}
SEG_KO = {"dev": "개발 구간", "val": "검증 구간"}


def fetch(data: Path) -> int:
    """Download daily candles for every KRW market that does not have a file yet."""
    root = data / "raw" / "upbit" / "daily"
    end = datetime.fromisoformat(CONFIG["fetch_end"]).replace(tzinfo=UTC)
    n = 0
    for m in daily.krw_markets():
        if (root / f"{m}.json").exists():
            continue
        rows = daily.fetch_days(m, end)
        if rows:
            daily.save(root, m, rows)
            n += 1
    return n


def load_panel(root: Path) -> dict:
    """Open, close and volume as day x market arrays on one calendar grid; a missing candle is NaN."""
    series = {}
    for f in sorted(root.glob("KRW-*.json")):
        rows = json.loads(f.read_bytes())
        if rows:
            series[f.stem] = rows
    first = min(r[0]["date"] for r in series.values())
    d0 = datetime.fromisoformat(first).replace(tzinfo=UTC)
    d1 = datetime.fromisoformat(CONFIG["fetch_end"]).replace(tzinfo=UTC)
    days, markets = (d1 - d0).days, sorted(series)
    o, c, v = (np.full((days, len(markets)), np.nan) for _ in range(3))
    for j, m in enumerate(markets):
        for r in series[m]:
            i = (datetime.fromisoformat(r["date"]).replace(tzinfo=UTC) - d0).days
            if 0 <= i < days:
                o[i, j], c[i, j], v[i, j] = r["open"], r["close"], r["volume"]
    return {"dates": [d0 + timedelta(days=i) for i in range(days)], "markets": markets, "open": o, "close": c, "volume": v}


def universe(p: dict, d: int, cfg: dict = CONFIG) -> np.ndarray:
    """Indices of the markets eligible on day d, using closes up to and including day d."""
    w = cfg["window"]
    if d + 1 < w:
        return np.array([], dtype=int)
    c, v = p["close"][d - w + 1 : d + 1], p["volume"][d - w + 1 : d + 1]
    full = np.isfinite(c).all(axis=0) & (c > 0).all(axis=0)
    idx = np.flatnonzero(full)
    if not len(idx):
        return idx
    vol = np.diff(np.log(c[:, idx]), axis=0).std(axis=0)
    idx = idx[vol >= cfg["min_vol"]]
    value = np.median(c[:, idx] * v[:, idx], axis=0)
    return idx[np.argsort(-value, kind="stable")[: cfg["universe"]]]


def targets(p: dict, d: int, lookback: int, pick: str, cfg: dict = CONFIG) -> np.ndarray:
    u = universe(p, d, cfg)
    if len(u) < cfg["min_universe"]:
        return np.array([], dtype=int)
    if pick == "U":
        return u
    past = p["close"][d, u] / p["close"][d - lookback, u] - 1
    k = max(2, round(len(u) * cfg["share"]))
    order = np.argsort(-past if pick == "W" else past, kind="stable")
    return u[order[:k]]


def simulate(p: dict, lo: int, hi: int, lookback: int, pick: str, cost: float, cfg: dict = CONFIG) -> dict:
    """Signal at the close of a rebalance day, trade at the next day's open, value at each day's close."""
    o, c = p["open"], p["close"]
    m = c.shape[1]
    cash, units, last = float(cfg["cash"]), np.zeros(m), np.full(m, np.nan)
    equity, turnover, held, stale, rebalances = [], 0.0, [], 0, 0
    pending = None
    for d in range(lo, hi):
        if pending is not None:
            px = o[d]
            can = np.isfinite(px) & (px > 0)
            val = np.where(can, px, np.nan_to_num(last))
            e = cash + float((units * val).sum())
            want = np.zeros(m)
            if len(pending):
                want[pending] = e / len(pending)
            cur = units * val
            sell = np.where(can & (cur > want), cur - want, 0.0)
            cash += float(sell.sum()) * (1 - cost)
            units -= np.where(can, sell / np.where(can, px, 1.0), 0.0)
            buy = np.where(can & (want > cur), want - cur, 0.0)
            need = float(buy.sum()) * (1 + cost)
            if need > 0:
                buy *= min(1.0, cash / need)
                cash -= float(buy.sum()) * (1 + cost)
                units += np.where(can, buy / np.where(can, px, 1.0), 0.0)
            units[units < 1e-15] = 0.0
            last = np.where(can & (units > 0), px, last)
            turnover += float(sell.sum() + buy.sum()) / e
            rebalances += 1
            pending = None
        seen = np.isfinite(c[d])
        stale += int(((units > 0) & ~seen).sum())
        last = np.where(seen, c[d], last)
        equity.append(cash + float((units * np.nan_to_num(last)).sum()))
        held.append(int((units > 0).sum()))
        if (d - lo) % cfg["rebalance_days"] == 0 and d + 1 < hi:
            pending = targets(p, d, lookback, pick, cfg)
    eq = np.array(equity)
    r = np.diff(np.log(np.concatenate([[cfg["cash"]], eq])))
    peak = np.maximum.accumulate(np.concatenate([[cfg["cash"]], eq]))
    return {"daily_log": r, "ann_log": float(r.mean() * 365), "sharpe": stats.sharpe(r),
            "max_drawdown": float((1 - np.concatenate([[cfg["cash"]], eq]) / peak).max()),
            "turnover_per_rebalance": turnover / rebalances if rebalances else 0.0,
            "mean_holdings": float(np.mean(held)), "stale_marks": stale, "final": float(eq[-1])}


def _slim(r: dict) -> dict:
    return {k: v for k, v in r.items() if k != "daily_log"}


def run(data: Path) -> dict:
    cfg = CONFIG
    p = load_panel(data / "raw" / "upbit" / "daily")
    res = {"config": cfg, "markets": len(p["markets"]), "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "segments": {}, "verdicts": {}}
    bs = cfg["bootstrap"]
    for name, (a, b) in cfg["segments"].items():
        lo = p["dates"].index(datetime.fromisoformat(a).replace(tzinfo=UTC))
        hi = (datetime.fromisoformat(b).replace(tzinfo=UTC) - p["dates"][0]).days
        sizes = [len(universe(p, d)) for d in range(lo, hi, cfg["rebalance_days"])]
        seg = {"universe_mean": float(np.mean(sizes)), "universe_min": int(min(sizes)), "cash_rebalances": int(sum(s < cfg["min_universe"] for s in sizes)), "lookbacks": {}}
        base = {mult: simulate(p, lo, hi, cfg["lookbacks"][0], "U", cfg["cost"] * mult) for mult in (1, 2)}
        seg["U"], seg["U_2x"] = _slim(base[1]), _slim(base[2])
        for lb in cfg["lookbacks"]:
            cell = {}
            for pick in ("W", "L"):
                for mult in (1, 2):
                    r = simulate(p, lo, hi, lb, pick, cfg["cost"] * mult)
                    diff = r["daily_log"] - base[mult]["daily_log"]
                    boot = stats.block_bootstrap_mean(diff, bs["block_days"], bs["n"], bs["seed"])
                    cell[pick + ("_2x" if mult == 2 else "")] = {**_slim(r), "diff": boot["mean"] * 365, "ci_low": boot["ci_low"] * 365,
                                                                  "ci_high": boot["ci_high"] * 365, "p": boot["p"]}
            seg["lookbacks"][str(lb)] = cell
        res["segments"][name] = seg
    val = res["segments"]["val"]["lookbacks"]
    for lb, adj in zip(val, stats.holm([val[lb]["W"]["p"] for lb in val])):
        val[lb]["W"]["p_holm"] = adj
    for lb in val:
        v, v2, dv = val[lb]["W"], val[lb]["W_2x"], res["segments"]["dev"]["lookbacks"][lb]["W"]
        if v["diff"] <= 0:
            verdict = "기각"
        elif v["p_holm"] < cfg["alpha"] and dv["diff"] > 0 and v["ann_log"] > 0 and v2["ann_log"] > 0 and v2["diff"] > 0:
            verdict = "모의투자 후보"
        else:
            verdict = "근거 부족"
        res["verdicts"][lb] = verdict
    return res


def _pct(x):
    return "–" if x is None else f"{x * 100:+.1f}%"


def _num(x):
    return "–" if x is None else f"{x:.2f}"


def render(res: dict) -> str:
    cfg = res["config"]
    L: list[str] = []
    w = L.append
    w("# EXP-009 결과 | 종목 간 모멘텀 (주 단위 재구성)\n")
    w(f"생성: {res['generated_at']}. 실행 명령: `uv run argus exp009 --fetch`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 데이터를 받기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 19절에 고정했다. 2026년 데이터는 받지 않았다. "
      f"일봉이 있는 종목 {res['markets']}개를 썼다. **현재 상장된 종목만 포함해 생존 편향이 있다.**\n")
    w("## 판정\n")
    w("| 과거 수익률 기간 | 판정 | 검증 구간 상위 묶음 − 전체 (연율, 95% 구간) | Holm p | 개발 구간 차이 | 검증 구간 상위 묶음 연율 | 비용 2배: 연율 / 차이 |\n|---|---|---|---|---|---|---|")
    for lb, verdict in res["verdicts"].items():
        v, v2 = res["segments"]["val"]["lookbacks"][lb]["W"], res["segments"]["val"]["lookbacks"][lb]["W_2x"]
        dv = res["segments"]["dev"]["lookbacks"][lb]["W"]
        w(f"| {lb}일 | **{verdict}** | {_pct(v['diff'])}p ({_pct(v['ci_low'])} ~ {_pct(v['ci_high'])}) | {v['p_holm']:.3f} | {_pct(dv['diff'])}p | {_pct(v['ann_log'])} | {_pct(v2['ann_log'])} / {_pct(v2['diff'])}p |")
    w("")
    for name in ("val", "dev"):
        seg = res["segments"][name]
        w(f"## {SEG_KO[name]}\n")
        w(f"재구성일의 종목군 크기: 평균 {seg['universe_mean']:.1f}개, 최소 {seg['universe_min']}개. 종목군이 {cfg['min_universe']}개 미만이라 현금으로 둔 재구성일: {seg['cash_rebalances']}회.\n")
        w("| 묶음 | 연율 로그수익률 | 전체 대비 차이 (95% 구간) | p | Sharpe | 최대 낙폭 | 재구성당 회전율 | 평균 보유 종목 | 결측 평가 |\n|---|---|---|---|---|---|---|---|---|")
        u = seg["U"]
        w(f"| 전체 동일가중 (U) | {_pct(u['ann_log'])} | – | – | {_num(u['sharpe'])} | {_pct(-u['max_drawdown'])} | {u['turnover_per_rebalance'] * 100:.0f}% | {u['mean_holdings']:.1f} | {u['stale_marks']} |")
        for lb, cell in seg["lookbacks"].items():
            for pick, label in (("W", "상위"), ("L", "하위")):
                r = cell[pick]
                w(f"| {lb}일 {label} 20% ({pick}) | {_pct(r['ann_log'])} | {_pct(r['diff'])}p ({_pct(r['ci_low'])} ~ {_pct(r['ci_high'])}) | {r['p']:.3f} | {_num(r['sharpe'])} | "
                  f"{_pct(-r['max_drawdown'])} | {r['turnover_per_rebalance'] * 100:.0f}% | {r['mean_holdings']:.1f} | {r['stale_marks']} |")
        w("")
    w("## 한계\n")
    w("- 생존 편향: 상장폐지된 종목이 빠졌다. E-14, E-15는 이 편향이 모멘텀 수익을 부풀린다고 보고한다.")
    w("- 상위·하위 묶음은 6개 안팎이어서 종목 고유 위험이 크다.")
    w("- 다음 날 시가에 원하는 금액이 체결된다고 가정했다. 소형 종목에서는 낙관적이다.")
    w("- p는 블록 부트스트랩의 양측 값이다. 하위 묶음 수치는 보조 보고이며 판정 대상이 아니다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path, do_fetch: bool) -> dict:
    if do_fetch:
        fetch(data)
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8", newline="\n")
    return res
