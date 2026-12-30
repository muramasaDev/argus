"""EXP-025: forward record of the EXP-023 listing short on perpetuals first listed in 2027 or later.

One cell (30-day hold, 1.5x stop), fixed in docs/research/EXPERIMENTS.md section 37 before any 2027 data existed.
Nothing but counts is computed or reported until 100 events have run their full 30 days.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from argus.data import binance
from argus.experiments import exp023

CONFIG = {**exp023.CONFIG, "id": "EXP-025", "listed_from": "2027-01-01", "horizon": 30, "min_events": 100}


def months_from(first: str, last: str) -> list[str]:
    (y, m), (y1, m1) = (int(first[:4]), int(first[5:7])), (int(last[:4]), int(last[5:7]))
    out = []
    while (y, m) <= (y1, m1):
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def is_forward(all_months: list[str], cfg: dict = CONFIG) -> bool:
    """A listing counts only when its first file on the site, 2026 names included, is from the registered start on."""
    return bool(all_months) and all_months[0] >= cfg["listed_from"][:7]


def status(first_day: str, last_hedge_day: str | None, cfg: dict = CONFIG) -> str:
    """'early' before the registered start, 'pending' while the 30 days are not all on disk, else 'ready'."""
    if first_day < cfg["listed_from"]:
        return "early"
    exit_day = (date.fromisoformat(first_day) + timedelta(days=cfg["horizon"] + 1)).isoformat()
    return "ready" if last_hedge_day and exit_day <= last_hedge_day else "pending"


def verdict(s: dict, cfg: dict = CONFIG) -> str:
    if s.get("events", 0) < cfg["min_events"]:
        return "데이터 부족"
    if s["mean"] <= 0:
        return "기각"
    return "모의투자 후보" if s["p"] is not None and s["p"] < 0.05 and s["mean_slip2"] > 0 else "근거 부족"


def ask_again(data: Path, symbol: str, months: list[str]) -> None:
    """Forget 'not on the site' marks. A forward month may simply not have been published yet when it was first asked for."""
    for month in months:
        for p in (binance.um_daily_path(data, symbol, month), binance.funding_path(data, symbol, month)):
            p.with_suffix(".missing").unlink(missing_ok=True)


def fetch(data: Path, today: str, log=print) -> dict:
    """File names of every symbol (2026 names included, to find the first month), then the 2027+ files of forward listings."""
    cfg = CONFIG
    manifest = Path(data) / "external" / "binance" / "um_daily" / "_listing_forward.json"
    known = {}
    last = (date.fromisoformat(today).replace(day=1) - timedelta(days=1)).isoformat()[:7]      # the last finished month
    for sym in binance.um_symbols():
        if exp023.eligible(sym, cfg):
            known[sym] = binance.um_months(sym, with_2026=True)
            if is_forward(known[sym], cfg):
                months = [m for m in known[sym] if m <= last]
                ask_again(data, sym, months)
                binance.fetch_um_daily(data, sym, months)
                binance.fetch_funding(data, [sym], months, pause_s=0.05, log=lambda *_: None)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(known), encoding="utf-8")
    if last >= cfg["listed_from"][:7]:
        span = months_from(cfg["listed_from"], last)
        ask_again(data, cfg["hedge"], span)
        binance.fetch_um_daily(data, cfg["hedge"], span)
        binance.fetch_funding(data, [cfg["hedge"]], span, pause_s=0.05, log=lambda *_: None)
    log(f"forward listings on the site: {sum(is_forward(v, cfg) for v in known.values())}", flush=True)
    return known


def run(data: Path, do_fetch: bool = False, today: str | None = None, log=print) -> dict:
    cfg = CONFIG
    today = today or datetime.now(UTC).date().isoformat()
    manifest = Path(data) / "external" / "binance" / "um_daily" / "_listing_forward.json"
    known = fetch(data, today, log) if do_fetch else (json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {})
    span = months_from(cfg["listed_from"], today)
    hedge, hedge_fund = binance.um_daily(data, cfg["hedge"], span), exp023.fund_by_day(data, cfg["hedge"], span)
    last_hedge = max(hedge) if hedge else None
    rows, counts = [], {"pending": 0, "dropped": 0}
    for sym, all_months in sorted(known.items()):
        if not is_forward(all_months, cfg):
            continue
        alt = binance.um_daily(data, sym, all_months)
        if not alt:
            counts["pending"] += 1
            continue
        first = min(alt)
        st = status(first, last_hedge, cfg)
        if st != "ready":
            counts["pending"] += st == "pending"
            continue
        res, _ = exp023.event(alt, hedge, exp023.fund_by_day(data, sym, all_months), hedge_fund, first, cfg["horizon"], cfg["stop"], cfg)
        if res is None:
            counts["dropped"] += 1
        else:
            rows.append({**res, "symbol": sym})
    out = {"config": {**cfg, "cost": exp023.cost(cfg)}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
           "events": len(rows), **counts, "last_data_day": last_hedge}
    if len(rows) >= cfg["min_events"]:             # no mean, no single result before the registered count
        out["summary"] = exp023.summarise(rows, cfg)
        out["worst_events"] = sorted(({"symbol": r["symbol"], "first_day": r["first_day"], "pnl": r["pnl"], "mae": r["mae"]} for r in rows), key=lambda r: r["pnl"])[:5]
    out["verdict"] = verdict(out.get("summary", {"events": len(rows)}), cfg)
    return out


def render(res: dict) -> str:
    c = res["config"]
    L = ["# EXP-025 선물 신규 상장 공매도의 전진 기록 (2027년 상장분)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 37절. 규칙: 둘째 날 공매도 + BTC 매수, 30일 보유, 1.5배 손절. 비용 {c['cost']:.2%}.",
         f"자료의 마지막 날: {res['last_data_day'] or '아직 없음'}. 판정: **{res['verdict']}**", "",
         "| 30일이 끝난 사건 | 판정에 필요한 건수 | 진행 중 | 버린 사건 |", "|---|---|---|---|",
         f"| {res['events']} | {c['min_events']} | {res['pending']} | {res['dropped']} |", ""]
    s = res.get("summary")
    if not s:
        return "\n".join(L + ["등록한 대로 100건이 되기 전에는 손익을 계산하지 않는다.", ""])
    pc = lambda x, d=2: "–" if x is None else f"{x * 100:+.{d}f}%"
    L += ["| 평균 | 95% 구간 | p | 중앙값 | 이익 비율 | 최악 1건 | 하위 5% 평균 | 미끄러짐 2배 | 손절 발동 |", "|---|---|---|---|---|---|---|---|---|",
          f"| {pc(s['mean'])} | {pc(s['ci_low'])} ~ {pc(s['ci_high'])} | {s['p']:.3f} | {pc(s['median'])} | {s['win']:.0%} | {pc(s['worst'], 0)} | {pc(s['worst_5pct_mean'], 0)} | {pc(s['mean_slip2'])} | {s['stopped']:.0%} |",
          "", "가장 나빴던 사건: " + ", ".join(f"{w['symbol']} {w['first_day']} {pc(w['pnl'], 0)}" for w in res["worst_events"]) + ".", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, fetch: bool = False) -> dict:
    res = run(data, do_fetch=fetch)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
