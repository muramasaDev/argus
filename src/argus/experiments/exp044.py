"""EXP-044: the equal-weight weekly funding-carry rule of EXP-042, on Bybit history.

The paper books of EXP-040 and EXP-043 run on Bybit while the rule was tested on Binance. This runs the same book on
Bybit's own daily bars and funding, delisted contracts included, and charges the 00:00 settlement of a rebalancing
Monday to what was held before the rebalance. Fixed in docs/research/EXPERIMENTS.md section 57 before any data was
fetched. Nothing from 2026 is fetched or read.
"""
from __future__ import annotations

import csv
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import bybit
from argus.experiments import exp030 as base, exp041, exp042

CONFIG = {**exp042.CONFIG, "id": "EXP-044", "midnight_to_holder": True,
          "fetch_first": "2020-01-01", "fetch_last": bybit.PERP_LAST, "latest_launch": "2025-07-05", "trials": 43}
SEGMENT_KO = exp041.SEGMENT_KO
_pc, _num = exp041._pc, exp041._num


def universe(cfg: dict = CONFIG) -> list[str]:
    """The contracts worth fetching: in the universe of section 30 and launched early enough to reach 180 listed days."""
    latest = bybit._ms(cfg["latest_launch"])
    return sorted({i["symbol"] for i in bybit.perpetuals() if base.in_universe(i["symbol"], cfg) and i["launch"] <= latest})


def fetch(data: Path, cfg: dict = CONFIG, pause: float = 0.05, log=print) -> dict:
    """Daily bars and funding of every contract in the universe, one file each. A contract already on disk is not asked again."""
    names = universe(cfg)
    (data / "raw" / "bybit" / "perp").mkdir(parents=True, exist_ok=True)
    (data / "raw" / "bybit" / "perp" / "symbols.json").write_text(json.dumps(names), encoding="utf-8")
    done = failed = 0
    for n, s in enumerate(names, 1):
        dp, fp = bybit.perp_path(data, "daily", s), bybit.perp_path(data, "funding", s)
        if dp.exists() and fp.exists():
            continue
        try:
            bars = bybit.daily_bars(s, cfg["fetch_first"], cfg["fetch_last"])
            time.sleep(pause)
            rates = bybit.funding_history(s, cfg["fetch_first"], cfg["fetch_last"])
            time.sleep(pause)
        except Exception as e:      # left without files, so that the next call asks again
            failed += 1
            log(f"{s}: {type(e).__name__}")
            continue
        for path, head, rows in ((dp, ("day", "open", "close", "turnover"), [(d, *bars[d]) for d in sorted(bars)]), (fp, ("ts", "rate"), rates)):
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(head)
                w.writerows(rows)
        done += 1
        if n % 50 == 0:
            log(f"{n}/{len(names)}")
    return {"symbols": len(names), "fetched": done, "failed": failed}


def read_symbol(data: Path, symbol: str) -> tuple[dict, list]:
    """(day -> (open, close, turnover), [(settlement time, rate)]) from disk. A row from 2026 is refused, not skipped."""
    bars, rates = {}, []
    dp, fp = bybit.perp_path(data, "daily", symbol), bybit.perp_path(data, "funding", symbol)
    if not dp.exists() or not fp.exists():
        return bars, rates
    with open(dp, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["day"] >= "2026":
                raise ValueError("2026 is the untouched final segment; it is not read")
            bars[r["day"]] = (float(r["open"]), float(r["close"]), float(r["turnover"]))
    limit = bybit._ms("2026-01-01")
    with open(fp, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if int(r["ts"]) >= limit:
                raise ValueError("2026 is the untouched final segment; it is not read")
            rates.append((int(r["ts"]), float(r["rate"])))
    return bars, rates


def panel(series: dict[str, tuple[dict, list]], cfg: dict = CONFIG) -> dict:
    """Arrays of shape (days, symbols). A day without a bar is NaN; funding is NaN on a day without a settlement.

    `funding_midnight` is the part of a day's funding settled in the first five minutes after 00:00 UTC.
    """
    days = base._days(cfg["first_day"], cfg["last_day"])
    idx = {d: i for i, d in enumerate(days)}
    symbols = sorted(s for s, (bars, _) in series.items() if bars)
    o, c, v, f = (np.full((len(days), len(symbols)), np.nan) for _ in range(4))
    mid = np.zeros((len(days), len(symbols)))
    first = np.full(len(symbols), len(days))
    for j, s in enumerate(symbols):
        bars, rates = series[s]
        for d, (op, cl, tv) in bars.items():
            if d in idx and op > 0 and cl > 0:
                o[idx[d], j], c[idx[d], j], v[idx[d], j] = op, cl, tv
                first[j] = min(first[j], idx[d])
        for ts, rate in rates:
            t = datetime.fromtimestamp(ts / 1000, timezone.utc)
            i = idx.get(t.strftime("%Y-%m-%d"))
            if i is None:
                continue
            f[i, j] = rate if np.isnan(f[i, j]) else f[i, j] + rate
            if t.hour == 0 and t.minute < 5:
                mid[i, j] += rate
    return {"days": days, "symbols": symbols, "open": o, "close": c, "volume": v, "funding": f, "funding_midnight": mid, "first": first}


def load(data: Path, cfg: dict = CONFIG) -> dict:
    folder = bybit.perp_path(data, "daily", "X").parent
    names = sorted(p.stem for p in folder.glob("*.csv") if base.in_universe(p.stem, cfg)) if folder.exists() else []
    return panel({s: read_symbol(data, s) for s in names}, cfg)


def binance_net(data: Path) -> tuple[list[str], np.ndarray, np.ndarray]:
    """(days, daily net, active) of EXP-042 on its own Binance panel, for the correlation only."""
    cfg = exp042.CONFIG
    folder = base.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = sorted(d.name for d in folder.iterdir() if d.is_dir() and base.in_universe(d.name, cfg)) if folder.exists() else []
    bars = {s: b for s in symbols if (b := base.read_bars(data, s))}
    p = base.panel(bars, {s: base.read_funding(data, s) for s in bars}, cfg)
    run = exp041.simulate(p, cfg)
    return p["days"], run["net"], run["active"]


def run(data: Path, cfg: dict = CONFIG) -> dict:
    p = load(data, cfg)
    res = exp041.evaluate(p, cfg)
    kept = exp041.evaluate(p, {k: v for k, v in cfg.items() if k != "equal_weight"})      # reported, not judged
    main_run = exp041.simulate(p, cfg)
    s = base._slice(p["days"], cfg["segments"]["oos"])
    live = main_run["active"][s]
    first_active = next((d for d, a in zip(p["days"], main_run["active"]) if a), None)
    r = main_run["net"][s][live]
    deflated = stats.deflated_sharpe(r, cfg["trials"], 1 / math.sqrt(len(r))) if len(r) > 3 else None
    corr = None
    try:
        bdays, bnet, bact = binance_net(data)
        if bdays == p["days"]:
            both = main_run["active"] & bact
            both[:s.start], both[s.stop:] = False, False
            if both.sum() > 30:
                corr = {"days": int(both.sum()), "corr": float(np.corrcoef(main_run["net"][both], bnet[both])[0, 1]),
                        "binance_ann": float(bnet[both].mean() * 365), "bybit_ann": float(main_run["net"][both].mean() * 365)}
    except Exception:      # the Binance files are not on this machine: the correlation is left out
        corr = None
    return {"experiment": cfg["id"], "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"symbols": len(p["symbols"]), "first_active_day": first_active}, **res, "kept": kept["segments"],
            "active_only": base.measure(r),      # the verdict's series counts the idle days before the first book as zero; this one leaves them out
            "deflated": None if deflated is None else {**deflated, "sharpe_ann": deflated["sharpe"] * math.sqrt(365), "threshold_ann": deflated["threshold"] * math.sqrt(365)},
            "binance": corr}


def _row(name: str, cfg: dict, s: dict) -> str:
    n = s["net"]
    ci = f"{_pc(n.get('ci_low'))} ~ {_pc(n.get('ci_high'))}" if "ci_low" in n else "–"
    return (f"| {SEGMENT_KO[name]} | {cfg['segments'][name][0]}~{cfg['segments'][name][1]} | {s['active_days']:,} | {s['weeks']} | {s['k_median']} | "
            f"{'–' if s['turnover'] is None else format(s['turnover'] * 100, '.0f') + '%'} | {_pc(n['ann'])} | {ci} | {_num(n.get('p'), 3)} | {_num(n['sharpe'])} | "
            f"{_pc(s['net_2x_cost']['ann'])} | {_pc(s['price_ann'])} | {_pc(s['funding_ann'])} | {_pc(-s['cost_ann'] if s['cost_ann'] is not None else None)} | "
            f"{'–' if s['top_weight_max'] is None else format(s['top_weight_max'] * 100, '.1f') + '%'} | "
            f"{_pc(-n['max_drawdown'] if n['max_drawdown'] is not None else None)} | {_pc(n['worst_day'])} | {_num(s['bench']['sharpe'])} |")


def render(res: dict) -> str:
    cfg = res["config"]
    head = ["| 구간 | 기간 | 포지션 있는 날 | 형성한 주 | 한쪽 종목 수 중앙값 | 주간 교체율 | 연율 (비용·펀딩비 후) | 95% 구간 | p | Sharpe | 비용 두 배 | 가격 | 펀딩비 | 비용 | 포지션 최대 비중 | 최대 낙폭 | 하루 최악 | 보유 Sharpe |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    L = [f"# EXP-044 주 1회 펀딩비 캐리(동일가중), 바이비트 자료 — {res['verdict']}", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 57절. 2026년은 받지도 읽지도 않았다.",
         f"바이비트 USDT 무기한 {res['data']['symbols']}종목(닫힌 종목 포함). 첫 포지션 {res['data']['first_active_day'] or '없음'}. "
         f"거래 금액의 {cfg['cost'] * 1e4:.0f}bp, 펀딩비 반영, 월요일 00:00 정산은 재편성 전 포지션에 매김.", "",
         "## 판정 대상: 매주 동일가중", "", *head, *[_row(k, cfg, s) for k, s in res["segments"].items()], "",
         "## 함께 보고: 남는 종목 유지 (판정 없음)", "", *head, *[_row(k, cfg, s) for k, s in res["kept"].items()], ""]
    d, b, a = res.get("deflated"), res.get("binance"), res.get("active_only")
    if a and a.get("ann") is not None:
        L += [f"표의 연율과 Sharpe는 구간의 모든 날로 계산해 첫 포지션 전의 빈 날을 0으로 센다. 포지션이 있던 {a['days']:,}일만 보면 연율 {_pc(a['ann'])}, Sharpe {_num(a['sharpe'])}.", ""]
    if d:
        L += [f"깎은 Sharpe(시도 {d['trials']}회): {d['deflated']:.3f} (통과선 0.95). 연 Sharpe {d['sharpe_ann']:.2f}, 우연한 최댓값 기대치 {d['threshold_ann']:.2f}, "
              f"포지션 있는 {d['periods']:,}일 기준.", ""]
    if b:
        L += [f"바이낸스 EXP-042와 둘 다 포지션이 있던 {b['days']:,}일의 일 수익률 상관계수 {b['corr']:.2f}. 그 기간 연율은 바이비트 {_pc(b['bybit_ann'])}, 바이낸스 {_pc(b['binance_ann'])}.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
