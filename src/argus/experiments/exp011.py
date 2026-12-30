"""EXP-011: price behaviour of KRW-BTC and KRW-ETH around scheduled FOMC statements and US CPI releases.

An event study on stored 15-minute candles. Hypotheses, windows, controls and the
decision rule were fixed in docs/research/EXPERIMENTS.md section 21 before any
number was computed. Event dates come from config/macro_events.json (official pages only).
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from argus import stats
from argus.data import store

UTC = timezone.utc
NY = ZoneInfo("America/New_York")
CONFIG = {
    "id": "EXP-011",
    "markets": ["KRW-BTC", "KRW-ETH"],
    "events": {"fomc": "14:00", "cpi": "08:30"},   # US Eastern time of the release
    "dev_years": [2018, 2023],
    "val_years": [2024, 2025],
    "control_weeks": [-2, -1, 1, 2],
    "bootstrap_n": 5000,
    "seed": 20261229,
    "min_events": 12,
    "alpha": 0.05,
}
HYP = {"H1": "발표 후 1시간 변동폭 − 대조군", "H2": "발표 전 24시간 수익률", "H3": "첫 30분 방향 × 다음 4시간 수익률"}


def load_events(path: Path) -> dict[str, list[date]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    fomc = [date.fromisoformat(e["date"]) for e in raw["fomc"] if e.get("scheduled", True)]  # emergency meetings are excluded
    cpi = [date.fromisoformat(e["date"]) for e in raw["cpi"]]
    lo, hi = CONFIG["dev_years"][0], CONFIG["val_years"][1]
    return {"fomc": sorted(d for d in set(fomc) if lo <= d.year <= hi), "cpi": sorted(d for d in set(cpi) if lo <= d.year <= hi)}


def at(d: date, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(d, time(h, m), NY).astimezone(UTC)


def measures(px: dict, t: datetime) -> dict | None:
    """The three raw measures at time t, or None if any needed bar is missing (nothing is filled in)."""
    need = [t - timedelta(hours=24), t, t + timedelta(minutes=30), t + timedelta(hours=1), t + timedelta(hours=4, minutes=30)]
    if any(x not in px for x in need):
        return None
    p24, p0, p30, p60, p270 = (px[x] for x in need)
    first = math.log(p30 / p0)
    return {"abs1h": abs(math.log(p60 / p0)), "pre24": math.log(p0 / p24),
            "cont": (1 if first > 0 else -1 if first < 0 else 0) * math.log(p270 / p30)}


def boot(x: np.ndarray) -> dict:
    """Mean with an event-level bootstrap and a two-sided p value against zero."""
    if len(x) == 0:
        return {"n": 0, "mean": None, "ci_low": None, "ci_high": None, "p": None}
    obs = float(x.mean())
    if len(x) < 2:
        return {"n": len(x), "mean": obs, "ci_low": None, "ci_high": None, "p": None}
    rng = np.random.default_rng(CONFIG["seed"])
    means = x[rng.integers(0, len(x), size=(CONFIG["bootstrap_n"], len(x)))].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    p = float((np.abs(means - obs) >= abs(obs) - 1e-18).mean()) if obs != 0 else 1.0
    return {"n": len(x), "mean": obs, "ci_low": float(lo), "ci_high": float(hi), "p": p}


def run(root: Path, events_path: Path) -> dict:
    cfg = CONFIG
    ev = load_events(events_path)
    all_days = {d for ds in ev.values() for d in ds}
    res = {"config": cfg, "event_counts": {k: len(v) for k, v in ev.items()}, "cells": [], "dropped": {},
           "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        px = {r["ts"].astimezone(UTC): r["open"] for r in store.read_candles(store.candle_path(root, "upbit", market, 15))
              if r["ts"].year <= cfg["val_years"][1] + 1}
        for kind, hhmm in cfg["events"].items():
            rows = {"dev": {h: [] for h in HYP}, "val": {h: [] for h in HYP}}
            dropped = no_control = 0
            for d in ev[kind]:
                seg = "dev" if d.year <= cfg["dev_years"][1] else "val"
                m = measures(px, at(d, hhmm))
                if m is None:
                    dropped += 1
                    continue
                rows[seg]["H2"].append(m["pre24"])
                rows[seg]["H3"].append(m["cont"])
                ctrl = []
                for w in cfg["control_weeks"]:
                    cd = d + timedelta(weeks=w)
                    # a control must be free of any release on that day and the day before or after
                    if any(cd + timedelta(days=k) in all_days for k in (-1, 0, 1)) or cd.year > cfg["val_years"][1]:
                        continue
                    cm = measures(px, at(cd, hhmm))
                    if cm is not None:
                        ctrl.append(cm["abs1h"])
                if ctrl:
                    rows[seg]["H1"].append(m["abs1h"] - float(np.mean(ctrl)))
                else:
                    no_control += 1
            res["dropped"][f"{market} {kind}"] = {"missing_bars": dropped, "no_control_for_H1": no_control}
            for h in HYP:
                res["cells"].append({"market": market, "event": kind, "hyp": h,
                                     "dev": boot(np.array(rows["dev"][h])), "val": boot(np.array(rows["val"][h]))})
    cs = [c for c in res["cells"] if c["val"]["p"] is not None]
    for c, adj in zip(cs, stats.holm([c["val"]["p"] for c in cs])):
        c["val"]["p_holm"] = adj
    for c in res["cells"]:
        v, d = c["val"], c["dev"]
        if v["n"] < cfg["min_events"]:
            c["verdict"] = "데이터 부족"
        elif v.get("p_holm") is not None and v["p_holm"] < cfg["alpha"] and d["mean"] is not None and d["mean"] * v["mean"] > 0:
            c["verdict"] = "패턴 지지"
        else:
            c["verdict"] = "근거 부족"
    return res


def _pc(x):
    return "–" if x is None else f"{x * 100:+.3f}%"


def render(res: dict) -> str:
    L = ["# EXP-011 FOMC·CPI 발표 전후의 가격 움직임", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 21절. 15분 봉, 2018 ~ 2025. "
         f"사건 수: FOMC {res['event_counts']['fomc']}건(예정 회의만), CPI {res['event_counts']['cpi']}건.", "",
         "값은 로그수익률이다. H1은 사건 값에서 대조군 평균을 뺀 것, H2는 발표 전 24시간, H3은 첫 30분 방향으로 다음 4시간을 탄 결과다. 비용은 빼지 않았다.", "",
         "| 종목 | 사건 | 가설 | 개발 건수 | 개발 평균 | 검증 건수 | 검증 평균 | 검증 95% 구간 | p (Holm) | 판정 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        v, d = c["val"], c["dev"]
        p = "–" if v["p"] is None else f"{v['p']:.3f} ({v.get('p_holm', float('nan')):.3f})"
        L.append(f"| {c['market']} | {c['event'].upper()} | {c['hyp']} {HYP[c['hyp']]} | {d['n']} | {_pc(d['mean'])} | {v['n']} | {_pc(v['mean'])} | "
                 f"{_pc(v['ci_low'])} ~ {_pc(v['ci_high'])} | {p} | {c['verdict']} |")
    L += ["", "## 뺀 사건", "", "| 종목·사건 | 봉 결측으로 제외 | 대조군 없어 H1에서 제외 |", "|---|---|---|"]
    L += [f"| {k} | {v['missing_bars']} | {v['no_control_for_H1']} |" for k, v in res["dropped"].items()]
    return "\n".join(L) + "\n"


def main(root: Path, events_path: Path, out_dir: Path) -> dict:
    res = run(root, events_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
