"""EXP-019: Upbit returns after an extreme kimchi premium. A predictor study, not a strategy.

Registered in docs/research/EXPERIMENTS.md section 29 before the premium was computed.
Premium = Upbit open / (Binance open x won-per-dollar) - 1, with the last exchange rate dated before the day.
The flags, the bootstrap and the verdict are the ones of EXP-017.
"""
from __future__ import annotations

import json
from bisect import bisect_left
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import binance, fred
from argus.experiments import exp017

CONFIG = {
    "id": "EXP-019",
    "pairs": {"KRW-BTC": "BTCUSDT", "KRW-ETH": "ETHUSDT"},
    "months": ["2017-09", "2025-12"],
    "fx_series": "DEXKOUS",
    "fx_range": ["2017-08-01", "2025-12-31"],
    "fx_max_age_days": 10,
    "segments": {"dev": ["2019-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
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
EPOCH = date(1970, 1, 1)
SIDE_KO = {"high": "높음 (상위 10%)", "low": "낮음 (하위 10%)"}


def fx_before(rows: list[tuple[str, float]], days: list[date], max_age: int) -> np.ndarray:
    """For each day, the last rate dated strictly before it; NaN if that rate is older than max_age days."""
    dates = [date.fromisoformat(d) for d, _ in rows]
    out = np.full(len(days), np.nan)
    for i, d in enumerate(days):
        k = bisect_left(dates, d) - 1          # the last entry with a date before d
        if k >= 0 and (d - dates[k]).days <= max_age:
            out[i] = rows[k][1]
    return out


def premium(upbit_open: np.ndarray, binance_open: np.ndarray, fx: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return upbit_open / (binance_open * fx) - 1


def run(data: Path, fetch: bool = False, log=print) -> dict:
    cfg = CONFIG
    ms = exp017.months(*cfg["months"])
    if fetch:
        log(binance.fetch_daily(data, list(cfg["pairs"].values()), ms))
        fred.fetch(data, cfg["fx_series"], *cfg["fx_range"])
    rates = fred.series(data, cfg["fx_series"])
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    res = {"config": cfg, "cells": [], "excess_cells": [], "premium": {}, "fx_rows": len(rates),
           "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market, sym in cfg["pairs"].items():
        days, open_ = exp017.load_daily(data, market)
        abroad = binance.daily_opens(data, sym, ms)
        b = np.array([abroad.get(d.isoformat(), np.nan) for d in days])
        fx = fx_before(rates, days, cfg["fx_max_age_days"])
        p = premium(open_, b, fx)
        fl = exp017.flags(p, cfg)
        di = np.array([(d - EPOCH).days for d in days])
        res["premium"][market] = {}
        for k, (a, z) in seg.items():
            v = p[np.array([a <= d < z for d in days]) & np.isfinite(p)]
            res["premium"][market][k] = {"days": int(len(v)), "median": float(np.median(v)), "min": float(v.min()), "max": float(v.max())} if len(v) else {"days": 0}
        for side in ("high", "low"):
            for h in cfg["horizons"]:
                ret = exp017.forward(open_, h)
                usd_krw = exp017.forward(b * fx, h)             # the same days abroad, in won at the known rates
                cell = {"market": market, "side": side, "horizon_days": h}
                extra = {"market": market, "side": side, "horizon_days": h}
                for k, (a, z) in seg.items():
                    m = np.array([a <= d < z and d + timedelta(days=h) < seg["val"][1] for d in days]) & np.isfinite(p)
                    cell[k] = exp017.summarise(ret[m], fl[side][m], di[m], cfg)
                    extra[k] = exp017.summarise((ret - usd_krw)[m], fl[side][m], di[m], cfg)
                res["cells"].append(cell)
                res["excess_cells"].append(extra)
    vals = [c["val"] for c in res["cells"]]
    for v, adj in zip(vals, stats.holm([v.get("p", 1.0) for v in vals])):
        if "p" in v:
            v["p_holm"] = adj
    for c in res["cells"]:
        c["verdict"] = exp017.verdict(c["val"], c["dev"], cfg)
    return res


def _pc(x, d=2):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def _table(cells: list[dict], with_verdict: bool) -> list[str]:
    L = ["| 종목 | 프리미엄 | 보유 | 구간 | 표시된 날 (연속 구간) | 표시된 날 평균 | 나머지 평균 | 차이 | 95% 구간 | p" + (" (Holm) | 5% 분위 (표시 / 나머지) | 판정 |" if with_verdict else " |"),
         "|---|---|---|---|---|---|---|---|---|---|" + ("---|---|" if with_verdict else "")]
    for c in cells:
        for k in ("dev", "val"):
            s = c[k]
            head = f"| {c['market']} | {SIDE_KO[c['side']]} | {c['horizon_days']}일 | {'개발' if k == 'dev' else '검증'} | {s['flagged']:,} ({s['runs']}) "
            if "diff" not in s:
                L.append(head + "| – | – | – | – | –" + (f" | – | {c['verdict'] if k == 'val' else ''} |" if with_verdict else " |"))
                continue
            p = f"{s['p']:.3f}" + (f" ({s['p_holm']:.3f})" if "p_holm" in s else "")
            row = head + f"| {_pc(s['mean_flagged'])} | {_pc(s['mean_other'])} | {_pc(s['diff'])} | {_pc(s['ci_low'])} ~ {_pc(s['ci_high'])} | {p}"
            L.append(row + (f" | {_pc(s['p5_flagged'], 1)} / {_pc(s['p5_other'], 1)} | {c['verdict'] if k == 'val' else ''} |" if with_verdict else " |"))
    return L


def render(res: dict) -> str:
    L = ["# EXP-019 김치 프리미엄 극단 뒤의 업비트 수익률", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 29절. 예측 연구이며 전략 실험이 아니다. 환율 {res['fx_rows']:,}행. 2026년은 쓰지 않았다.", "",
         "## 프리미엄의 분포", "", "| 종목 | 구간 | 날 수 | 중앙값 | 최소 | 최대 |", "|---|---|---|---|---|---|"]
    for market, segs in res["premium"].items():
        for k, s in segs.items():
            if s["days"]:
                L.append(f"| {market} | {'개발' if k == 'dev' else '검증'} | {s['days']:,} | {_pc(s['median'])} | {_pc(s['min'])} | {_pc(s['max'])} |")
    L += ["", "## 원화 수익률 (판정 대상)", "", *_table(res["cells"], True), "",
          "## 해외 수익률을 뺀 초과 수익률 = 프리미엄의 변화 (판정 없음)", "", *_table(res["excess_cells"], False), "",
          "표시는 그날 시가의 프리미엄을 그 전 365일의 분위와 비교한 것이다. 환율은 그날보다 앞선 날짜의 값만 썼다. USDT를 1달러로 보았다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, fetch: bool = False) -> dict:
    res = run(data, fetch)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
