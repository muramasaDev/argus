"""EXP-051: next-day returns after a day of abnormal own volume, Upbit KRW daily candles.

Registered in docs/research/EXPERIMENTS.md section 65 before anything here was computed.
A prediction study: no trading rule and no costs. The signal is yesterday's volume against the same market's
previous 30 days; the outcome is the open-to-open return of the next day.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.experiments import exp009, exp016

CONFIG = {
    "id": "EXP-051",
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "window_days": 30,          # the universe rule of EXP-016, taken as one group
    "min_listed_days": 60,
    "min_value_krw": 1e9,
    "signal_days": 30,
    "min_names": 20,
    "share": 0.2,
    "terciles": 3,
    "block_days": 7,
    "bootstrap_n": 5000,
    "seed": 20261231,
    "min_days": 300,
    "alpha": 0.05,
}


def universe(p: dict, d: int, cfg: dict = CONFIG) -> np.ndarray:
    """Markets eligible on day d: 30 full days before d, listed for 60 days, mean traded value of 1e9 KRW or more."""
    one = {"window_days": cfg["window_days"], "min_listed_days": cfg["min_listed_days"], "min_value_krw": cfg["min_value_krw"],
           "groups": {"all": [0, None]}, "min_group": 1}
    return exp016.groups(p, d, one).get("all", np.array([], dtype=int))


def signal(p: dict, d: int, members: np.ndarray, cfg: dict = CONFIG) -> tuple[np.ndarray, np.ndarray]:
    """Volume of day d-1 less the mean of the 30 days before it, over their sample standard deviation.

    A market with a missing volume in those 31 days, or with no variation in the 30, has no signal that day.
    """
    n = cfg["signal_days"]
    if d - 1 - n < 0 or not len(members):
        return members[:0], np.array([])
    v = p["volume"]
    ref, cur = v[d - 1 - n:d - 1, members], v[d - 1, members]
    full = np.isfinite(ref).all(axis=0) & np.isfinite(cur)
    members, ref, cur = members[full], ref[:, full], cur[full]
    sd = ref.std(axis=0, ddof=1) if len(members) else np.array([])
    ok = sd > 0
    return members[ok], (cur[ok] - ref[:, ok].mean(axis=0)) / sd[ok]


def fifths(members: np.ndarray, sig: np.ndarray, cfg: dict = CONFIG) -> list[np.ndarray]:
    """Five groups from the lowest signal to the highest. The two ends hold floor(n * share) names; ties keep market order."""
    order = members[np.argsort(sig, kind="stable")]
    k = int(len(order) * cfg["share"])
    return [order[:k], *np.array_split(order[k:len(order) - k], 3), order[len(order) - k:]]


def mean_return(p: dict, d: int, held: np.ndarray) -> tuple[float, int] | None:
    """Equal-weight open-to-open return from day d to d+1 and the number of names left out for a missing open."""
    o0, o1 = p["open"][d, held], p["open"][d + 1, held]
    ok = np.isfinite(o0) & np.isfinite(o1)
    if not ok.any():
        return None
    return float((o1[ok] / o0[ok] - 1).mean()), int((~ok).sum())


def matched_difference(p: dict, d: int, members: np.ndarray, sig: np.ndarray, cfg: dict = CONFIG) -> float | None:
    """Top fifth by signal less the rest, inside each third of yesterday's return, averaged over the thirds."""
    prev = p["close"][d - 1, members] / p["close"][d - 2, members] - 1
    known = np.isfinite(prev)
    members, sig, prev = members[known], sig[known], prev[known]
    diffs = []
    for part in np.array_split(np.argsort(prev, kind="stable"), cfg["terciles"]):
        k = max(1, int(len(part) * cfg["share"]))
        by_sig = part[np.argsort(sig[part], kind="stable")]
        top, rest = mean_return(p, d, members[by_sig[len(by_sig) - k:]]), mean_return(p, d, members[by_sig[:len(by_sig) - k]])
        if len(by_sig) <= k or top is None or rest is None:
            return None
        diffs.append(top[0] - rest[0])
    return float(np.mean(diffs))


def day_row(p: dict, d: int, cfg: dict = CONFIG, pool=None) -> dict | None:
    """One day's groups and returns. `pool` gives another market's eligible names (EXP-052); the default is this one's."""
    members, sig = signal(p, d, (pool or universe)(p, d, cfg), cfg)
    if len(members) < cfg["min_names"]:
        return None
    groups = fifths(members, sig, cfg)
    rets = [mean_return(p, d, g) for g in groups]
    whole = mean_return(p, d, members)
    if any(r is None for r in rets) or whole is None:
        return None
    prev = p["close"][d - 1, groups[4]] / p["close"][d - 2, groups[4]] - 1
    return {"d": d, "d1": rets[4][0] - rets[0][0], "d2": matched_difference(p, d, members, sig, cfg), "fifths": [r[0] for r in rets],
            "all": whole[0], "q5_prev": float(np.nanmean(prev)), "names": len(members), "skipped": whole[1]}


def summarise(rows: list[dict], cfg: dict = CONFIG) -> dict:
    if not rows:
        return {"days": 0}
    di = np.array([r["d"] for r in rows])
    col = lambda k: np.array([r[k] for r in rows])
    has = np.array([r["d2"] is not None for r in rows])
    fifth = np.array([r["fifths"] for r in rows])
    return {"days": len(rows), "d1": exp016.week_boot(col("d1"), di, cfg),
            "d2": exp016.week_boot(np.array([r["d2"] for r in rows if r["d2"] is not None]), di[has], cfg), "d2_days": int(has.sum()),
            "fifths": [float(x) for x in fifth.mean(axis=0)], "all": float(col("all").mean()), "q5_minus_all": float((fifth[:, 4] - col("all")).mean()),
            "q5_prev": float(col("q5_prev").mean()), "names_per_day": float(col("names").mean()), "skipped_names": int(col("skipped").sum())}


def verdict(val: dict, dev: dict, cfg: dict = CONFIG) -> str:
    if val["days"] < cfg["min_days"]:
        return "데이터 부족"
    a, b = val["d1"], val["d2"]
    holm_ok = all(x.get("p_holm") is not None and x["p_holm"] < cfg["alpha"] for x in (a, b))
    if a["mean"] < 0 and b["mean"] is not None and b["mean"] < 0 and dev["days"] and dev["d1"]["mean"] < 0 and holm_ok:
        return "패턴 지지"
    return "근거 부족"


def run(data: Path) -> dict:
    cfg = CONFIG
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    dates = [x.date() for x in p["dates"]]
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    rows, skipped = [], 0
    for d in range(cfg["signal_days"] + 1, len(dates) - 1):
        if not seg["dev"][0] <= dates[d] < seg["val"][1]:
            continue
        r = day_row(p, d, cfg)
        if r is None:
            skipped += 1
            continue
        rows.append({**r, "date": dates[d]})
    cell = {"name": "abnormal_volume"}
    for k, (a, z) in seg.items():
        cell[k] = summarise([r for r in rows if a <= r["date"] < z], cfg)
    tested = [cell["val"][k] for k in ("d1", "d2")] if cell["val"]["days"] else []
    tested = [t for t in tested if t["p"] is not None]
    for t, adj in zip(tested, stats.holm([t["p"] for t in tested])):
        t["p_holm"] = adj
    cell["verdict"] = verdict(cell["val"], cell["dev"], cfg)
    return {"config": cfg, "markets": len(p["markets"]), "last_day": str(dates[-1]), "cells": [cell], "skipped_days": skipped,
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}


def _pc(x, d=3):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    c = res["cells"][0]
    L = ["# EXP-051 자기 대비 비정상 거래량 상위 5분의 1의 다음 날 수익률 (업비트 KRW, 예측 연구)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 65절. 일봉이 있는 종목 {res['markets']}개, 마지막 날 {res['last_day']}. 2026년은 쓰지 않았다.",
         "전일 거래량을 그 종목의 직전 30일 평균·표준편차로 맞춘 값으로 날마다 다섯 묶음을 만들고, 그날 시가에서 다음 날 시가까지의 수익률을 본다. 매매 규칙이 아니고 비용은 없다.", "",
         f"**판정: {c['verdict']}**", "",
         "| 구간 | 유효일 | Q5 − Q1 (하루 평균) | 95% 구간 | p (Holm) | 전일 수익률을 맞춘 차이 | 95% 구간 | p (Holm) |", "|---|---|---|---|---|---|---|---|"]
    pv = lambda x: "–" if x["p"] is None else f"{x['p']:.3f}" + (f" ({x['p_holm']:.3f})" if "p_holm" in x else "")
    for k in ("dev", "val"):
        s = c[k]
        if not s["days"]:
            L.append(f"| {'개발' if k == 'dev' else '검증'} | 0 | – | – | – | – | – | – |")
            continue
        a, b = s["d1"], s["d2"]
        L.append(f"| {'개발' if k == 'dev' else '검증'} | {s['days']:,} | {_pc(a['mean'])} | {_pc(a['ci_low'])} ~ {_pc(a['ci_high'])} | {pv(a)} | "
                 f"{_pc(b['mean'])} | {_pc(b['ci_low'])} ~ {_pc(b['ci_high'])} | {pv(b)} |")
    L += ["", "Holm은 검증 구간의 두 값에만 적용했다. 전일 수익률을 맞춘 차이는 전일 수익률로 나눈 세 묶음 각각에서 신호 상위 5분의 1과 나머지의 차이를 평균한 값이다.", "",
          "## 함께 보고 (판정 없음)", "",
          "| 구간 | Q1 (낮음) | Q2 | Q3 | Q4 | Q5 (높음) | 대상 전체 | Q5 − 전체 | Q5의 전일 수익률 | 하루 종목 수 | 시가가 없어 뺀 종목·날 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for k in ("dev", "val"):
        s = c[k]
        if s["days"]:
            L.append(f"| {'개발' if k == 'dev' else '검증'} | " + " | ".join(_pc(x) for x in s["fifths"]) + f" | {_pc(s['all'])} | {_pc(s['q5_minus_all'])} | "
                     f"{_pc(s['q5_prev'], 2)} | {s['names_per_day']:.1f} | {s['skipped_names']:,} |")
    L += ["", f"신호가 있는 종목이 {res['config']['min_names']}개 미만이거나 묶음에 시가가 없어 건너뛴 날: {res['skipped_days']:,}일.",
          "지금 상장된 종목만 있다. 입출금이 막힌 동안의 급등을 걸러내지 못했다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
