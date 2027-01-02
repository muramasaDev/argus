"""EXP-041: the weekly funding-carry rule of EXP-040 on Binance history.

Once a week, at Monday's open, the book holds the tenth of the perpetuals with the lowest funding of the last seven
days long and the highest tenth short. A name that stays in its leg is not traded; only leavers and joiners pay the
cost. Rule and verdict were fixed in docs/research/EXPERIMENTS.md sections 53 and 54 before this was computed. It
runs on the panel of EXP-030 and reads nothing from 2026.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np

from argus.experiments import exp030 as base

CONFIG = {
    "id": "EXP-041",
    "funding_days": 7, "groups": 10, "min_symbols": 50,
    "min_listed_days": 180, "min_quote_volume": 1_000_000.0,
    "cost": 0.0015,
    "excluded_bases": base.CONFIG["excluded_bases"],
    "first_day": "2019-09-01", "last_day": "2025-12-31",
    "segments": {"oos": ["2020-07-01", "2025-12-31"], "first": ["2020-07-01", "2023-03-31"], "second": ["2023-04-01", "2025-12-31"]},
    "min_active_days": 500, "alpha": 0.05,
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261231},
}
SEGMENT_KO = {"oos": "전체", "first": "전반", "second": "후반"}


def is_monday(day: str) -> bool:
    return datetime.strptime(day, "%Y-%m-%d").weekday() == 0


def eligible(p: dict, t: int, cfg: dict = CONFIG) -> np.ndarray:
    """Indices of the symbols that may be ranked at the close of day t (a Sunday)."""
    need = cfg["funding_days"]
    if t < need - 1:
        return np.array([], dtype=int)
    ok = ~np.isnan(p["close"][t])
    ok &= p["first"] <= t - cfg["min_listed_days"]
    ok &= np.nan_to_num(p["volume"][t], nan=0.0) >= cfg["min_quote_volume"]
    ok &= ~np.isnan(p["funding"][t - need + 1:t + 1]).any(axis=0)
    return np.flatnonzero(ok)


def legs(p: dict, t: int, cfg: dict = CONFIG) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(eligible, longs, shorts) at the close of day t: the lowest and the highest tenth by the last seven days' funding."""
    el = eligible(p, t, cfg)
    none = np.array([], dtype=int)
    if len(el) < cfg["min_symbols"]:
        return el, none, none
    order = el[np.argsort(p["funding"][t - cfg["funding_days"] + 1:t + 1, el].sum(axis=0), kind="stable")]
    k = len(el) // cfg["groups"]
    return el, order[:k], order[-k:]


FORMERS = {"carry": legs}    # ranking rule by the "former" of a config; EXP-045 adds its own


def simulate(p: dict, cfg: dict = CONFIG, cost: float | None = None) -> dict:
    """Daily results of one book that starts at 1 and reinvests. Components are fractions of the equity at the day's start.

    With `equal_weight` in the config (EXP-042) every position that stays is traded back to this week's size, and the
    amount traded pays the cost. Without it (EXP-041) a position that stays is left as it is.

    With `midnight_to_holder` in the config and a `funding_midnight` array in the panel (EXP-044), the settlement at
    00:00 on a rebalancing Monday is charged to what was held before the rebalance, and the new book gets the rest of
    the day. Without it the whole day's funding goes to the new book, as EXP-041 and EXP-042 were registered.
    """
    cost = cfg["cost"] if cost is None else cost
    days, o, c, f = p["days"], p["open"], p["close"], p["funding"]
    n = len(days)
    mid = p.get("funding_midnight") if cfg.get("midnight_to_holder") else None
    out = {k: np.zeros(n) for k in ("net", "price", "funding", "cost", "bench")}
    active, top = np.zeros(n, dtype=bool), np.zeros(n)
    equity, pos, group, weeks = 1.0, {}, np.array([], dtype=int), []      # pos: symbol index -> [side, notional, last price]
    for d in range(n):
        start, price, fund, fee = equity, 0.0, 0.0, 0.0
        rebalance = d >= 1 and is_monday(days[d])
        if rebalance:
            group, longs, shorts = FORMERS[cfg.get("former", "carry")](p, d - 1, cfg)
            target = {**{int(j): 1 for j in longs}, **{int(j): -1 for j in shorts}}
            for j, q in pos.items():                    # the move from the last price to Monday's open
                if not np.isnan(o[d, j]):
                    r = o[d, j] / q[2] - 1
                    price += q[0] * q[1] * r
                    q[1], q[2] = q[1] * (1 + r), o[d, j]
                if mid is not None and not np.isnan(f[d, j]):
                    fund -= q[0] * q[1] * mid[d, j]      # settled at 00:00, before the book is changed
            leaving = [j for j, q in pos.items() if target.get(j) != q[0]]
            for j in leaving:
                fee += cost * pos.pop(j)[1]
            k, joined = len(longs), 0
            if k:
                size = (start + price - fee) * 0.5 / k
                if cfg.get("equal_weight"):
                    for q in pos.values():
                        fee += cost * abs(size - q[1])
                        q[1] = size
                for j, side in target.items():
                    if j in pos or np.isnan(o[d, j]) or np.isnan(c[d, j]):
                        continue
                    pos[j] = [side, size, o[d, j]]
                    fee += cost * size
                    joined += 1
            weeks.append({"day": days[d], "eligible": len(group), "k": k, "joined": joined, "left": len(leaving), "held": len(pos)})
        for j, q in pos.items():
            if not np.isnan(f[d, j]):
                fund -= q[0] * q[1] * (f[d, j] - (mid[d, j] if mid is not None and rebalance else 0.0))    # a long pays positive funding
            if not np.isnan(c[d, j]):
                r = c[d, j] / q[2] - 1
                price += q[0] * q[1] * r
                q[1], q[2] = q[1] * (1 + r), c[d, j]
        equity = start + price + fund - fee
        out["price"][d], out["funding"][d], out["cost"][d] = price / start, fund / start, fee / start
        out["net"][d] = equity / start - 1
        active[d] = bool(pos)
        top[d] = max((q[1] for q in pos.values()), default=0.0) / equity if equity > 0 else 0.0
        if d >= 1 and len(group):
            with np.errstate(invalid="ignore"):
                r = c[d, group] / c[d - 1, group] - 1
            if (~np.isnan(r)).any():
                out["bench"][d] = float(np.nanmean(r))
    return {**out, "active": active, "weeks": weeks, "top_weight": top}


def evaluate(p: dict, cfg: dict = CONFIG) -> dict:
    run, run2 = simulate(p, cfg), simulate(p, cfg, cost=cfg["cost"] * 2)
    segments = {}
    for name, seg in cfg["segments"].items():
        s = base._slice(p["days"], seg)
        wk = [w for w in run["weeks"] if seg[0] <= w["day"] <= seg[1] and w["k"]]
        segments[name] = {
            "active_days": int(run["active"][s].sum()),
            "eligible_median": int(np.median([w["eligible"] for w in wk])) if wk else 0,
            "k_median": int(np.median([w["k"] for w in wk])) if wk else 0,
            "weeks": len(wk),
            "turnover": float(np.mean([w["joined"] / (2 * w["k"]) for w in wk])) if wk else None,
            "net": base.measure(run["net"][s], cfg["bootstrap"]), "net_2x_cost": base.measure(run2["net"][s]), "bench": base.measure(run["bench"][s]),
            "price_ann": float(run["price"][s].mean() * 365) if s.stop > s.start else None,
            "funding_ann": float(run["funding"][s].mean() * 365) if s.stop > s.start else None,
            "cost_ann": float(run["cost"][s].mean() * 365) if s.stop > s.start else None,
            "top_weight_max": float(run["top_weight"][s].max()) if s.stop > s.start else None,
        }
    return {"segments": segments, "verdict": base.verdict(segments, cfg)}


def run(data: Path, cfg: dict = CONFIG) -> dict:
    folder = base.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = sorted(d.name for d in folder.iterdir() if d.is_dir() and base.in_universe(d.name, cfg)) if folder.exists() else []
    bars = {s: b for s in symbols if (b := base.read_bars(data, s))}
    p = base.panel(bars, {s: base.read_funding(data, s) for s in bars}, cfg)
    return {"experiment": cfg["id"], "generated_at": base.datetime.now(base.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"symbols": len(p["symbols"])}, **evaluate(p, cfg)}


def _pc(x, d: int = 1) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def _num(x, d: int = 2) -> str:
    return "–" if x is None else f"{x:.{d}f}"


def render(res: dict) -> str:
    cfg, seg = res["config"], res["segments"]
    L = [f"# EXP-041 주 1회 펀딩비 캐리의 과거 시험 — {res['verdict']}", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 54절(규칙은 53절). 2026년은 쓰지 않았다.",
         f"바이낸스 USDT 무기한 선물 {res['data']['symbols']}종목(상장폐지 포함). 월요일 시가에 직전 {cfg['funding_days']}일 펀딩비 합 하위 10분의 1 매수, 상위 10분의 1 매도. "
         f"남는 종목은 거래하지 않는다. 거래 금액의 {cfg['cost'] * 1e4:.0f}bp, 펀딩비 반영.", "",
         "| 구간 | 기간 | 포지션 있는 날 | 형성한 주 | 한쪽 종목 수 중앙값 | 주간 교체율 | 연율 (비용·펀딩비 후) | 95% 구간 | p | Sharpe | 비용 두 배 | 가격 | 펀딩비 | 비용 | 최대 낙폭 | 하루 최악 | 보유 Sharpe |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in seg.items():
        n = s["net"]
        ci = f"{_pc(n.get('ci_low'))} ~ {_pc(n.get('ci_high'))}" if "ci_low" in n else "–"
        L.append(f"| {SEGMENT_KO[name]} | {cfg['segments'][name][0]}~{cfg['segments'][name][1]} | {s['active_days']:,} | {s['weeks']} | {s['k_median']} | "
                 f"{'–' if s['turnover'] is None else format(s['turnover'] * 100, '.0f') + '%'} | {_pc(n['ann'])} | {ci} | {_num(n.get('p'), 3)} | {_num(n['sharpe'])} | "
                 f"{_pc(s['net_2x_cost']['ann'])} | {_pc(s['price_ann'])} | {_pc(s['funding_ann'])} | {_pc(-s['cost_ann'] if s['cost_ann'] is not None else None)} | "
                 f"{_pc(-n['max_drawdown'] if n['max_drawdown'] is not None else None)} | {_pc(n['worst_day'])} | {_num(s['bench']['sharpe'])} |")
    L += ["", "연율은 일 수익률 평균 × 365다. 가격·펀딩비·비용은 그날 시작 자산 대비 비율의 평균 × 365다. 주간 교체율은 새로 연 포지션 수 ÷ (한쪽 종목 수 × 2)의 주간 평균이다. "
          "보유 Sharpe는 직전 형성 때의 편입 종목을 동일가중으로 보유한 것이다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
