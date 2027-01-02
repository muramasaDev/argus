"""EXP-017: spot returns on Upbit after extreme perpetual funding on Binance. A predictor study, not a strategy.

Registered in docs/research/EXPERIMENTS.md section 27 before the funding history was fetched.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import binance

CONFIG = {
    "id": "EXP-017",
    "pairs": {"KRW-BTC": "BTCUSDT", "KRW-ETH": "ETHUSDT"},
    "months": ["2020-01", "2025-12"],
    "segments": {"dev": ["2021-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "settlements": 9,
    "window_days": 365,
    "min_window": 300,
    "high_pct": 90,
    "low_pct": 10,
    "horizons": [3, 7],
    "block_days": 14,
    "bootstrap_n": 5000,
    "seed": 20261229,
    "min_flagged": 60,
    "alpha": 0.05,
}
SLOT_MS = 8 * 3600 * 1000
EPOCH = date(1970, 1, 1)
SIDE_KO = {"high": "높음 (상위 10%)", "low": "낮음 (하위 10%)"}


def months(first: str, last: str) -> list[str]:
    y, m = map(int, first.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def signal(rows: list[tuple[int, float]], days: list[date], n: int) -> np.ndarray:
    """F(d): mean of the n settlements up to and including the one at 00:00 UTC of day d; NaN if any is missing.

    Settlement times carry a few milliseconds of jitter, so each is snapped to its 8-hour slot.
    """
    by_slot = {round(ms / SLOT_MS): rate for ms, rate in rows}
    out = np.full(len(days), np.nan)
    for i, d in enumerate(days):
        last = (d - EPOCH).days * 3
        vals = [by_slot.get(last - k) for k in range(n)]
        if all(v is not None for v in vals):
            out[i] = float(np.mean(vals))
    return out


def flags(f: np.ndarray, cfg: dict = CONFIG) -> dict[str, np.ndarray]:
    """high / low: F(d) against the percentiles of F over the 365 days before d (d itself excluded)."""
    w = cfg["window_days"]
    hi, lo = np.zeros(len(f), bool), np.zeros(len(f), bool)
    for i in range(len(f)):
        if not np.isfinite(f[i]):
            continue
        past = f[max(0, i - w):i]
        past = past[np.isfinite(past)]
        if len(past) < cfg["min_window"]:
            continue
        a, b = np.percentile(past, [cfg["low_pct"], cfg["high_pct"]])
        hi[i], lo[i] = f[i] >= b, f[i] <= a
    return {"high": hi, "low": lo}


def forward(open_: np.ndarray, h: int) -> np.ndarray:
    out = np.full(len(open_), np.nan)
    out[:-h] = open_[h:] / open_[:-h] - 1
    return out


def diff_boot(ret: np.ndarray, flag: np.ndarray, day_index: np.ndarray, cfg: dict = CONFIG) -> dict:
    """Mean return on flagged days minus the mean on the other days, with whole 14-day blocks resampled together."""
    obs = float(ret[flag].mean() - ret[~flag].mean())
    block = day_index // cfg["block_days"]
    _, inv = np.unique(block, return_inverse=True)
    k = inv.max() + 1
    sf, nf = np.bincount(inv, weights=ret * flag, minlength=k), np.bincount(inv, weights=flag.astype(float), minlength=k)
    so, no = np.bincount(inv, weights=ret * ~flag, minlength=k), np.bincount(inv, weights=(~flag).astype(float), minlength=k)
    rng = np.random.default_rng(cfg["seed"])
    idx = rng.integers(0, k, size=(cfg["bootstrap_n"], k))
    with np.errstate(invalid="ignore", divide="ignore"):
        d = sf[idx].sum(axis=1) / nf[idx].sum(axis=1) - so[idx].sum(axis=1) / no[idx].sum(axis=1)
    d = d[np.isfinite(d)]
    lo, hi = np.percentile(d, [2.5, 97.5])
    return {"diff": obs, "ci_low": float(lo), "ci_high": float(hi), "p": float(((np.abs(d - obs) >= abs(obs) - 1e-18).sum() + 1) / (len(d) + 1))}      # +1: a resampled p is never exactly 0


def runs(flag: np.ndarray, day_index: np.ndarray) -> int:
    """Number of separate stretches of consecutive flagged days."""
    d = day_index[flag]
    return int(len(d) and 1 + (np.diff(d) > 1).sum())


def summarise(ret: np.ndarray, flag: np.ndarray, day_index: np.ndarray, cfg: dict = CONFIG) -> dict:
    ok = np.isfinite(ret)
    ret, flag, day_index = ret[ok], flag[ok], day_index[ok]
    n = int(flag.sum())
    out = {"days": int(len(ret)), "flagged": n, "runs": runs(flag, day_index)}
    if n == 0 or n == len(ret):
        return out
    out.update({"mean_flagged": float(ret[flag].mean()), "mean_other": float(ret[~flag].mean()),
                "p5_flagged": float(np.percentile(ret[flag], 5)), "p5_other": float(np.percentile(ret[~flag], 5)),
                **diff_boot(ret, flag, day_index, cfg)})
    return out


def verdict(val: dict, dev: dict, cfg: dict = CONFIG) -> str:
    if val["flagged"] < cfg["min_flagged"] or "diff" not in val:
        return "데이터 부족"
    same = "diff" in dev and dev["diff"] * val["diff"] > 0
    return "패턴 지지" if same and val.get("p_holm") is not None and val["p_holm"] < cfg["alpha"] else "근거 부족"


def load_daily(data: Path, market: str) -> tuple[list[date], np.ndarray]:
    """Days from the first to the last candle on one calendar grid; a missing day is NaN."""
    rows = json.loads((Path(data) / "raw" / "upbit" / "daily" / f"{market}.json").read_bytes())
    d0, d1 = date.fromisoformat(rows[0]["date"]), date.fromisoformat(rows[-1]["date"])
    days = [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
    open_ = np.full(len(days), np.nan)
    for r in rows:
        open_[(date.fromisoformat(r["date"]) - d0).days] = r["open"]
    return days, open_


def run(data: Path, fetch: bool = False, log=print) -> dict:
    cfg = CONFIG
    ms = months(*cfg["months"])
    if fetch:
        log(binance.fetch_funding(data, list(cfg["pairs"].values()), ms))
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    end_ms = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp() * 1000) - SLOT_MS // 2     # the last file ends with the 2026-01-01 00:00 settlement: not used
    res = {"config": cfg, "cells": [], "funding_rows": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market, sym in cfg["pairs"].items():
        rows = [r for r in binance.funding(data, sym, ms) if r[0] < end_ms]
        res["funding_rows"][sym] = len(rows)
        days, open_ = load_daily(data, market)
        f = signal(rows, days, cfg["settlements"])
        fl = flags(f, cfg)
        di = np.array([(d - EPOCH).days for d in days])
        for side in ("high", "low"):
            for h in cfg["horizons"]:
                ret = forward(open_, h)
                cell = {"market": market, "side": side, "horizon_days": h}
                for k, (a, z) in seg.items():
                    m = np.array([a <= d < z and d + timedelta(days=h) < seg["val"][1] for d in days]) & np.isfinite(f)
                    cell[k] = summarise(ret[m], fl[side][m], di[m], cfg)
                res["cells"].append(cell)
    vals = [c["val"] for c in res["cells"]]
    for v, adj in zip(vals, stats.holm([v.get("p", 1.0) for v in vals])):
        if "p" in v:
            v["p_holm"] = adj
    for c in res["cells"]:
        c["verdict"] = verdict(c["val"], c["dev"], cfg)
    return res


def _pc(x, d=2):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    L = ["# EXP-017 선물 펀딩비가 극단일 때 뒤따르는 현물 수익률", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 27절. 예측 연구이며 전략 실험이 아니다. 2026년은 쓰지 않았다.",
         "펀딩비 정산 건수: " + ", ".join(f"{k} {v:,}" for k, v in res["funding_rows"].items()) + ". 신호는 최근 9회 평균이고 기준은 직전 365일의 분포다.", "",
         "| 종목 | 펀딩비 | 보유 | 구간 | 날 수 | 표시된 날 (연속 구간) | 표시된 날 평균 | 나머지 평균 | 차이 | 95% 구간 | p (Holm) | 5% 분위: 표시 / 나머지 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k in ("dev", "val"):
            s = c[k]
            head = f"| {c['market'].replace('KRW-', '')} | {SIDE_KO[c['side']]} | {c['horizon_days']}일 | {'개발' if k == 'dev' else '검증'} | {s['days']:,} | {s['flagged']:,} ({s['runs']}) "
            if "diff" not in s:
                L.append(head + f"| – | – | – | – | – | – | {c['verdict'] if k == 'val' else ''} |")
                continue
            p = f"{s['p']:.3f}" + (f" ({s['p_holm']:.3f})" if "p_holm" in s else "")
            L.append(head + f"| {_pc(s['mean_flagged'])} | {_pc(s['mean_other'])} | {_pc(s['diff'])} | {_pc(s['ci_low'])} ~ {_pc(s['ci_high'])} | {p} | "
                     f"{_pc(s['p5_flagged'], 1)} / {_pc(s['p5_other'], 1)} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "차이는 표시된 날의 평균 수익률에서 같은 구간 나머지 날의 평균을 뺀 값이다. 보유 기간이 겹치므로 14일 블록으로 재표집했다.",
          "연속 구간 수가 서로 독립에 가까운 사건의 수다. 날 수가 많아도 연속 구간이 적으면 근거는 약하다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, fetch: bool = False) -> dict:
    res = run(data, fetch)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
