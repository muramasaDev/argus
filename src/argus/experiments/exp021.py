"""EXP-021: daily distribution of the funding received by spot long + perpetual short. Descriptive, no verdict.

Registered in docs/research/EXPERIMENTS.md section 32 before the rates were summed.
Price moves are taken to cancel; basis changes, liquidation risk and transfer costs are not modelled.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from argus.data import binance
from argus.experiments import exp017

CONFIG = {
    "id": "EXP-021",
    "symbols": ["BTCUSDT", "ETHUSDT"],
    "months": ["2020-01", "2025-12"],
    "capital_per_notional": 1.5,          # spot in full plus 50% margin on the short
    "round_trip_cost": 0.0041,            # spot 0.05% x 2, perpetual taker 0.055% x 2, slippage 0.05% x 4
    "rebalances_per_year": 12,
    "recent_from": "2024-01-01",
}


def daily_sums(rows: list[tuple[int, float]]) -> tuple[list[str], np.ndarray, np.ndarray]:
    """UTC days in order, the sum of that day's settlements, and how many settlements each day had. 2026 is dropped."""
    total, count = defaultdict(float), defaultdict(int)
    for ts, rate in rows:
        day = datetime.fromtimestamp(ts / 1000, UTC).strftime("%Y-%m-%d")
        if day[:4] != "2026":
            total[day] += rate
            count[day] += 1
    days = sorted(total)
    return days, np.array([total[d] for d in days]), np.array([count[d] for d in days])


def longest_negative_run(x: np.ndarray) -> int:
    best = run = 0
    for v in x:
        run = run + 1 if v < 0 else 0
        best = max(best, run)
    return best


def describe(x: np.ndarray, cfg: dict = CONFIG) -> dict:
    """Figures for one stretch of daily sums (share of notional)."""
    n = len(x)
    if n == 0:
        return {"days": 0}
    years = n / 365
    annual = float(x.sum() / years)
    cost = cfg["round_trip_cost"]
    win = np.convolve(x, np.ones(30), "valid") if n >= 30 else np.array([x.sum()])
    return {"days": n, "daily_mean": float(x.mean()), "annual": annual, "annual_on_capital": annual / cfg["capital_per_notional"],
            "positive_share": float((x > 0).mean()), "longest_negative_run": longest_negative_run(x), "worst_30d": float(win.min()),
            "annual_after_one_entry": float((x.sum() - cost) / years),
            "annual_after_monthly": float(annual - cost * cfg["rebalances_per_year"])}


def run(data: Path) -> dict:
    cfg = CONFIG
    ms = exp017.months(*cfg["months"])
    res = {"config": cfg, "symbols": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for sym in cfg["symbols"]:
        days, x, n = daily_sums(binance.funding(data, sym, ms))
        years = sorted({d[:4] for d in days})
        idx = {y: np.array([d[:4] == y for d in days]) for y in years}
        recent = np.array([d >= cfg["recent_from"] for d in days])
        res["symbols"][sym] = {"first": days[0], "last": days[-1], "days_not_three": int((n != 3).sum()),
                               "all": describe(x, cfg), "recent": describe(x[recent], cfg),
                               "by_year": {y: describe(x[idx[y]], cfg) for y in years}}
    return res


def _pc(x, d=2):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    c = res["config"]
    L = ["# EXP-021 펀딩비 수취의 일별 손익 분포", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 32절. 기술 통계이며 판정은 없다. 2026년은 쓰지 않았다.",
         "현물 매수와 같은 수량의 무기한 선물 매도를 함께 든 경우에 받는 펀딩비다. 바이낸스 USDⓈ-M 기준. 비율은 명목 금액 대비다.",
         f"자본 대비는 명목의 {c['capital_per_notional']:.1f}배를 자본으로 본 값이다. 왕복 비용 {c['round_trip_cost']:.2%}.", "",
         "| 종목 | 기간 | 날 수 | 일평균 | 연율 (명목) | 연율 (자본) | 양수인 날 | 최장 연속 음수 | 최악의 30일 | 한 번 진입 후 유지 | 달마다 재진입 |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for sym, s in res["symbols"].items():
        rows = [("전체", s["all"]), ("2024 ~ 2025", s["recent"]), *s["by_year"].items()]
        for name, d in rows:
            if not d["days"]:
                continue
            L.append(f"| {sym} | {name} | {d['days']:,} | {_pc(d['daily_mean'], 4)} | {_pc(d['annual'])} | {_pc(d['annual_on_capital'])} | {d['positive_share']:.0%} | "
                     f"{d['longest_negative_run']}일 | {_pc(d['worst_30d'])} | {_pc(d['annual_after_one_entry'])} | {_pc(d['annual_after_monthly'])} |")
    L += ["", "정산이 3회가 아닌 날: " + ", ".join(f"{k} {v['days_not_three']}일" for k, v in res["symbols"].items()) + ".",
          "넣지 않은 것: 베이시스 변동, 선물 청산 위험과 추가 증거금, 거래소 간 자금 이동과 환전 비용, 거래소 위험, 세금. 모두 수익을 줄이거나 위험을 키우는 쪽이다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
