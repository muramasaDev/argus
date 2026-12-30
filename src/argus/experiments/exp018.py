"""EXP-018: returns right after a KRW listing on Upbit, in excess of KRW-BTC. A predictor study, not a strategy.

Registered in docs/research/EXPERIMENTS.md section 28 before any post-listing return was computed.
The listing day is the day of the first daily candle; entry is the next day's open.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.experiments import exp009

CONFIG = {
    "id": "EXP-018",
    "benchmark": "KRW-BTC",
    "listed": ["2018-01-01", "2025-12-01"],
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "windows": {"d1_7": [1, 8], "d1_30": [1, 31], "d31_61": [31, 61]},
    "bootstrap_n": 5000,
    "seed": 20261229,
    "min_events": 30,
    "alpha": 0.05,
}
WINDOW_KO = {"d1_7": "상장 다음 날부터 7일", "d1_30": "상장 다음 날부터 30일", "d31_61": "상장 31일째부터 30일"}


def listings(p: dict, cfg: dict = CONFIG) -> list[tuple[int, int]]:
    """(market index, day index of its first candle) for markets first seen inside the registered range, benchmark excluded."""
    lo, hi = (date.fromisoformat(x) for x in cfg["listed"])
    dates = [d.date() for d in p["dates"]]
    out = []
    for j, m in enumerate(p["markets"]):
        seen = np.flatnonzero(np.isfinite(p["open"][:, j]))
        if m == cfg["benchmark"] or not len(seen):
            continue
        if lo <= dates[seen[0]] < hi:
            out.append((j, int(seen[0])))
    return out


def excess(p: dict, j: int, first: int, a: int, b: int, bench: int) -> float | None:
    """Open-to-open return of market j from day first+a to first+b, minus the benchmark's over the same days. None if any open is missing."""
    o = p["open"]
    i0, i1 = first + a, first + b
    if i1 >= len(o):
        return None
    vals = (o[i0, j], o[i1, j], o[i0, bench], o[i1, bench])
    if not all(np.isfinite(v) for v in vals):
        return None
    return float(vals[1] / vals[0] - vals[3] / vals[2])


def peer_excess(p: dict, first: int, a: int, b: int, bench: int, firsts: np.ndarray, seasoned_days: int = 180) -> float | None:
    """Mean excess return, over the same days, of the markets that had been listed at least `seasoned_days` by the event day.

    Added after the registered run as a check that the result is not just altcoins lagging BTC in general.
    """
    o = p["open"]
    i0, i1 = first + a, first + b
    if i1 >= len(o):
        return None
    peers = np.flatnonzero((firsts >= 0) & (firsts <= first - seasoned_days))
    peers = peers[peers != bench]
    r = o[i1, peers] / o[i0, peers]
    r = r[np.isfinite(r)]
    if not len(r) or not np.isfinite(o[i0, bench]) or not np.isfinite(o[i1, bench]):
        return None
    return float(r.mean() - o[i1, bench] / o[i0, bench])


def month_boot(x: np.ndarray, month: np.ndarray, cfg: dict = CONFIG) -> dict:
    """Mean with all listings of one calendar month resampled together."""
    obs = float(x.mean())
    _, inv, cnt = np.unique(month, return_inverse=True, return_counts=True)
    k = len(cnt)
    if k < 2:
        return {"mean": obs, "ci_low": None, "ci_high": None, "p": None, "months": k}
    sums = np.bincount(inv, weights=x)
    idx = np.random.default_rng(cfg["seed"]).integers(0, k, size=(cfg["bootstrap_n"], k))
    means = sums[idx].sum(axis=1) / cnt[idx].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"mean": obs, "ci_low": float(lo), "ci_high": float(hi), "p": float(((np.abs(means - obs) >= abs(obs) - 1e-18).sum() + 1) / (len(means) + 1)), "months": k}      # +1: a resampled p is never exactly 0


def summarise(rows: list[tuple[float, int]], dropped: int, cfg: dict = CONFIG) -> dict:
    out = {"events": len(rows), "dropped": dropped}
    if not rows:
        return out
    x, month = np.array([r[0] for r in rows]), np.array([r[1] for r in rows])
    q25, med, q75 = np.percentile(x, [25, 50, 75])
    out.update({**month_boot(x, month, cfg), "median": float(med), "q25": float(q25), "q75": float(q75), "negative_share": float((x < 0).mean())})
    return out


def verdict(val: dict, dev: dict, cfg: dict = CONFIG) -> str:
    if val["events"] < cfg["min_events"] or val.get("p") is None:
        return "데이터 부족"
    same = dev.get("mean") is not None and dev["mean"] * val["mean"] > 0
    return "패턴 지지" if same and val.get("p_holm") is not None and val["p_holm"] < cfg["alpha"] else "근거 부족"


def run(data: Path) -> dict:
    cfg = CONFIG
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    dates = [d.date() for d in p["dates"]]
    bench = p["markets"].index(cfg["benchmark"])
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    events = listings(p, cfg)
    res = {"config": cfg, "listings": len(events), "cells": [], "peer_check": [], "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    seen = np.isfinite(p["open"])
    firsts = np.where(seen.any(axis=0), seen.argmax(axis=0), -1)
    for name, (a, b) in cfg["windows"].items():
        cell = {"window": name}
        for k, (lo, hi) in seg.items():
            rows, dropped = [], 0
            for j, first in events:
                d0 = dates[first]
                if not lo <= d0 < hi:
                    continue
                e = excess(p, j, first, a, b, bench)
                if e is None:
                    dropped += 1
                else:
                    rows.append((e, d0.year * 12 + d0.month))
            cell[k] = summarise(rows, dropped, cfg)
        res["cells"].append(cell)
        check = {"window": name}
        for k, (lo, hi) in seg.items():
            rows = []
            for j, first in events:
                d0 = dates[first]
                e = excess(p, j, first, a, b, bench) if lo <= d0 < hi else None
                peer = peer_excess(p, first, a, b, bench, firsts) if e is not None else None
                if peer is not None:
                    rows.append((e - peer, d0.year * 12 + d0.month, peer))
            s = summarise([r[:2] for r in rows], 0, cfg)
            s["peer_mean"] = float(np.mean([r[2] for r in rows])) if rows else None
            check[k] = s
        res["peer_check"].append(check)
    vals = [c["val"] for c in res["cells"]]
    ps = [1.0 if v.get("p") is None else v["p"] for v in vals]
    for v, adj in zip(vals, stats.holm(ps)):
        if v.get("p") is not None:
            v["p_holm"] = adj
    for c in res["cells"]:
        c["verdict"] = verdict(c["val"], c["dev"], cfg)
    return res


def _pc(x, d=1):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    L = ["# EXP-018 원화 시장 신규 상장 직후의 수익률", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 28절. 예측 연구이며 전략 실험이 아니다. 사건 {res['listings']}건(첫 일봉이 2018-01-01 ~ 2025-11-30). 2026년은 쓰지 않았다.",
         "수익률은 같은 기간 KRW-BTC 수익률을 뺀 값이다. 지금 상장된 종목만 있어 실제보다 좋게 나온다.", "",
         "| 기간 | 구간 | 사건 (빠짐) | 평균 초과 수익률 | 95% 구간 | p (Holm) | 중앙값 | 하위 25% / 상위 25% | 음수 비율 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k in ("dev", "val"):
            s = c[k]
            head = f"| {WINDOW_KO[c['window']]} | {'개발' if k == 'dev' else '검증'} | {s['events']:,} ({s['dropped']}) "
            if "mean" not in s:
                L.append(head + f"| – | – | – | – | – | – | {c['verdict'] if k == 'val' else ''} |")
                continue
            p = "–" if s["p"] is None else f"{s['p']:.3f}" + (f" ({s['p_holm']:.3f})" if "p_holm" in s else "")
            L.append(head + f"| {_pc(s['mean'])} | {_pc(s['ci_low'])} ~ {_pc(s['ci_high'])} | {p} | {_pc(s['median'])} | {_pc(s['q25'])} / {_pc(s['q75'])} | "
                     f"{s['negative_share']:.0%} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "## 등록 뒤에 더한 점검: 상장 180일이 지난 종목들과의 비교 (판정 없음)", "",
          "알트코인이 전반적으로 BTC보다 약했던 기간이라면 위 수치는 신규 상장과 무관할 수 있다. 같은 날짜에 상장 180일이 지난 종목 전체의 평균 초과 수익률을 빼고 다시 봤다. 결과를 본 뒤에 더한 것이므로 판정에 쓰지 않는다.", "",
          "| 기간 | 구간 | 사건 | 기존 종목의 평균 초과 수익률 | 신규 − 기존 | 95% 구간 | p | 음수 비율 |", "|---|---|---|---|---|---|---|---|"]
    for c in res["peer_check"]:
        for k in ("dev", "val"):
            s = c[k]
            if "mean" not in s:
                continue
            L.append(f"| {WINDOW_KO[c['window']]} | {'개발' if k == 'dev' else '검증'} | {s['events']:,} | {_pc(s['peer_mean'])} | {_pc(s['mean'])} | "
                     f"{_pc(s['ci_low'])} ~ {_pc(s['ci_high'])} | {'–' if s['p'] is None else format(s['p'], '.3f')} | {s['negative_share']:.0%} |")
    L += ["", "같은 달에 상장한 종목은 함께 움직이므로 상장 월 단위로 재표집했다. 빠진 사건은 필요한 날의 시가가 없거나 2025-12-31을 넘는 경우다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
