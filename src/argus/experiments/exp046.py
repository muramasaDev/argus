"""EXP-046: spot long against perpetual short, for the tenth of the contracts with the highest funding.

Buying the coin and selling its perpetual cancels the price and leaves the perpetual's funding. Once a week the book
holds the tenth of the pairs whose perpetual paid the most funding over the last seven days. Rule and verdict were
fixed in docs/research/EXPERIMENTS.md section 59 before this was computed. The perpetual side is the data of EXP-030;
the spot bars come from the same public archive, delisted pairs included. Nothing from 2026 is fetched or read.
"""
from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import binance
from argus.experiments import exp030 as base, exp041, exp044, exp045

CONFIG = {**exp045.CONFIG, "id": "EXP-046", "former": "top_funding", "trials": 45, "squeeze": 0.5}


def perps_on_disk(data: Path, cfg: dict = CONFIG) -> list[str]:
    folder = binance.um_daily_path(data, "X", "2020-01").parent.parent
    return sorted(d.name for d in folder.iterdir() if d.is_dir() and base.in_universe(d.name, cfg)) if folder.exists() else []


def fetch(data: Path, cfg: dict = CONFIG, workers: int = 4, log=print) -> dict:
    """Spot daily bars of every perpetual on disk that has a spot pair of the same name. A file already there is not asked again."""
    listed = set(binance.spot_symbols())
    names = [s for s in perps_on_disk(data, cfg) if s in listed]
    quiet = lambda *_: None   # noqa: E731

    def one(sym: str) -> int:
        return binance.fetch_daily(data, [sym], binance.spot_months(sym), pause_s=0.02, log=quiet)["downloaded"]

    got = 0
    with ThreadPoolExecutor(workers) as pool:
        for n, a in enumerate(pool.map(one, names), 1):
            got += a
            if n % 100 == 0:
                log(f"{n}/{len(names)} symbols")
    return {"symbols": len(names), "bar_files": got}


def spot_panel(data: Path, names: list[str], cfg: dict = CONFIG) -> dict:
    """Spot bars as a panel. Spot pays no funding, so both funding arrays are zero."""
    bars = {}
    for s in names:
        folder = binance.daily_path(data, s, "2020-01").parent
        if folder.exists() and (b := base.read_bars(data, s, folder=folder)):
            bars[s] = b
    p = base.panel(bars, {}, cfg)
    zero = np.zeros(p["close"].shape)
    return {**p, "funding": zero, "funding_midnight": zero.copy()}


def top_funding(p: dict, t: int, cfg: dict = CONFIG) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(eligible pairs, spot columns to hold long, perpetual columns to hold short) at the close of day t.

    A pair is eligible when its spot column and its perpetual column each pass the test of EXP-041. The tenth whose
    perpetual paid the most funding over the last seven days is held. A pair without an open or a close on the next
    day on either side is not held.
    """
    n, none = p["n"], np.array([], dtype=int)
    cols = exp041.eligible(p, t, cfg)
    el = np.intersect1d(cols[cols < n], cols[cols >= n] - n)
    if len(el) < cfg["min_symbols"] or t + 1 >= len(p["days"]):
        return el, none, none
    paid = p["funding"][t - cfg["funding_days"] + 1:t + 1, n + el].sum(axis=0)
    high = el[np.argsort(paid, kind="stable")][-(len(el) // cfg["groups"]):]
    o, c = p["open"][t + 1], p["close"][t + 1]
    high = high[~np.isnan(o[high]) & ~np.isnan(c[high]) & ~np.isnan(o[n + high]) & ~np.isnan(c[n + high])]
    return el, high, n + high


exp041.FORMERS["top_funding"] = top_funding


def squeezes(p: dict, cfg: dict = CONFIG) -> list[dict]:
    """Days on which a perpetual the book was short closed more than `squeeze` above the day before.

    The book assumes the hedge survives such a day. At one times margin a short of that size is close to liquidation,
    so these are the days on which the assumption carries the result.
    """
    out, held = [], np.array([], dtype=int)
    for d in range(1, len(p["days"])):
        if exp041.is_monday(p["days"][d]):
            held = exp041.FORMERS[cfg["former"]](p, d - 1, cfg)[2]
        for j in held:
            a, b = p["close"][d - 1, j], p["close"][d, j]
            if not np.isnan(a) and not np.isnan(b) and b / a - 1 > cfg["squeeze"]:
                out.append({"day": p["days"][d], "symbol": p["symbols"][j - p["n"]], "move": float(b / a - 1)})
    return out


def load(data: Path, cfg: dict = CONFIG) -> dict:
    perp = exp045.binance_panel(data, cfg)
    return exp045.stack(spot_panel(data, perp["symbols"], cfg), perp)


def run(data: Path, cfg: dict = CONFIG) -> dict:
    p = load(data, cfg)
    if p["days"] and max(p["days"]) >= base.CUTOFF:
        raise ValueError("2026 is the untouched final segment; it is not read")
    res = exp041.evaluate(p, cfg)
    book = exp041.simulate(p, cfg)
    s = base._slice(p["days"], cfg["segments"]["oos"])
    r = book["net"][s][book["active"][s]]
    deflated = stats.deflated_sharpe(r, cfg["trials"], 1 / math.sqrt(len(r))) if len(r) > 3 else None
    return {"experiment": cfg["id"], "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"pairs": p["n"], "first_active_day": next((d for d, a in zip(p["days"], book["active"]) if a), None)}, **res,
            "active_only": base.measure(r),      # the verdict's series counts the idle days before the first book as zero; this one leaves them out
            "deflated": None if deflated is None else {**deflated, "sharpe_ann": deflated["sharpe"] * math.sqrt(365), "threshold_ann": deflated["threshold"] * math.sqrt(365)},
            "squeezes": squeezes(p, cfg)}


def render(res: dict) -> str:
    cfg, d, a, q = res["config"], res.get("deflated"), res.get("active_only"), res.get("squeezes") or []
    L = [f"# EXP-046 현물 매수 + 무기한 매도 — {res['verdict']}", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 59절. 2026년은 받지도 읽지도 않았다.",
         f"바이낸스에 같은 이름의 현물과 USDT 무기한이 있는 {res['data']['pairs']}쌍(닫힌 종목 포함). 첫 포지션 {res['data']['first_active_day'] or '없음'}. "
         f"월요일 시가에 무기한의 직전 {cfg['funding_days']}일 펀딩비 합 상위 10분의 1을 현물 매수 + 무기한 매도. "
         f"다리마다 거래 금액의 {cfg['cost'] * 1e4:.0f}bp, 매주 동일가중, 월요일 00:00 정산은 재편성 전 포지션에 매김.", "",
         "| 구간 | 기간 | 포지션 있는 날 | 형성한 주 | 쌍 수 중앙값 | 주간 교체율 | 연율 (비용·펀딩비 후) | 95% 구간 | p | Sharpe | 비용 두 배 | 가격 | 펀딩비 | 비용 | 다리 최대 비중 | 최대 낙폭 | 하루 최악 | 보유 Sharpe |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
         *[exp044._row(k, cfg, s) for k, s in res["segments"].items()], "",
         "보유 Sharpe는 편입된 쌍의 현물을 동일가중으로 보유한 것이다.", ""]
    if a and a.get("ann") is not None:
        L += [f"표의 연율과 Sharpe는 구간의 모든 날로 계산해 첫 포지션 전의 빈 날을 0으로 센다. 포지션이 있던 {a['days']:,}일만 보면 연율 {exp044._pc(a['ann'])}, Sharpe {exp044._num(a['sharpe'])}.", ""]
    if d:
        L += [f"깎은 Sharpe(시도 {d['trials']}회): {d['deflated']:.3f} (통과선 0.95). 연 Sharpe {d['sharpe_ann']:.2f}, 우연한 최댓값 기대치 {d['threshold_ann']:.2f}, "
              f"포지션 있는 {d['periods']:,}일 기준.", ""]
    worst = ", ".join(f"{x['symbol']} {x['day']} {exp044._pc(x['move'], 0)}" for x in sorted(q, key=lambda x: -x["move"])[:5])
    L += [f"매도하던 무기한이 하루에 {cfg['squeeze'] * 100:.0f}% 넘게 오른 날: {len(q)}번" + (f" ({worst})." if q else "."),
          "이 계산은 그런 날에도 헤지가 유지된다고 본다. 증거금 1배의 매도는 그만한 상승에서 청산에 가깝다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
