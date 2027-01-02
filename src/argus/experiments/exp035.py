"""EXP-035: returns after a burst of liquidations, on the terminal's own record from 2027 on.

A forward prediction study on five Bybit USDT perpetuals. The burst definition, the horizons, the day of the
single run and the verdict were fixed in docs/research/EXPERIMENTS.md section 48 before any of the record existed.
Until that day only events are counted: `count` never touches a price.
"""
from __future__ import annotations

import json
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import bybit

CONFIG = {
    "id": "EXP-035",
    "symbols": ["BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "DOGEUSDT"],
    "start": "2027-01-01",
    "end": "2028-01-01",
    "bar_s": 900,
    "baseline_bars": 2880,
    "min_baseline": 2000,
    "percentile": 99,
    "quiet_bars": 16,
    "horizons": [4, 16, 96],
    "run_at_events": 300,
    "run_by": "2027-12-31",
    "min_events": 100,
    "block_days": 7,
    "bootstrap_n": 5000,
    "seed": 20261231,
    "alpha": 0.05,
}
SIDES = ("long", "short")


def _ms(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp() * 1000)


def read_record(directory: Path, cfg: dict = CONFIG) -> list[dict]:
    """Every line of the daily files from the day before `start` on, in file order.

    The day before is read for its connection marks only: `coverage` needs to know whether a stretch was open at
    midnight, and `grid` drops every print before `start`.
    """
    first = datetime.fromtimestamp(_ms(cfg["start"]) / 1000 - 86400, UTC).strftime("%Y-%m-%d")
    out = []
    for p in sorted(directory.glob("*.jsonl")):
        if first <= p.stem < cfg["end"]:
            with open(p, encoding="utf-8") as f:
                out += [json.loads(line) for line in f if line.strip()]
    return out


def coverage(lines: list[dict]) -> list[tuple[int, int]]:
    """Stretches [from, to] in arrival time during which the stream was up without a break.

    A stretch runs from a "connected" mark to the next "disconnected" mark. When the process died there is no such
    mark: the stretch then ends at the last line written before the next "connected", or before the end of the record.
    """
    out, start, last = [], None, None
    for r in lines:
        kind, at = r.get("type"), r["recv_ms"]
        if kind == "connected":
            if start is not None and last is not None and last > start:
                out.append((start, last))
            start = at
        elif kind == "disconnected":
            if start is not None:
                out.append((start, at))
            start = None
        last = at
    if start is not None and last is not None and last > start:
        out.append((start, last))
    return out


def grid(lines: list[dict], cfg: dict = CONFIG) -> dict:
    """Liquidated dollars per symbol, side and 15-minute bar, and which bars lie wholly inside a covered stretch."""
    t0, t1, step = _ms(cfg["start"]), _ms(cfg["end"]), cfg["bar_s"] * 1000
    n = (t1 - t0) // step
    valid = np.zeros(n, bool)
    for a, z in coverage(lines):
        i, j = -(-(max(a, t0) - t0) // step), (min(z, t1) - t0) // step      # first bar starting at or after a; bars ending at or before z
        if j > i:
            valid[i:j] = True
    usd = {s: {side: np.zeros(n) for side in SIDES} for s in cfg["symbols"]}
    for r in lines:
        if "type" in r or r.get("symbol") not in usd or not t0 <= r["ts"] < t1:
            continue
        usd[r["symbol"]][r["side"]][(r["ts"] - t0) // step] += r["usd"]
    return {"t0": t0, "valid": valid, "usd": usd}


def bursts(x: np.ndarray, valid: np.ndarray, cfg: dict = CONFIG) -> np.ndarray:
    """Bars whose liquidated dollars are positive and at or above the 99th percentile of the covered bars among the 2,880 before."""
    out, w = np.zeros(len(x), bool), cfg["baseline_bars"]
    for t in np.flatnonzero(valid & (x > 0)):
        past = x[max(0, t - w):t][valid[max(0, t - w):t]]
        if len(past) >= cfg["min_baseline"]:
            out[t] = x[t] >= np.percentile(past, cfg["percentile"])
    return out


def events(burst: np.ndarray, valid: np.ndarray, cfg: dict = CONFIG) -> np.ndarray:
    """Bursts with no burst in the 16 bars before. Those 16 bars must all be covered, or the quiet cannot be known."""
    out, q = np.zeros(len(burst), bool), cfg["quiet_bars"]
    for t in np.flatnonzero(burst):
        out[t] = t >= q and valid[t - q:t].all() and not burst[t - q:t].any()
    return out


def find(lines: list[dict], cfg: dict = CONFIG) -> dict:
    g = grid(lines, cfg)
    ev = {s: {side: events(bursts(g["usd"][s][side], g["valid"], cfg), g["valid"], cfg) for side in SIDES} for s in cfg["symbols"]}
    return {**g, "events": ev}


def count(directory: Path, cfg: dict = CONFIG, now_ms: int | None = None) -> dict:
    """Events per side so far and the share of elapsed bars that were covered. No price is read."""
    f = find(read_record(directory, cfg), cfg)
    now_ms = int(datetime.now(UTC).timestamp() * 1000) if now_ms is None else now_ms
    elapsed = int(min(len(f["valid"]), max(0, (now_ms - f["t0"]) // (cfg["bar_s"] * 1000))))
    by_side = {side: int(sum(f["events"][s][side].sum() for s in cfg["symbols"])) for side in SIDES}
    due = min(by_side.values()) >= cfg["run_at_events"] or now_ms >= _ms(cfg["run_by"])
    return {"events": by_side, "covered_bars": int(f["valid"][:elapsed].sum()), "elapsed_bars": elapsed,
            "covered_share": float(f["valid"][:elapsed].mean()) if elapsed else None, "run_due": bool(due)}


def fetch_opens(symbol: str, cfg: dict = CONFIG, read=bybit._read) -> np.ndarray:
    """Open of every 15-minute bar of the window, NaN where the exchange returns none. Nothing before `start` is asked for."""
    t0, t1, step = _ms(cfg["start"]), _ms(cfg["end"]), cfg["bar_s"] * 1000
    if cfg["start"] < "2027-01-01":
        raise ValueError("2026 is the untouched final segment; it is not fetched")
    out, at = np.full((t1 - t0) // step, np.nan), t0
    while at < t1:
        end = min(at + 1000 * step, t1) - 1
        url = f"{bybit.API}/kline?category=linear&symbol={urllib.parse.quote(symbol)}&interval=15&start={at}&end={end}&limit=1000"
        for r in json.loads(read(url))["result"].get("list", []):
            if t0 <= int(r[0]) < t1:
                out[(int(r[0]) - t0) // step] = float(r[1])
        at = end + 1
    return out


def forward(open_: np.ndarray, k: int) -> np.ndarray:
    """Return from the open of the next bar to the open k bars after it; NaN where a price is missing."""
    out = np.full(len(open_), np.nan)
    n = len(open_) - k - 1
    if n > 0:
        out[:n] = open_[1 + k:] / open_[1:1 + n] - 1
    return out


def pooled_boot(ret: np.ndarray, flag: np.ndarray, block: np.ndarray, cfg: dict = CONFIG) -> dict:
    """Mean return after events minus the mean over all covered bars, resampling whole calendar blocks across symbols together."""
    obs = float(ret[flag].mean() - ret.mean())
    _, inv = np.unique(block, return_inverse=True)
    k = inv.max() + 1
    sf, nf = np.bincount(inv, weights=ret * flag, minlength=k), np.bincount(inv, weights=flag.astype(float), minlength=k)
    sa, na = np.bincount(inv, weights=ret, minlength=k), np.bincount(inv, minlength=k).astype(float)
    idx = np.random.default_rng(cfg["seed"]).integers(0, k, size=(cfg["bootstrap_n"], k))
    with np.errstate(invalid="ignore", divide="ignore"):
        d = sf[idx].sum(axis=1) / nf[idx].sum(axis=1) - sa[idx].sum(axis=1) / na[idx].sum(axis=1)
    d = d[np.isfinite(d)]
    lo, hi = np.percentile(d, [2.5, 97.5])
    g = len(np.unique(block[flag]))      # weeks with events: with few of them the resampled p is too small, so the t one is reported beside it
    t = stats.t_tail(obs / (d.std(ddof=1) * np.sqrt(g / (g - 1))), g - 1) if g > 1 and d.std(ddof=1) > 0 else None
    return {"event_blocks": int(g), "p_t": t, "diff": obs, "ci_low": float(lo), "ci_high": float(hi), "p": float(((np.abs(d - obs) >= abs(obs) - 1e-18).sum() + 1) / (len(d) + 1))}


def verdict(cell: dict, cfg: dict = CONFIG) -> str:
    if cell["events"] < cfg["min_events"] or "diff" not in cell:
        return "데이터 부족"
    return "패턴 지지" if cell.get("p_holm") is not None and cell["p_holm"] < cfg["alpha"] else "근거 부족"


def evaluate(found: dict, opens: dict[str, np.ndarray], cfg: dict = CONFIG) -> list[dict]:
    valid, week = found["valid"], np.arange(len(found["valid"])) // (cfg["block_days"] * 86400 // cfg["bar_s"])
    cells = []
    for side in SIDES:
        for k in cfg["horizons"]:
            ret, flag, block, per = [], [], [], {}
            for s in cfg["symbols"]:
                r = forward(opens[s], k)
                ok = valid & np.isfinite(r)
                ret.append(r[ok]); flag.append(found["events"][s][side][ok]); block.append(week[ok])
                e = found["events"][s][side] & ok
                per[s] = {"events": int(e.sum()), "mean": float(r[e].mean()) if e.any() else None}
            ret, flag, block = np.concatenate(ret), np.concatenate(flag), np.concatenate(block)
            cell = {"side": side, "horizon_bars": k, "events": int(flag.sum()), "bars": int(len(ret)), "by_symbol": per}
            if cell["events"] and cell["bars"] > cell["events"]:
                cell.update({"mean_events": float(ret[flag].mean()), "mean_all": float(ret.mean()), **pooled_boot(ret, flag, block, cfg)})
            cells.append(cell)
    for c, adj in zip(cells, stats.holm([c.get("p", 1.0) for c in cells])):
        if "p" in c:
            c["p_holm"] = adj
    for c in cells:
        c["verdict"] = verdict(c, cfg)
    return cells


def run(directory: Path, cfg: dict = CONFIG, now_ms: int | None = None, read=bybit._read) -> dict:
    state = count(directory, cfg, now_ms)
    if not state["run_due"]:
        raise RuntimeError(f"EXP-035 runs once, at {cfg['run_at_events']} events per side or on {cfg['run_by']}; so far {state['events']}")
    found = find(read_record(directory, cfg), cfg)
    opens = {s: fetch_opens(s, cfg, read) for s in cfg["symbols"]}
    return {"config": cfg, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "record": state, "cells": evaluate(found, opens, cfg)}


def _pc(x, d: int = 3) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    rec = res["record"]
    L = ["# EXP-035 큰 청산 뒤의 수익률", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 48절. 예측 연구이며 전략 실험이 아니다. 2026년 기록은 쓰지 않았다.",
         f"기록된 15분 칸 {rec['covered_bars']:,}개, 지나간 칸의 {rec['covered_share'] * 100:.1f}%. 나머지는 기록이 끊겨 쓰지 않았다.", "",
         "| 청산된 쪽 | 보유 | 사건 | 사건 뒤 평균 | 전체 평균 | 차이 | 95% 구간 | p (Holm) | 판정 | t 분포 p (주 수) |", "|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        head = f"| {'매수 포지션' if c['side'] == 'long' else '매도 포지션'} | {c['horizon_bars'] * 15 // 60}시간 | {c['events']:,} "
        if "diff" not in c:
            L.append(head + f"| – | – | – | – | – | {c['verdict']} | – |")
            continue
        L.append(head + f"| {_pc(c['mean_events'])} | {_pc(c['mean_all'])} | {_pc(c['diff'])} | {_pc(c['ci_low'])} ~ {_pc(c['ci_high'])} | {c['p']:.3f} ({c['p_holm']:.3f}) | {c['verdict']} | {'–' if c['p_t'] is None else format(c['p_t'], '.3f')} ({c['event_blocks']}) |")
    L += ["", "수익률은 부호를 바꾸지 않았다. 양수면 가격이 올랐다. t 분포 p는 보정하지 않은 값이고 판정에 쓰지 않는다. 비교 대상이 모든 봉이라 급변 뒤의 평범한 되돌림도 차이로 잡힌다(48절의 주의).", "", "## 종목별", "", "| 청산된 쪽 | 보유 | " + " | ".join(s.removesuffix("USDT") for s in res["config"]["symbols"]) + " |",
          "|---|---|" + "---|" * len(res["config"]["symbols"])]
    for c in res["cells"]:
        L.append(f"| {'매수 포지션' if c['side'] == 'long' else '매도 포지션'} | {c['horizon_bars'] * 15 // 60}시간 | "
                 + " | ".join(f"{_pc(v['mean'])} ({v['events']})" for v in c["by_symbol"].values()) + " |")
    return "\n".join(L + [""])


def main(data: Path, out_dir: Path) -> dict:
    res = run(Path(data) / "raw" / "bybit" / "liquidations")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
