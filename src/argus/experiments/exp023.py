"""EXP-023: short a newly listed USD-M perpetual from its second day, hedged with a BTC long, funding included.

Registered in docs/research/EXPERIMENTS.md section 35 before any futures bar was fetched.
Daily bars only: the path inside a day, and so a forced liquidation before the stop, is not seen.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from argus.data import binance
from argus.experiments import exp017, exp021

CONFIG = {
    "id": "EXP-023",
    "listed": ["2020-06-01", "2025-10-31"],
    "val_from": "2024-01-01",
    "horizons": [7, 30],
    "stop": 1.5,                  # close when a day's high reaches this multiple of the entry price
    "stop_slip": 1.02,
    "hedge": "BTCUSDT",
    "excluded": ["BTCUSDT", "USDCUSDT", "BUSDUSDT", "TUSDUSDT", "FDUSDUSDT", "USDPUSDT"],
    "fee": 0.00055,               # taker, each of four fills
    "slip_alt": 0.0010,
    "slip_hedge": 0.0002,
    "min_val_events": 100,
    "bootstrap_n": 5000,
    "seed": 20261229,
}


def cost(cfg: dict = CONFIG, slip_mult: float = 1.0) -> float:
    return 4 * cfg["fee"] + slip_mult * 2 * (cfg["slip_alt"] + cfg["slip_hedge"])


def eligible(symbol: str, cfg: dict = CONFIG) -> bool:
    return symbol.endswith("USDT") and "_" not in symbol and symbol not in cfg["excluded"]


def _days(first: str, n: int) -> list[str]:
    d0 = date.fromisoformat(first)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(n)]


def event(alt: dict, hedge: dict, alt_fund: dict, hedge_fund: dict, first_day: str, horizon: int, stop: float | None,
          cfg: dict = CONFIG) -> tuple[dict | None, str]:
    """One listing. Bars are day -> (open, high, low, close); funding is day -> the sum of that day's settlements.

    Returns (result, "") or (None, why it was dropped). Nothing missing is filled in.
    """
    days = _days(first_day, horizon + 2)[1:]            # entry day .. exit day
    entry_day, hold, exit_day = days[0], days[:-1], days[-1]
    if any(d not in alt for d in days) or any(d not in hedge for d in days):
        return None, "bar missing"
    if any(d not in alt_fund for d in hold) or any(d not in hedge_fund for d in hold):
        return None, "funding missing"
    entry, h_entry = alt[entry_day][0], hedge[entry_day][0]
    if entry <= 0 or h_entry <= 0:
        return None, "bad price"
    exit_px, h_exit, held, stopped = alt[exit_day][0], hedge[exit_day][0], hold, False
    if stop is not None:
        for i, d in enumerate(hold):
            o, hi = alt[d][0], alt[d][1]
            if hi >= stop * entry:
                exit_px = o if (i > 0 and o >= stop * entry) else stop * entry * cfg["stop_slip"]
                h_exit, held, stopped = hedge[d][3], hold[: i + 1], True
                break
    r_alt, r_hedge = exit_px / entry - 1, h_exit / h_entry - 1
    funding = sum(alt_fund[d] for d in held) - sum(hedge_fund[d] for d in held)
    gross = -r_alt + r_hedge + funding
    return {"first_day": first_day, "pnl": gross - cost(cfg), "gross": gross, "funding": funding, "unhedged": -r_alt + sum(alt_fund[d] for d in held) - 2 * (cfg["fee"] + cfg["slip_alt"]),
            "mae": max(alt[d][1] for d in held) / entry - 1, "stopped": stopped, "days_held": len(held)}, ""


def boot(x: np.ndarray, month: np.ndarray, cfg: dict = CONFIG) -> dict:
    """Mean with all listings of one calendar month resampled together; one-sided p for mean > 0."""
    _, inv, cnt = np.unique(month, return_inverse=True, return_counts=True)
    k = len(cnt)
    if k < 2:
        return {"ci_low": None, "ci_high": None, "p": None, "months": k}
    sums = np.bincount(inv, weights=x)
    idx = np.random.default_rng(cfg["seed"]).integers(0, k, size=(cfg["bootstrap_n"], k))
    means = sums[idx].sum(axis=1) / cnt[idx].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"ci_low": float(lo), "ci_high": float(hi), "p": float(((means <= 0).sum() + 1) / (len(means) + 1)), "months": k}


def summarise(rows: list[dict], cfg: dict = CONFIG) -> dict:
    if not rows:
        return {"events": 0}
    x = np.array([r["pnl"] for r in rows])
    mae = np.array([r["mae"] for r in rows])
    tail = np.sort(x)[: max(1, len(x) // 20)]
    by_year = defaultdict(list)
    for r in rows:
        by_year[r["first_day"][:4]].append(r["pnl"])
    return {"events": len(x), "mean": float(x.mean()), "median": float(np.median(x)), "win": float((x > 0).mean()),
            "worst": float(x.min()), "worst_5pct_mean": float(tail.mean()), "mean_slip2": float(x.mean() - (cost(cfg, 2.0) - cost(cfg))),
            "funding_mean": float(np.mean([r["funding"] for r in rows])), "unhedged_mean": float(np.mean([r["unhedged"] for r in rows])),
            "stopped": float(np.mean([r["stopped"] for r in rows])),
            "mae": {"p50": float(np.percentile(mae, 50)), "p90": float(np.percentile(mae, 90)), "p99": float(np.percentile(mae, 99)), "max": float(mae.max())},
            "by_year": {y: [len(v), float(np.mean(v))] for y, v in sorted(by_year.items())},
            **boot(x, np.array([r["first_day"][:7] for r in rows]), cfg)}


def verdict(dev: dict, val: dict, p_holm: float | None, cfg: dict = CONFIG) -> str:
    if val.get("events", 0) < cfg["min_val_events"]:
        return "데이터 부족"
    if val["mean"] <= 0:
        return "기각"
    if p_holm is not None and p_holm < 0.05 and dev.get("events") and dev["mean"] > 0 and val["mean_slip2"] > 0:
        return "모의투자 후보"
    return "근거 부족"


def holm(ps: list[float | None]) -> list[float | None]:
    order = sorted((p, i) for i, p in enumerate(ps) if p is not None)
    out: list[float | None] = [None] * len(ps)
    worst = 0.0
    for rank, (p, i) in enumerate(order):
        worst = max(worst, min(1.0, p * (len(order) - rank)))
        out[i] = worst
    return out


def fund_by_day(root: Path, symbol: str, months: list[str]) -> dict[str, float]:
    days, x, _ = exp021.daily_sums(binance.funding(root, symbol, months))
    return dict(zip(days, (float(v) for v in x)))


def next_months(month: str, n: int) -> list[str]:
    y, m = int(month[:4]), int(month[5:])
    out = []
    for _ in range(n):
        if y != 2026:
            out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def fetch(data: Path, log=print) -> dict:
    """List the symbols, find each one's first month, and download its first three months of bars and funding."""
    cfg = CONFIG
    manifest = Path(data) / "external" / "binance" / "um_daily" / "_listing.json"
    known = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
    symbols = [s for s in binance.um_symbols() if eligible(s, cfg)]
    for i, sym in enumerate(symbols):
        if sym not in known:
            known[sym] = binance.um_months(sym)
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps(known), encoding="utf-8")
        if not known[sym]:
            continue
        months = next_months(known[sym][0], 3)
        binance.fetch_um_daily(data, sym, months)
        binance.fetch_funding(data, [sym], months, pause_s=0.05, log=lambda *_: None)
        if i % 50 == 0:
            log(f"{i}/{len(symbols)} {sym} first month {known[sym][0]}", flush=True)
    span = exp017.months(cfg["listed"][0][:7], "2025-12")
    binance.fetch_um_daily(data, cfg["hedge"], span)
    binance.fetch_funding(data, [cfg["hedge"]], span, pause_s=0.05, log=lambda *_: None)
    return known


def run(data: Path, do_fetch: bool = False, log=print) -> dict:
    cfg = CONFIG
    manifest = Path(data) / "external" / "binance" / "um_daily" / "_listing.json"
    known = fetch(data, log) if do_fetch else json.loads(manifest.read_text(encoding="utf-8"))
    span = exp017.months(cfg["listed"][0][:7], "2025-12")
    hedge, hedge_fund = binance.um_daily(data, cfg["hedge"], span), fund_by_day(data, cfg["hedge"], span)
    cells = {(h, s): {"dev": [], "val": []} for h in cfg["horizons"] for s in (None, cfg["stop"])}
    dropped, listings = defaultdict(int), 0
    for sym, all_months in sorted(known.items()):
        if not eligible(sym, cfg) or not all_months:
            continue
        months = next_months(all_months[0], 3)
        alt = binance.um_daily(data, sym, months)
        if not alt:
            dropped["no bars on disk"] += 1
            continue
        first = min(alt)
        if not cfg["listed"][0] <= first <= cfg["listed"][1]:
            continue
        listings += 1
        alt_fund = fund_by_day(data, sym, months)
        seg = "val" if first >= cfg["val_from"] else "dev"
        for (h, s), box in cells.items():
            res, why = event(alt, hedge, alt_fund, hedge_fund, first, h, s, cfg)
            if res is None:
                dropped[f"{h}d: {why}"] += 1
            else:
                box[seg].append({**res, "symbol": sym})
    out = []
    for (h, s), box in cells.items():
        out.append({"horizon": h, "stop": s, "dev": summarise(box["dev"], cfg), "val": summarise(box["val"], cfg),
                    "worst_events": sorted(({"symbol": r["symbol"], "first_day": r["first_day"], "pnl": r["pnl"], "mae": r["mae"]} for r in box["val"]),
                                           key=lambda r: r["pnl"])[:5]})
    for c, p in zip(out, holm([c["val"].get("p") for c in out])):
        c["p_holm"] = p
        c["verdict"] = verdict(c["dev"], c["val"], p, cfg)
    return {"config": {**cfg, "cost": cost(cfg), "cost_slip2": cost(cfg, 2.0)}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "symbols_listed_on_site": len(known), "listings_in_range": listings, "dropped": dict(dropped), "cells": out}


def _pc(x, d=2):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    c = res["config"]
    L = ["# EXP-023 선물 신규 상장 공매도 (BTC 헤지, 펀딩비 포함)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 35절. 바이낸스 USDⓈ-M 일봉과 펀딩비. 2026년은 쓰지 않았다.",
         f"사이트에 있는 종목 {res['symbols_listed_on_site']}개 가운데 첫 일봉이 {c['listed'][0]} ~ {c['listed'][1]}인 상장 {res['listings_in_range']}건. "
         f"왕복 비용 {c['cost']:.2%}(미끄러짐 2배 {c['cost_slip2']:.2%}). 손익은 공매도 명목 금액 대비다.", "",
         "| 보유 | 손절 | 구간 | 사건 | 평균 | 95% 구간 | p (Holm) | 중앙값 | 이익 비율 | 최악 1건 | 하위 5% 평균 | 미끄러짐 2배 | 펀딩비 몫 | 헤지 없음 | 손절 발동 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for cell in res["cells"]:
        for seg, name in (("dev", "개발"), ("val", "검증")):
            s = cell[seg]
            if not s.get("events"):
                L.append(f"| {cell['horizon']}일 | {'있음' if cell['stop'] else '없음'} | {name} | 0 | – | – | – | – | – | – | – | – | – | – | – | {cell['verdict'] if seg == 'val' else ''} |")
                continue
            p = "–" if s["p"] is None else f"{s['p']:.3f}" + (f" ({cell['p_holm']:.3f})" if seg == "val" and cell["p_holm"] is not None else "")
            L.append(f"| {cell['horizon']}일 | {'있음' if cell['stop'] else '없음'} | {name} | {s['events']} | {_pc(s['mean'])} | {_pc(s['ci_low'])} ~ {_pc(s['ci_high'])} | {p} | "
                     f"{_pc(s['median'])} | {s['win']:.0%} | {_pc(s['worst'], 0)} | {_pc(s['worst_5pct_mean'], 0)} | {_pc(s['mean_slip2'])} | {_pc(s['funding_mean'])} | "
                     f"{_pc(s['unhedged_mean'])} | {s['stopped']:.0%} | {cell['verdict'] if seg == 'val' else ''} |")
    L += ["", "## 보유 중 최대 역행 (고가 ÷ 진입가 − 1)", "", "| 보유 | 손절 | 구간 | 중앙값 | 상위 10% | 상위 1% | 최대 |", "|---|---|---|---|---|---|---|"]
    for cell in res["cells"]:
        for seg, name in (("dev", "개발"), ("val", "검증")):
            m = cell[seg].get("mae")
            if m:
                L.append(f"| {cell['horizon']}일 | {'있음' if cell['stop'] else '없음'} | {name} | {_pc(m['p50'], 0)} | {_pc(m['p90'], 0)} | {_pc(m['p99'], 0)} | {_pc(m['max'], 0)} |")
    L += ["", "## 상장 연도별 평균 (건수)", "", "| 보유 | 손절 | " + " | ".join(str(y) for y in range(2020, 2026)) + " |", "|---|---|" + "---|" * 6]
    for cell in res["cells"]:
        by = {**cell["dev"].get("by_year", {}), **cell["val"].get("by_year", {})}
        L.append(f"| {cell['horizon']}일 | {'있음' if cell['stop'] else '없음'} | " + " | ".join(f"{_pc(by[str(y)][1])} ({by[str(y)][0]})" if str(y) in by else "–" for y in range(2020, 2026)) + " |")
    L += ["", "## 검증 구간에서 가장 나빴던 사건", ""]
    for cell in res["cells"]:
        L.append(f"- {cell['horizon']}일, 손절 {'있음' if cell['stop'] else '없음'}: " + ", ".join(f"{w['symbol']} {w['first_day']} {_pc(w['pnl'], 0)} (역행 {_pc(w['mae'], 0)})" for w in cell["worst_events"]))
    L += ["", "버린 사건: " + (", ".join(f"{k} {v}건" for k, v in sorted(res["dropped"].items())) or "없음") + ".",
          "", "일봉이라 하루 안의 경로는 모른다. 손절 없는 칸의 손실에는 한도가 없다. 미끄러짐과 포지션 한도는 가정이며 확인하지 않았다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, fetch: bool = False) -> dict:
    res = run(data, do_fetch=fetch)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
