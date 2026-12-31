"""EXP-050: the book of EXP-048 with leverage on its short leg, and what liquidation takes.

EXP-048 buys a coin and sells its perpetual while the funding stays positive, and assumes the short survives every
day. Here the short posts its value divided by the leverage as margin, the money that frees buys larger pairs, and
the short is liquidated on the day the perpetual's high reaches the liquidation price set at Monday's open. Four
books, one for each leverage. Rule and verdict were fixed in docs/research/EXPERIMENTS.md section 63 before this was
computed. The bars are the files EXP-048 read; their highs and lows are read as well. Nothing from 2026 is read.
"""
from __future__ import annotations

import io
import json
import math
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import binance
from argus.experiments import exp030 as base, exp041, exp044, exp046, exp048

CONFIG = {**exp048.CONFIG, "id": "EXP-050", "trials": 52, "leverages": [1, 3, 5, 10], "mmr": 0.025, "mmr_also": [0.01, 0.05]}


def read_range(root: Path, symbol: str, folder: Path | None = None, before: str = base.CUTOFF) -> dict[str, tuple[float, float]]:
    """day -> (high, low) from the monthly files on disk, for day < before. The same files and the same rows as base.read_bars."""
    out: dict[str, tuple[float, float]] = {}
    folder = folder or binance.um_daily_path(root, symbol, "2020-01").parent
    for p in sorted(folder.glob(f"{symbol}-1d-*.zip")) if folder.exists() else []:
        if not base._wanted(p.name[-11:-4], "", before):
            continue
        with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
            for line in z.read(z.namelist()[0]).decode("ascii", "replace").splitlines():
                c = line.strip().split(",")
                if len(c) < 8 or not c[0].strip().isdigit():
                    continue
                t = int(c[0])
                day = datetime.fromtimestamp((t // 1000 if t > 10**14 else t) / 1000, timezone.utc).strftime("%Y-%m-%d")
                if day < before:
                    out[day] = (float(c[2]), float(c[3]))
    return out


def with_ranges(data: Path, p: dict) -> dict:
    """The stacked panel with `high` and `low`, NaN wherever the panel has no close."""
    n, idx = p["n"], {d: i for i, d in enumerate(p["days"])}
    hi, lo = np.full(p["close"].shape, np.nan), np.full(p["close"].shape, np.nan)
    for j, s in enumerate(p["symbols"]):
        for col, folder in ((j, binance.daily_path(data, s, "2020-01").parent), (n + j, None)):
            for day, (h, l) in read_range(data, s, folder=folder).items():
                i = idx.get(day)
                if i is not None and not np.isnan(p["close"][i, col]) and h > 0 and l > 0:
                    hi[i, col], lo[i, col] = h, l
    return {**p, "high": hi, "low": lo}


def simulate(p: dict, cfg: dict = CONFIG, leverage: float = 1.0, cost: float | None = None, mmr: float | None = None,
             liquidate: bool = True, spot_at: str = "close") -> dict:
    """Daily results of one book that starts at 1 and reinvests, as exp041.simulate, with margin on the short leg.

    A leg is equity / (pairs x (1 + 1/leverage)). At Monday's open every short is set to that size and its liquidation
    price becomes that open x (1 + 1/leverage - mmr). On a day whose high reaches it the short loses its whole margin,
    the spot leg is sold at the lower of the same proportional rise and that day's spot close (`spot_at="low"`: the
    day's low; `spot_at="same"`: the proportional rise itself, a check made after the run), the pair gets no funding
    that day and stays out until the next Monday.
    With leverage 1 and `liquidate=False` this is exp041.simulate.
    """
    cost = cfg["cost"] if cost is None else cost
    mmr = cfg["mmr"] if mmr is None else mmr
    days, o, c, f, n = p["days"], p["open"], p["close"], p["funding"], p["n"]
    hi, alt = p.get("high"), None if spot_at == "same" else p.get("low" if spot_at == "low" else "close")
    m = len(days)
    mid = p.get("funding_midnight") if cfg.get("midnight_to_holder") else None
    out = {k: np.zeros(m) for k in ("net", "price", "funding", "cost", "bench", "liq")}
    active, top, hits = np.zeros(m, dtype=bool), np.zeros(m), np.zeros(m, dtype=int)
    equity, pos, group, weeks = 1.0, {}, np.array([], dtype=int), []      # pos: column -> [side, notional, last price]
    ref: dict[int, tuple[float, float, float]] = {}                         # perpetual column -> (its open, the spot's open, notional) at the last Monday
    for d in range(m):
        start, price, fund, fee, lost = equity, 0.0, 0.0, 0.0, 0.0
        rebalance = d >= 1 and exp041.is_monday(days[d])
        if rebalance:
            group, longs, shorts = exp041.FORMERS[cfg.get("former", "carry")](p, d - 1, cfg)
            target = {**{int(j): 1 for j in longs}, **{int(j): -1 for j in shorts}}
            for j, q in pos.items():                    # the move from the last price to Monday's open
                if not np.isnan(o[d, j]):
                    r = o[d, j] / q[2] - 1
                    price += q[0] * q[1] * r
                    q[1], q[2] = q[1] * (1 + r), o[d, j]
                if mid is not None and not np.isnan(f[d, j]):
                    fund -= q[0] * q[1] * mid[d, j]      # settled at 00:00, before the book is changed
            leaving = [j for j, q in pos.items() if target.get(j) != q[0]]
            for j in leaving:
                fee += cost * pos.pop(j)[1]
            k, joined = len(longs), 0
            if k:
                size = (start + price - fee) / (k * (1 + 1 / leverage))
                if cfg.get("equal_weight"):
                    for q in pos.values():
                        fee += cost * abs(size - q[1])
                        q[1] = size
                for j, side in target.items():
                    if j in pos or np.isnan(o[d, j]) or np.isnan(c[d, j]):
                        continue
                    pos[j] = [side, size, o[d, j]]
                    fee += cost * size
                    joined += 1
            ref = {j: (q[2], pos[j - n][2] if j - n in pos else float("nan"), q[1]) for j, q in pos.items() if j >= n}
            weeks.append({"day": days[d], "eligible": len(group), "k": k, "joined": joined, "left": len(leaving), "held": len(pos)})
        if liquidate and hi is not None:
            for j in [j for j in pos if j >= n and j in ref]:
                entry, spot_entry, size0 = ref[j]
                level = entry * (1 + 1 / leverage - mmr)
                if np.isnan(hi[d, j]) or hi[d, j] < level:
                    continue
                q = pos.pop(j)
                price += q[0] * q[1] * (level / q[2] - 1)      # the short's loss up to the liquidation price
                lost += mmr * size0                              # and the maintenance margin that was left
                hits[d] += 1
                s = pos.pop(j - n, None)
                if s is not None:
                    sold = spot_entry * level / entry if not np.isnan(spot_entry) else s[2]
                    if alt is not None and not np.isnan(alt[d, j - n]):
                        sold = min(sold, alt[d, j - n])
                    r = sold / s[2] - 1
                    price += s[0] * s[1] * r
                    fee += cost * s[1] * (1 + r)
        for j, q in pos.items():
            if not np.isnan(f[d, j]):
                fund -= q[0] * q[1] * (f[d, j] - (mid[d, j] if mid is not None and rebalance else 0.0))    # a long pays positive funding
            if not np.isnan(c[d, j]):
                r = c[d, j] / q[2] - 1
                price += q[0] * q[1] * r
                q[1], q[2] = q[1] * (1 + r), c[d, j]
        equity = start + price + fund - fee - lost
        out["price"][d], out["funding"][d], out["cost"][d], out["liq"][d] = price / start, fund / start, fee / start, lost / start
        out["net"][d] = equity / start - 1
        active[d] = bool(pos) or hits[d] > 0
        top[d] = max((q[1] for q in pos.values()), default=0.0) / equity if equity > 0 else 0.0
        if d >= 1 and len(group):
            with np.errstate(invalid="ignore"):
                r = c[d, group] / c[d - 1, group] - 1
            if (~np.isnan(r)).any():
                out["bench"][d] = float(np.nanmean(r))
    return {**out, "active": active, "weeks": weeks, "top_weight": top, "hits": hits}


def evaluate(p: dict, cfg: dict, leverage: float) -> dict:
    """One book: the segments of exp041.evaluate with the liquidations added, its verdict and its deflated Sharpe."""
    run, run2 = simulate(p, cfg, leverage), simulate(p, cfg, leverage, cost=cfg["cost"] * 2)
    segments = {}
    for name, seg in cfg["segments"].items():
        s = base._slice(p["days"], seg)
        wk = [w for w in run["weeks"] if seg[0] <= w["day"] <= seg[1] and w["k"]]
        some = s.stop > s.start
        segments[name] = {
            "active_days": int(run["active"][s].sum()),
            "eligible_median": int(np.median([w["eligible"] for w in wk])) if wk else 0,
            "k_median": int(np.median([w["k"] for w in wk])) if wk else 0,
            "weeks": len(wk),
            "turnover": float(np.mean([w["joined"] / (2 * w["k"]) for w in wk])) if wk else None,
            "net": base.measure(run["net"][s], cfg["bootstrap"]), "net_2x_cost": base.measure(run2["net"][s]), "bench": base.measure(run["bench"][s]),
            "price_ann": float(run["price"][s].mean() * 365) if some else None,
            "funding_ann": float(run["funding"][s].mean() * 365) if some else None,
            "cost_ann": float(run["cost"][s].mean() * 365) if some else None,
            "liq_ann": float(run["liq"][s].mean() * 365) if some else None,
            "liquidations": int(run["hits"][s].sum()),
            "top_weight_max": float(run["top_weight"][s].max()) if some else None,
        }
    s = base._slice(p["days"], cfg["segments"]["oos"])
    r = run["net"][s][run["active"][s]]
    d = stats.deflated_sharpe(r, cfg["trials"], 1 / math.sqrt(len(r))) if len(r) > 3 else None
    deflated = None if d is None else {**d, "sharpe_ann": d["sharpe"] * math.sqrt(365), "threshold_ann": d["threshold"] * math.sqrt(365)}
    verdict = base.verdict(segments, cfg)
    if verdict == "모의투자 후보" and (deflated is None or deflated["deflated"] < 0.95):
        verdict = "근거 부족"
    also = {}
    for rate in cfg["mmr_also"]:
        other = simulate(p, cfg, leverage, mmr=rate)
        also[f"mmr_{rate:g}"] = {"ann": float(other["net"][s].mean() * 365), "liquidations": int(other["hits"][s].sum())}
    low = simulate(p, cfg, leverage, spot_at="low")
    also["spot_at_low"] = {"ann": float(low["net"][s].mean() * 365), "liquidations": int(low["hits"][s].sum())}
    first = next((day for day, a in zip(p["days"], run["active"]) if a), None)
    return {"leverage": leverage, "segments": segments, "verdict": verdict, "deflated": deflated, "also": also, "first_active_day": first}


def load(data: Path, cfg: dict = CONFIG) -> dict:
    return with_ranges(data, exp046.load(data, cfg))


def run(data: Path, cfg: dict = CONFIG) -> dict:
    p = load(data, cfg)
    if p["days"] and max(p["days"]) >= base.CUTOFF:
        raise ValueError("2026 is the untouched final segment; it is not read")
    books = [evaluate(p, cfg, lev) for lev in cfg["leverages"]]
    return {"experiment": cfg["id"], "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"pairs": p["n"]}, "books": books,
            "verdict": ", ".join(f"{b['leverage']:g}배 {b['verdict']}" for b in books)}      # every book has its own; none is picked


_pc, _num = exp044._pc, exp044._num


def render(res: dict) -> str:
    cfg, books = res["config"], res["books"]
    each = ", ".join(f"{b['leverage']:g}배 {b['verdict']}" for b in books)
    L = [f"# EXP-050 EXP-048 장부의 매도 다리에 배율을 걸었을 때의 강제 청산 — {each}", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 63절. 2026년은 읽지 않았다.",
         f"바이낸스에 같은 이름의 현물과 USDT 무기한이 있는 {res['data']['pairs']}쌍(닫힌 종목 포함). 들어가고 나가는 규칙은 EXP-048과 같다. "
         f"다리 하나의 명목은 자산 ÷ (쌍 수 × (1 + 1/배율)), 매도 증거금은 명목 ÷ 배율, 청산가는 월요일 시가 × (1 + 1/배율 − {cfg['mmr'] * 100:g}%). "
         "그 주에 무기한 일봉 고가가 청산가에 닿으면 증거금 전액을 잃고, 현물은 같은 비율로 오른 값과 그날 종가 가운데 낮은 값에 판다.", "",
         "| 배율 | 구간 | 포지션 있는 날 | 쌍 수 중앙값 | 청산 횟수 | 연율 (비용·펀딩비·청산 후) | 95% 구간 | p | Sharpe | 비용 두 배 | 가격 | 펀딩비 | 비용 | 남은 증거금 손실 | 최대 낙폭 | 하루 최악 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for b in books:
        for name, s in b["segments"].items():
            n = s["net"]
            ci = f"{_pc(n.get('ci_low'))} ~ {_pc(n.get('ci_high'))}" if "ci_low" in n else "–"
            L.append(f"| {b['leverage']:g}배 | {exp041.SEGMENT_KO[name]} | {s['active_days']:,} | {s['k_median']} | {s['liquidations']:,} | {_pc(n['ann'])} | {ci} | {_num(n.get('p'), 3)} | "
                     f"{_num(n['sharpe'])} | {_pc(s['net_2x_cost']['ann'])} | {_pc(s['price_ann'])} | {_pc(s['funding_ann'])} | {_pc(-s['cost_ann'] if s['cost_ann'] is not None else None)} | "
                     f"{_pc(-s['liq_ann'] if s['liq_ann'] is not None else None)} | {_pc(-n['max_drawdown'] if n['max_drawdown'] is not None else None)} | {_pc(n['worst_day'])} | "
                     f"{b['verdict'] if name == 'oos' else ''} |")
    L += ["", "'가격'에는 청산가까지의 매도 손실과 현물을 판 값이 들어 있다. '남은 증거금 손실'은 청산 때 거래소가 가져가는 유지증거금이다.", "",
          "| 배율 | 깎은 Sharpe (시도 52회, 통과선 0.95) | 연 Sharpe | 우연한 최댓값 기대치 | 유지증거금률 1%: 연율, 청산 | 유지증거금률 5%: 연율, 청산 | 현물을 그날 저가에 판 경우: 연율 |",
          "|---|---|---|---|---|---|---|"]
    for b in books:
        d, a = b["deflated"], b["also"]
        L.append(f"| {b['leverage']:g}배 | {'–' if d is None else format(d['deflated'], '.3f')} | {'–' if d is None else format(d['sharpe_ann'], '.2f')} | "
                 f"{'–' if d is None else format(d['threshold_ann'], '.2f')} | {_pc(a['mmr_0.01']['ann'])}, {a['mmr_0.01']['liquidations']:,} | "
                 f"{_pc(a['mmr_0.05']['ann'])}, {a['mmr_0.05']['liquidations']:,} | {_pc(a['spot_at_low']['ann'])} |")
    L += ["", "둘째 표의 오른쪽 세 열은 전체 구간 값이고 판정에 쓰지 않는다.",
          "일봉 고가는 체결가다. 거래소는 마크 가격으로 청산하므로 청산 횟수는 실제보다 많게 나온다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
