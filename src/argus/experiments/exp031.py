"""EXP-031: does the top traders' long-short ratio rank the next day's returns across USDT perpetuals?

A forward test on 2027 data, registered in docs/research/EXPERIMENTS.md section 44 before any of that data existed.
It runs once, when 500 test days exist. Before that only the number of days is reported: no correlation, no return.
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
from argus.experiments import exp030

START = "2027-01-01"
CONFIG = {
    "id": "EXP-031",
    "start": START, "first_test_day": "2027-01-31",
    "column": "sum_toptrader_long_short_ratio", "signal_before": "23:55:00",
    "universe_days": 30, "universe_size": 150, "min_symbols": 20, "test_days": 500,
    "tail": 0.10, "cost": 0.0004, "alpha": 0.05,
    "excluded_bases": exp030.CONFIG["excluded_bases"],
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261231},
}


def signal_of(rows: list[tuple[str, float]], day: str, cfg: dict = CONFIG) -> float | None:
    """Natural log of the day's last ratio stamped before 23:55 UTC. None when the day has no positive value before then."""
    lo, hi = f"{day} 00:00:00", f"{day} {cfg['signal_before']}"
    seen = [v for t, v in rows if lo <= t < hi and v > 0 and math.isfinite(v)]
    return math.log(seen[-1]) if seen else None


def panel(bars: dict[str, dict], funding: dict[str, tuple[dict, set]], signals: dict[str, dict[str, float]], last_day: str) -> dict:
    """Arrays of shape (days, symbols) from 2027-01-01. `signal` sits on the day its metrics file covers; day t trades on row t-1.

    A day without a bar is NaN. Funding is NaN where that month's file is absent, zero where the file has no settlement that day.
    """
    days = exp030._days(START, last_day)
    idx = {d: i for i, d in enumerate(days)}
    symbols = sorted(bars)
    o, c, v, f, g = (np.full((len(days), len(symbols)), np.nan) for _ in range(5))
    for j, s in enumerate(symbols):
        for d, (op, cl, qv) in bars[s].items():
            if d in idx and op > 0 and cl > 0:
                o[idx[d], j], c[idx[d], j], v[idx[d], j] = op, cl, qv
        total, months = funding.get(s, ({}, set()))
        for i, d in enumerate(days):
            if d[:7] in months:
                f[i, j] = total.get(d, 0.0)
        for d, x in signals.get(s, {}).items():
            if d in idx:
                g[idx[d], j] = x
    return {"days": days, "symbols": symbols, "open": o, "close": c, "volume": v, "funding": f, "signal": g}


def universe(p: dict, t: int, cfg: dict = CONFIG) -> np.ndarray:
    """The 150 symbols with the largest quote volume summed over the 30 days before day t. Empty before 30 days exist."""
    n = cfg["universe_days"]
    if t < n:
        return np.array([], dtype=int)
    total = np.nansum(p["volume"][t - n:t], axis=0)
    order = np.argsort(-total, kind="stable")
    return order[:cfg["universe_size"]][total[order[:cfg["universe_size"]]] > 0]


def eligible(p: dict, t: int, cfg: dict = CONFIG) -> np.ndarray:
    """Universe members with yesterday's signal, today's bar and today's funding file. A missing value drops the symbol for the day."""
    u = universe(p, t, cfg)
    if not len(u):
        return u
    ok = ~np.isnan(p["signal"][t - 1, u]) & ~np.isnan(p["open"][t, u]) & ~np.isnan(p["close"][t, u]) & ~np.isnan(p["funding"][t, u])
    return u[ok]


def test_days(p: dict, cfg: dict = CONFIG) -> list[int]:
    """Indices of the first 500 days, from 2027-01-31, on which at least 20 symbols are eligible."""
    if cfg["first_test_day"] not in p["days"]:
        return []
    out = []
    for t in range(p["days"].index(cfg["first_test_day"]), len(p["days"])):
        if len(eligible(p, t, cfg)) >= cfg["min_symbols"]:
            out.append(t)
            if len(out) == cfg["test_days"]:
                break
    return out


def count(p: dict, cfg: dict = CONFIG) -> dict:
    """How many test days exist. Nothing about the signal's relation to returns is computed here."""
    days = test_days(p, cfg)
    return {"test_days": len(days), "needed": cfg["test_days"], "last_day_with_bars": p["days"][-1] if p["symbols"] else None,
            "last_test_day": p["days"][days[-1]] if days else None, "run_due": len(days) >= cfg["test_days"]}


def _ranks(x: np.ndarray) -> np.ndarray:
    """Ranks from 1, ties sharing their mean rank."""
    order = np.argsort(x, kind="stable")
    r = np.empty(len(x))
    r[order] = np.arange(1, len(x) + 1)
    for v in np.unique(x):
        same = x == v
        if same.sum() > 1:
            r[same] = r[same].mean()
    return r


def spearman(x: np.ndarray, y: np.ndarray) -> float:
    """Rank correlation. Zero when either side does not vary."""
    a, b = _ranks(np.asarray(x, dtype=float)), _ranks(np.asarray(y, dtype=float))
    a, b = a - a.mean(), b - b.mean()
    den = math.sqrt(float((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den > 0 else 0.0


def information(p: dict, days: list[int], cfg: dict = CONFIG) -> np.ndarray:
    """Per test day: rank correlation between yesterday's signal and today's open-to-close return."""
    out = np.zeros(len(days))
    for i, t in enumerate(days):
        el = eligible(p, t, cfg)
        out[i] = spearman(p["signal"][t - 1, el], p["close"][t, el] / p["open"][t, el] - 1)
    return out


def simulate(p: dict, days: list[int], cfg: dict = CONFIG, cost: float | None = None) -> dict:
    """Daily results of the long-short book, as a fraction of capital held constant.

    Each test day the top tenth by signal is held long and the bottom tenth short, equal weight, half of capital a side,
    from the open to the close. The cost is charged on the weight that changes hands against yesterday's book after its
    drift. A book left over a day that is not a test day is closed at its close, and so is the last one.
    """
    cost = cfg["cost"] if cost is None else cost
    out = {k: np.zeros(len(days)) for k in ("price", "funding", "cost", "turnover")}
    held: dict[int, float] = {}
    prev = None
    for i, t in enumerate(days):
        carry = 0.0
        if prev is not None and prev != t - 1:
            carry, held = sum(abs(w) for w in held.values()), {}
        el = eligible(p, t, cfg)
        order = el[np.argsort(p["signal"][t - 1, el], kind="stable")]
        k = max(1, int(len(el) * cfg["tail"]))
        w = {int(j): 0.5 / k for j in order[-k:]} | {int(j): -0.5 / k for j in order[:k]}
        turn = carry + sum(abs(w.get(j, 0.0) - held.get(j, 0.0)) for j in set(w) | set(held))
        r = {j: float(p["close"][t, j] / p["open"][t, j] - 1) for j in w}
        out["price"][i] = sum(w[j] * r[j] for j in w)
        out["funding"][i] = -sum(w[j] * float(p["funding"][t, j]) for j in w)
        out["turnover"][i] = turn
        held = {j: w[j] * (1 + r[j]) for j in w}
        prev = t
    if len(days):
        out["turnover"][-1] += sum(abs(w) for w in held.values())
    out["cost"] = out["turnover"] * cost
    out["net"] = out["price"] + out["funding"] - out["cost"]
    return out


def verdict(res: dict, cfg: dict = CONFIG) -> str:
    """Section 44's table, in order."""
    if res["test_days"] < cfg["test_days"]:
        return "진행 중"
    ic = res["ic"]
    if not (ic["mean"] > 0 and ic["p"] < cfg["alpha"]):
        return "예측력 없음"
    b = res["book"]
    passed = (b["net"]["mean"] > 0 and b["net"]["p"] < cfg["alpha"] and b["net_double_cost"]["mean"] > 0
              and b["first_half"]["mean"] > 0 and b["second_half"]["mean"] > 0 and b["without_funding"]["mean"] > 0)
    return "모의투자 후보" if passed else "예측력 지지"


def evaluate(p: dict, cfg: dict = CONFIG) -> dict:
    days = test_days(p, cfg)
    res: dict = {"test_days": len(days), "first_test_day": p["days"][days[0]] if days else None, "last_test_day": p["days"][days[-1]] if days else None}
    if len(days) < cfg["test_days"]:
        return {**res, "verdict": verdict(res, cfg)}
    bs = cfg["bootstrap"]
    ic = information(p, days, cfg)
    boot = stats.block_bootstrap_mean(ic, bs["block_days"], bs["n"], bs["seed"])
    res["ic"] = {**boot, "t": float(ic.mean() / (ic.std(ddof=1) / math.sqrt(len(ic)))) if ic.std(ddof=1) > 0 else None,
                 "positive_days": float((ic > 0).mean())}
    one, two = simulate(p, days, cfg), simulate(p, days, cfg, cost=2 * cfg["cost"])
    half = len(days) // 2
    res["book"] = {
        "net": exp030.measure(one["net"], bs), "net_double_cost": exp030.measure(two["net"], bs),
        "first_half": exp030.measure(one["net"][:half]), "second_half": exp030.measure(one["net"][half:]),
        "without_funding": exp030.measure(one["price"] - one["cost"]),
        "price_mean": float(one["price"].mean()), "funding_mean": float(one["funding"].mean()), "cost_mean": float(one["cost"].mean()),
        "turnover_mean": float(one["turnover"].mean()),
    }
    res["symbols_per_day"] = {"min": int(min(len(eligible(p, t, cfg)) for t in days)), "median": float(np.median([len(eligible(p, t, cfg)) for t in days]))}
    return {**res, "verdict": verdict(res, cfg)}


def _months(first: str, last: str) -> list[str]:
    return sorted({d[:7] for d in exp030._days(first, last)})


def fetch(data: Path, last_day: str, workers: int = 4, cfg: dict = CONFIG, log=print) -> dict:
    """Download 2027-onward daily bars and funding for the universe, then the metrics files the ranking needs.

    Nothing before 2027-01-01 is asked for: the months are built from the start day, and the metrics loader refuses
    an earlier day. A metrics file is fetched for a symbol only on the eve of a day it is in the top 150.
    """
    if last_day < START:
        raise ValueError("EXP-031 reads 2027 onward")
    symbols = [s for s in binance.um_symbols() if exp030.in_universe(s, cfg)]
    months = _months(START, last_day)
    quiet = lambda *_: None   # noqa: E731

    def one(sym: str) -> int:
        have = [m for m in binance.um_months(sym) if m in months]
        return binance.fetch_um_daily(data, sym, have, pause_s=0.02)["downloaded"] + binance.fetch_funding(data, [sym], have, pause_s=0.02, log=quiet)["downloaded"]

    with ThreadPoolExecutor(workers) as pool:
        files = sum(pool.map(one, symbols))
    bars = {s: b for s in symbols if (b := exp030.read_bars(data, s, first=START, before=None))}
    p = panel(bars, {}, {}, last_day)
    want: dict[str, list[str]] = {}
    for t in range(cfg["universe_days"], len(p["days"])):
        for j in universe(p, t, cfg):
            want.setdefault(p["symbols"][int(j)], []).append(p["days"][t - 1])
    with ThreadPoolExecutor(workers) as pool:
        got = sum(r["downloaded"] for r in pool.map(lambda kv: binance.fetch_metrics(data, kv[0], kv[1]), want.items()))
    log(f"{len(symbols)} symbols, {files} bar and funding files, {got} metrics files")
    return {"symbols": len(symbols), "bar_and_funding_files": files, "metrics_files": got}


def load(data: Path, cfg: dict = CONFIG) -> dict:
    """The panel from what is on disk. Bars decide the last day; a signal is read only where a metrics file exists."""
    folder = binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = sorted(d.name for d in folder.iterdir() if d.is_dir() and exp030.in_universe(d.name, cfg)) if folder.exists() else []
    bars = {s: b for s in symbols if (b := exp030.read_bars(data, s, first=START, before=None))}
    if not bars:
        return panel({}, {}, {}, START)
    last_day = max(max(b) for b in bars.values())
    signals: dict[str, dict[str, float]] = {}
    for s in bars:
        folder = binance.metrics_path(data, s, START).parent
        for f in sorted(folder.glob(f"{s}-metrics-*.zip")) if folder.exists() else []:
            day = f.name[-14:-4]
            x = signal_of(binance.metrics(data, s, day, cfg["column"]), day, cfg) if day >= START else None
            if x is not None:
                signals.setdefault(s, {})[day] = x
    return panel(bars, {s: exp030.read_funding(data, s, first=START, before=None) for s in bars}, signals, last_day)


def run(data: Path, cfg: dict = CONFIG) -> dict:
    """The single run. Refused until 500 test days exist."""
    p = load(data, cfg)
    c = count(p, cfg)
    if not c["run_due"]:
        raise RuntimeError(f"EXP-031 is not due: {c['test_days']} of {c['needed']} test days")
    return {"experiment": cfg["id"], "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"symbols": len(p["symbols"]), "last_day_with_bars": c["last_day_with_bars"]}, **evaluate(p, cfg)}


def _pc(x, d: int = 3) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    ic, b = res["ic"], res["book"]
    L = ["# EXP-031 상위 거래자 롱숏 비율의 종목 간 예측력", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 44절. 시험일 {res['test_days']}일 ({res['first_test_day']} ~ {res['last_test_day']}). 2026년 자료는 쓰지 않았다.",
         f"날마다 순위를 매긴 종목 수: 최소 {res['symbols_per_day']['min']}, 중앙값 {res['symbols_per_day']['median']:.0f}.", "",
         f"**판정: {res['verdict']}**", "", "## 정보계수", "",
         "| 평균 | 95% 구간 | p | t | 양수인 날 |", "|---|---|---|---|---|",
         f"| {ic['mean']:+.4f} | {ic['ci_low']:+.4f} ~ {ic['ci_high']:+.4f} | {ic['p']:.3f} | {'–' if ic['t'] is None else format(ic['t'], '+.2f')} | {ic['positive_days'] * 100:.1f}% |", "",
         "## 매수·매도 (하루 평균, 자본 대비)", "", "| 항목 | 평균 | 연 환산 | p |", "|---|---|---|---|"]
    for name, key in (("순 수익 (편도 4bp)", "net"), ("순 수익 (편도 8bp)", "net_double_cost"), ("앞 절반", "first_half"), ("뒤 절반", "second_half"), ("펀딩비 제외", "without_funding")):
        m = b[key]
        L.append(f"| {name} | {_pc(m['mean'])} | {_pc(m['ann'], 1)} | {format(m['p'], '.3f') if 'p' in m else '–'} |")
    L += ["", f"가격 손익 {_pc(b['price_mean'])}, 펀딩비 {_pc(b['funding_mean'])}, 비용 {_pc(b['cost_mean'])}, 하루 교체 비중 {b['turnover_mean'] * 100:.0f}%.",
          f"최대 낙폭 {_pc(b['net']['max_drawdown'], 1)}, 최악의 하루 {_pc(b['net']['worst_day'], 2)}.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, download: bool = True, last_day: str | None = None, log=print) -> dict:
    if download:
        fetch(data, last_day or datetime.now(timezone.utc).strftime("%Y-%m-%d"), log=log)
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
