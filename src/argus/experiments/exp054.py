"""EXP-054: short the top fifth by the Upbit volume signal on perpetuals for a day, long the rest, with fees and funding.

Registered in docs/research/EXPERIMENTS.md section 68 before anything here was computed.
The sort is EXP-053's. What is new is the money: a one-day position each day, the taker fee on what is traded,
and the funding actually settled that day.
"""
from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.experiments import exp009, exp030, exp051, exp053

CONFIG = {
    **exp053.CONFIG,
    "id": "EXP-054",
    "segments": {"dev": ["2020-01-01", "2023-12-31"], "oos": ["2024-01-01", "2025-12-31"],
                 "first": ["2024-01-01", "2024-12-31"], "second": ["2025-01-01", "2025-12-31"]},
    "gross_each_side": 0.5,
    "cost": 0.00055,            # taker fee on the notional traded
    "cost_also": 0.0015,        # the per-trade cost of the earlier perpetual tests, reported beside
    "min_active_days": 500,
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261231},
    "trials": 53,
}
SEGMENT_KO = {"dev": "개발 2020~2023", "oos": "판정 2024~2025", "first": "2024년", "second": "2025년"}


def on_grid(p: dict, per_contract: dict[str, dict[str, float]], symbols: set[str], cfg: dict = CONFIG) -> np.ndarray:
    """Values keyed contract -> day -> number, laid on the Upbit panel's days and markets; NaN where there is none."""
    out = np.full(p["open"].shape, np.nan)
    row = {d.strftime("%Y-%m-%d"): i for i, d in enumerate(p["dates"])}
    for j, m in enumerate(p["markets"]):
        s = exp053.contract(m, symbols, cfg)
        for day, x in (per_contract.get(s, {}).items() if s else ()):
            if day in row:
                out[row[day], j] = x
    return out


def funding_by_day(total: dict[str, float], months: set[str], days: list[str]) -> dict[str, float]:
    """The day's settled funding where that month's file is on disk (zero on a day without a settlement), nothing otherwise."""
    return {d: total.get(d, 0.0) for d in days if d[:7] in months}


def weights(p: dict, po: np.ndarray, pf: np.ndarray, d: int, cfg: dict = CONFIG) -> np.ndarray | None:
    """Target weights at the open of day d: the top fifth short, the other four fifths long, each side equal weight."""
    pool = exp053.picker(po)(p, d, cfg)
    members, sig = exp051.signal(p, d, pool[np.isfinite(pf[d, pool])] if len(pool) else pool, cfg)
    if len(members) < cfg["min_names"]:
        return None
    groups = exp051.fifths(members, sig, cfg)
    short, long = groups[4], np.concatenate(groups[:4])
    w = np.zeros(po.shape[1])
    w[long], w[short] = cfg["gross_each_side"] / len(long), -cfg["gross_each_side"] / len(short)
    return w


def simulate(p: dict, po: np.ndarray, pf: np.ndarray, cfg: dict = CONFIG, cost: float | None = None) -> dict:
    """Daily series as a fraction of capital. Day d holds from the open of d to the open of d+1."""
    cost = cfg["cost"] if cost is None else cost
    days = [x.strftime("%Y-%m-%d") for x in p["dates"]]
    n = len(days)
    out = {k: np.zeros(n) for k in ("price", "long", "short", "funding", "cost", "bench", "turnover")}
    active, prev = np.zeros(n, dtype=bool), np.zeros(po.shape[1])
    first, last = cfg["segments"]["dev"][0], cfg["segments"]["oos"][1]
    for d in range(cfg["signal_days"] + 1, n - 1):
        w = weights(p, po, pf, d, cfg) if first <= days[d] <= last else None
        cur = np.zeros(po.shape[1]) if w is None else w
        out["turnover"][d] = np.abs(cur - prev).sum()
        out["cost"][d] = cost * out["turnover"][d]
        prev = cur
        if w is None:
            continue
        held = np.flatnonzero(w)
        r = po[d + 1, held] / po[d, held] - 1
        out["long"][d] = float((w[held] * r)[w[held] > 0].sum())
        out["short"][d] = float((w[held] * r)[w[held] < 0].sum())
        out["funding"][d] = float(-(w[held] * pf[d, held]).sum())
        out["bench"][d] = float(r.mean())
        active[d] = True
    out["price"] = out["long"] + out["short"]
    out["net"] = out["price"] + out["funding"] - out["cost"]
    return {**out, "active": active, "days": days}


def evaluate(p: dict, po: np.ndarray, pf: np.ndarray, cfg: dict = CONFIG) -> dict:
    run, run2, run3 = simulate(p, po, pf, cfg), simulate(p, po, pf, cfg, cfg["cost"] * 2), simulate(p, po, pf, cfg, cfg["cost_also"])
    segments = {}
    for name, seg in cfg["segments"].items():
        s = exp030._slice(run["days"], seg)
        some = s.stop > s.start
        ann = lambda k, r=run: float(r[k][s].mean() * 365) if some else None
        segments[name] = {
            "active_days": int(run["active"][s].sum()),
            "net": exp030.measure(run["net"][s], cfg["bootstrap"]), "net_2x_cost": exp030.measure(run2["net"][s]),
            "net_conventional_cost": exp030.measure(run3["net"][s]), "bench": exp030.measure(run["bench"][s]),
            "price_ann": ann("price"), "long_ann": ann("long"), "short_ann": ann("short"), "funding_ann": ann("funding"), "cost_ann": ann("cost"),
            "turnover": float(run["turnover"][s][run["active"][s]].mean()) if some and run["active"][s].any() else None,
        }
    s = exp030._slice(run["days"], cfg["segments"]["oos"])
    r = run["net"][s][run["active"][s]]
    return {"segments": segments, "verdict": exp030.verdict(segments, cfg),
            "deflated": stats.deflated_sharpe(r, cfg["trials"], 1 / math.sqrt(len(r))) if len(r) > 3 else None}


def run(data: Path) -> dict:
    cfg = CONFIG
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")              # ends before 2026
    folder = exp030.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = {d.name for d in folder.iterdir() if d.is_dir() and exp030.in_universe(d.name, cfg)} if folder.exists() else set()
    wanted = sorted({s for m in p["markets"] if (s := exp053.contract(m, symbols, cfg))})
    bars = {s: b for s in wanted if (b := exp030.read_bars(data, s))}          # both readers stop before 2026
    days = [x.strftime("%Y-%m-%d") for x in p["dates"]]
    fund = {s: funding_by_day(*exp030.read_funding(data, s), days) for s in bars}
    po = exp053.perp_open(p, bars, cfg)
    pf = on_grid(p, fund, set(bars), cfg)
    return {"experiment": cfg["id"], "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "config": cfg,
            "data": {"markets": len(p["markets"]), "matched": len(bars), "last_day": days[-1]}, **evaluate(p, po, pf, cfg)}


def _pc(x, d: int = 1) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def _num(x, d: int = 2) -> str:
    return "–" if x is None else f"{x:.{d}f}"


def render(res: dict) -> str:
    cfg, seg, dfl = res["config"], res["segments"], res["deflated"]
    L = ["# EXP-054 업비트 거래량이 튄 코인을 선물로 하루 매도, 나머지 매수 (비용·펀딩비 포함)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 68절. 선물 계약이 맞는 종목 {res['data']['matched']}개, 마지막 날 {res['data']['last_day']}. 2026년은 쓰지 않았다.",
         f"거래한 금액의 {cfg['cost'] * 100:.3f}%를 비용으로 뺐고 그날의 실제 펀딩비를 넣었다. 주문은 나가지 않았다.", "",
         f"**판정: {res['verdict']}**", "",
         "| 구간 | 포지션 있는 날 | 연율 (비용·펀딩비 후) | 95% 구간 | p | Sharpe | 비용 두 배 연율 | 거래당 0.15% 연율 | 동일가중 보유 Sharpe |", "|---|---|---|---|---|---|---|---|---|"]
    for k in ("dev", "oos", "first", "second"):
        s = seg[k]
        m = s["net"]
        ci = f"{_pc(m.get('ci_low'))} ~ {_pc(m.get('ci_high'))}"
        L.append(f"| {SEGMENT_KO[k]} | {s['active_days']:,} | {_pc(m['ann'])} | {ci} | {_num(m.get('p'), 3)} | {_num(m['sharpe'])} | "
                 f"{_pc(s['net_2x_cost']['ann'])} | {_pc(s['net_conventional_cost']['ann'])} | {_num(s['bench']['sharpe'])} |")
    L += ["", "## 어디서 벌고 어디서 나갔나 (연율)", "",
          "| 구간 | 가격 손익 | 매수 쪽 | 매도 쪽 | 펀딩비 | 비용 | 하루 평균 회전 | 최대 낙폭 | 하루 최대 손실 |", "|---|---|---|---|---|---|---|---|---|"]
    for k in ("dev", "oos", "first", "second"):
        s = seg[k]
        L.append(f"| {SEGMENT_KO[k]} | {_pc(s['price_ann'])} | {_pc(s['long_ann'])} | {_pc(s['short_ann'])} | {_pc(s['funding_ann'])} | {_pc(None if s['cost_ann'] is None else -s['cost_ann'])} | "
                 f"{_num(s['turnover'])} | {_pc(None if s['net']['max_drawdown'] is None else -s['net']['max_drawdown'])} | {_pc(s['net']['worst_day'])} |")
    L += ["", "회전은 자본 대비 하루에 거래한 금액이다(1.00이면 자본만큼).",
          f"깎은 Sharpe(시도 {cfg['trials']}회, 통과선 0.95): " + ("계산할 수 없다." if not dfl else f"{dfl['deflated']:.3f}."),
          "신호가 확정되는 시각에 바로 들어갔다고 본 값이다. 지연과 강제 청산은 넣지 않았다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
