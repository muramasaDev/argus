"""EXP-053: the coins sorted by the Upbit volume signal of EXP-051, measured at their Binance perpetual price.

Registered in docs/research/EXPERIMENTS.md section 67 before anything here was computed.
A prediction study: no trading rule, no costs, no funding. Same coins, same groups, two prices: if the next-day
weakness is in the coin, the perpetual shows it too; if it is in the Upbit price alone, it does not.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.experiments import exp009, exp016, exp030, exp051, exp052

CONFIG = {
    **exp051.CONFIG,
    "id": "EXP-053",
    "segments": exp052.CONFIG["segments"],
    "excluded_bases": exp030.CONFIG["excluded_bases"],
    "contract_forms": ["{}USDT", "1000{}USDT"],     # the first that exists; other multiples are left out
}


def contract(market: str, symbols: set[str], cfg: dict = CONFIG) -> str | None:
    """The perpetual for an Upbit market: KRW-X -> XUSDT, else 1000XUSDT, else none."""
    base = market.split("-", 1)[1]
    return next((s for f in cfg["contract_forms"] if (s := f.format(base)) in symbols), None)


def perp_open(p: dict, bars: dict[str, dict], cfg: dict = CONFIG) -> np.ndarray:
    """Perpetual opens on the Upbit panel's grid of days and markets; NaN where there is no contract or no bar."""
    out = np.full(p["open"].shape, np.nan)
    row = {d.strftime("%Y-%m-%d"): i for i, d in enumerate(p["dates"])}
    for j, m in enumerate(p["markets"]):
        s = contract(m, set(bars), cfg)
        for day, (op, _cl, _qv) in (bars[s].items() if s else ()):
            if day in row and op > 0:
                out[row[day], j] = op
    return out


def picker(po: np.ndarray):
    """EXP-051's eligible markets on day d, kept only where the perpetual has an open on d and on d+1."""
    def pool(p: dict, d: int, cfg: dict) -> np.ndarray:
        m = exp051.universe(p, d, cfg)
        return m[np.isfinite(po[d, m]) & np.isfinite(po[d + 1, m])] if len(m) else m
    return pool


def rows(p: dict, po: np.ndarray, cfg: dict = CONFIG) -> tuple[list[dict], int]:
    """Per day: the perpetual measures (P1, P2, group means) and, for the same coins and groups, the Upbit difference U1."""
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    days, pool, at_perp = [x.date() for x in p["dates"]], picker(po), {**p, "open": po}
    out, skipped = [], 0
    for d in range(cfg["signal_days"] + 1, len(days) - 1):
        if not seg["dev"][0] <= days[d] < seg["val"][1]:
            continue
        a, u = exp051.day_row(at_perp, d, cfg, pool), exp051.day_row(p, d, cfg, pool)
        if a is None or u is None:
            skipped += 1
            continue
        out.append({**a, "date": days[d], "u1": u["d1"], "gap": u["d1"] - a["d1"]})
    return out, skipped


def summarise(rs: list[dict], cfg: dict = CONFIG) -> dict:
    s = exp051.summarise(rs, cfg)
    if rs:
        di = np.array([r["d"] for r in rs])
        s["u1"] = exp016.week_boot(np.array([r["u1"] for r in rs]), di, cfg)
        s["gap"] = exp016.week_boot(np.array([r["gap"] for r in rs]), di, cfg)
    return s


def run(data: Path) -> dict:
    cfg = CONFIG
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")              # ends before 2026
    folder = exp030.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = {d.name for d in folder.iterdir() if d.is_dir() and exp030.in_universe(d.name, cfg)} if folder.exists() else set()
    wanted = {s for m in p["markets"] if (s := contract(m, symbols, cfg))}
    bars = {s: b for s in sorted(wanted) if (b := exp030.read_bars(data, s))}  # read_bars stops before 2026
    rs, skipped = rows(p, perp_open(p, bars, cfg), cfg)
    cell = {"name": "upbit_signal_perp_price"}
    for k, (a, z) in cfg["segments"].items():
        cell[k] = summarise([r for r in rs if date.fromisoformat(a) <= r["date"] < date.fromisoformat(z)], cfg)
    tested = [t for t in ([cell["val"][k] for k in ("d1", "d2")] if cell["val"]["days"] else []) if t["p"] is not None]
    for t, adj in zip(tested, stats.holm([t["p"] for t in tested])):
        t["p_holm"] = adj
    cell["verdict"] = exp051.verdict(cell["val"], cell["dev"], cfg)
    return {"config": cfg, "markets": len(p["markets"]), "matched": len(bars), "last_day": str(p["dates"][-1].date()), "cells": [cell],
            "skipped_days": skipped, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}


def render(res: dict) -> str:
    c, pc = res["cells"][0], exp051._pc
    pv = lambda x: "–" if x["p"] is None else f"{x['p']:.3f}" + (f" ({x['p_holm']:.3f})" if "p_holm" in x else "")
    ci = lambda x: f"{pc(x['mean'])} ({pc(x['ci_low'])} ~ {pc(x['ci_high'])})"
    L = ["# EXP-053 업비트 거래량이 튄 코인의 선물 가격도 다음 날 약한가 (종목을 맞춘 예측 연구)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 67절. 업비트 종목 {res['markets']}개 가운데 선물 계약이 맞는 것 {res['matched']}개, 마지막 날 {res['last_day']}. 2026년은 쓰지 않았다.",
         "묶음은 업비트 거래량 신호(EXP-051)로 만들고, 같은 종목의 바이낸스 USDT 무기한 시가로 다음 날 수익률을 잰다. 매매 규칙이 아니고 비용과 펀딩비는 없다.", "",
         f"**판정: {c['verdict']}**", "",
         "| 구간 | 유효일 | 선물 Q5 − Q1 (P1) | 95% 구간 | p (Holm) | 전일 수익률을 맞춘 차이 (P2) | 95% 구간 | p (Holm) |", "|---|---|---|---|---|---|---|---|"]
    for k in ("dev", "val"):
        s = c[k]
        if not s["days"]:
            L.append(f"| {'개발' if k == 'dev' else '검증'} | 0 | – | – | – | – | – | – |")
            continue
        a, b = s["d1"], s["d2"]
        L.append(f"| {'개발' if k == 'dev' else '검증'} | {s['days']:,} | {pc(a['mean'])} | {pc(a['ci_low'])} ~ {pc(a['ci_high'])} | {pv(a)} | "
                 f"{pc(b['mean'])} | {pc(b['ci_low'])} ~ {pc(b['ci_high'])} | {pv(b)} |")
    L += ["", "## 같은 종목, 두 가격 (판정 없음)", "",
          "| 구간 | 업비트 Q5 − Q1 (U1) | 업비트 − 선물 (U1 − P1) | 선물 Q5 − 전체 | 하루 종목 수 |", "|---|---|---|---|---|"]
    for k in ("dev", "val"):
        s = c[k]
        if s["days"]:
            L.append(f"| {'개발' if k == 'dev' else '검증'} | {ci(s['u1'])} | {ci(s['gap'])} | {pc(s['q5_minus_all'])} | {s['names_per_day']:.1f} |")
    L += ["", "괄호는 95% 구간이다. U1 − P1이 음수면 같은 코인이 업비트 가격으로 더 약했다는 뜻이다.", "",
          "선물 수익률의 다섯 묶음 평균(낮은 신호부터): " + "; ".join(
              f"{'개발' if k == 'dev' else '검증'} " + ", ".join(pc(x) for x in c[k]["fifths"]) for k in ("dev", "val") if c[k]["days"]) + ".",
          f"건너뛴 날: {res['skipped_days']:,}일.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
