"""EXP-057: the EXP-055 book rules on the bars and funding already on disk, 2021 to 2025, at 1x and 10x.

Registered in docs/research/EXPERIMENTS.md section 72 before this file existed. The daily change of the 1x book with
the three conditions is tested; the 10x book and the books without the conditions are described. Nothing is downloaded
and 2026 is never read. The rules of EXP-055 are not changed by what comes out here.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from argus import combo
from argus.experiments import exp009, exp030, exp038, exp051, exp053, exp054

CONFIG = {
    "id": "EXP-057",
    "segments": {"dev": ["2021-01-01", "2023-12-31"], "val": ["2024-01-01", "2025-12-31"]},
    "universe": 30, "min_listed_days": 180, "max_positions": 10, "slots": 50, "leverages": [1, 10],
    "fee": 0.00055, "seed": 10_000.0, "min_notional": 5.0,
    "mmr_major": 0.005, "mmr": 0.025, "majors": ["KRW-BTC", "KRW-ETH"],
    "excluded_bases": exp030.CONFIG["excluded_bases"], "contract_forms": exp053.CONFIG["contract_forms"],
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261231}, "alpha": 0.05,
}
SEGMENT_KO = {"dev": "개발 (2021~2023)", "val": "검증 (2024~2025)"}
FIELDS = ("open", "high", "low", "close", "volume")


# ---- data on the Upbit panel's days and markets ----

def grid(p: dict, bars: dict[str, dict], quote: dict[str, dict], funding: dict[str, dict], cfg: dict = CONFIG) -> dict:
    """Perpetual bars, quote volume, funding, score and the row of each contract's first bar. Missing bars stay missing."""
    row = {d.strftime("%Y-%m-%d"): i for i, d in enumerate(p["dates"])}
    n, m = len(row), len(p["markets"])
    g = {k: np.full((n, m), np.nan) for k in (*FIELDS, "quote", "funding", "score")}
    first = np.full(m, n)
    for j, market in enumerate(p["markets"]):
        s = exp053.contract(market, set(bars), cfg)
        if s is None:
            continue
        for day, x in bars[s].items():
            if day in row:
                for k, v in zip(FIELDS, x):
                    g[k][row[day], j] = v
        for name, src in (("quote", quote), ("funding", funding)):
            for day, v in src.get(s, {}).items():
                if day in row:
                    g[name][row[day], j] = v
        ok = ~np.isnan(g["close"][:, j])
        if ok.any():
            first[j] = int(np.flatnonzero(ok)[0])
        if ok.sum() > combo.WARMUP:
            g["score"][ok, j] = combo.score(combo.votes(*(g[k][ok, j] for k in FIELDS)))
    return {"days": list(row), "markets": list(p["markets"]), "first": first, **g}


# ---- the day's decision ----

def decide(p: dict, g: dict, d: int, conditions: bool = True, cfg: dict = CONFIG) -> list[tuple[int, int]]:
    """(market, side) allowed at the open of day d, in the order places are given out. Uses nothing later than day d-1's close."""
    if d < 1:
        return []
    members, sig = exp051.signal(p, d, exp051.universe(p, d))
    top = set(exp051.fifths(members, sig)[4].tolist()) if len(members) >= exp051.CONFIG["min_names"] else set()
    pool = [int(j) for j in members if g["open"][d, j] > 0 and np.isfinite(g["close"][d - 1, j]) and np.isfinite(g["quote"][d - 1, j])
            and d - g["first"][j] >= cfg["min_listed_days"]]
    pool = sorted(pool, key=lambda j: (-g["quote"][d - 1, j], j))[:cfg["universe"]]
    out = []
    for j in pool:
        x, f = g["score"][d - 1, j], g["funding"][d - 1, j]
        if np.isnan(x) or x == 0:
            continue
        side = 1 if x > 0 else -1
        if conditions and ((side > 0 and j in top) or (side < 0 and not f >= 0)):      # an unknown funding is not zero or more
            continue
        first = 0 if conditions and side < 0 and j in top else 1
        out.append((first, -abs(x), -g["quote"][d - 1, j], j, side))
    return [(j, side) for *_, j, side in sorted(out)]


# ---- the book ----

def book(g: dict, plan: dict[int, list], lo: int, hi: int, leverage: float, fee: float, cfg: dict = CONFIG) -> dict:
    """One isolated-margin book over days [lo, hi]: closed and opened at the open, liquidated inside the day, marked at the close."""
    cash, pos = cfg["seed"], {}
    fees = fund = 0.0
    hits = opens = 0
    legs = {1: 0.0, -1: 0.0}
    curve = []

    def back(q, px):
        return max(0.0, q["margin"] + q["side"] * q["qty"] * (px - q["entry"]))

    def close(j, px):
        nonlocal cash, fees
        q = pos.pop(j)
        paid = min(q["qty"] * px * fee, back(q, px))
        cash += back(q, px) - paid
        fees += paid
        legs[q["side"]] += back(q, px) - paid - q["paid_in"]

    for t in range(lo, hi + 1):
        o, c = g["open"][t], g["close"][t]
        high, low = g.get("liq_high", g["high"])[t], g.get("liq_low", g["low"])[t]      # traded prices unless told otherwise
        want = dict(plan.get(t, []))
        for j in list(pos):
            if np.isnan(o[j]):
                close(j, pos[j]["last"])                     # the contract stopped trading: out at its last close
            elif want.get(j) != pos[j]["side"]:
                close(j, o[j])
        for j, side in plan.get(t, []):
            if len(pos) >= cfg["max_positions"]:
                break
            if j in pos:
                continue
            worth = cash + sum(back(q, o[i]) for i, q in pos.items())
            margin = min(worth / cfg["slots"], cash / (1 + leverage * fee))
            if margin * leverage < cfg["min_notional"]:
                continue
            paid = margin * leverage * fee
            cash -= margin + paid
            fees += paid
            opens += 1
            mmr = cfg["mmr_major"] if g["markets"][j] in cfg["majors"] else cfg["mmr"]
            pos[j] = {"side": side, "qty": margin * leverage / o[j], "entry": o[j], "margin": margin, "paid_in": margin + paid, "last": o[j],
                      "liq": exp038.liquidation_price(side, o[j], leverage, mmr)}
        for j in list(pos):
            q = pos[j]
            if (low[j] <= q["liq"]) if q["side"] > 0 else (high[j] >= q["liq"]):
                hits += 1
                legs[q["side"]] -= q["paid_in"]
                del pos[j]
                continue
            f = g["funding"][t, j]
            paid = q["side"] * q["qty"] * o[j] * (0.0 if np.isnan(f) else f)
            q["margin"] -= paid                               # isolated margin: funding settles against the position
            fund += paid
            q["last"] = c[j]
        curve.append(cash + sum(back(q, q["last"]) for q in pos.values()))
    for q in pos.values():
        legs[q["side"]] += back(q, q["last"]) - q["paid_in"]
    eq = np.asarray(curve)
    before = np.concatenate(([cfg["seed"]], eq[:-1]))
    return {"leverage": leverage, "returns": np.where(before > 0, eq / np.where(before > 0, before, 1.0) - 1, 0.0), "final": float(eq[-1]), "liquidations": hits,
            "opens": opens, "fees": float(fees), "funding": float(fund), "long_pnl": float(legs[1]), "short_pnl": float(legs[-1])}


def verdict(segments: dict, cfg: dict = CONFIG) -> str:
    """Section 72's table, on the 1x book with the conditions."""
    val, dev = segments["val"], segments["dev"]
    if val["tested"]["mean"] <= 0:
        return "기각"
    if val["tested"]["p"] < cfg["alpha"] and dev["tested"]["mean"] > 0 and val["double_fee"]["mean"] > 0:
        return "지지"
    return "근거 부족"


def evaluate(p: dict, g: dict, cfg: dict = CONFIG) -> dict:
    out = {"segments": {}}
    for name, seg in cfg["segments"].items():
        s = exp030._slice(g["days"], seg)
        lo, hi = s.start, s.stop - 1
        plans = {k: {d: decide(p, g, d, k == "with", cfg) for d in range(lo, hi + 1)} for k in ("with", "without")}
        books = {k: [book(g, plans[k], lo, hi, lev, cfg["fee"], cfg) for lev in cfg["leverages"]] for k in plans}
        one = books["with"][0]["returns"]
        wanted = [x for d in plans["with"].values() for _, x in d]
        out["segments"][name] = {
            "tested": exp030.measure(one, cfg["bootstrap"]),
            "double_fee": exp030.measure(book(g, plans["with"], lo, hi, 1, 2 * cfg["fee"], cfg)["returns"]),
            "allowed_long_per_day": wanted.count(1) / (hi - lo + 1), "allowed_short_per_day": wanted.count(-1) / (hi - lo + 1),
            "books": {k: [{**{x: y for x, y in b.items() if x != "returns"}, **{x: exp030.measure(b["returns"])[x] for x in ("ann", "max_drawdown", "worst_day")}}
                          for b in v] for k, v in books.items()},
        }
    out["verdict"] = verdict(out["segments"], cfg)
    return out


def load(data: Path, cfg: dict = CONFIG) -> tuple[dict, dict, dict]:
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")              # ends before 2026
    folder = exp030.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = {d.name for d in folder.iterdir() if d.is_dir() and exp030.in_universe(d.name, cfg)} if folder.exists() else set()
    wanted = sorted({s for m in p["markets"] if (s := exp053.contract(m, symbols, cfg))})
    bars = {s: b for s in wanted if (b := exp038.read_ohlcv(data, s))}         # every reader here stops before 2026
    quote = {s: {d: x[2] for d, x in exp030.read_bars(data, s).items()} for s in bars}
    days = [x.strftime("%Y-%m-%d") for x in p["dates"]]
    fund = {s: exp054.funding_by_day(*exp030.read_funding(data, s), days) for s in bars}
    return p, grid(p, bars, quote, fund, cfg), {"markets": len(p["markets"]), "matched": len(bars), "last_day": days[-1]}


def run(data: Path) -> dict:
    cfg = CONFIG
    p, g, facts = load(data, cfg)
    return {"experiment": cfg["id"], "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "config": cfg, "data": facts, **evaluate(p, g, cfg)}


# ---- after the run: the same books with liquidation judged on the mark price (section 72, no verdict) ----

def fetch_mark(data: Path, workers: int = 4) -> dict:
    """Mark-price daily bars for the months whose traded bars are on disk, 2021 to 2025."""
    folder = exp030.binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = {d.name for d in folder.iterdir() if d.is_dir() and exp030.in_universe(d.name, CONFIG)}
    markets = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")["markets"]
    wanted = sorted({s for m in markets if (s := exp053.contract(m, symbols, CONFIG))})

    def one(s: str) -> dict:
        months = sorted(x for f in (folder / s).glob(f"{s}-1d-*.zip") if "2021" <= (x := f.name[-11:-4]) < "2026")
        return exp030.binance.fetch_um_daily(data, s, months, 0.02, exp030.binance.MARK_BASE, exp030.binance.mark_daily_path)

    with ThreadPoolExecutor(workers) as pool:
        got = list(pool.map(one, wanted))
    return {k: sum(x[k] for x in got) for k in ("downloaded", "already_there", "missing")}


def with_mark(g: dict, mark: dict[int, dict]) -> dict:
    """The grid with liquidation judged on the mark price's high and low; a day without one keeps the traded price."""
    row = {d: i for i, d in enumerate(g["days"])}
    high, low = g["high"].copy(), g["low"].copy()
    seen = np.zeros(high.shape, dtype=bool)
    for j, bars in mark.items():
        for day, x in bars.items():
            if day in row:
                high[row[day], j], low[row[day], j], seen[row[day], j] = x[1], x[2], True
    return {**g, "liq_high": high, "liq_low": low, "mark_seen": seen}


def mark_check(data: Path, cfg: dict = CONFIG) -> dict:
    p, g, _ = load(data, cfg)
    folder = exp030.binance.mark_daily_path(data, "X", "2021-01").parent.parent
    symbols = {d.name for d in folder.iterdir() if d.is_dir()}
    marks = {j: exp038.read_ohlcv(data, s, folder / s) for j, m in enumerate(p["markets"]) if (s := exp053.contract(m, symbols, cfg))}
    gm = with_mark(g, marks)
    out = {"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "segments": {}}
    for name, seg in cfg["segments"].items():
        s = exp030._slice(g["days"], seg)
        lo, hi = s.start, s.stop - 1
        plan = {d: decide(p, g, d, True, cfg) for d in range(lo, hi + 1)}
        bar = np.isfinite(g["close"][s])
        out["segments"][name] = {"mark_share": float(gm["mark_seen"][s][bar].mean())}
        for label, grid_ in (("traded", g), ("mark", gm)):
            out["segments"][name][label] = [{**{k: b[k] for k in ("leverage", "final", "liquidations", "opens")}, "max_drawdown": exp030.measure(b["returns"])["max_drawdown"]}
                                            for lev in cfg["leverages"] for b in [book(grid_, plan, lo, hi, lev, cfg["fee"], cfg)]]
    return out


def _pc(x, d: int = 1) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    cfg = res["config"]
    L = [f"# {cfg['id']} EXP-055 장부 규칙의 과거 시험 (바이낸스 USDT 무기한, 2021~2025)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 72절. 업비트 {res['data']['markets']}종목 가운데 {res['data']['matched']}종목에 맞는 계약이 있다. 마지막 날 {res['data']['last_day']}.", "",
         f"**판정: {res['verdict']}** (조건을 붙인 1배 장부, 검증 구간)", "",
         "| 구간 | 연 환산 (95% 구간) | p | Sharpe | 수수료 두 배 | 최대 낙폭 | 하루 매수 후보 | 하루 매도 후보 |", "|---|---|---|---|---|---|---|---|"]
    for k, title in SEGMENT_KO.items():
        s = res["segments"][k]
        t = s["tested"]
        L.append(f"| {title} | {_pc(t['ann'])} ({_pc(t['ci_low'])} ~ {_pc(t['ci_high'])}) | {t['p']:.3f} | {t['sharpe']:.2f} | {_pc(s['double_fee']['ann'])} | "
                 f"{_pc(-t['max_drawdown'])} | {s['allowed_long_per_day']:.1f} | {s['allowed_short_per_day']:.1f} |")
    L += ["", f"장부 (구간마다 {cfg['seed']:,.0f}에서 시작, 판정 없음)", "",
          "| 구간 | 조건 | 배율 | 최종 자산 | 최대 낙폭 | 최악의 날 | 연 횟수 | 강제 청산 | 수수료 | 펀딩비 | 매수 손익 | 매도 손익 |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, title in SEGMENT_KO.items():
        s = res["segments"][k]
        years = s["tested"]["days"] / 365
        for cond, name in (("with", "있음"), ("without", "없음")):
            for b in s["books"][cond]:
                L.append(f"| {title} | {name} | {b['leverage']}배 | {b['final']:,.0f} | {_pc(-b['max_drawdown'])} | {_pc(b['worst_day'])} | {b['opens'] / years:,.0f} | "
                         f"{b['liquidations']:,} | {b['fees']:,.0f} | {b['funding']:,.0f} | {b['long_pnl']:+,.0f} | {b['short_pnl']:+,.0f} |")
    L += ["", "펀딩비는 낸 금액이 양수, 받은 금액이 음수다. 매수·매도 손익에는 수수료와 펀딩비, 청산으로 잃은 증거금이 들어 있다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
