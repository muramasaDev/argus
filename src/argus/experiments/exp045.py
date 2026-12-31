"""EXP-045: the funding difference between two venues, hedged pair by pair.

For a contract listed under the same name on Binance and on Bybit, the book is long on one venue and short on the
other, so the price cancels and the difference between the two funding rates is what is left. Once a week it holds the
tenth of the pairs with the largest difference (Bybit minus Binance) short on Bybit and long on Binance, and the tenth
with the smallest the other way round. Rule and verdict were fixed in docs/research/EXPERIMENTS.md section 58 before
this was computed. It reads the files of EXP-030 and EXP-044 that are already on disk, and nothing from 2026.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.experiments import exp030 as base, exp041, exp044

CONFIG = {**{k: v for k, v in exp044.CONFIG.items() if not k.startswith("fetch_") and k != "latest_launch"},
          "id": "EXP-045", "former": "venue_spread", "trials": 44}
FIELDS = ("open", "close", "volume", "funding", "funding_midnight")


def binance_panel(data: Path, cfg: dict = CONFIG) -> dict:
    """The panel of EXP-030 with the part of each day's funding that was settled in the first five minutes after 00:00 UTC."""
    folder = base.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = sorted(d.name for d in folder.iterdir() if d.is_dir() and base.in_universe(d.name, cfg)) if folder.exists() else []
    bars = {s: b for s in symbols if (b := base.read_bars(data, s))}
    p = base.panel(bars, {s: base.read_funding(data, s) for s in bars}, cfg)
    idx = {d: i for i, d in enumerate(p["days"])}
    mid = np.zeros(p["close"].shape)
    for j, s in enumerate(p["symbols"]):
        fdir = base.binance.funding_path(data, s, "2020-01").parent
        months = sorted(q.name[-11:-4] for q in fdir.glob(f"{s}-fundingRate-*.zip")) if fdir.exists() else []
        for ts, rate in base.binance.funding(data, s, [m for m in months if base._wanted(m, "", base.CUTOFF)]):
            t = datetime.fromtimestamp(ts / 1000, timezone.utc)
            i = idx.get(t.strftime("%Y-%m-%d"))
            if i is not None and t.hour == 0 and t.minute < 5:
                mid[i, j] += rate
    return {**p, "funding_midnight": mid}


def stack(a: dict, b: dict) -> dict:
    """One panel of the contracts both venues list under the same name: column i is venue a, column n + i is venue b."""
    if a["days"] != b["days"]:
        raise ValueError("the two panels cover different days")
    names = sorted(set(a["symbols"]) & set(b["symbols"]))
    ia, ib = [a["symbols"].index(s) for s in names], [b["symbols"].index(s) for s in names]
    out = {k: np.hstack([a[k][:, ia], b[k][:, ib]]) for k in FIELDS}
    return {"days": a["days"], "symbols": names, "n": len(names), "first": np.concatenate([a["first"][ia], b["first"][ib]]), **out}


def spread(p: dict, t: int, names: np.ndarray, cfg: dict = CONFIG) -> np.ndarray:
    """The last seven days' funding on venue b minus venue a, for the pairs in `names`."""
    f = p["funding"][t - cfg["funding_days"] + 1:t + 1]
    return f[:, p["n"] + names].sum(axis=0) - f[:, names].sum(axis=0)


def pairs(p: dict, t: int, cfg: dict = CONFIG) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(eligible pairs, columns to hold long, columns to hold short) at the close of day t.

    A pair is eligible when each venue's column passes the test of EXP-041 by itself. The tenth with the largest
    difference is short on venue b and long on venue a; the tenth with the smallest is the other way round. A pair
    without an open or a close on the next day on either venue is not held.
    """
    n, none = p["n"], np.array([], dtype=int)
    cols = exp041.eligible(p, t, cfg)
    el = np.intersect1d(cols[cols < n], cols[cols >= n] - n)
    if len(el) < cfg["min_symbols"] or t + 1 >= len(p["days"]):
        return el, none, none
    order = el[np.argsort(spread(p, t, el, cfg), kind="stable")]
    k = len(el) // cfg["groups"]
    o, c = p["open"][t + 1], p["close"][t + 1]
    whole = lambda x: x[~np.isnan(o[x]) & ~np.isnan(c[x]) & ~np.isnan(o[n + x]) & ~np.isnan(c[n + x])]
    high, low = whole(order[-k:]), whole(order[:k])
    return el, np.concatenate([high, n + low]), np.concatenate([n + high, low])


exp041.FORMERS["venue_spread"] = pairs


def load(data: Path, cfg: dict = CONFIG) -> dict:
    return stack(binance_panel(data, cfg), exp044.load(data, cfg))


def run(data: Path, cfg: dict = CONFIG) -> dict:
    p = load(data, cfg)
    if p["days"] and max(p["days"]) >= base.CUTOFF:
        raise ValueError("2026 is the untouched final segment; it is not read")
    res = exp041.evaluate(p, cfg)
    book = exp041.simulate(p, cfg)
    s = base._slice(p["days"], cfg["segments"]["oos"])
    live = book["active"][s]
    r = book["net"][s][live]
    deflated = stats.deflated_sharpe(r, cfg["trials"], 1 / math.sqrt(len(r))) if len(r) > 3 else None
    return {"experiment": cfg["id"], "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"pairs": p["n"], "first_active_day": next((d for d, a in zip(p["days"], book["active"]) if a), None)}, **res,
            "active_only": base.measure(r),      # the verdict's series counts the idle days before the first book as zero; this one leaves them out
            "deflated": None if deflated is None else {**deflated, "sharpe_ann": deflated["sharpe"] * math.sqrt(365), "threshold_ann": deflated["threshold"] * math.sqrt(365)}}


def render(res: dict) -> str:
    cfg, d, a = res["config"], res.get("deflated"), res.get("active_only")
    L = [f"# EXP-045 두 거래소 사이의 펀딩비 차이 — {res['verdict']}", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 58절. 2026년은 읽지 않았다.",
         f"바이낸스와 바이비트에 같은 이름으로 있는 USDT 무기한 {res['data']['pairs']}쌍. 첫 포지션 {res['data']['first_active_day'] or '없음'}. "
         f"월요일 시가에 직전 {cfg['funding_days']}일 펀딩비 차이(바이비트 − 바이낸스) 상위 10분의 1은 바이비트 매도 + 바이낸스 매수, 하위 10분의 1은 반대. "
         f"다리마다 거래 금액의 {cfg['cost'] * 1e4:.0f}bp, 매주 동일가중, 월요일 00:00 정산은 재편성 전 포지션에 매김.", "",
         "| 구간 | 기간 | 포지션 있는 날 | 형성한 주 | 다리 수 중앙값 (한 방향) | 주간 교체율 | 연율 (비용·펀딩비 후) | 95% 구간 | p | Sharpe | 비용 두 배 | 가격 | 펀딩비 | 비용 | 다리 최대 비중 | 최대 낙폭 | 하루 최악 | 보유 Sharpe |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
         *[exp044._row(k, cfg, s) for k, s in res["segments"].items()], "",
         "다리 수는 매수 다리의 수다. 한 쌍은 매수 다리 하나와 매도 다리 하나이므로 쌍의 수와 같다. 보유 Sharpe는 편입된 쌍의 바이낸스 쪽을 동일가중으로 보유한 것이다.", ""]
    if a and a.get("ann") is not None:
        L += [f"표의 연율과 Sharpe는 구간의 모든 날로 계산해 첫 포지션 전의 빈 날을 0으로 센다. 포지션이 있던 {a['days']:,}일만 보면 연율 {exp044._pc(a['ann'])}, Sharpe {exp044._num(a['sharpe'])}.", ""]
    if d:
        L += [f"깎은 Sharpe(시도 {d['trials']}회): {d['deflated']:.3f} (통과선 0.95). 연 Sharpe {d['sharpe_ann']:.2f}, 우연한 최댓값 기대치 {d['threshold_ann']:.2f}, "
              f"포지션 있는 {d['periods']:,}일 기준.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
