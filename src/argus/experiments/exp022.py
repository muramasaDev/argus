"""EXP-022: altcoin funding. Do last month's highest payers keep paying the month after? Descriptive, one segment.

Registered in docs/research/EXPERIMENTS.md section 33 before the funding files were fetched.
The spot leg is an Upbit KRW market, the short leg a Binance USD-M perpetual matched by ticker only.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from argus.data import binance
from argus.experiments import exp017, exp021

CONFIG = {
    "id": "EXP-022",
    "months": ["2024-01", "2025-12"],
    "top": 5,
    "min_listed_days": 180,
    "excluded": ["USDT", "USDC"],
    "benchmark": ["BTCUSDT", "ETHUSDT"],
    "capital_per_notional": 1.5,
    "round_trip_cost": 0.0061,            # spot 0.05% x 2, perpetual taker 0.055% x 2, slippage 0.10% x 4
    "min_pool": 10,
    "bootstrap": 5000,
    "seed": 20261229,
}


def prev_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:])
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"


def first_days(data: Path) -> dict[str, date]:
    """Coin ticker -> date of its first Upbit daily candle."""
    out = {}
    for p in sorted((Path(data) / "raw" / "upbit" / "daily").glob("KRW-*.json")):
        rows = json.loads(p.read_bytes())
        if rows:
            out[p.stem.removeprefix("KRW-")] = date.fromisoformat(rows[0]["date"])
    return out


def resolve(data: Path, coin: str, months: list[str]) -> str | None:
    """The perpetual's symbol: <coin>USDT if any of its monthly files is there, else 1000<coin>USDT, else none."""
    for sym in (f"{coin}USDT", f"1000{coin}USDT"):
        if any(binance.funding_path(data, sym, m).exists() for m in months):
            return sym
    return None


def month_table(data: Path, sym: str, months: list[str]) -> dict[str, dict[str, float]]:
    """month -> {day: funding summed over that day's settlements}, only for months whose file exists."""
    out = {}
    for m in months:
        if not binance.funding_path(data, sym, m).exists():
            continue
        days, x, _ = exp021.daily_sums(binance.funding(data, sym, [m]))
        out[m] = {d: float(v) for d, v in zip(days, x) if d[:7] == m}
    return out


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = (np.argsort(np.argsort(v)).astype(float) for v in (np.array(a), np.array(b)))
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def simulate(daily: dict[str, dict[str, dict[str, float]]], eligible: dict[str, set[str]], months: list[str], cfg: dict = CONFIG) -> list[dict]:
    """One row per month: the top picks by last month's funding, what they then received, and the pool average."""
    rows, held = [], set()
    for m in months:
        pm = prev_month(m)
        pool = sorted(s for s in eligible.get(m, ()) if m in daily.get(s, {}) and pm in daily[s])
        if not pool:
            continue
        before = {s: sum(daily[s][pm].values()) for s in pool}
        after = {s: sum(daily[s][m].values()) for s in pool}
        picks = sorted(pool, key=lambda s: (-before[s], s))[:cfg["top"]]
        turnover = len(set(picks) - held) / len(picks)
        days = sorted({d for s in picks for d in daily[s][m]})
        day_ret = [float(np.mean([daily[s][m].get(d, 0.0) for s in picks])) for d in days]
        gross = float(np.mean([after[s] for s in picks]))
        bench = [after[s] for s in cfg["benchmark"] if s in after]
        rows.append({"month": m, "pool": len(pool), "picks": picks, "gross": gross, "turnover": turnover,
                     "net": gross - cfg["round_trip_cost"] * turnover, "pool_mean": float(np.mean(list(after.values()))),
                     "benchmark": float(np.mean(bench)) if bench else None,
                     "rank_corr": spearman([before[s] for s in pool], [after[s] for s in pool]), "days": days, "day_ret": day_ret})
        held = set(picks)
    return rows


def summarise(rows: list[dict], cfg: dict = CONFIG) -> dict:
    if not rows:
        return {"months": 0, "verdict": "데이터 부족"}
    net = np.array([r["net"] for r in rows])
    diff = np.array([r["gross"] - r["pool_mean"] for r in rows])
    rng = np.random.default_rng(cfg["seed"])
    boot = diff[rng.integers(0, len(diff), (cfg["bootstrap"], len(diff)))].mean(axis=1)
    lo, hi = (float(v) for v in np.percentile(boot, [2.5, 97.5]))
    thin = sum(r["pool"] < cfg["min_pool"] for r in rows)
    verdict = "데이터 부족" if thin * 2 > len(rows) else "지속성 지지" if lo > 0 else "근거 부족"
    day = np.array([v for r in rows for v in r["day_ret"]])
    years = len(rows) / 12
    cap = cfg["capital_per_notional"]
    corr = [r["rank_corr"] for r in rows if r["rank_corr"] is not None]
    bench = [r["benchmark"] for r in rows if r["benchmark"] is not None]
    worst = rows[int(net.argmin())]
    return {"months": len(rows), "thin_months": thin, "verdict": verdict,
            "gross_annual": float(sum(r["gross"] for r in rows) / years), "net_annual": float(net.sum() / years),
            "net_annual_on_capital": float(net.sum() / years / cap),
            "pool_annual": float((sum(r["pool_mean"] for r in rows) - cfg["round_trip_cost"]) / years),
            "benchmark_annual": float((sum(bench) - cfg["round_trip_cost"]) / years) if bench else None,
            "diff_mean": float(diff.mean()), "diff_ci": [lo, hi],
            "negative_months": int((net < 0).sum()), "worst_month": worst["month"], "worst_month_net": float(net.min()),
            "positive_days": float((day > 0).mean()), "longest_negative_run": exp021.longest_negative_run(day),
            "mean_turnover": float(np.mean([r["turnover"] for r in rows])),
            "mean_rank_corr": float(np.mean(corr)) if corr else None,
            "mean_pool": float(np.mean([r["pool"] for r in rows]))}


def run(data: Path, fetch: bool = False, log=print) -> dict:
    cfg = CONFIG
    months = exp017.months(*cfg["months"])
    need = [prev_month(months[0]), *months]
    first = {c: d for c, d in first_days(data).items() if c not in cfg["excluded"]}
    if fetch:
        for coin in sorted(first):
            binance.fetch_funding(data, [f"{coin}USDT"], need, pause_s=0.05, log=lambda *_: None)
            if resolve(data, coin, need) is None:
                binance.fetch_funding(data, [f"1000{coin}USDT"], need, pause_s=0.05, log=lambda *_: None)
            log(f"{coin}: {resolve(data, coin, need) or 'no perpetual'}")
    symbol = {c: s for c in sorted(first) if (s := resolve(data, c, need))}
    daily = {s: month_table(data, s, need) for s in symbol.values()}
    eligible = defaultdict(set)
    for m in months:
        day1 = date.fromisoformat(m + "-01")
        for c, s in symbol.items():
            if (day1 - first[c]).days >= cfg["min_listed_days"]:
                eligible[m].add(s)
    rows = simulate(daily, eligible, months, cfg)
    counts = defaultdict(int)
    for r in rows:
        for s in r["picks"]:
            counts[s] += 1
    return {"config": cfg, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "upbit_coins": len(first), "matched": symbol, "summary": summarise(rows, cfg),
            "rows": [{k: v for k, v in r.items() if k not in ("days", "day_ret")} for r in rows],
            "pick_counts": dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))}


def _pc(x, d=2):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    c, s = res["config"], res["summary"]
    L = ["# EXP-022 알트코인 펀딩비 수취", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 33절. 한 구간만 본 기술 통계다. 2026년은 쓰지 않았다.",
         f"업비트 원화 종목 {res['upbit_coins']}개 가운데 바이낸스 무기한 선물과 기호가 맞은 것 {len(res['matched'])}개. 같은 기호가 같은 코인인지는 확인하지 않았다.",
         f"매달 전달 펀딩비 합 상위 {c['top']}종목을 같은 비중으로 든다. 왕복 비용 {c['round_trip_cost']:.2%}를 교체율만큼 뺀다. 비율은 명목 금액 대비다.", ""]
    if not s["months"]:
        return "\n".join(L + ["대상 달이 없다.", ""])
    L += [f"**판정: {s['verdict']}.** 상위 {c['top']}종목과 전체 평균의 월 차이 {_pc(s['diff_mean'], 3)} (95% 구간 {_pc(s['diff_ci'][0], 3)} ~ {_pc(s['diff_ci'][1], 3)}), {s['months']}개 달.", "",
          "| 항목 | 값 |", "|---|---|",
          f"| 상위 {c['top']}종목 연율, 비용 전 | {_pc(s['gross_annual'])} |",
          f"| 상위 {c['top']}종목 연율, 비용 후 | {_pc(s['net_annual'])} |",
          f"| 같은 것, 자본 대비 (명목의 {c['capital_per_notional']:.1f}배) | {_pc(s['net_annual_on_capital'])} |",
          f"| 대상 종목 전체 평균 연율 (한 번 진입) | {_pc(s['pool_annual'])} |",
          f"| BTC·ETH 반반 연율 (한 번 진입) | {_pc(s['benchmark_annual'])} |",
          f"| 비용 후 음수인 달 | {s['negative_months']} / {s['months']} |",
          f"| 최악의 달 | {s['worst_month']} ({_pc(s['worst_month_net'])}) |",
          f"| 양수인 날 | {s['positive_days']:.0%} |",
          f"| 최장 연속 음수 | {s['longest_negative_run']}일 |",
          f"| 평균 교체율 | {s['mean_turnover']:.0%} |",
          f"| 전달 순위와 다음 달 펀딩비의 순위 상관 (월 평균) | {'–' if s['mean_rank_corr'] is None else format(s['mean_rank_corr'], '+.2f')} |",
          f"| 월평균 대상 종목 수 (10개 미만인 달 {s['thin_months']}) | {s['mean_pool']:.0f} |", "",
          "## 월별", "", "| 달 | 대상 | 고른 종목 | 비용 전 | 교체율 | 비용 후 | 전체 평균 | BTC·ETH |", "|---|---|---|---|---|---|---|---|"]
    for r in res["rows"]:
        L.append(f"| {r['month']} | {r['pool']} | {', '.join(x.removesuffix('USDT') for x in r['picks'])} | {_pc(r['gross'])} | {r['turnover']:.0%} | {_pc(r['net'])} | {_pc(r['pool_mean'])} | {_pc(r['benchmark'])} |")
    L += ["", "자주 뽑힌 종목: " + ", ".join(f"{k.removesuffix('USDT')} {v}회" for k, v in list(res["pick_counts"].items())[:12]) + ".",
          "", "넣지 않은 것: 현물과 선물의 가격 차 변동(업비트와 바이낸스는 김치 프리미엄만큼 따로 움직인다), 급등 시 추가 증거금과 청산, 업비트 입출금 정지, 환전과 송금 비용, 거래소 위험, 세금.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, fetch: bool = False) -> dict:
    res = run(data, fetch=fetch)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
