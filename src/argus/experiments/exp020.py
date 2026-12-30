"""EXP-020: when does the weakness after a KRW listing end? Follow-up of EXP-018, a predictor study.

Registered in docs/research/EXPERIMENTS.md section 31 before any return past day 61 was computed.
The outcome is the new market's return minus the mean return of markets listed at least 180 days earlier.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.experiments import exp009, exp018

CONFIG = {
    **exp018.CONFIG,
    "id": "EXP-020",
    "listed": ["2018-01-01", "2025-07-01"],
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2025-07-01"]},
    "windows": {"d61_91": [61, 91], "d91_121": [91, 121], "d121_181": [121, 181]},
    "seasoned_days": 180,
}
WINDOW_KO = {"d61_91": "상장 61 ~ 91일", "d91_121": "상장 91 ~ 121일", "d121_181": "상장 121 ~ 181일"}


def run(data: Path) -> dict:
    cfg = CONFIG
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    dates = [d.date() for d in p["dates"]]
    bench = p["markets"].index(cfg["benchmark"])
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    events = exp018.listings(p, cfg)
    seen = np.isfinite(p["open"])
    firsts = np.where(seen.any(axis=0), seen.argmax(axis=0), -1)
    res = {"config": cfg, "listings": len(events), "cells": [], "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for name, (a, b) in cfg["windows"].items():
        cell = {"window": name}
        for k, (lo, hi) in seg.items():
            rows, dropped = [], 0
            for j, first in events:
                d0 = dates[first]
                if not lo <= d0 < hi:
                    continue
                e = exp018.excess(p, j, first, a, b, bench)
                peer = exp018.peer_excess(p, first, a, b, bench, firsts, cfg["seasoned_days"]) if e is not None else None
                if peer is None:
                    dropped += 1
                else:
                    rows.append((e - peer, d0.year * 12 + d0.month, peer, e))      # the benchmark cancels in e - peer
            s = exp018.summarise([r[:2] for r in rows], dropped, cfg)
            if rows:
                s["peer_excess_mean"] = float(np.mean([r[2] for r in rows]))
                s["btc_excess_mean"] = float(np.mean([r[3] for r in rows]))
            cell[k] = s
        res["cells"].append(cell)
    vals = [c["val"] for c in res["cells"]]
    for v, adj in zip(vals, stats.holm([1.0 if v.get("p") is None else v["p"] for v in vals])):
        if v.get("p") is not None:
            v["p_holm"] = adj
    for c in res["cells"]:
        c["verdict"] = exp018.verdict(c["val"], c["dev"], cfg)
    return res


def _pc(x, d=1):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    L = ["# EXP-020 상장 후 약세는 언제 끝나는가", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 31절. EXP-018의 후속 예측 연구다. 사건 {res['listings']}건(첫 일봉이 2018-01-01 ~ 2025-06-30). 2026년은 쓰지 않았다.",
         "수익률은 같은 날짜 구간에서 상장 180일 이상 지난 종목들의 평균 수익률을 뺀 값이다.", "",
         "| 기간 | 구간 | 사건 (빠짐) | 신규 − 기존 평균 | 95% 구간 | p (Holm) | 중앙값 | 하위 25% / 상위 25% | 음수 비율 | 기존 종목의 BTC 대비 | 신규의 BTC 대비 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k in ("dev", "val"):
            s = c[k]
            head = f"| {WINDOW_KO[c['window']]} | {'개발' if k == 'dev' else '검증'} | {s['events']:,} ({s['dropped']}) "
            if "mean" not in s:
                L.append(head + f"| – | – | – | – | – | – | – | – | {c['verdict'] if k == 'val' else ''} |")
                continue
            p = "–" if s["p"] is None else f"{s['p']:.4f}" + (f" ({s['p_holm']:.4f})" if "p_holm" in s else "")
            L.append(head + f"| {_pc(s['mean'])} | {_pc(s['ci_low'])} ~ {_pc(s['ci_high'])} | {p} | {_pc(s['median'])} | {_pc(s['q25'])} / {_pc(s['q75'])} | "
                     f"{s['negative_share']:.0%} | {_pc(s['peer_excess_mean'])} | {_pc(s['btc_excess_mean'])} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "같은 달에 상장한 종목을 함께 재표집했다. 빠진 사건은 필요한 시가가 없거나 창이 2025-12-31을 넘는 경우다. 지금 상장된 종목만 있어 신규와 기존 양쪽 모두 실제보다 좋게 나온다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
