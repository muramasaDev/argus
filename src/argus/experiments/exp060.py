"""EXP-060: returns after a burst of liquidations in fifty altcoins, against bars that moved as far without one.

A forward prediction study on the terminal's own 2027 record. The symbols, the burst, the strata, the day of the single
run and the verdict were fixed in docs/research/EXPERIMENTS.md section 75 before the record was opened and before this
file was written. The burst and the event are those of EXP-035; only the comparison differs. `count` never reads a price.
"""
from __future__ import annotations

import json
import math
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import bybit
from argus.experiments import exp035
from argus.experiments.exp035 import SIDES, _ms, _pc, bursts, events, forward

CONFIG = {
    **exp035.CONFIG,
    "id": "EXP-060",
    "symbols": [s + "USDT" for s in (
        "ZEC MAGMA HYPE NEAR STRK ENA BICO BANANA WLD TAO 1000PEPE ADA BTW FARTCOIN VVV SUI PUMPFUN HOME POPCAT BAN US LINK BNB UNI AAVE "
        "QNT ONDO TRIA 1000TURBO LIT AVAX ARB POWER RIVER INJ M SKYAI1 LTC PIEVERSE PENGU TIA USELESS XMR HBAR APT TRUMP ZRO XLM C98 ICNT").split()],
    "start": "2027-01-03",
    "z_edges": [-6, -4, -3, -2, -1, -0.5, 0.5, 1, 2, 3, 4, 6],
    "min_controls": 30,
    "run_at_events": 1000,
    "run_at_blocks": 26,
    "min_events": 300,
    "min_blocks": 12,
    "round_trip_cost": 0.003,
    "seed": 20270102,
}


def read_lines(directory: Path, cfg: dict = CONFIG) -> Iterator[dict]:
    """The lines of `exp035.read_record`, one at a time: a year of two hundred contracts does not fit in memory."""
    first = datetime.fromtimestamp(_ms(cfg["start"]) / 1000 - 86400, UTC).strftime("%Y-%m-%d")
    for p in sorted(directory.glob("*.jsonl")):
        if first <= p.stem < cfg["end"]:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        yield json.loads(line)


def grid(lines: Iterable[dict], cfg: dict = CONFIG) -> dict:
    """Liquidated dollars per symbol, side and bar, and per symbol the bars that lie inside a stretch which had subscribed to it."""
    t0, t1, step = _ms(cfg["start"]), _ms(cfg["end"]), cfg["bar_s"] * 1000
    n = (t1 - t0) // step
    usd = {s: {side: np.zeros(n) for side in SIDES} for s in cfg["symbols"]}
    subscribed: dict[int, set] = {}      # arrival time of a "connected" mark -> the contracts it asked for

    def passing() -> Iterator[dict]:
        for r in lines:
            if r.get("type") == "connected":
                subscribed[r["recv_ms"]] = set(r.get("symbols", ()))
            elif "type" not in r and r.get("symbol") in usd and t0 <= r["ts"] < t1:
                usd[r["symbol"]][r["side"]][(r["ts"] - t0) // step] += r["usd"]
            yield r

    valid = {s: np.zeros(n, bool) for s in cfg["symbols"]}
    for a, z in exp035.coverage(passing()):
        i, j = -(-(max(a, t0) - t0) // step), (min(z, t1) - t0) // step
        for s in subscribed[a] & valid.keys() if j > i else ():
            valid[s][i:j] = True
    return {"t0": t0, "valid": valid, "usd": usd}


def find(lines: Iterable[dict], cfg: dict = CONFIG) -> dict:
    g = grid(lines, cfg)
    burst = {s: {side: bursts(g["usd"][s][side], g["valid"][s], cfg) for side in SIDES} for s in cfg["symbols"]}
    return {**g, "burst": burst, "events": {s: {side: events(burst[s][side], g["valid"][s], cfg) for side in SIDES} for s in cfg["symbols"]}}


def _block(n: int, cfg: dict) -> np.ndarray:
    return np.arange(n) // (cfg["block_days"] * 86400 // cfg["bar_s"])


def _state(f: dict, cfg: dict, now_ms: int | None) -> dict:
    now_ms = int(datetime.now(UTC).timestamp() * 1000) if now_ms is None else now_ms
    n = len(next(iter(f["valid"].values())))
    elapsed = int(min(n, max(0, (now_ms - f["t0"]) // (cfg["bar_s"] * 1000))))
    block = _block(n, cfg)
    ev = {side: int(sum(f["events"][s][side].sum() for s in cfg["symbols"])) for side in SIDES}
    weeks = {side: int(len(np.unique(np.concatenate([block[f["events"][s][side]] for s in cfg["symbols"]])))) for side in SIDES}
    due = (min(ev.values()) >= cfg["run_at_events"] and min(weeks.values()) >= cfg["run_at_blocks"]) or now_ms >= _ms(cfg["run_by"])
    share = float(np.mean([f["valid"][s][:elapsed].mean() for s in cfg["symbols"]])) if elapsed else None
    return {"events": ev, "blocks": weeks, "elapsed_bars": elapsed, "covered_share": share, "run_due": bool(due)}


def count(directory: Path, cfg: dict = CONFIG, now_ms: int | None = None) -> dict:
    """Events and weeks per side so far and the mean share of elapsed bars that were covered. No price is read."""
    return _state(find(read_lines(directory, cfg), cfg), cfg, now_ms)


def trailing_sum(x: np.ndarray, w: int) -> np.ndarray:
    """Sum of the w values before each position, fewer at the start; the position itself is left out."""
    c = np.concatenate([[0.0], np.cumsum(x, dtype=float)])
    t = np.arange(len(x))
    return c[t] - c[np.maximum(t - w, 0)]


def zscore(open_: np.ndarray, cfg: dict = CONFIG) -> np.ndarray:
    """Return of each bar over the standard deviation of the 2,880 before it; NaN with fewer than 2,000 of them."""
    r = np.full(len(open_), np.nan)
    r[:-1] = open_[1:] / open_[:-1] - 1
    ok = np.isfinite(r)
    v, w = np.where(ok, r, 0.0), cfg["baseline_bars"]
    n, s1, s2 = trailing_sum(ok, w), trailing_sum(v, w), trailing_sum(v * v, w)
    with np.errstate(invalid="ignore", divide="ignore"):
        sd = np.sqrt(np.maximum((s2 - s1 * s1 / n) / (n - 1), 0.0))
        return np.where((n >= cfg["min_baseline"]) & (sd > 0), r / sd, np.nan)


def quiet(burst: dict, valid: np.ndarray, cfg: dict = CONFIG) -> np.ndarray:
    """Bars that may serve as controls: covered with their 16 predecessors, and no burst of either side in those 17 bars."""
    q = cfg["quiet_bars"]
    out = valid & ~burst["long"] & ~burst["short"] & (trailing_sum(valid, q) == q) & (trailing_sum(burst["long"] | burst["short"], q) == 0)
    return out


def t_tail(t: float, df: int) -> float:
    """Two-sided p of Student's t. With t = sqrt(df) tan(a) the density is a power of the cosine, summed here at midpoints."""
    a, n = math.atan(abs(t) / math.sqrt(df)), 20_000
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(math.pi)
    return max(0.0, 1 - 2 * c * float(np.sum(np.cos((np.arange(n) + 0.5) * a / n) ** (df - 1))) * a / n)


def t_quantile(p: float, df: int) -> float:
    """The t whose two-sided tail is p."""
    lo, hi = 0.0, 1000.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if t_tail(mid, df) > p else (lo, mid)
    return hi


def matched_boot(ret: np.ndarray, flag: np.ndarray, ctrl: np.ndarray, z: np.ndarray, block: np.ndarray, cfg: dict = CONFIG) -> dict:
    """Mean over events of the return minus what the controls of the same stratum returned at the size of the event.

    That is the least-squares line of return on z through the controls of the stratum: inside one stratum the bars with
    liquidations are still the larger ones. Weeks are resampled for all symbols together, and each resample draws the lines anew. The spread of the resamples
    gives the standard error; p and interval come from Student's t on the number of weeks with events, as there are few of them. Events of a stratum with too few controls are left out and counted.
    """
    k = len(cfg["z_edges"]) + 1
    stratum = np.searchsorted(cfg["z_edges"], z, side="right")
    enough = np.bincount(stratum[ctrl], minlength=k) >= cfg["min_controls"]
    used = flag & enough[stratum]
    out = {"events": int(used.sum()), "dropped": int((flag & ~used).sum()), "blocks": int(len(np.unique(block[used]))),
           "controls": int(ctrl.sum()), "by_stratum": np.bincount(stratum[used], minlength=k).tolist()}
    if not used.any():
        return out
    names, inv = np.unique(block, return_inverse=True)
    b = len(names)

    def table(mask: np.ndarray, weights: np.ndarray | None = None) -> np.ndarray:
        return np.bincount(inv[mask] * k + stratum[mask], weights=None if weights is None else weights[mask], minlength=b * k).reshape(b, k).astype(float)

    sf, nf, zf = table(used, ret), table(used), table(used, z)
    sc, nc, zc, zz, rz = table(ctrl, ret), table(ctrl), table(ctrl, z), table(ctrl, z * z), table(ctrl, ret * z)

    def diff(w: np.ndarray) -> np.ndarray:      # w: how often each week is drawn, one row per resample
        a, n, m = w @ sf, w @ nf, w @ nc
        with np.errstate(invalid="ignore", divide="ignore"):
            r0, z0 = w @ sc / m, w @ zc / m
            var = w @ zz / m - z0 * z0
            slope = np.where(var > 1e-12, (w @ rz / m - r0 * z0) / var, 0.0)
            exp = np.where(n > 0, n * r0 + slope * (w @ zf - n * z0), 0.0)      # NaN when a drawn stratum has events and no control: that resample is not used
            return (a.sum(axis=1) - exp.sum(axis=1)) / n.sum(axis=1)

    obs = float(diff(np.ones((1, b)))[0])
    d = diff(np.random.default_rng(cfg["seed"]).multinomial(b, np.full(b, 1 / b), size=cfg["bootstrap_n"]).astype(float))
    d = d[np.isfinite(d)]
    g = out["blocks"]
    if g < 2 or len(d) < 2 or not (sd := float(d.std(ddof=1))) > 0:
        return out
    se = sd * math.sqrt(g / (g - 1))
    half = t_quantile(0.05, g - 1) * se
    return {**out, "mean_events": float(ret[used].mean()), "diff": obs, "se": se, "ci_low": obs - half, "ci_high": obs + half,
            "p": t_tail(obs / se, g - 1), "resamples": int(len(d))}


def verdict(cell: dict, cfg: dict = CONFIG) -> str:
    if cell["events"] < cfg["min_events"] or cell["blocks"] < cfg["min_blocks"] or "diff" not in cell:
        return "데이터 부족"
    return "패턴 지지" if cell["p_holm"] < cfg["alpha"] else "근거 부족"


def evaluate(found: dict, opens: dict[str, np.ndarray], cfg: dict = CONFIG) -> list[dict]:
    z = {s: zscore(opens[s], cfg) for s in cfg["symbols"]}
    calm = {s: quiet(found["burst"][s], found["valid"][s], cfg) for s in cfg["symbols"]}
    week = _block(len(next(iter(z.values()))), cfg)
    cells = []
    for side in SIDES:
        for h in cfg["horizons"]:
            parts, per = [], {}
            for s in cfg["symbols"]:
                r = forward(opens[s], h)
                ok = found["valid"][s] & np.isfinite(r) & np.isfinite(z[s])
                flag = found["events"][s][side] & ok
                parts.append((r[ok], flag[ok], (calm[s] & ok)[ok], z[s][ok], week[ok]))
                per[s] = int(flag.sum())
            ret, flag, ctrl, size, block = (np.concatenate(x) for x in zip(*parts))
            cell = {"side": side, "horizon_bars": h, **matched_boot(ret, flag, ctrl, size, block, cfg), "by_symbol": per}
            if flag.any():
                cell["diff_all_bars"] = float(ret[flag].mean() - ret.mean())      # the comparison of EXP-035, without a verdict
            cells.append(cell)
    for c, adj in zip(cells, stats.holm([c.get("p", 1.0) for c in cells])):
        if "p" in c:
            c["p_holm"] = adj
    for c in cells:
        c["verdict"] = verdict(c, cfg)
        c["beyond_cost"] = bool("diff" in c and abs(c["diff"]) > cfg["round_trip_cost"])
    return cells


def run(directory: Path, cfg: dict = CONFIG, now_ms: int | None = None, read=bybit._read) -> dict:
    found = find(read_lines(directory, cfg), cfg)
    state = _state(found, cfg, now_ms)
    if not state["run_due"]:
        raise RuntimeError(f"EXP-060 runs once, at {cfg['run_at_events']} events per side over {cfg['run_at_blocks']} weeks or on {cfg['run_by']}; "
                           f"so far {state['events']} over {state['blocks']}")
    opens = {s: exp035.fetch_opens(s, cfg, read) for s in cfg["symbols"]}
    return {"config": cfg, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "record": state,
            "no_price": [s for s in cfg["symbols"] if not np.isfinite(opens[s]).any()], "cells": evaluate(found, opens, cfg)}


def render(res: dict) -> str:
    rec, cfg = res["record"], res["config"]
    L = ["# EXP-060 알트코인의 큰 청산 뒤 수익률, 같은 크기로 움직인 봉과 비교", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 75절. 예측 연구이며 전략 실험이 아니다. 2026년 기록은 쓰지 않았다.",
         f"종목 {len(cfg['symbols'])}개, 지나간 15분 칸 가운데 기록된 비율은 종목 평균 {rec['covered_share'] * 100:.1f}%. 가격이 없는 종목: {', '.join(res['no_price']) or '없음'}.", "",
         "| 청산된 쪽 | 보유 | 사건 (주) | 사건 뒤 평균 | 비교 봉과 차이 | 95% 구간 | p (Holm) | 왕복 비용 | 판정 | 모든 봉과 차이 | 뺀 사건 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        head = f"| {'매수 포지션' if c['side'] == 'long' else '매도 포지션'} | {c['horizon_bars'] * cfg['bar_s'] // 3600}시간 | {c['events']:,} ({c['blocks']}) "
        if "diff" not in c:
            L.append(head + f"| – | – | – | – | – | {c['verdict']} | – | {c['dropped']} |")
            continue
        L.append(head + f"| {_pc(c['mean_events'])} | {_pc(c['diff'])} | {_pc(c['ci_low'])} ~ {_pc(c['ci_high'])} | {c['p']:.3f} ({c['p_holm']:.3f}) "
                 f"| {'넘음' if c['beyond_cost'] else '못 넘음'} | {c['verdict']} | {_pc(c['diff_all_bars'])} | {c['dropped']} |")
    e = cfg["z_edges"]
    L += ["", f"수익률은 부호를 바꾸지 않았다. 양수면 가격이 올랐다. 왕복 비용 가정은 {cfg['round_trip_cost'] * 100:.2f}%다.", "", "## 봉의 크기별 사건 수", "",
          "| 청산된 쪽 | 보유 | " + " | ".join([f"{e[0]} 미만", *(f"{a} ~ {b}" for a, b in zip(e, e[1:])), f"{e[-1]} 이상"]) + " |", "|---|---|" + "---|" * (len(e) + 1)]
    for c in res["cells"]:
        L.append(f"| {'매수 포지션' if c['side'] == 'long' else '매도 포지션'} | {c['horizon_bars'] * cfg['bar_s'] // 3600}시간 | " + " | ".join(str(x) for x in c["by_stratum"]) + " |")
    L += ["", "## 종목별 사건 수", "", "| 종목 | 매수 포지션 청산 | 매도 포지션 청산 |", "|---|---|---|"]
    first = {c["side"]: c["by_symbol"] for c in reversed(res["cells"])}      # the shortest horizon keeps the most events
    L += [f"| {s.removesuffix('USDT')} | {first['long'][s]} | {first['short'][s]} |" for s in cfg["symbols"]]
    return "\n".join(L + [""])


def main(data: Path, out_dir: Path) -> dict:
    if (out_dir / "results.json").exists():
        raise RuntimeError("EXP-060 has run; the registration allows one run")
    res = run(Path(data) / "raw" / "bybit" / "liquidations-alts")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
