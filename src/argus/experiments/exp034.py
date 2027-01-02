"""EXP-034: what follows a 15-minute close through a round price, against placebo levels half a step away.

A prediction study on Upbit KRW-BTC and KRW-ETH. The grid, the 24-hour freshness window, the horizons, the
segments and the verdict were fixed in docs/research/EXPERIMENTS.md section 47 before any of this was computed.
The bars come from the EXP-013 grid loader, which reads nothing from 2026.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.experiments import exp013, exp017

CONFIG = {
    "id": "EXP-034",
    "markets": ["KRW-BTC", "KRW-ETH"],
    "fresh_bars": 96,
    "horizons": [4, 16],
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "block_days": 7,
    "bootstrap_n": 5000,
    "seed": 20261231,
    "min_events": 100,
    "fee_round_trip": 0.001,
    "alpha": 0.05,
}
DAY = 86400 // exp013.BAR


def step(price: float) -> float:
    """Grid step for a price: round levels are the prices with at most two significant digits."""
    return 10.0 ** (np.floor(np.log10(price)) - 1)


def crossings(close: np.ndarray, cfg: dict = CONFIG) -> tuple[np.ndarray, np.ndarray]:
    """(kind, direction) per bar. kind 1: one round level crossed, 2: one placebo level, 0: no event.

    A level is crossed when the close lands on the other side of it than the previous close, and it counts only if
    every close of the `fresh_bars` before sat on the previous close's side. A bar that crosses levels of both kinds,
    or more than one of a kind, is no event.
    """
    n, w = len(close), cfg["fresh_bars"]
    kind, direction = np.zeros(n, dtype=int), np.zeros(n, dtype=int)
    for t in range(w, n):
        window = close[t - w:t + 1]
        if np.isnan(window).any():
            continue
        prev, now, s = window[-2], window[-1], step(window[-2])
        hits = []
        for k, offset in ((1, 0.0), (2, 0.5)):
            a, b = np.floor(prev / s - offset), np.floor(now / s - offset)
            if a != b:
                hits.append((k, int(abs(b - a)), (max(a, b) + offset) * s))
        if len(hits) != 1 or hits[0][1] != 1:
            continue
        k, _, level = hits[0]
        before = window[:-1]
        if now > prev and (before < level).all():
            kind[t], direction[t] = k, 1
        elif now < prev and (before >= level).all():
            kind[t], direction[t] = k, -1
    return kind, direction


def signed_forward(open_: np.ndarray, direction: np.ndarray, k: int) -> np.ndarray:
    """Return from the open of the next bar to the open k bars after it, times the crossing direction; NaN where a price is missing."""
    out = np.full(len(open_), np.nan)
    n = len(open_) - k - 1
    if n > 0:
        out[:n] = (open_[1 + k:] / open_[1:1 + n] - 1) * direction[:n]
    return out


def summarise(ret: np.ndarray, kind: np.ndarray, direction: np.ndarray, day: np.ndarray, cfg: dict = CONFIG) -> dict:
    ok = np.isfinite(ret) & (kind > 0)
    r, k, d, dy = ret[ok], kind[ok], direction[ok], day[ok]
    rnd = k == 1
    out = {"round": int(rnd.sum()), "placebo": int((~rnd).sum())}
    if not out["round"] or not out["placebo"]:
        return out
    out.update({"mean_round": float(r[rnd].mean()), "mean_placebo": float(r[~rnd].mean()),
                "mean_round_up": float(r[rnd & (d > 0)].mean()) if (rnd & (d > 0)).any() else None,
                "mean_round_down": float(r[rnd & (d < 0)].mean()) if (rnd & (d < 0)).any() else None,
                "round_net_of_fee": float(r[rnd].mean() - cfg["fee_round_trip"]),
                **exp017.diff_boot(r, rnd, dy, cfg)})
    return out


def verdict(val: dict, dev: dict, cfg: dict = CONFIG) -> str:
    if val["round"] < cfg["min_events"] or "diff" not in val:
        return "데이터 부족"
    same = "diff" in dev and dev["diff"] * val["diff"] > 0
    return "패턴 지지" if same and val.get("p_holm") is not None and val["p_holm"] < cfg["alpha"] else "근거 부족"


def evaluate(grids: dict[str, dict], cfg: dict = CONFIG) -> list[dict]:
    seg = {name: tuple(int(datetime.fromisoformat(x).replace(tzinfo=UTC).timestamp() - exp013.T0) // exp013.BAR for x in pair) for name, pair in cfg["segments"].items()}
    cells = []
    for market in cfg["markets"]:
        g = grids[market]
        kind, direction = crossings(g["close"], cfg)
        slot = np.arange(len(kind))
        for k in cfg["horizons"]:
            ret = signed_forward(g["open"], direction, k)
            cell = {"market": market, "horizon_bars": k}
            for name, (a, z) in seg.items():
                m = (slot + 1 >= a) & (slot + 1 + k < z)           # the entry and the exit both inside the segment
                cell[name] = summarise(ret[m], kind[m], direction[m], slot[m] // DAY, cfg)
            cells.append(cell)
    vals = [c["val"] for c in cells]
    for v, adj in zip(vals, stats.holm([v.get("p", 1.0) for v in vals])):
        if "p" in v:
            v["p_holm"] = adj
    for c in cells:
        c["verdict"] = verdict(c["val"], c["dev"], cfg)
    return cells


def run(data: Path) -> dict:
    grids = {m: exp013.load_grid(data, m) for m in CONFIG["markets"]}
    return {"config": CONFIG, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "bars": {m: int(np.isfinite(g["close"]).sum()) for m, g in grids.items()}, "cells": evaluate(grids)}


def _pc(x, d: int = 3) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    L = ["# EXP-034 어림수 가격을 넘은 뒤의 움직임: 가짜 수준과의 비교", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 47절. 예측 연구이며 전략 실험이 아니다. 2026년은 쓰지 않았다.",
         "15분 봉 수: " + ", ".join(f"{m.replace('KRW-', '')} {n:,}" for m, n in res["bars"].items()) + ". 격자는 2018-01-01에 시작한다.", "",
         "| 종목 | 보유 | 구간 | 어림수 사건 | 가짜 수준 사건 | 어림수 평균 | 가짜 수준 평균 | 차이 | 95% 구간 | p (Holm) | 위로 / 아래로 | 수수료 뒤 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k in ("dev", "val"):
            s = c[k]
            head = f"| {c['market'].replace('KRW-', '')} | {c['horizon_bars'] * 15 // 60}시간 | {'개발' if k == 'dev' else '검증'} | {s['round']:,} | {s['placebo']:,} "
            if "diff" not in s:
                L.append(head + f"| – | – | – | – | – | – | – | {c['verdict'] if k == 'val' else ''} |")
                continue
            p = f"{s['p']:.3f}" + (f" ({s['p_holm']:.3f})" if "p_holm" in s else "")
            L.append(head + f"| {_pc(s['mean_round'])} | {_pc(s['mean_placebo'])} | {_pc(s['diff'])} | {_pc(s['ci_low'])} ~ {_pc(s['ci_high'])} | {p} | "
                     f"{_pc(s['mean_round_up'])} / {_pc(s['mean_round_down'])} | {_pc(s['round_net_of_fee'])} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "수익률은 넘은 방향으로 부호를 맞춘 값이다. 양수면 움직임이 이어졌고 음수면 되돌렸다. 수수료 뒤는 어림수 평균에서 왕복 0.10%를 뺀 값이다.",
          "사건이 며칠에 몰리므로 7일 블록으로 재표집했다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
