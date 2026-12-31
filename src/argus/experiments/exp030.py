"""EXP-030: cross-sectional momentum, long the winners and short the losers, on Binance USDT perpetuals.

A falsification test of the (14, 7) rule of Han, Kang and Ryu on the months after their data ends. The rule,
every choice the source leaves open, the segments and the verdict were fixed in docs/research/EXPERIMENTS.md
section 43 before any of this data was fetched. Delisted contracts are part of the universe. Nothing from
2026 is fetched or read.
"""
from __future__ import annotations

import io
import json
import math
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import binance

CUTOFF = "2026-01-01"
CONFIG = {
    "id": "EXP-030",
    "lookback": 14, "hold": 7, "groups": 5, "min_symbols": 20,
    "min_listed_days": 30, "min_quote_volume": 1_000_000.0,
    "cost": 0.0015,
    "excluded_bases": ["USDC", "BUSD", "TUSD", "FDUSD", "USDP", "DAI", "BTCDOM", "DEFI", "FOOTBALL", "BLUEBIRD"],
    "first_day": "2019-09-01", "last_day": "2025-12-31",
    "segments": {"overlap": ["2020-02-12", "2023-11-17"], "oos": ["2023-12-01", "2025-12-31"],
                 "first": ["2023-12-01", "2024-12-31"], "second": ["2025-01-01", "2025-12-31"]},
    "min_active_days": 500, "alpha": 0.05,
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261231},
}
SEGMENT_KO = {"overlap": "겹침 (논문 표본)", "oos": "표본 밖", "first": "전반", "second": "후반"}


def in_universe(symbol: str, cfg: dict = CONFIG) -> bool:
    """A USDT perpetual that is neither a stablecoin nor an index product. Dated contracts carry an underscore."""
    return symbol.endswith("USDT") and "_" not in symbol and symbol[:-4] not in cfg["excluded_bases"] and symbol[:-4] != ""


def fetch(data: Path, workers: int = 4, log=print) -> dict:
    """Download the daily bars and funding files of every contract in the universe. 2026 is refused by the loaders."""
    symbols = [s for s in binance.um_symbols() if in_universe(s)]
    quiet = lambda *_: None   # noqa: E731

    def one(sym: str) -> tuple[int, int]:
        months = binance.um_months(sym)
        a = binance.fetch_um_daily(data, sym, months, pause_s=0.02)
        b = binance.fetch_funding(data, [sym], months, pause_s=0.02, log=quiet)
        return a["downloaded"], b["downloaded"]

    got = [0, 0]
    with ThreadPoolExecutor(workers) as pool:
        for n, (a, b) in enumerate(pool.map(one, symbols), 1):
            got[0], got[1] = got[0] + a, got[1] + b
            if n % 100 == 0:
                log(f"{n}/{len(symbols)} symbols")
    return {"symbols": len(symbols), "bar_files": got[0], "funding_files": got[1]}


def _days(first: str, last: str) -> list[str]:
    a, b = date.fromisoformat(first), date.fromisoformat(last)
    return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def _wanted(month: str, first: str, before: str | None) -> bool:
    """Whether a monthly file can hold a day in [first, before). A month that starts on `before` holds none."""
    return month >= first[:7] and (before is None or month < before[:7] or (month == before[:7] and before[8:] != "01"))


def read_bars(root: Path, symbol: str, first: str = "", before: str | None = CUTOFF, folder: Path | None = None) -> dict[str, tuple[float, float, float]]:
    """day -> (open, close, quote volume) from the monthly files on disk, for first <= day < before.

    The default drops every day from 2026 on. EXP-031 reads from 2027-01-01 with no upper bound. `folder` reads the
    same kind of files from another place (EXP-046: the spot bars); the default is the futures folder.
    """
    out: dict[str, tuple] = {}
    folder = folder or binance.um_daily_path(root, symbol, "2020-01").parent
    for p in sorted(folder.glob(f"{symbol}-1d-*.zip")) if folder.exists() else []:
        if not _wanted(p.name[-11:-4], first, before):
            continue
        with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
            for line in z.read(z.namelist()[0]).decode("ascii", "replace").splitlines():
                c = line.strip().split(",")
                if len(c) < 8 or not c[0].strip().isdigit():
                    continue
                t = int(c[0])
                day = datetime.fromtimestamp((t // 1000 if t > 10**14 else t) / 1000, timezone.utc).strftime("%Y-%m-%d")
                if day >= first and (before is None or day < before):
                    out[day] = (float(c[1]), float(c[4]), float(c[7]))
    return out


def read_funding(root: Path, symbol: str, first: str = "", before: str | None = CUTOFF) -> tuple[dict[str, float], set[str]]:
    """day -> the sum of that day's settlements, and the months (YYYY-MM) whose file is on disk, for first <= day < before."""
    folder = binance.funding_path(root, symbol, "2020-01").parent
    months = sorted(p.name[-11:-4] for p in folder.glob(f"{symbol}-fundingRate-*.zip")) if folder.exists() else []
    months = [m for m in months if _wanted(m, first, before)]
    total: dict[str, float] = {}
    for ts, rate in binance.funding(root, symbol, months):
        day = datetime.fromtimestamp(ts / 1000, timezone.utc).strftime("%Y-%m-%d")
        if day >= first and (before is None or day < before):
            total[day] = total.get(day, 0.0) + rate
    return total, set(months)


def panel(bars: dict[str, dict], funding: dict[str, tuple[dict, set]], cfg: dict = CONFIG) -> dict:
    """Arrays of shape (days, symbols). A day without a bar is NaN; funding is NaN where that month's file is absent."""
    days = _days(cfg["first_day"], cfg["last_day"])
    idx = {d: i for i, d in enumerate(days)}
    symbols = sorted(bars)
    o, c, v, f = (np.full((len(days), len(symbols)), np.nan) for _ in range(4))
    first = np.full(len(symbols), len(days))
    for j, s in enumerate(symbols):
        for d, (op, cl, qv) in bars[s].items():
            if d in idx and op > 0 and cl > 0:
                o[idx[d], j], c[idx[d], j], v[idx[d], j] = op, cl, qv
        seen = np.flatnonzero(~np.isnan(c[:, j]))
        if len(seen):
            first[j] = seen[0]
        total, months = funding.get(s, ({}, set()))
        for i, d in enumerate(days):
            if d[:7] in months:
                f[i, j] = total.get(d, 0.0)
    return {"days": days, "symbols": symbols, "open": o, "close": c, "volume": v, "funding": f, "first": first}


def eligible(p: dict, t: int, cfg: dict = CONFIG) -> np.ndarray:
    """Indices of the symbols that may be ranked at the close of day t."""
    lb, hold = cfg["lookback"], cfg["hold"]
    if t < lb or t + hold >= len(p["days"]):
        return np.array([], dtype=int)
    closes, vol = p["close"][t - lb:t + 1], p["volume"][t - lb + 1:t + 1]
    ok = ~np.isnan(closes).any(axis=0)
    ok &= p["first"] <= t - cfg["min_listed_days"]
    with np.errstate(all="ignore"):
        ok &= np.nan_to_num(np.nanmedian(np.where(np.isnan(vol), np.nan, vol), axis=0), nan=0.0) >= cfg["min_quote_volume"]
    ok &= ~np.isnan(p["funding"][t + 1]) & ~np.isnan(p["funding"][t + hold])
    return np.flatnonzero(ok)


def form(p: dict, t: int, cfg: dict = CONFIG) -> tuple[np.ndarray, np.ndarray] | None:
    """(longs, shorts) at the close of day t: the top and the bottom fifth by the look-back return. None under the minimum."""
    el = eligible(p, t, cfg)
    if len(el) < cfg["min_symbols"]:
        return None
    r = p["close"][t, el] / p["close"][t - cfg["lookback"], el] - 1
    order = el[np.argsort(r, kind="stable")]
    k = len(el) // cfg["groups"]
    return order[-k:], order[:k]


FORMERS = {"momentum": form}    # ranking rule by the "signal" of a config; EXP-033 adds its own


def simulate(p: dict, cfg: dict = CONFIG, cost: float | None = None) -> dict:
    """Daily returns of the seven overlapping tranches, as a fraction of total capital.

    A tranche formed at the close of day t enters at the open of t+1 and leaves at the open of t+1+hold, half long and
    half short, equal weight. A name without a bar on the entry day is not opened. A held name without a bar keeps its
    last close; one that never trades again is settled there.
    """
    cost = cfg["cost"] if cost is None else cost
    n, hold = len(p["days"]), cfg["hold"]
    o, c, f = p["open"], p["close"], p["funding"]
    out = {k: np.zeros(n) for k in ("net", "long", "short", "funding", "cost", "bench")}
    active, n_el = np.zeros(n, dtype=bool), np.zeros(n, dtype=int)
    for t in range(n - hold - 1):
        el = eligible(p, t, cfg)
        n_el[t] = len(el)
        if len(el):
            nxt = c[t + 1, el] / c[t, el] - 1
            if (~np.isnan(nxt)).any():
                out["bench"][t + 1] = float(np.nanmean(nxt))
        legs = FORMERS[cfg.get("signal", "momentum")](p, t, cfg)
        if legs is None:
            continue
        k = len(legs[0])
        for side, names in ((1.0, legs[0]), (-1.0, legs[1])):
            key = "long" if side > 0 else "short"
            for j in names:
                e = t + 1
                if np.isnan(o[e, j]) or np.isnan(c[e, j]):
                    continue
                v, last = 0.5 / k, o[e, j]
                out["cost"][e] += cost * v / hold
                for d in range(e, e + hold + 1):
                    px = o[d, j] if d == e + hold else c[d, j]
                    r = 0.0 if np.isnan(px) else px / last - 1
                    out[key][d] += side * v * r / hold
                    if d < e + hold:
                        out["funding"][d] += -side * v * f[d, j] / hold if not np.isnan(f[d, j]) else 0.0
                        active[d] = True
                    v *= 1 + r
                    if not np.isnan(px):
                        last = px
                out["cost"][e + hold] += cost * v / hold
    out["net"] = out["long"] + out["short"] + out["funding"] - out["cost"]
    return {**out, "active": active, "eligible": n_el}


def measure(r: np.ndarray, bs: dict | None = None) -> dict:
    """Mean, annualised mean, Sharpe, drawdown and the worst day of a series of daily simple returns."""
    if len(r) < 2:
        return {"days": len(r), "mean": None, "ann": None, "sharpe": None, "max_drawdown": None, "worst_day": None, "total": None}
    eq = np.cumprod(1 + r)
    peak = np.maximum.accumulate(np.concatenate(([1.0], eq)))[1:]
    sd = r.std(ddof=1)
    m = {"days": len(r), "mean": float(r.mean()), "ann": float(r.mean() * 365), "sharpe": float(r.mean() / sd * math.sqrt(365)) if sd > 0 else None,
         "max_drawdown": float((1 - eq / peak).max()), "worst_day": float(r.min()), "total": float(eq[-1] - 1)}
    if bs:
        boot = stats.block_bootstrap_mean(r, bs["block_days"], bs["n"], bs["seed"])
        m.update(p=boot["p"], ci_low=boot["ci_low"] * 365, ci_high=boot["ci_high"] * 365)
    return m


def _slice(days: list[str], seg: list[str]) -> slice:
    inside = [i for i, d in enumerate(days) if seg[0] <= d <= seg[1]]
    return slice(inside[0], inside[-1] + 1) if inside else slice(0, 0)


def verdict(segments: dict, cfg: dict = CONFIG) -> str:
    """The rule of section 43, on the out-of-sample segment."""
    o = segments["oos"]
    if o["active_days"] < cfg["min_active_days"] or o["net"]["mean"] is None:
        return "데이터 부족"
    if o["net"]["mean"] <= 0:
        return "기각"
    halves = [segments[k]["net"]["mean"] for k in ("first", "second")]
    if (o["net"]["p"] < cfg["alpha"] and o["net_2x_cost"]["mean"] > 0 and all(h is not None and h > 0 for h in halves)
            and o["net"]["sharpe"] is not None and o["bench"]["sharpe"] is not None and o["net"]["sharpe"] > o["bench"]["sharpe"]):
        return "모의투자 후보"
    return "근거 부족"


def evaluate(p: dict, cfg: dict = CONFIG) -> dict:
    run, run2 = simulate(p, cfg), simulate(p, cfg, cost=cfg["cost"] * 2)
    segments = {}
    for name, seg in cfg["segments"].items():
        s = _slice(p["days"], seg)
        el = run["eligible"][s]
        segments[name] = {
            "active_days": int(run["active"][s].sum()),
            "eligible_median": int(np.median(el[el > 0])) if (el > 0).any() else 0,
            "net": measure(run["net"][s], cfg["bootstrap"]), "net_2x_cost": measure(run2["net"][s]),
            "long": measure(run["long"][s]), "short": measure(run["short"][s]), "bench": measure(run["bench"][s]),
            "funding_ann": float(run["funding"][s].mean() * 365) if s.stop > s.start else None,
            "cost_ann": float(run["cost"][s].mean() * 365) if s.stop > s.start else None,
        }
    return {"segments": segments, "verdict": verdict(segments, cfg)}


def run(data: Path, cfg: dict = CONFIG) -> dict:
    folder = binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = sorted(d.name for d in folder.iterdir() if d.is_dir() and in_universe(d.name, cfg)) if folder.exists() else []
    bars = {s: b for s in symbols if (b := read_bars(data, s))}
    p = panel(bars, {s: read_funding(data, s) for s in bars}, cfg)
    last_bar = [int(seen[-1]) if len(seen := np.flatnonzero(~np.isnan(p["close"][:, j]))) else -1 for j in range(len(p["symbols"]))]
    return {
        "experiment": cfg["id"], "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
        "data": {"symbols": len(p["symbols"]), "ended_before_last_day": int(sum(i < len(p["days"]) - 1 for i in last_bar)),
                 "first_day_with_bars": p["days"][int(p["first"].min())] if len(p["symbols"]) else None},
        **evaluate(p, cfg),
    }


def _pc(x, d: int = 1) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    cfg, seg = res["config"], res["segments"]
    L: list[str] = []
    w = L.append
    w("# EXP-030 결과 | 선물 종목 간 모멘텀 매수·매도\n")
    w(f"생성: {res['generated_at']}. 실행 명령: `uv run argus exp030`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("규칙, 구간, 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 43절에 고정했다. 2026년 자료는 받지도 읽지도 않았다.\n")
    w(f"## 판정: {res['verdict']}\n")
    o = seg["oos"]
    w(f"표본 밖(2023-12~2025-12) 비용·펀딩비 차감 뒤 연율 {_pc(o['net']['ann'])} (95% 구간 {_pc(o['net'].get('ci_low'))} ~ {_pc(o['net'].get('ci_high'))}), "
      f"p {o['net'].get('p', float('nan')):.3f}, 비용 두 배에서 {_pc(o['net_2x_cost']['ann'])}. 포지션이 있던 날 {o['active_days']}일.\n")
    w("## 구간별\n")
    w("| 구간 | 포지션 있는 날 | 편입 가능 종목 (중앙값) | 순 연율 | Sharpe | 최대 낙폭 | 하루 최대 손실 | 비용 두 배 연율 | 매수 쪽 | 매도 쪽 | 펀딩비 | 비용 | 종목군 동일가중 연율 (Sharpe) |")
    w("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    sh = lambda x: "–" if x is None else f"{x:.2f}"   # noqa: E731
    for k in ("overlap", "oos", "first", "second"):
        s = seg[k]
        w(f"| {SEGMENT_KO[k]} | {s['active_days']} | {s['eligible_median']} | {_pc(s['net']['ann'])} | {sh(s['net']['sharpe'])} | {_pc(None if s['net']['max_drawdown'] is None else -s['net']['max_drawdown'])} | "
          f"{_pc(s['net']['worst_day'], 2)} | {_pc(s['net_2x_cost']['ann'])} | {_pc(s['long']['ann'])} | {_pc(s['short']['ann'])} | {_pc(s['funding_ann'])} | "
          f"{_pc(None if s['cost_ann'] is None else -s['cost_ann'])} | {_pc(s['bench']['ann'])} ({sh(s['bench']['sharpe'])}) |")
    w("\n연율은 일 단순수익률 평균 × 365다. 매수 쪽과 매도 쪽은 비용과 펀딩비를 빼기 전이며, 각각 자산의 절반으로 운용한 손익이다. 순 연율 = 매수 쪽 + 매도 쪽 + 펀딩비 − 비용.\n")
    w("## 자료\n")
    d = res["data"]
    w(f"종목 {d['symbols']}개(그중 마지막 날 전에 봉이 끝난 종목 {d['ended_before_last_day']}개, 상장폐지 포함). 봉이 있는 첫 날 {d['first_day_with_bars']}. "
      f"편도 비용 {cfg['cost'] * 1e4:.0f}bp, 신호 {cfg['lookback']}일, 보유 {cfg['hold']}일, 최소 {cfg['min_symbols']}종목.\n")
    w("## 읽는 법과 한계\n")
    w("- 반증 시험이다. 출처 논문이 이 종목군에서 2022년 이후 부진을 직접 보고했다.")
    w("- 동일가중이라 논문의 시총가중 결과와 직접 비교할 수 없다.")
    w("- 일봉으로는 장중 급등에 따른 매도 쪽 강제 청산을 볼 수 없다.")
    w("- 비용은 묶음마다 전액 거래한 것으로 계산해 실제보다 크게 잡았다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path, download: bool = True, log=print) -> dict:
    if download:
        log(f"fetched: {fetch(data, log=log)}")
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
