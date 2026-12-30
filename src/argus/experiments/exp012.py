"""EXP-012: a ridge model, re-fitted after every day, decides which passive round-trip attempts to place.

Registered in docs/research/EXPERIMENTS.md section 22 before any result on this data was seen.
The model for day d is fitted on days before d only.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import tardis
from argus.experiments import exp004, exp008, exp010

UTC = timezone.utc
CONFIG = {
    "id": "EXP-012",
    "markets": exp010.CONFIG["markets"],
    "ridge": 1.0,
    "variants": {"expanding": 1.0, "decay_0.9": 0.9},   # weight multiplier applied to the past after each day
    "min_train_days": 5,
    "min_round_trips": 300,
    "alpha": 0.05,
}
FEATURES = ["imb", "flow", "log_flow_krw", "spread_bp", "ret_60s", "vol_60s", "hour_sin", "hour_cos"]
KST_MS = 9 * 3_600_000


def features(s: dict) -> tuple[np.ndarray, np.ndarray]:
    """(second timestamps, feature rows) from EXP-004's per-second samples. A row uses data up to its own second only.

    A 10-second window with no trade has zero flow. The 60-second inputs are NaN until 60 seconds of quotes exist.
    """
    t = s["t"]
    if len(t) == 0:
        return t, np.zeros((0, len(FEATURES)))
    mid = (s["bid"] + s["ask"]) / 2
    sec = (t // 1000).astype(np.int64)
    n = int(sec[-1] - sec[0]) + 1
    dense = np.full(n, np.nan)
    dense[sec - sec[0]] = np.log(mid)
    r1 = np.diff(dense, prepend=np.nan)                       # 1-second log return, NaN where either quote is absent
    ok = ~np.isnan(r1)
    c = np.cumsum(np.where(ok, 1.0, 0.0)); c1 = np.cumsum(np.where(ok, r1, 0.0)); c2 = np.cumsum(np.where(ok, r1 * r1, 0.0))
    def win(a):
        out = a.copy(); out[60:] = a[60:] - a[:-60]; return out
    k, s1, s2 = win(c), win(c1), win(c2)
    full = (k == 60) & (np.arange(n) >= 60)                   # every one of the last 60 seconds has a return
    var = np.where(full, np.maximum(s2 / 60 - (s1 / 60) ** 2, 0.0), np.nan)
    i = sec - sec[0]
    hour = ((t + KST_MS) % 86_400_000) / 3_600_000 * (2 * np.pi / 24)
    F = np.column_stack([
        s["imb"], np.where(np.isnan(s["flow"]), 0.0, s["flow"]), np.log1p(s["flow_krw"]),
        (s["ask"] - s["bid"]) / mid * 1e4, np.where(full[i], s1[i], np.nan), np.sqrt(var[i]), np.sin(hour), np.cos(hour)])
    return sec, F


class Ridge:
    """Ridge on standardised inputs from running weighted moments, so each day is added without keeping the rows."""

    def __init__(self, k: int, lam: float, keep: float):
        self.k, self.lam, self.keep = k, lam, keep
        self.n = 0.0; self.sx = np.zeros(k); self.sxx = np.zeros((k, k)); self.sxy = np.zeros(k); self.sy = 0.0
        self.days = 0
        self.mu = self.sd = self.beta = None; self.b0 = 0.0

    def add_day(self, X: np.ndarray, y: np.ndarray) -> None:
        for name in ("n", "sx", "sxx", "sxy", "sy"):
            setattr(self, name, getattr(self, name) * self.keep)
        self.n += len(y); self.sx += X.sum(axis=0); self.sxx += X.T @ X; self.sxy += X.T @ y; self.sy += float(y.sum())
        self.days += 1
        if self.n < 2:
            return
        mu = self.sx / self.n
        sd = np.sqrt(np.maximum(np.diag(self.sxx) / self.n - mu ** 2, 1e-18))
        zz = (self.sxx - self.n * np.outer(mu, mu)) / np.outer(sd, sd)
        zy = (self.sxy - mu * self.sy) / sd
        self.mu, self.sd, self.b0 = mu, sd, self.sy / self.n
        self.beta = np.linalg.solve(zz + self.lam * np.eye(self.k), zy)

    def predict(self, x: np.ndarray) -> float:
        return float(self.b0 + ((x - self.mu) / self.sd) @ self.beta)


def run(root: Path, log=print) -> dict:
    cfg = CONFIG
    days = [(d, "dev") for d in exp010.days("dev")] + [(d, "val") for d in exp010.days("val")]
    res = {"config": {**cfg, "features": FEATURES, "exp008": exp008.CONFIG}, "cells": [], "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        models = {v: Ridge(len(FEATURES), cfg["ridge"], keep) for v, keep in cfg["variants"].items()}
        acc = {v: {seg: {"attempts": 0, "entry_fills": 0, "aborted": 0, "trips": [], "offered": 0} for seg in ("dev", "val")} for v in models}
        base = {seg: [] for seg in ("dev", "val")}
        for day, seg in days:
            d = tardis.load_day(root, market, day)
            if d is None:
                continue
            sec, F = features(exp004.samples(d))
            row = {int(x): j for j, x in enumerate(sec)}
            def feat(ts):
                j = row.get(ts // 1000)
                return None if j is None or np.isnan(F[j]).any() else F[j]
            for v, m in models.items():
                if m.days < cfg["min_train_days"] or m.beta is None:
                    continue
                offered = [0]
                def accept(ts, m=m, offered=offered):
                    offered[0] += 1
                    x = feat(ts)
                    return x is not None and m.predict(x) > 0
                r = exp008.replay(d["events"], accept=accept)
                a = acc[v][seg]
                for k in ("attempts", "entry_fills", "aborted"):
                    a[k] += r[k]
                a["trips"] += r["trips"]; a["offered"] += offered[0]
            full = exp008.replay(d["events"])                    # the unfiltered day is what the model learns from
            base[seg] += [t["net"] for t in full["trips"]]
            net = {t["order_ts"]: t["net"] for t in full["trips"]}
            X, y = [], []
            for ts in full["orders"]:
                x = feat(ts)
                if x is not None:
                    X.append(x); y.append(net.get(ts, 0.0))
            if X:
                for m in models.values():
                    m.add_day(np.array(X), np.array(y))
            log(f"{market} {day}: learned from {len(X)} attempts")
        for v, m in models.items():
            cell = {"market": market, "variant": v, "coef": None if m.beta is None else dict(zip(FEATURES, map(float, m.beta)))}
            for seg in ("dev", "val"):
                a = acc[v][seg]
                s = exp008.summarise(a)
                s["placed_share"] = a["attempts"] / a["offered"] if a["offered"] else None
                s["unfiltered_mean"] = float(np.mean(base[seg])) if base[seg] else None
                cell[seg] = s
            res["cells"].append(cell)
    cs = [c["val"]["net"] for c in res["cells"] if c["val"]["net"]["p"] is not None]
    for c, adj in zip(cs, stats.holm([c["p"] for c in cs])):
        c["p_holm"] = adj
    for c in res["cells"]:
        v, n = c["val"], c["val"]["net"]
        if v["round_trips"] < cfg["min_round_trips"]:
            c["verdict"] = "데이터 부족"
        elif n["mean"] <= 0:
            c["verdict"] = "기각"
        elif n.get("p_holm") is not None and n["p_holm"] < cfg["alpha"]:
            c["verdict"] = "모의투자 후보"
        else:
            c["verdict"] = "근거 부족"
    return res


def _bp(x, d=1):
    return "–" if x is None else f"{x * 1e4:+.{d}f}bp"


def render(res: dict) -> str:
    name = {"expanding": "모든 과거 같은 무게", "decay_0.9": "최근 날에 더 큰 무게(0.9)"}
    L = ["# EXP-012 날마다 다시 배우는 모형으로 지정가 왕복 시도 거르기", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 22절. 데이터와 한계는 EXP-010과 같다(Tardis 무료일, 5단계 호가, 수집 방식 미대조).", "",
         "| 종목 | 변형 | 구간 | 건 시도 비율 | 왕복 | 평균 순수익 | 95% 구간 | p (Holm) | 거르지 않았을 때 평균 | 판정 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for seg in ("dev", "val"):
            s, n = c[seg], c[seg]["net"]
            p = "–" if n["p"] is None else f"{n['p']:.3f}" + (f" ({n['p_holm']:.3f})" if "p_holm" in n else "")
            L.append(f"| {c['market']} | {name[c['variant']]} | {'개발' if seg == 'dev' else '검증'} | "
                     f"{'–' if s['placed_share'] is None else format(s['placed_share'], '.1%')} | {s['round_trips']:,} | {_bp(n['mean'])} | "
                     f"{_bp(n['ci_low'])} ~ {_bp(n['ci_high'])} | {p} | {_bp(s['unfiltered_mean'])} | {c['verdict'] if seg == 'val' else ''} |")
    L += ["", "개발 구간의 첫 5일은 학습만 하고 걸지 않는다. '거르지 않았을 때 평균'은 같은 날들의 EXP-008 규칙 결과다(보조 수치, 판정에 쓰지 않음).", "",
          "## 마지막 날까지 배운 표준화 계수 (보조)", "", "| 종목 | 변형 | " + " | ".join(FEATURES) + " |", "|---|---|" + "---|" * len(FEATURES)]
    for c in res["cells"]:
        if c["coef"]:
            L.append(f"| {c['market']} | {name[c['variant']]} | " + " | ".join(f"{c['coef'][f] * 1e4:+.2f}" for f in FEATURES) + " |")
    L += ["", "계수 단위는 입력 1 표준편차당 예측 순수익(bp)이다.", ""]
    return "\n".join(L)


def main(root: Path, out_dir: Path) -> dict:
    res = run(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
