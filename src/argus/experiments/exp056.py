"""EXP-056: after a quarter-hour bar whose traded value lifted, does a surge follow more often, and is the next hour higher?

Registered in docs/research/EXPERIMENTS.md section 71 before this file was written. A prediction study: no fills, no costs.
The threshold comes from the development figures of the pre-surge measurement (section 70). Nothing from 2026 is read.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from argus import stats
from argus.data import store
from argus.experiments import exp009, exp016, exp051, presurge

BAR_MS, DAY_MS = 15 * 60_000, 86_400_000
CONFIG = {
    "id": "EXP-056",
    "first": "2018-01-01", "cutoff": "2026-01-01",
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "min_value_ratio": 2.4, "surge_return": 0.05, "lookback_bars": 23, "quiet_bars": 96, "ahead_bars": 4,
    "block_days": 7, "bootstrap_n": 5000, "seed": 20261231,
    "min_days": 300, "alpha": 0.05, "fee_round_trip": 0.001,
}


def _ms(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp() * 1000)


def read_market(data: Path, market: str, cfg: dict = CONFIG) -> dict | None:
    """Bars of one market before the cutoff as arrays, oldest first."""
    path = store.candle_path(data, "upbit", market, 15)
    if not path.exists():
        return None
    t = pq.read_table(path, columns=["ts", "open", "close", "value"])
    ts = t["ts"].cast("timestamp[ms]").cast("int64").to_numpy()
    keep = (ts >= _ms(cfg["first"])) & (ts < _ms(cfg["cutoff"]))
    order = np.argsort(ts[keep], kind="stable")
    col = lambda k: t[k].to_numpy(zero_copy_only=False).astype(float)[keep][order]
    return {"ts": ts[keep][order], "open": col("open"), "close": col("close"), "value": col("value")}


def on_grid(b: dict) -> dict:
    """The same bars on a quarter-hour grid from the first to the last; a slot without a bar is NaN."""
    slot = (b["ts"] - b["ts"][0]) // BAR_MS
    n = int(slot[-1]) + 1
    out = {"t0": int(b["ts"][0])}
    for k in ("open", "close", "value"):
        a = np.full(n, np.nan)
        a[slot] = b[k]
        out[k] = a
    return out


def classify(g: dict, cfg: dict = CONFIG) -> dict:
    """Per slot: is it a precursor bar, a comparison bar, and what the bars after it did."""
    o, c, v = g["open"], g["close"], g["value"]
    n = len(o)
    exists = ~np.isnan(o) & (np.nan_to_num(o) > 0)
    r = np.where(exists, c / np.where(exists, o, 1.0) - 1, np.nan)
    surge = exists & (np.nan_to_num(r, nan=-1.0) >= cfg["surge_return"])
    k = cfg["lookback_bars"]
    cv = np.concatenate([[0.0], np.cumsum(np.where(exists, v, 0.0))])
    idx = np.arange(n)
    before = cv[idx] - cv[np.maximum(idx - k, 0)]                    # traded value of the k slots before this one
    has_v = exists & (idx >= k) & (before > 0)
    ratio = np.where(has_v, v / np.where(has_v, before / k, 1.0), np.nan)
    cs = np.concatenate([[0], np.cumsum(surge)])
    quiet = cs[idx] - cs[np.maximum(idx - cfg["quiet_bars"], 0)] == 0
    calm = exists & quiet & has_v & ~surge
    pre = calm & (ratio >= cfg["min_value_ratio"]) & (r > 0)
    base = calm & ~pre
    nxt = np.zeros(n, dtype=bool)
    nxt[:-1] = exists[1:]
    n1, n4, surge_next = np.full(n, np.nan), np.full(n, np.nan), np.zeros(n, dtype=bool)
    n1[:-1] = r[1:]
    surge_next[:-1] = surge[1:]
    last = np.full(n, np.nan)
    for a in range(1, cfg["ahead_bars"] + 1):                        # the last close traded among the next bars
        shifted = np.full(n, np.nan)
        shifted[:-a] = c[a:]
        ok = np.zeros(n, dtype=bool)
        ok[:-a] = exists[a:]
        last = np.where(ok, shifted, last)
    entry = np.full(n, np.nan)
    entry[:-1] = o[1:]
    n4 = np.where(nxt, last / np.where(nxt, entry, 1.0) - 1, np.nan)
    return {"pre": pre, "base": base, "next": nxt, "n1": n1, "n4": n4, "surge_next": surge_next, "ratio": ratio, "ret": r}


def tally(g: dict, ok_days: set[int], cfg: dict = CONFIG) -> dict:
    """Per UTC day (days since the epoch): sums and counts of what followed precursor bars and comparison bars of one market."""
    f = classify(g, cfg)
    day = (g["t0"] + np.arange(len(f["pre"])) * BAR_MS) // DAY_MS
    elig = np.isin(day, np.fromiter(ok_days, dtype=np.int64, count=len(ok_days))) if ok_days else np.zeros(len(day), dtype=bool)
    out = {"no_next": {}}
    for name in ("pre", "base"):
        m = f[name] & elig
        out["no_next"][name] = int((m & ~f["next"]).sum())
        m &= f["next"]
        out[name] = {"day": day[m], "n1": f["n1"][m], "n4": f["n4"][m], "surge": f["surge_next"][m]}
    return out


def by_day(parts: list[dict]) -> dict[int, dict]:
    """Merge the markets: day -> {"pre": [n, sum n1, sum n4, surges], "base": [...]}."""
    days: dict[int, dict] = {}
    for part in parts:
        for name in ("pre", "base"):
            p = part[name]
            if not len(p["day"]):
                continue
            u, inv = np.unique(p["day"], return_inverse=True)
            cols = [np.bincount(inv), np.bincount(inv, weights=p["n1"]), np.bincount(inv, weights=p["n4"]), np.bincount(inv, weights=p["surge"])]
            for i, d in enumerate(u):
                row = days.setdefault(int(d), {"pre": [0, 0.0, 0.0, 0], "base": [0, 0.0, 0.0, 0]})[name]
                for j in range(4):
                    row[j] += float(cols[j][i])
    return days


def summarise(days: dict[int, dict], first: int, last: int, cfg: dict = CONFIG) -> dict:
    """One segment: bars counted, the surge rate after each kind, and the per-day differences with their intervals."""
    seg = {d: x for d, x in days.items() if first <= d < last}
    tot = {name: [sum(x[name][j] for x in seg.values()) for j in range(4)] for name in ("pre", "base")}
    rate = lambda name: tot[name][3] / tot[name][0] if tot[name][0] else None
    mean = lambda name, j: tot[name][j] / tot[name][0] if tot[name][0] else None
    both = sorted(d for d, x in seg.items() if x["pre"][0] and x["base"][0])
    di = np.array(both, dtype=np.int64)
    diff = lambda j: np.array([seg[d]["pre"][j] / seg[d]["pre"][0] - seg[d]["base"][j] / seg[d]["base"][0] for d in both])
    out = {"days": len(both), "pre_bars": int(tot["pre"][0]), "base_bars": int(tot["base"][0]),
           "surge_rate_pre": rate("pre"), "surge_rate_base": rate("base"), "pre_n1": mean("pre", 1), "base_n1": mean("base", 1), "pre_n4": mean("pre", 2), "base_n4": mean("base", 2)}
    out["surge_ratio"] = out["surge_rate_pre"] / out["surge_rate_base"] if out["surge_rate_pre"] is not None and out["surge_rate_base"] else None
    out["d4"] = exp016.week_boot(diff(2), di, cfg) if both else {"mean": None, "p": None}
    out["d1"] = exp016.week_boot(diff(1), di, cfg) if both else {"mean": None, "p": None}
    return out


def verdict(val: dict, dev: dict, cfg: dict = CONFIG) -> str:
    if val["days"] < cfg["min_days"]:
        return "데이터 부족"
    a, b = val["d4"], dev.get("d4") or {}
    if a.get("p_holm") is not None and a["p_holm"] < cfg["alpha"] and b.get("mean") is not None and (a["mean"] > 0) == (b["mean"] > 0):
        return "패턴 지지"
    return "근거 부족"


def run(data: Path, log=print) -> dict:
    cfg = CONFIG
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    ok = {m: {_ms(d) // DAY_MS for d in days} for m, days in presurge.eligible_days(p).items()}
    parts, used, no_next = [], 0, {"pre": 0, "base": 0}
    for market in sorted(ok):
        b = read_market(data, market, cfg)
        if b is None or len(b["ts"]) < 2:
            continue
        part = tally(on_grid(b), ok[market], cfg)
        parts.append(part)
        used += 1
        for k in no_next:
            no_next[k] += part["no_next"][k]
    days = by_day(parts)
    cell = {"name": "value_lift"}
    for name, (a, z) in cfg["segments"].items():
        cell[name] = summarise(days, _ms(a) // DAY_MS, _ms(z) // DAY_MS, cfg)
    tested = [cell["val"][k] for k in ("d4", "d1") if cell["val"][k].get("p") is not None]
    for t, adj in zip(tested, stats.holm([t["p"] for t in tested])):
        t["p_holm"] = adj
    cell["verdict"] = verdict(cell["val"], cell["dev"], cfg)
    return {"config": cfg, "markets": used, "no_next": no_next, "cells": [cell], "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}


def _pc(x, d=3):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    c, cfg = res["cells"][0], res["config"]
    L = [f"# {cfg['id']} 거래대금이 먼저 늘어난 15분 봉 뒤 (업비트 KRW, 예측 연구)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 71절. 체결과 비용을 넣지 않은 예측 연구다. 2026년 자료는 쓰지 않았다.",
         f"종목 {res['markets']}개. 다음 봉이 없어 뺀 봉: 전조 {res['no_next']['pre']:,}, 비교 {res['no_next']['base']:,}.", "",
         f"**판정: {c['verdict']}** (주 지표는 D4, 검증 구간)", "",
         "| 구간 | 전조 봉이 있는 날 | 전조 봉 | 비교 봉 | 급등 비율: 전조 뒤 | 비교 뒤 | 비 | D4 (95% 구간) | p | D1 (95% 구간) | p |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, title in (("dev", "개발 2018~2023"), ("val", "검증 2024~2025")):
        s = c[name]
        ci = lambda t: f"{_pc(t.get('mean'))} ({_pc(t.get('ci_low'))} ~ {_pc(t.get('ci_high'))})"
        p = lambda t: "–" if t.get("p") is None else f"{t['p']:.3f}" + (f" (Holm {t['p_holm']:.3f})" if t.get("p_holm") is not None else "")
        ratio = "–" if s["surge_ratio"] is None else f"{s['surge_ratio']:.1f}배"
        L.append(f"| {title} | {s['days']:,} | {s['pre_bars']:,} | {s['base_bars']:,} | {_pc(s['surge_rate_pre'])} | {_pc(s['surge_rate_base'])} | {ratio} | {ci(s['d4'])} | {p(s['d4'])} | {ci(s['d1'])} | {p(s['d1'])} |")
    L += ["", "| 구간 | 전조 뒤 60분 평균 | 비교 뒤 60분 평균 | 전조 뒤 다음 봉 평균 | 비교 뒤 다음 봉 평균 |", "|---|---|---|---|---|"]
    for name, title in (("dev", "개발"), ("val", "검증")):
        s = c[name]
        L.append(f"| {title} | {_pc(s['pre_n4'])} | {_pc(s['base_n4'])} | {_pc(s['pre_n1'])} | {_pc(s['base_n1'])} |")
    L += ["", f"D4, D1은 날짜마다 (전조 봉 뒤의 평균) − (비교 봉 뒤의 평균)을 구해 평균한 값이다. 참고: 업비트 왕복 수수료는 {cfg['fee_round_trip'] * 100:.1f}%다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
