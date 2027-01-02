"""EXP-013: volume-surge breakout on altcoins, 15-minute bars, held one or four hours.

Registered in docs/research/EXPERIMENTS.md section 23 before the candles were fetched.
This file holds the pool selection (daily bars only) and, once the data is in, the simulation.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from argus.experiments import exp009

CONFIG = {
    "id": "EXP-013",
    "exclude": ["KRW-BTC", "KRW-ETH"],
    "pool_size": 20,
    "pool_window_days": 30,
    "min_listed_days": 60,
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "lookback_bars": 96,
    "value_multiple": 3.0,
    "hold_bars": [4, 16],
    "stop": 0.03,
    "max_positions": 5,
    "fee": 0.0005,
    "min_slip": 0.0005,
    "bootstrap_n": 5000,
    "seed": 20261229,
    "min_trades": 300,
    "alpha": 0.05,
}


def pools(panel: dict, cfg: dict = CONFIG) -> dict:
    """date -> markets tradable that day: top by mean traded value over the previous 30 days, known the day before."""
    c, v, markets = panel["close"], panel["volume"], panel["markets"]
    value = c * v
    w, need = cfg["pool_window_days"], cfg["min_listed_days"]
    banned = np.array([m in cfg["exclude"] for m in markets])
    seen = np.cumsum(np.isfinite(c), axis=0)          # days with a candle so far
    first = np.argmax(np.isfinite(c), axis=0)         # index of the first candle
    has_any = np.isfinite(c).any(axis=0)
    out = {}
    for d in range(max(w, need), len(panel["dates"])):
        win = value[d - w : d]                        # the 30 days before d
        ok = np.isfinite(win).all(axis=0) & has_any & (d - first >= need) & ~banned & (seen[d - 1] > 0)
        idx = np.flatnonzero(ok)
        if not len(idx):
            continue
        mean = win[:, idx].mean(axis=0)
        top = idx[np.argsort(-mean, kind="stable")[: cfg["pool_size"]]]
        out[panel["dates"][d].date()] = [markets[j] for j in top]
    return out


def fetch_list(data: Path, cfg: dict = CONFIG) -> list[str]:
    """Every market that was in the pool on at least one day of the dev or validation segment."""
    from datetime import date

    p = pools(exp009.load_panel(Path(data) / "raw" / "upbit" / "daily"), cfg)
    lo, hi = date.fromisoformat(cfg["segments"]["dev"][0]), date.fromisoformat(cfg["segments"]["val"][1])
    return sorted({m for d, ms in p.items() if lo <= d < hi for m in ms})


# ---------------------------------------------------------------- simulation

import json  # noqa: E402
from datetime import date, datetime, timezone  # noqa: E402

import pyarrow.parquet as pq  # noqa: E402

from argus import stats  # noqa: E402
from argus.data import store  # noqa: E402
from argus.exec.upbit import krw_tick  # noqa: E402

UTC = timezone.utc
BAR = 900  # seconds
T0 = int(datetime(2018, 1, 1, tzinfo=UTC).timestamp())
T1 = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
SLOTS = (T1 - T0) // BAR


def load_grid(data: Path, market: str) -> dict | None:
    """Open, high, low, close and traded value on the fixed 15-minute grid; a bar without trades stays NaN."""
    path = store.candle_path(data, "upbit", market, 15)
    if not path.exists():
        return None
    t = pq.read_table(path, columns=["ts", "open", "high", "low", "close", "value"])
    sec = t.column("ts").cast("int64").to_numpy() // 1000        # stored as milliseconds since the epoch, UTC
    i = (sec - T0) // BAR
    keep = (sec >= T0) & (sec < T1) & ((sec - T0) % BAR == 0)
    g = {k: np.full(SLOTS, np.nan) for k in ("open", "high", "low", "close", "value")}
    for k in g:
        g[k][i[keep]] = t.column(k).to_numpy()[keep]
    return g


def signals(g: dict, cfg: dict = CONFIG) -> np.ndarray:
    """Slots whose close breaks the high of the previous 96 bars on at least 3x their mean value. All 96 must exist."""
    n = cfg["lookback_bars"]
    from numpy.lib.stride_tricks import sliding_window_view as win

    hi = win(g["high"], n).max(axis=1)        # NaN if any of the n bars is missing
    mv = win(g["value"], n).mean(axis=1)
    k = np.arange(n, SLOTS)                   # slot k looks back at slots k-n .. k-1
    ok = (g["close"][k] > hi[k - n]) & (g["value"][k] >= cfg["value_multiple"] * mv[k - n])
    return k[ok]


def candidate(g: dict, k: int, hold: int, cfg: dict = CONFIG) -> dict | None:
    """The trade a signal at slot k would make on its own: entry at the next bar's open, exit by time or stop."""
    e = k + 1
    if e >= SLOTS or np.isnan(g["open"][e]):
        return None                           # no next bar to buy at
    px = float(g["open"][e])
    stop = px * (1 - cfg["stop"])
    j = e
    while j < SLOTS:
        if not np.isnan(g["open"][j]):
            if j >= e + hold:
                return {"entry_slot": e, "exit_slot": j, "entry_px": px, "exit_px": float(g["open"][j]), "how": "time"}
            if j > e and g["open"][j] <= stop:
                return {"entry_slot": e, "exit_slot": j, "entry_px": px, "exit_px": float(g["open"][j]), "how": "stop"}
            if g["low"][j] <= stop:
                return {"entry_slot": e, "exit_slot": j, "entry_px": px, "exit_px": stop, "how": "stop"}
        j += 1
    return None                               # the data ends before the exit


def net_return(entry_px: float, exit_px: float, cfg: dict, slip_x: float = 1.0) -> float:
    cost = lambda p: cfg["fee"] + slip_x * max(cfg["min_slip"], krw_tick(p) / p)
    return exit_px * (1 - cost(exit_px)) / (entry_px * (1 + cost(entry_px))) - 1


def day_boot(net: np.ndarray, day: np.ndarray, cfg: dict = CONFIG) -> dict:
    """Mean per trade, with whole entry days resampled together."""
    if len(net) == 0:
        return {"mean": None, "ci_low": None, "ci_high": None, "p": None, "days": 0}
    _, inv, cnt = np.unique(day, return_inverse=True, return_counts=True)
    sums, k, obs = np.bincount(inv, weights=net), len(cnt), float(net.mean())
    if k < 2:
        return {"mean": obs, "ci_low": None, "ci_high": None, "p": None, "days": k}
    rng = np.random.default_rng(cfg["seed"])
    idx = rng.integers(0, k, size=(cfg["bootstrap_n"], k))
    means = sums[idx].sum(axis=1) / cnt[idx].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"mean": obs, "ci_low": float(lo), "ci_high": float(hi), "p": float((np.abs(means - obs) >= abs(obs) - 1e-18).mean()), "days": k}


def portfolio(cands: list[dict], pool: dict, cfg: dict = CONFIG) -> list[dict]:
    """Take candidates in time order: at most 5 open, one per market, only markets in that day's pool.

    Candidates entering on the same bar are ranked by their value multiple, largest first.
    """
    cands = sorted(cands, key=lambda c: (c["entry_slot"], -c["ratio"], c["market"]))
    open_until: dict[str, int] = {}
    taken = []
    for c in cands:
        for m in [m for m, x in open_until.items() if x <= c["entry_slot"]]:
            del open_until[m]
        d = datetime.fromtimestamp(T0 + c["entry_slot"] * BAR, UTC).date()
        if c["market"] in open_until or len(open_until) >= cfg["max_positions"] or c["market"] not in pool.get(d, ()):
            continue
        open_until[c["market"]] = c["exit_slot"]
        taken.append({**c, "day": d})
    return taken


def summarise(trades: list[dict], cfg: dict, years: float) -> dict:
    if not trades:
        return {"trades": 0, "net": day_boot(np.array([]), np.array([]))}
    net = np.array([t["net"] for t in trades])
    out = {"trades": len(trades), "net": day_boot(net, np.array([t["day"].toordinal() for t in trades]), cfg),
           "net_2x_slip": float(np.mean([t["net2"] for t in trades])), "win_share": float((net > 0).mean()),
           "stop_share": float(np.mean([t["how"] == "stop" for t in trades])), "trades_per_day": len(trades) / (years * 365)}
    eq, peak, dd = 1.0, 1.0, 0.0
    for t in sorted(trades, key=lambda t: t["exit_slot"]):   # each trade risks one fifth of the equity
        eq *= 1 + t["net"] / cfg["max_positions"]
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    out.update(annual_log=float(np.log(eq) / years), max_drawdown=float(dd), final_equity=float(eq))
    return out


def pool_hold(panel: dict, pool: dict, lo: date, hi: date) -> float | None:
    """Annual log return of holding each day's pool with equal weights (close to close), for comparison only."""
    idx = {m: j for j, m in enumerate(panel["markets"])}
    c, total, n = panel["close"], 0.0, 0
    for i in range(1, len(panel["dates"])):
        d = panel["dates"][i].date()
        if not (lo <= d < hi) or d not in pool:
            continue
        r = [c[i, idx[m]] / c[i - 1, idx[m]] - 1 for m in pool[d] if np.isfinite(c[i, idx[m]]) and np.isfinite(c[i - 1, idx[m]])]
        if r:
            total += float(np.log1p(np.mean(r)))
            n += 1
    return total / n * 365 if n else None


def run(data: Path, log=print) -> dict:
    cfg = CONFIG
    panel = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    pool = pools(panel, cfg)
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    markets = sorted({m for d, ms in pool.items() if seg["dev"][0] <= d < seg["val"][1] for m in ms})
    cands = {h: [] for h in cfg["hold_bars"]}
    missing = []
    for m in markets:
        g = load_grid(data, m)
        if g is None:
            missing.append(m)
            continue
        n = cfg["lookback_bars"]
        from numpy.lib.stride_tricks import sliding_window_view as win
        mv = win(g["value"], n).mean(axis=1)
        sig = signals(g, cfg)
        for h in cfg["hold_bars"]:
            for k in sig:
                c = candidate(g, int(k), h, cfg)
                if c:
                    c.update(market=m, ratio=float(g["value"][k] / mv[k - n]),
                             net=net_return(c["entry_px"], c["exit_px"], cfg), net2=net_return(c["entry_px"], c["exit_px"], cfg, 2.0))
                    cands[h].append(c)
        log(f"{m}: {len(sig)} signals")
    res = {"config": cfg, "markets": len(markets), "missing_markets": missing, "cells": [],
           "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "pool_hold": {}}
    for k, (lo, hi) in seg.items():
        res["pool_hold"][k] = pool_hold(panel, pool, lo, hi)
    for h in cfg["hold_bars"]:
        taken = portfolio(cands[h], pool, cfg)
        cell = {"hold_bars": h, "candidates": len(cands[h])}
        for k, (lo, hi) in seg.items():
            cell[k] = summarise([t for t in taken if lo <= t["day"] < hi], cfg, (hi - lo).days / 365)
        res["cells"].append(cell)
    cs = [c["val"]["net"] for c in res["cells"] if c["val"]["net"]["p"] is not None]
    for c, adj in zip(cs, stats.holm([c["p"] for c in cs])):
        c["p_holm"] = adj
    for c in res["cells"]:
        v, d = c["val"], c["dev"]
        n = v["net"]
        if v["trades"] < cfg["min_trades"]:
            c["verdict"] = "데이터 부족"
        elif n["mean"] <= 0:
            c["verdict"] = "기각"
        elif (n.get("p_holm") is not None and n["p_holm"] < cfg["alpha"] and d["net"]["mean"] is not None and d["net"]["mean"] > 0
              and v["net_2x_slip"] > 0):
            c["verdict"] = "모의투자 후보"
        else:
            c["verdict"] = "근거 부족"
    return res


def _pc(x, d=2):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    L = ["# EXP-013 알트코인 거래대금 급증 돌파 (15분 봉)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 23절. 종목 {res['markets']}개(기간 중 하루라도 거래대금 상위 20에 든 알트코인). 2026년은 쓰지 않았다.", "",
         "지금 상장된 종목만 있어 생존 편향이 있다(결과가 실제보다 좋게 나오는 쪽). 호가 단위는 현재 표를 과거 가격에 적용했다.", "",
         "| 보유 | 구간 | 거래 | 하루 평균 거래 | 건당 평균 순수익 | 95% 구간 | p (Holm) | 미끄러짐 2배 | 승률 | 손절 비율 | 연율 로그수익률 | 최대 낙폭 | 풀 보유(비교) | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k in ("dev", "val"):
            s = c[k]
            if not s["trades"]:
                L.append(f"| {c['hold_bars'] * 15}분 | {'개발' if k == 'dev' else '검증'} | 0 | – | – | – | – | – | – | – | – | – | {_pc(res['pool_hold'][k], 0)} | {c['verdict'] if k == 'val' else ''} |")
                continue
            n = s["net"]
            p = "–" if n["p"] is None else f"{n['p']:.3f}" + (f" ({n['p_holm']:.3f})" if "p_holm" in n else "")
            L.append(f"| {c['hold_bars'] * 15}분 | {'개발' if k == 'dev' else '검증'} | {s['trades']:,} | {s['trades_per_day']:.1f} | {_pc(n['mean'], 3)} | "
                     f"{_pc(n['ci_low'], 3)} ~ {_pc(n['ci_high'], 3)} | {p} | {_pc(s['net_2x_slip'], 3)} | {s['win_share']:.0%} | {s['stop_share']:.0%} | "
                     f"{_pc(s['annual_log'], 0)} | {_pc(s['max_drawdown'], 0)} | {_pc(res['pool_hold'][k], 0)} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "연율과 낙폭은 거래마다 자산의 20%를 건 결과다. '풀 보유'는 그날의 상위 20종목을 같은 비중으로 들고 있었을 때의 연율 로그수익률이다.", "",
          f"봉 파일이 없어 뺀 종목: {', '.join(res['missing_markets']) or '없음'}.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
