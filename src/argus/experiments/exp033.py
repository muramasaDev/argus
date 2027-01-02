"""EXP-033: lottery preference. Long the contracts with the highest maximum daily return, short the lowest.

A falsification test of the MAX effect of Li, Urquhart, Wang and Zhang on Binance USDT perpetuals after their
sample ends, with costs and funding. It runs on the engine and the data of EXP-030; only the ranking differs.
Every choice was fixed in docs/research/EXPERIMENTS.md section 46 before the ranking was computed. Nothing from
2026 is read.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from argus.experiments import exp030 as base

CONFIG = {
    "id": "EXP-033", "signal": "max",
    "lookback": 30, "hold": 7, "groups": 10, "min_symbols": 50,
    "min_listed_days": 180, "min_quote_volume": 1_000_000.0,
    "cost": 0.0015,
    "excluded_bases": base.CONFIG["excluded_bases"],
    "first_day": "2019-09-01", "last_day": "2025-12-31",
    "segments": {"oos": ["2020-07-01", "2025-12-31"], "first": ["2020-07-01", "2023-03-31"], "second": ["2023-04-01", "2025-12-31"]},
    "min_active_days": 500, "alpha": 0.05,
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261231},
}
SEGMENT_KO = {"oos": "표본 밖", "first": "전반", "second": "후반"}


def max_return(p: dict, t: int, names: np.ndarray, cfg: dict = CONFIG) -> np.ndarray:
    """Largest close-to-close daily return over the look-back days ending at day t, for each of `names`."""
    c = p["close"][t - cfg["lookback"]:t + 1, names]
    return (c[1:] / c[:-1] - 1).max(axis=0)


def form(p: dict, t: int, cfg: dict = CONFIG) -> tuple[np.ndarray, np.ndarray] | None:
    """(longs, shorts) at the close of day t: the top and the bottom tenth by MAX. None under the minimum."""
    el = base.eligible(p, t, cfg)
    if len(el) < cfg["min_symbols"]:
        return None
    order = el[np.argsort(max_return(p, t, el, cfg), kind="stable")]
    k = len(el) // cfg["groups"]
    return order[-k:], order[:k]


base.FORMERS["max"] = form


def reverse(p: dict, cfg: dict = CONFIG) -> dict:
    """Net daily return of the opposite trade (long low MAX, short high MAX) by segment: price and funding flip, cost stays."""
    r = base.simulate(p, cfg)
    net = -(r["long"] + r["short"] + r["funding"]) - r["cost"]
    return {name: base.measure(net[base._slice(p["days"], seg)]) for name, seg in cfg["segments"].items()}


def run(data: Path, cfg: dict = CONFIG) -> dict:
    folder = base.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = sorted(d.name for d in folder.iterdir() if d.is_dir() and base.in_universe(d.name, cfg)) if folder.exists() else []
    bars = {s: b for s in symbols if (b := base.read_bars(data, s))}
    p = base.panel(bars, {s: base.read_funding(data, s) for s in bars}, cfg)
    return {"experiment": cfg["id"], "generated_at": base.datetime.now(base.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"symbols": len(p["symbols"])}, **base.evaluate(p, cfg), "reverse": reverse(p, cfg)}


def _pc(x, d: int = 1) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def _num(x, d: int = 2) -> str:
    return "–" if x is None else f"{x:.{d}f}"


def render(res: dict) -> str:
    cfg, seg = res["config"], res["segments"]
    L = [f"# EXP-033 복권 선호: 최대 일수익률 상위 매수·하위 매도 — {res['verdict']}", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 46절. 2026년은 쓰지 않았다.",
         f"바이낸스 USDT 무기한 선물 {res['data']['symbols']}종목(상장폐지 포함). 신호는 직전 {cfg['lookback']}일의 최대 일수익률, 10분위, {cfg['hold']}일 보유, 거래마다 {cfg['cost'] * 1e4:.0f}bp, 펀딩비 반영.", "",
         "| 구간 | 기간 | 포지션 있는 날 | 종목 수 중앙값 | 연율 (비용·펀딩비 후) | 95% 구간 | p | Sharpe | 비용 두 배 | 매수 쪽 | 매도 쪽 | 펀딩비 | 비용 | 최대 낙폭 | 하루 최악 | 보유 Sharpe |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in seg.items():
        n = s["net"]
        ci = f"{_pc(n.get('ci_low'))} ~ {_pc(n.get('ci_high'))}" if "ci_low" in n else "–"
        L.append(f"| {SEGMENT_KO[name]} | {cfg['segments'][name][0]}~{cfg['segments'][name][1]} | {s['active_days']:,} | {s['eligible_median']} | {_pc(n['ann'])} | {ci} | "
                 f"{_num(n.get('p'), 3)} | {_num(n['sharpe'])} | {_pc(s['net_2x_cost']['ann'])} | {_pc(s['long']['ann'])} | {_pc(s['short']['ann'])} | {_pc(s['funding_ann'])} | "
                 f"{_pc(-s['cost_ann'] if s['cost_ann'] is not None else None)} | {_pc(-n['max_drawdown'] if n['max_drawdown'] is not None else None)} | {_pc(n['worst_day'])} | {_num(s['bench']['sharpe'])} |")
    L += ["", "## 반대 방향 (MAX 하위 매수, 상위 매도, 판정 없음)", "", "| 구간 | 연율 (비용·펀딩비 후) | Sharpe | 최대 낙폭 |", "|---|---|---|---|"]
    for name, m in res["reverse"].items():
        L.append(f"| {SEGMENT_KO[name]} | {_pc(m['ann'])} | {_num(m['sharpe'])} | {_pc(-m['max_drawdown'] if m['max_drawdown'] is not None else None)} |")
    L += ["", "매수 쪽과 매도 쪽은 가격 손익만이고 자본의 절반씩이다. 보유 Sharpe는 같은 종목군의 동일가중 매수 후 보유다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
