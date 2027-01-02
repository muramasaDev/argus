"""EXP-059: what follows the chart patterns on perpetuals, bearish ones sold and bullish ones bought, hourly bars 2021 to 2025.

Registered in docs/research/EXPERIMENTS.md section 74 before this file existed and before any hourly bar was downloaded.
The detector, the exits, the statistics and the verdict are EXP-015's. What differs: the market, its costs, settled
funding, and the short side. A short is simulated on negated prices, so both directions run through the same exit code.
"""
from __future__ import annotations

import io
import json
import urllib.error
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from argus import stats
from argus.analysis import patterns
from argus.data import binance
from argus.experiments import exp015, exp030, exp052

HOUR_MS = 3_600_000
EPOCH = date(1970, 1, 1)
CONFIG = {
    "id": "EXP-059",
    "segments": {"dev": ["2021-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "top": 30, "threshold": 0.02, "limit": 48, "sides": ["short", "long"], "cells": ["H", "D", "I"],
    "fee": 0.00055, "slip": 0.0003, "control_seed": 20270102,
    "leverages": [1, 3, 5, 10, 20], "mmr_major": 0.005, "mmr": 0.025, "majors": ["BTCUSDT", "ETHUSDT"],
    "bootstrap_n": 5000, "seed": 20261229, "min_trades": 300, "alpha": 0.05,      # the names exp015 reads
}
CELL_KO = {("short", "H"): "하모닉 하락형 매도", ("short", "D"): "이중 천장 매도", ("short", "I"): "헤드앤숄더 매도",
           ("long", "H"): "하모닉 상승형 매수", ("long", "D"): "이중 바닥 매수", ("long", "I"): "역헤드앤숄더 매수"}


# ---- data ----

def hourly_path(root: Path, symbol: str, month: str) -> Path:
    return Path(root) / "external" / "binance" / "um_1h" / symbol / f"{symbol}-1h-{month}.zip"


def pools(data: Path, cfg: dict = CONFIG) -> dict[date, set[str]]:
    """day -> the contracts traded that day: EXP-052's conditions, then the largest by 30-day mean quote volume."""
    c52 = exp052.CONFIG
    folder = binance.um_daily_path(data, "X", "2020-01").parent.parent
    bars = {d.name: b for d in sorted(folder.iterdir()) if d.is_dir() and exp030.in_universe(d.name, c52) and (b := exp030.read_bars(data, d.name))}
    p = exp030.panel(bars, {}, c52)
    return top_by_day(p, cfg)


def top_by_day(p: dict, cfg: dict = CONFIG) -> dict[date, set[str]]:
    lo, hi = cfg["segments"]["dev"][0], cfg["segments"]["val"][1]
    w, out = exp052.CONFIG["window_days"], {}
    for d, day in enumerate(p["days"]):
        if lo <= day < hi:
            idx = exp052.pool(p, d)
            mean = p["volume"][d - w:d, idx].mean(axis=0) if len(idx) else np.array([])
            out[date.fromisoformat(day)] = {p["symbols"][idx[k]] for k in np.lexsort((idx, -mean))[:cfg["top"]]}
    return out


def months_needed(pool: dict[date, set[str]]) -> dict[str, list[str]]:
    """symbol -> every month from the one before its first pool day to its last pool day."""
    span: dict[str, list[date]] = {}
    for d, names in pool.items():
        for s in names:
            a = span.setdefault(s, [d, d])
            a[0], a[1] = min(a[0], d), max(a[1], d)
    out = {}
    for s, (a, z) in span.items():
        m, months = (a.replace(day=1) - timedelta(days=1)).replace(day=1), []
        while m <= z:
            months.append(m.strftime("%Y-%m"))
            m = (m + timedelta(days=32)).replace(day=1)
        out[s] = months
    return out


def fetch(data: Path, need: dict[str, list[str]], workers: int = 4) -> dict:
    """Download the monthly hourly bars that are not on disk. A month the site does not have is marked."""
    jobs = [(s, m) for s, ms in need.items() for m in ms if not hourly_path(data, s, m).exists() and not hourly_path(data, s, m).with_suffix(".missing").exists()]
    if any(m[:4] >= "2026" for _, m in jobs):
        raise ValueError("2026 is the untouched final segment; it is not fetched")

    def one(job: tuple[str, str]) -> int:
        s, m = job
        p = hourly_path(data, s, m)
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            with binance._open(f"{binance.UM_BASE}/{s}/1h/{p.name}", timeout=60) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            p.with_suffix(".missing").write_text("404", encoding="utf-8")
            return 0
        p.write_bytes(body)
        return 1
    with ThreadPoolExecutor(workers) as ex:
        got = sum(ex.map(one, jobs))
    return {"asked": len(jobs), "downloaded": got, "absent": len(jobs) - got}


def load_hours(data: Path, symbol: str, months: list[str]) -> dict:
    """Existing hourly bars in order; slot is the hour since 1970. Bars of 2026 are dropped."""
    rows = {}
    end = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp() * 1000)
    for m in months:
        p = hourly_path(data, symbol, m)
        if not p.exists():
            continue
        with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
            for line in z.read(z.namelist()[0]).decode("ascii", "replace").splitlines():
                c = line.split(",")
                if len(c) < 5 or not c[0].strip().isdigit():
                    continue
                t = int(c[0])
                t = t // 1000 if t > 10**14 else t
                if t < end:
                    rows[t // HOUR_MS] = tuple(float(x) for x in c[1:5])
    slots = sorted(rows)
    a = np.array([rows[s] for s in slots], dtype=float).reshape(len(slots), 4)
    return {"open": a[:, 0], "high": a[:, 1], "low": a[:, 2], "close": a[:, 3], "slot": np.array(slots, dtype=np.int64)}


# ---- one trade ----

def facing(b: dict, side: str) -> dict:
    """The bars as the exit code sees them: a short's prices are negated, so its stop lies below and its target above."""
    return b if side == "long" else {"open": -b["open"], "high": -b["low"], "low": -b["high"], "close": -b["close"], "slot": b["slot"]}


def net(side: str, entry: float, exit_px: float, funding: float, slip: float, cfg: dict = CONFIG) -> float:
    """Return on the entry notional after fee, slippage on both legs and funding. A short receives a positive rate."""
    sign, cost = (1 if side == "long" else -1), cfg["fee"] + slip
    return sign * (exit_px / entry - 1) - cost * (1 + exit_px / entry) - sign * funding


def funded(f: tuple[np.ndarray, np.ndarray], a: int, z: int) -> float:
    """Sum of the rates settled after hour a and up to hour z."""
    return float(f[1][np.searchsorted(f[0], a, "right"):np.searchsorted(f[0], z, "right")].sum())


def liquidated(fb: dict, i: int, t: dict, stop: float, mmr: float, cfg: dict = CONFIG) -> dict[int, bool]:
    """Per leverage, whether the liquidation price was touched no later than the exit. A nearer stop rules it out."""
    entry, j = fb["open"][i], t["exit_bar"]
    at_open = j > i and t["exit_px"] == fb["open"][j]
    worst = min(fb["low"][i:j if at_open else j + 1].min(), fb["open"][j])
    size, out = abs(entry), {}
    for lev in cfg["leverages"]:
        gap = 1 / lev - mmr
        out[lev] = bool((entry - stop) / size > gap and (entry - worst) / size >= gap)
    return out


def trades(symbol: str, b: dict, sigs: dict[str, list[dict]], allowed, funding: tuple, rng, cfg: dict = CONFIG) -> tuple[list[dict], dict]:
    """Every pattern trade of one contract with its matched control, and the dropped signals by reason."""
    dropped = dict.fromkeys(("no_next_bar", "not_in_pool", "no_levels", "already_past_level", "position_open", "data_ended"), 0)
    day = [EPOCH + timedelta(hours=int(s)) for s in b["slot"]]
    month = np.array([d.year * 12 + d.month for d in day])
    ok = {d: allowed(d) for d in set(day)}
    can_enter = np.array([k > 0 and b["slot"][k] == b["slot"][k - 1] + 1 and ok[day[k]] for k in range(len(day))], dtype=bool)
    mmr = cfg["mmr_major"] if symbol in cfg["majors"] else cfg["mmr"]
    out = []
    for side in cfg["sides"]:
        fb, sign, busy = facing(b, side), 1 if side == "long" else -1, {}

        def result(i: int, t: dict, slip: float) -> float:
            return net(side, b["open"][i], sign * t["exit_px"], funded(funding, int(b["slot"][i]), int(b["slot"][t["exit_bar"]])), slip, cfg)
        for s in sorted(sigs[side], key=lambda x: x["bar"]):
            i = exp015.next_bar(b, s["bar"])
            why = None
            if i is None:
                why = "no_next_bar"
            elif not ok[day[i]]:
                why = "not_in_pool"
            elif s["target"] is None or s["stop"] is None:
                why = "no_levels"
            elif not sign * s["stop"] < fb["open"][i] < sign * s["target"]:
                why = "already_past_level"
            elif busy.get(s["cell"], -1) >= i:
                why = "position_open"
            if why:
                dropped[why] += 1
                continue
            entry, target, stop = fb["open"][i], sign * s["target"], sign * s["stop"]
            t = exp015.simulate(fb, i, target, stop, cfg["limit"])
            if t is None:
                dropped["data_ended"] += 1
                continue
            busy[s["cell"]] = t["exit_bar"]
            row = {"symbol": symbol, "side": side, "cell": s["cell"], "name": s["name"], "day": day[i], "reason": t["reason"], "bars": t["bars"],
                   "net": result(i, t, cfg["slip"]), "net2": result(i, t, 2 * cfg["slip"]), "liq": liquidated(fb, i, t, stop, mmr, cfg), "control": None}
            pick = np.flatnonzero(can_enter & (month == month[i]))
            if len(pick):
                k = int(rng.choice(pick))
                c = exp015.simulate(fb, k, fb["open"][k] * target / entry, fb["open"][k] * stop / entry, cfg["limit"])
                if c is not None:
                    row["control"] = result(k, c, cfg["slip"])
            out.append(row)
    return out, dropped


# ---- the run ----

def summarise(rows: list[dict], cfg: dict = CONFIG) -> dict:
    s = exp015.summarise(rows, cfg)
    if rows:
        s["liquidated"] = {str(lev): sum(r["liq"][lev] for r in rows) / len(rows) for lev in cfg["leverages"]}
    return s


def run(data: Path, log=print) -> dict:
    cfg = CONFIG
    pool = pools(data, cfg)
    need = months_needed(pool)
    log(f"contracts {len(need)}, files {sum(map(len, need.values()))}")
    log(f"hourly files: {fetch(data, need)}")
    rng = np.random.default_rng(cfg["control_seed"])
    rows, dropped, no_bars, no_funding = [], {}, [], 0
    for n, (s, months) in enumerate(sorted(need.items())):
        b = load_hours(data, s, months)
        if len(b["slot"]) < 100:
            no_bars.append(s)
            continue
        bull, bear = exp015.signals(patterns.detect(b["open"], b["high"], b["low"], b["close"], ("harmonic", "classical"), {"threshold": cfg["threshold"]}))
        f = binance.funding(data, s, months)
        fund = (np.array([round(t / HOUR_MS) for t, _ in f], dtype=np.int64), np.array([r for _, r in f], dtype=float))
        have = {m for m in months if binance.funding_path(data, s, m).exists()}
        got, drop = trades(s, b, {"short": bear, "long": bull}, lambda d, s=s: s in pool.get(d, ()), fund, rng, cfg)
        no_funding += sum(r["day"].strftime("%Y-%m") not in have for r in got)
        rows += got
        for k, v in drop.items():
            dropped[k] = dropped.get(k, 0) + v
        if n % 25 == 0:
            log(f"{n + 1}/{len(need)} {s}: {len(rows)} trades so far")
    seg = {k: (date.fromisoformat(a), date.fromisoformat(z)) for k, (a, z) in cfg["segments"].items()}
    cells = [{"timeframe": "60m", "side": side, "cell": c,
              **{k: summarise([r for r in rows if r["side"] == side and r["cell"] == c and a <= r["day"] < z], cfg) for k, (a, z) in seg.items()}}
             for side in cfg["sides"] for c in cfg["cells"]]
    judge(cells, cfg)
    return {"config": cfg, "contracts": len(need), "no_bars": no_bars, "trades_without_funding_file": no_funding, "dropped": dropped, "cells": cells,
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}


def judge(cells: list[dict], cfg: dict = CONFIG) -> None:
    """Holm over all six registered cells: one without a p-value counts as p = 1. Then EXP-015's verdict."""
    nets = [c["val"].get("net") for c in cells]
    for n, adj in zip(nets, stats.holm([1.0 if n is None or n["p"] is None else n["p"] for n in nets])):
        if n is not None and n["p"] is not None:
            n["p_holm"] = adj
    for c in cells:
        c["verdict"] = exp015.verdict(c["val"], c["dev"], cfg)


def render(res: dict) -> str:
    pc = lambda x, d=3: "–" if x is None else f"{x * 100:+.{d}f}%"
    share = lambda x: f"{x * 100:.1f}%"
    L = ["# EXP-059 선물에서 차트 패턴 뒤의 손익 (바이낸스 USDT 무기한 1시간 봉)", "",
         f"계약 {res['contracts']}개, 계산 시각 {res['generated_at']}. 등록: [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 74절.", "",
         "건당 순수익률의 평균이다. 수수료, 미끄러짐, 펀딩비를 뺀 값이고 배율은 1배다.", "",
         "| 패턴 | 구간 | 거래 | 평균 (95% 구간) | p (Holm) | 미끄러짐 2배 | 대조군 | 차이 (p) | 승률 | 목표 / 손절 / 시간 | 판정 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k, ko in (("dev", "개발"), ("val", "검증")):
            v = c[k]
            if not v["trades"]:
                L.append(f"| {CELL_KO[c['side'], c['cell']]} | {ko} | 0 | – | – | – | – | – | – | – | {c['verdict'] if k == 'val' else ''} |")
                continue
            n, d = v["net"], v["vs_control"] or {"mean": None, "p": None}
            p = "–" if n["p"] is None else f"{n['p']:.3f}" + (f" ({n['p_holm']:.3f})" if "p_holm" in n else "")
            L.append(f"| {CELL_KO[c['side'], c['cell']]} | {ko} | {v['trades']:,} | {pc(n['mean'])} ({pc(n['ci_low'])} ~ {pc(n['ci_high'])}) | {p} | {pc(v['net_2x_slip'])} | {pc(v['control_mean'])} | "
                     f"{pc(d['mean'])} ({'–' if d['p'] is None else format(d['p'], '.3f')}) | {share(v['win_share'])} | {share(v['target_share'])} / {share(v['stop_share'])} / {share(v['time_share'])} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "## 손절이나 목표보다 먼저 강제 청산된 거래의 비율 (검증 구간, 판정 없음)", "",
          "| 패턴 | " + " | ".join(f"{x}배" for x in res["config"]["leverages"]) + " |", "|---|" + "---|" * len(res["config"]["leverages"])]
    L += [f"| {CELL_KO[c['side'], c['cell']]} | " + " | ".join(share(v) for v in c["val"]["liquidated"].values()) + " |" for c in res["cells"] if c["val"]["trades"]]
    d = res["dropped"]
    L += ["", "## 버린 신호", "", "| 다음 봉 없음 | 대상 밖 | 수준 없음 | 시가가 이미 수준 밖 | 보유 중 | 자료 끝 |", "|---|---|---|---|---|---|",
          "| " + " | ".join(f"{d.get(k, 0):,}" for k in ("no_next_bar", "not_in_pool", "no_levels", "already_past_level", "position_open", "data_ended")) + " |", "",
          f"펀딩비 파일이 없어 0으로 둔 거래: {res['trades_without_funding_file']:,}건. 봉이 없어 뺀 계약: {', '.join(res['no_bars']) or '없음'}."]
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path) -> dict:
    res = run(Path(data), lambda m: print(m, flush=True))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
