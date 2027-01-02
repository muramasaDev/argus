"""EXP-032: Bitcoin and Ethereum returns after the extreme states of the Crypto Fear and Greed Index.

A prediction study in the frame of EXP-017, not a strategy. The states, the one-day delay, the horizons, the
segments and the verdict were fixed in docs/research/EXPERIMENTS.md section 45 before the index was fetched.
Nothing from 2026 is kept or read.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import altme
from argus.experiments import exp017

EPOCH = date(1970, 1, 1)
CONFIG = {
    "id": "EXP-032",
    "markets": ["KRW-BTC", "KRW-ETH"],
    "states": {"fear": "Extreme Fear", "greed": "Extreme Greed"},
    "entry_delay_days": 1,
    "horizons": [7, 30],
    "block_per_horizon": 2,
    "segments": {"dev": ["2018-02-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "control_days": 30,
    "bootstrap_n": 5000,
    "seed": 20261231,
    "min_flagged": 60,
    "min_runs": 6,
    "alpha": 0.05,
}
STATE_KO = {"fear": "극단 공포", "greed": "극단 탐욕"}


def align(rows: list[dict], days: list[date]) -> tuple[np.ndarray, list[str | None]]:
    """Index value and label on the price calendar; NaN and None where the index has no row for the day."""
    by_day = {r["date"]: r for r in rows}
    value, label = np.full(len(days), np.nan), [None] * len(days)
    for i, d in enumerate(days):
        r = by_day.get(d.isoformat())
        if r:
            value[i], label[i] = r["value"], r["label"]
    return value, label


def delayed_forward(open_: np.ndarray, h: int, delay: int) -> np.ndarray:
    """Return from the open `delay` days after the signal day to the open h days later; NaN where a price is missing."""
    out = np.full(len(open_), np.nan)
    n = len(open_) - h - delay
    if n > 0:
        out[:n] = open_[delay + h:] / open_[delay:delay + n] - 1
    return out


def slopes(ret: np.ndarray, value: np.ndarray, past: np.ndarray) -> dict:
    """Return per one standard deviation of the index, alone and with the past return held fixed. Point estimates only."""
    ok = np.isfinite(ret) & np.isfinite(value) & np.isfinite(past)
    if ok.sum() < 30 or value[ok].std() == 0:
        return {"n": int(ok.sum())}
    y, z, c = ret[ok], (value[ok] - value[ok].mean()) / value[ok].std(), past[ok]
    alone = float(np.polyfit(z, y, 1)[0])
    beta = np.linalg.lstsq(np.column_stack([np.ones(len(z)), z, c]), y, rcond=None)[0]
    return {"n": int(ok.sum()), "per_sd": alone, "per_sd_controlled": float(beta[1]), "corr_with_past": float(np.corrcoef(value[ok], c)[0, 1])}


def verdict(val: dict, dev: dict, cfg: dict = CONFIG) -> str:
    if val["flagged"] < cfg["min_flagged"] or val["runs"] < cfg["min_runs"] or "diff" not in val:
        return "데이터 부족"
    same = "diff" in dev and dev["diff"] * val["diff"] > 0
    return "패턴 지지" if same and val.get("p_holm") is not None and val["p_holm"] < cfg["alpha"] else "근거 부족"


def evaluate(rows: list[dict], prices: dict[str, tuple[list[date], np.ndarray]], cfg: dict = CONFIG) -> dict:
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    delay = cfg["entry_delay_days"]
    cells, extra = [], []
    for market in cfg["markets"]:
        days, open_ = prices[market]
        value, label = align(rows, days)
        di = np.array([(d - EPOCH).days for d in days])
        past = np.full(len(days), np.nan)
        k = cfg["control_days"]
        past[k:] = open_[k:] / open_[:-k] - 1
        for h in cfg["horizons"]:
            ret = delayed_forward(open_, h, delay)
            boot = {"block_days": h * cfg["block_per_horizon"], "bootstrap_n": cfg["bootstrap_n"], "seed": cfg["seed"]}
            inside = {name: np.array([a <= d and d + timedelta(days=delay + h) < z for d in days]) & np.isfinite(value) for name, (a, z) in seg.items()}
            for state, text in cfg["states"].items():
                flag = np.array([x == text for x in label])
                cell = {"market": market, "state": state, "horizon_days": h}
                for name, m in inside.items():
                    cell[name] = exp017.summarise(ret[m], flag[m], di[m], boot)
                cells.append(cell)
            extra.append({"market": market, "horizon_days": h, **{name: slopes(ret[m], value[m], past[m]) for name, m in inside.items()}})
    vals = [c["val"] for c in cells]
    for v, adj in zip(vals, stats.holm([v.get("p", 1.0) for v in vals])):
        if "p" in v:
            v["p_holm"] = adj
    for c in cells:
        c["verdict"] = verdict(c["val"], c["dev"], cfg)
    return {"cells": cells, "slopes": extra}


def run(data: Path, fetch: bool = False, log=print) -> dict:
    if fetch:
        log(altme.fetch(data))
    rows = altme.load(data)
    cut = date.fromisoformat(altme.CUTOFF)
    prices = {}
    for market in CONFIG["markets"]:
        days, open_ = exp017.load_daily(data, market)
        keep = [i for i, d in enumerate(days) if d < cut]
        prices[market] = ([days[i] for i in keep], open_[keep])
    labels = sorted({r["label"] for r in rows})
    by_label = {x: [min(r["value"] for r in rows if r["label"] == x), max(r["value"] for r in rows if r["label"] == x)] for x in labels}
    return {"config": CONFIG, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "index": {"rows": len(rows), "first": rows[0]["date"], "last": rows[-1]["date"], "value_range_by_label": by_label},
            **evaluate(rows, prices)}


def _pc(x, d: int = 2) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    ix = res["index"]
    L = ["# EXP-032 공포·탐욕 지수의 극단 상태 뒤의 수익률", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 45절. 예측 연구이며 전략 실험이 아니다. 2026년은 쓰지 않았다.",
         f"지수 {ix['rows']:,}일({ix['first']}~{ix['last']}). 표지별 값 범위: " + ", ".join(f"{k} {a}~{b}" for k, (a, b) in ix["value_range_by_label"].items()) + ".",
         "신호일 다음 날 시가에 진입한 것으로 계산했다.", "",
         "| 종목 | 상태 | 보유 | 구간 | 날 수 | 표시된 날 (연속 구간) | 표시된 날 평균 | 나머지 평균 | 차이 | 95% 구간 | p (Holm) | 5% 분위: 표시 / 나머지 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k in ("dev", "val"):
            s = c[k]
            head = f"| {c['market'].replace('KRW-', '')} | {STATE_KO[c['state']]} | {c['horizon_days']}일 | {'개발' if k == 'dev' else '검증'} | {s['days']:,} | {s['flagged']:,} ({s['runs']}) "
            if "diff" not in s:
                L.append(head + f"| – | – | – | – | – | – | {c['verdict'] if k == 'val' else ''} |")
                continue
            p = f"{s['p']:.3f}" + (f" ({s['p_holm']:.3f})" if "p_holm" in s else "")
            L.append(head + f"| {_pc(s['mean_flagged'])} | {_pc(s['mean_other'])} | {_pc(s['diff'])} | {_pc(s['ci_low'])} ~ {_pc(s['ci_high'])} | {p} | "
                     f"{_pc(s['p5_flagged'], 1)} / {_pc(s['p5_other'], 1)} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "차이는 표시된 날의 평균 수익률에서 같은 구간 나머지 날의 평균을 뺀 값이다. 보유 기간이 겹치므로 보유 기간의 두 배 길이 블록으로 재표집했다.",
          "연속 구간 수가 서로 독립에 가까운 사건의 수다.", "",
          "## 지수 값과 수익률의 기울기 (판정 없음)", "",
          "| 종목 | 보유 | 구간 | 날 수 | 1 표준편차당 수익률 | 직전 30일 수익률 통제 뒤 | 지수와 직전 30일 수익률의 상관 |", "|---|---|---|---|---|---|---|"]
    for e in res["slopes"]:
        for k in ("dev", "val"):
            s = e[k]
            if "per_sd" not in s:
                L.append(f"| {e['market'].replace('KRW-', '')} | {e['horizon_days']}일 | {'개발' if k == 'dev' else '검증'} | {s['n']:,} | – | – | – |")
                continue
            L.append(f"| {e['market'].replace('KRW-', '')} | {e['horizon_days']}일 | {'개발' if k == 'dev' else '검증'} | {s['n']:,} | {_pc(s['per_sd'])} | {_pc(s['per_sd_controlled'])} | {s['corr_with_past']:+.2f} |")
    L += ["", "기울기는 점 추정이고 검정하지 않았다. 통제 뒤 기울기가 0에 가까워지면 지수가 최근 가격 추세를 다시 말한 것이다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, fetch: bool = False) -> dict:
    res = run(data, fetch)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
