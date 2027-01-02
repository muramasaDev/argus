"""EXP-024: the EXP-008 passive round trip on Bybit perpetuals whose tick is wide, at maker fees.

Registered in docs/research/EXPERIMENTS.md section 36 before any order-book file was replayed.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from argus.data import bybit
from argus.experiments import exp008

CONFIG = {
    "id": "EXP-024",
    "dev": ["2024-01", "2024-12"],
    "val": ["2025-01", "2025-12"],
    "min_tick": 0.0005,           # one tick as a share of price
    "min_turnover": 1_000_000,    # USDT, the day before
    "per_day": 3,
    "maker": 0.0002,
    "taker": 0.00055,
    "rule": {k: exp008.CONFIG[k] for k in ("grid_s", "entry_wait_s", "exit_wait_s", "gap_s")},
    "min_round_trips": 300,
    "min_symbol_days": 15,
    "bootstrap_n": 5000,
    "seed": 20261229,
}


def days(seg: str, cfg: dict = CONFIG) -> list[str]:
    (y0, m0), (y1, m1) = (map(int, x.split("-")) for x in cfg[seg])
    return [f"{y}-{m:02d}-01" for y in range(y0, y1 + 1) for m in range(1, 13) if (y, m) >= (y0, m0) and (y, m) <= (y1, m1)]


def pick(census: dict, day: str, cfg: dict = CONFIG) -> list[str]:
    """Symbols for one day: tick / yesterday's close and yesterday's turnover over the floors, largest turnover first."""
    prev = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    found = []
    for sym, c in census.items():
        bar = c["days"].get(prev)
        if bar and bar[0] > 0 and c["tick"] / bar[0] >= cfg["min_tick"] and bar[1] >= cfg["min_turnover"]:
            found.append((bar[1], sym))
    return [s for _, s in sorted(found, reverse=True)[: cfg["per_day"]]]


def net(trip: dict, cfg: dict = CONFIG) -> float:
    """Maker fee on the entry; maker on a limit exit, taker when the exit timed out and hit the bid."""
    return trip["exit_px"] / trip["entry_px"] - 1 - cfg["maker"] - (cfg["maker"] if trip["how"] == "limit" else cfg["taker"])


def replay_day(events, cfg: dict = CONFIG, strict: bool = False) -> dict:
    r = exp008.replay(events, {**exp008.CONFIG, **cfg["rule"]}, strict=strict)
    nets = [net(t, cfg) for t in r["trips"]]
    lim = [t["how"] == "limit" for t in r["trips"]]
    return {"attempts": r["attempts"], "entry_fills": r["entry_fills"], "aborted": r["aborted"], "nets": nets, "limit": lim}


def boot(groups: list[list[float]], cfg: dict = CONFIG) -> dict:
    """Mean over all trips with whole symbol-days resampled together; one-sided p for mean > 0."""
    groups = [g for g in groups if g]
    n = sum(len(g) for g in groups)
    if not n:
        return {"n": 0, "mean": None, "ci_low": None, "ci_high": None, "p": None, "groups": 0}
    sums, cnt = np.array([sum(g) for g in groups]), np.array([len(g) for g in groups])
    out = {"n": n, "mean": float(sums.sum() / n), "groups": len(groups), "ci_low": None, "ci_high": None, "p": None}
    if len(groups) >= 2:
        idx = np.random.default_rng(cfg["seed"]).integers(0, len(groups), size=(cfg["bootstrap_n"], len(groups)))
        means = sums[idx].sum(axis=1) / cnt[idx].sum(axis=1)
        lo, hi = np.percentile(means, [2.5, 97.5])
        out.update(ci_low=float(lo), ci_high=float(hi), p=float(((means <= 0).sum() + 1) / (len(means) + 1)))
    return out


def summarise(cells: list[dict], cfg: dict = CONFIG) -> dict:
    """`cells` are symbol-days of one segment, each with a normal and a strict replay."""
    out = boot([c["normal"]["nets"] for c in cells], cfg)
    nets = np.array([x for c in cells for x in c["normal"]["nets"]])
    lim = np.array([x for c in cells for x in c["normal"]["limit"]], dtype=bool)
    attempts, fills = sum(c["normal"]["attempts"] for c in cells), sum(c["normal"]["entry_fills"] for c in cells)
    strict = [x for c in cells for x in c["strict"]["nets"]]
    out.update(symbol_days=len(cells), attempts=attempts, entry_fill_rate=fills / attempts if attempts else None,
               limit_share=float(lim.mean()) if len(nets) else None,
               net_limit=float(nets[lim].mean()) if lim.any() else None, net_timeout=float(nets[~lim].mean()) if (~lim).any() else None,
               win_share=float((nets > 0).mean()) if len(nets) else None,
               strict_n=len(strict), strict_mean=float(np.mean(strict)) if strict else None)
    return out


def verdict(dev: dict, val: dict, cfg: dict = CONFIG) -> str:
    if val["n"] < cfg["min_round_trips"] or val["symbol_days"] < cfg["min_symbol_days"]:
        return "데이터 부족"
    if val["mean"] <= 0:
        return "기각"
    if val["p"] is not None and val["p"] < 0.05 and dev["mean"] is not None and dev["mean"] > 0 and val["strict_mean"] is not None and val["strict_mean"] > 0:
        return "모의투자 후보"
    return "근거 부족"


def census(data: Path, refresh: bool = False, log=print) -> dict:
    """Current tick size and 2023-12-25 .. 2025-12-31 daily (close, turnover) of every listed USDT perpetual, kept on disk."""
    path = Path(data) / "external" / "bybit" / "census.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for i, (sym, tick) in enumerate(sorted(bybit.tick_sizes().items())):
        bars = {**bybit.daily(sym, "2023-12-25", "2024-12-31"), **bybit.daily(sym, "2025-01-01", "2025-12-31")}
        out[sym] = {"tick": tick, "days": {d: list(v) for d, v in bars.items()}}
        if i % 100 == 0:
            log(f"census {i} {sym}", flush=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out), encoding="utf-8")
    return out


def run(data: Path, do_fetch: bool = False, log=print) -> dict:
    cfg = CONFIG
    cen = census(data, log=log)
    res = {"config": cfg, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "cells": [], "dropped": []}
    for seg in ("dev", "val"):
        for day in days(seg, cfg):
            for sym in pick(cen, day, cfg):
                if do_fetch:
                    bybit.fetch_day(data, sym, day)
                if not (bybit.ob_path(data, sym, day).exists() and bybit.trades_path(data, sym, day).exists()):
                    res["dropped"].append({"day": day, "symbol": sym, "why": "file missing"})
                    continue
                kept = Path(data) / "external" / "bybit" / "exp024" / f"{day}_{sym}.json"
                if kept.exists():                       # a finished symbol-day is not replayed again
                    res["cells" if "normal" in (cell := json.loads(kept.read_text(encoding="utf-8"))) else "dropped"].append(cell)
                    continue
                kept.parent.mkdir(parents=True, exist_ok=True)
                ev = lambda: bybit.events(data, sym, day)
                gap = bybit.min_gap(bybit.book_lines(bybit.ob_path(data, sym, day)))
                mid = next(((e[2][0][0] + e[3][0][0]) / 2 for e in ev() if e[1] == 0 and e[2] and e[3]), None)
                if not gap or not mid or gap / mid < cfg["min_tick"]:
                    res["dropped"].append({"day": day, "symbol": sym, "why": "real tick under the floor", "tick_bp": gap / mid * 1e4 if gap and mid else None})
                    kept.write_text(json.dumps(res["dropped"][-1]), encoding="utf-8")
                    continue
                cell = {"seg": seg, "day": day, "symbol": sym, "tick_bp": gap / mid * 1e4, "normal": replay_day(ev(), cfg), "strict": replay_day(ev(), cfg, strict=True)}
                res["cells"].append(cell)
                kept.write_text(json.dumps(cell), encoding="utf-8")
                n = cell["normal"]["nets"]
                log(f"{day} {sym} tick {cell['tick_bp']:.1f}bp trips {len(n)} mean {np.mean(n) * 1e4 if n else float('nan'):+.1f}bp", flush=True)
    res["dev"] = summarise([c for c in res["cells"] if c["seg"] == "dev"], cfg)
    res["val"] = summarise([c for c in res["cells"] if c["seg"] == "val"], cfg)
    res["verdict"] = verdict(res["dev"], res["val"], cfg)
    return res


def _bp(x, d=1):
    return "–" if x is None else f"{x * 1e4:+.{d}f}bp"


def _pc(x):
    return "–" if x is None else f"{x:.0%}"


def render(res: dict) -> str:
    c = res["config"]
    L = ["# EXP-024 호가 단위가 넓은 무기한 선물의 지정가 왕복 (메이커 수수료)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 36절. 바이비트 공개 과거 호가·체결, 매월 1일(UTC) 하루. 2026년은 쓰지 않았다.",
         f"수수료: 지정가 {c['maker']:.2%}, 시간 초과 시장가 청산 {c['taker']:.3%}. 판정: **{res['verdict']}**", "",
         "| 구간 | 종목·날 | 시도 | 진입 체결률 | 왕복 | 평균 | 95% 구간 | p | 지정가 청산 비율 | 지정가 청산 평균 | 시간 초과 평균 | 이익 비율 | 엄격한 체결: 왕복 | 엄격한 체결: 평균 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for seg, name in (("dev", "개발 (2024)"), ("val", "검증 (2025)")):
        s = res[seg]
        L.append(f"| {name} | {s['symbol_days']} | {s['attempts']} | {_pc(s['entry_fill_rate'])} | {s['n']} | {_bp(s['mean'])} | {_bp(s['ci_low'])} ~ {_bp(s['ci_high'])} | "
                 f"{'–' if s['p'] is None else format(s['p'], '.3f')} | {_pc(s['limit_share'])} | {_bp(s['net_limit'])} | {_bp(s['net_timeout'])} | {_pc(s['win_share'])} | {s['strict_n']} | {_bp(s['strict_mean'])} |")
    L += ["", "## 종목·날별", "", "| 날짜 | 종목 | 실제 호가 단위 | 시도 | 진입 체결 | 왕복 | 평균 | 엄격한 체결 평균 |", "|---|---|---|---|---|---|---|---|"]
    for x in res["cells"]:
        n, s = x["normal"]["nets"], x["strict"]["nets"]
        L.append(f"| {x['day']} | {x['symbol']} | {x['tick_bp']:.1f}bp | {x['normal']['attempts']} | {x['normal']['entry_fills']} | {len(n)} | {_bp(float(np.mean(n)) if n else None)} | {_bp(float(np.mean(s)) if s else None)} |")
    L += ["", "버린 종목·날: " + (", ".join(f"{d['day']} {d['symbol']} ({'파일 없음' if d['why'] == 'file missing' else '실제 호가 단위 ' + format(d.get('tick_bp') or 0, '.1f') + 'bp'})" for d in res["dropped"]) or "없음") + ".",
          "", "지연 0을 가정했다. 대상은 현재 상장된 종목과 현재 호가 단위로 골랐고, 그날 호가로 실제 단위를 확인했다. 한 달에 하루만 본다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, fetch: bool = False) -> dict:
    res = run(data, do_fetch=fetch)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
