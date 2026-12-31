"""EXP-052: the abnormal-volume sort of EXP-051 on Binance USDT perpetuals, where the coin can be sold short.

Registered in docs/research/EXPERIMENTS.md section 66 before anything here was computed.
A prediction study: no trading rule, no costs, no funding. The signal, the groups and the statistics are EXP-051's code;
only the market, its eligibility rule and the comparison with the Upbit series are here.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.experiments import exp009, exp016, exp030, exp051

CONFIG = {
    **exp051.CONFIG,
    "id": "EXP-052",
    "segments": {"dev": ["2020-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "min_value_usdt": 1_000_000.0,
    "excluded_bases": exp030.CONFIG["excluded_bases"],
    "first_day": "2019-09-01", "last_day": "2025-12-31",
}
del CONFIG["min_value_krw"]


def pool(p: dict, d: int, cfg: dict = CONFIG) -> np.ndarray:
    """Contracts eligible on day d: a bar on each of the 30 days before d, first bar 60 days back, mean quote volume of 1m USDT."""
    w = cfg["window_days"]
    if d < max(w, cfg["min_listed_days"]):
        return np.array([], dtype=int)
    value = p["volume"][d - w:d]
    ok = np.isfinite(value).all(axis=0) & np.isfinite(p["close"][d - w:d]).all(axis=0) & (p["first"] <= d - cfg["min_listed_days"])
    idx = np.flatnonzero(ok)
    return idx[value[:, idx].mean(axis=0) >= cfg["min_value_usdt"]]


def rows(p: dict, days: list[date], cfg: dict, picker=None) -> tuple[list[dict], int]:
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    out, skipped = [], 0
    for d in range(cfg["signal_days"] + 1, len(days) - 1):
        if not seg["dev"][0] <= days[d] < seg["val"][1]:
            continue
        r = exp051.day_row(p, d, cfg, picker)
        if r is None:
            skipped += 1
            continue
        out.append({**r, "date": days[d]})
    return out, skipped


def gap(perp: list[dict], spot: list[dict], cfg: dict = CONFIG) -> dict:
    """Upbit D1 less perpetual D1 on the validation days where both exist, with the same weekly block bootstrap."""
    a, z = (date.fromisoformat(x) for x in cfg["segments"]["val"])
    by_day = {r["date"]: r["d1"] for r in spot}
    both = [(r["d"], by_day[r["date"]] - r["d1"]) for r in perp if a <= r["date"] < z and r["date"] in by_day]
    if not both:
        return {"days": 0}
    di, x = np.array([b[0] for b in both]), np.array([b[1] for b in both])
    return {"days": len(both), **exp016.week_boot(x, di, cfg)}


def run(data: Path) -> dict:
    cfg = CONFIG
    folder = exp030.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = sorted(d.name for d in folder.iterdir() if d.is_dir() and exp030.in_universe(d.name, cfg)) if folder.exists() else []
    bars = {s: b for s in symbols if (b := exp030.read_bars(data, s))}          # read_bars stops before 2026
    p = exp030.panel(bars, {}, cfg)
    days = [date.fromisoformat(x) for x in p["days"]]
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    perp, skipped = rows(p, days, cfg, pool)
    cell = {"name": "abnormal_volume_perp"}
    for k, (a, z) in seg.items():
        cell[k] = exp051.summarise([r for r in perp if a <= r["date"] < z], cfg)
    tested = [t for t in ([cell["val"][k] for k in ("d1", "d2")] if cell["val"]["days"] else []) if t["p"] is not None]
    for t, adj in zip(tested, stats.holm([t["p"] for t in tested])):
        t["p_holm"] = adj
    cell["verdict"] = exp051.verdict(cell["val"], cell["dev"], cfg)
    up = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    spot, _ = rows(up, [x.date() for x in up["dates"]], {**exp051.CONFIG, "segments": cfg["segments"]})
    return {"config": cfg, "symbols": len(p["symbols"]), "last_day": p["days"][-1], "cells": [cell], "skipped_days": skipped,
            "gap": gap(perp, spot, cfg), "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}


def render(res: dict) -> str:
    c, g, pc = res["cells"][0], res["gap"], exp051._pc
    pv = lambda x: "–" if x["p"] is None else f"{x['p']:.3f}" + (f" ({x['p_holm']:.3f})" if "p_holm" in x else "")
    L = ["# EXP-052 팔 수 있는 시장에서도 거래량이 튄 다음 날이 약한가 (바이낸스 USDT 무기한, 예측 연구)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 66절. 일봉이 있는 계약 {res['symbols']}개(상장폐지 포함), 마지막 날 {res['last_day']}. 2026년은 쓰지 않았다.",
         "EXP-051의 신호와 묶음을 그대로 쓴다. 거래량은 거래대금(USDT)이다. 매매 규칙이 아니고 비용과 펀딩비는 없다.", "",
         f"**판정: {c['verdict']}**", "",
         "| 구간 | 유효일 | Q5 − Q1 (하루 평균) | 95% 구간 | p (Holm) | 전일 수익률을 맞춘 차이 | 95% 구간 | p (Holm) |", "|---|---|---|---|---|---|---|---|"]
    for k in ("dev", "val"):
        s = c[k]
        if not s["days"]:
            L.append(f"| {'개발' if k == 'dev' else '검증'} | 0 | – | – | – | – | – | – |")
            continue
        a, b = s["d1"], s["d2"]
        L.append(f"| {'개발' if k == 'dev' else '검증'} | {s['days']:,} | {pc(a['mean'])} | {pc(a['ci_low'])} ~ {pc(a['ci_high'])} | {pv(a)} | "
                 f"{pc(b['mean'])} | {pc(b['ci_low'])} ~ {pc(b['ci_high'])} | {pv(b)} |")
    L += ["", "## 함께 보고 (판정 없음)", "",
          "| 구간 | Q1 (낮음) | Q2 | Q3 | Q4 | Q5 (높음) | 대상 전체 | Q5 − 전체 | Q5의 전일 수익률 | 하루 종목 수 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for k in ("dev", "val"):
        s = c[k]
        if s["days"]:
            L.append(f"| {'개발' if k == 'dev' else '검증'} | " + " | ".join(pc(x) for x in s["fifths"]) + f" | {pc(s['all'])} | {pc(s['q5_minus_all'])} | {pc(s['q5_prev'], 2)} | {s['names_per_day']:.1f} |")
    L += ["", f"건너뛴 날: {res['skipped_days']:,}일.", "",
          "### 업비트와의 차이 (검증 구간, 두 시장 모두 값이 있는 날)", ""]
    L.append("값이 없다." if not g["days"] else
             f"업비트 D1 − 선물 D1의 하루 평균은 {pc(g['mean'])}, 95% 구간 {pc(g['ci_low'])} ~ {pc(g['ci_high'])}, {g['days']:,}일. 음수면 업비트 쪽 약세가 더 크다.")
    L.append("")
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
