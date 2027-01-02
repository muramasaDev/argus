"""Cost hurdle by holding period: how big is a typical move next to the round-trip cost?

A description of the data, not a strategy test. For a rule that is either
right or wrong about direction and earns or loses the absolute move, the
break-even hit rate is 0.5 + cost / (2 * mean |move|). The held-out 2026
segment is not read.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np

from argus.experiments import exp001
from argus.experiments.exp001 import UTC, _bounds

CONFIG = {
    "markets": ["KRW-BTC", "KRW-ETH"],
    "unit": 5,
    "horizons_min": [5, 15, 60, 240, 1440],
    "period": ["2018-01-01", "2026-01-01"],
    "costs": {"수수료만 (왕복 0.10%)": 0.0010, "수수료 + 불리한 가격 조정 (왕복 0.20%)": 0.0020},
}
H_KO = {5: "5분", 15: "15분", 60: "1시간", 240: "4시간", 1440: "1일"}


def moves(close: list, step: int) -> np.ndarray:
    """Non-overlapping log returns over `step` bars. A period counts only if both of its ends exist."""
    c = np.array([np.nan if x is None else x for x in close], dtype=float)
    a, b = c[:-step:step], c[step::step]
    r = np.log(b / a)
    return r[~np.isnan(r)]


def run(data: Path) -> dict:
    cfg = CONFIG
    out = {"config": cfg, "markets": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        d = exp001.load(data, market, cfg["unit"])
        lo, hi = _bounds(d["ts"], cfg["period"])
        rows = []
        for h in cfg["horizons_min"]:
            r = moves(d["close"][lo:hi], h // cfg["unit"])
            a = np.abs(r)
            row = {"horizon_min": h, "n": int(len(r)), "mean_abs": float(a.mean()), "median_abs": float(np.median(a)), "hurdles": {}}
            for name, cost in cfg["costs"].items():
                row["hurdles"][name] = {"breakeven_hit_rate": float(0.5 + cost / (2 * a.mean())), "share_above_cost": float((a > cost).mean())}
            rows.append(row)
        out["markets"][market] = rows
    return out


def render(res: dict) -> str:
    cfg = res["config"]
    L: list[str] = []
    w = L.append
    w("# 보유 기간별 비용 장벽\n")
    w(f"생성: {res['generated_at']}. 실행 명령: `uv run argus hurdle`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w(f"업비트 5분 봉 종가, {cfg['period'][0]} ~ {cfg['period'][1]} 직전(UTC). 2026년 최종 구간은 읽지 않았다. "
      "전략을 시험한 것이 아니라 가격이 보유 기간 동안 보통 얼마나 움직이는지를 잰 것이다.\n")
    w("**읽는 법.** 방향을 맞히면 그 기간의 움직임만큼 벌고 틀리면 그만큼 잃는 단순한 규칙을 가정하면, 본전이 되는 적중률은 "
      "`50% + 왕복 비용 / (2 × 평균 움직임)`이다. 100%를 넘으면 방향을 전부 맞혀도 평균적으로 손실이다.\n")
    for market, rows in res["markets"].items():
        w(f"## {market}\n")
        names = list(cfg["costs"])
        w("| 보유 기간 | 표본 | 평균 움직임 | 중앙값 | " + " | ".join(f"본전 적중률: {n}" for n in names) + " | "
          + " | ".join(f"비용보다 크게 움직인 비율: {n}" for n in names) + " |")
        w("|---|---|---|---|" + "---|" * (2 * len(names)))
        for r in rows:
            hit = " | ".join(f"{r['hurdles'][n]['breakeven_hit_rate'] * 100:.1f}%" for n in names)
            share = " | ".join(f"{r['hurdles'][n]['share_above_cost'] * 100:.1f}%" for n in names)
            w(f"| {H_KO[r['horizon_min']]} | {r['n']:,} | {r['mean_abs'] * 100:.3f}% | {r['median_abs'] * 100:.3f}% | {hit} | {share} |")
        w("")
    w("## 한계\n")
    w("- 본전 적중률 식은 이익과 손실의 크기가 같다고 본 단순화다. 손실을 짧게 끊고 이익을 길게 두는 규칙은 더 낮은 적중률로도 본전이 될 수 있다.")
    w("- 평균 움직임은 기간 전체의 평균이다. 변동성이 큰 시기만 골라 거래하면 장벽이 낮아지지만, 그 선택 자체가 검증 대상이다.")
    w("- 수수료 편도 0.05%는 가정값이다. 지정가 주문으로 스프레드를 내지 않아도 수수료는 같다.")
    return "\n".join(L) + "\n"


def main(data: Path, out: Path) -> dict:
    res = run(data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(res), encoding="utf-8")
    return res
