"""EXP-001: does a volume filter improve a price breakout after costs?

Every value in CONFIG was fixed in docs/research/EXPERIMENTS.md before any
result was seen. The `final` segment is held out and only runs on request.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq

from argus import indicators as ind
from argus import stats
from argus.data import store
from argus.data.validate import validate_candles
from argus.sim import metrics, simulate

UTC = timezone.utc

CONFIG = {
    "id": "EXP-001",
    "exchange": "upbit",
    "markets": ["KRW-BTC", "KRW-ETH"],
    "unit": 15,
    "entry_n": 20,
    "exit_n": 10,
    "rvol_n": 20,
    "rvol_min": 1.5,
    "ema_n": 200,
    "fee": 0.0005,
    "slip": 0.0005,
    "cash": 10_000_000.0,
    "min_order": 5000.0,
    "segments": {  # [start, end) in UTC
        "dev": ["2018-01-01", "2024-01-01"],
        "val": ["2024-01-01", "2026-01-01"],
        "final": ["2026-01-01", "2026-12-29"],
    },
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261229},
    "min_trades": 100,
    "alpha": 0.05,
}
VARIANTS = ["B1", "B2", "B3", "B4"]
COMPARISONS = [("B2", "B1", "volume"), ("B4", "B3", "volume"), ("B3", "B1", "trend"), ("B4", "B2", "trend")]


def load(data: Path, market: str, unit: int) -> dict:
    path = store.candle_path(data, CONFIG["exchange"], market, unit)
    t = pq.read_table(path, columns=["ts", "open", "high", "low", "close", "volume"])
    cols = {c: t.column(c).to_pylist() for c in t.column_names}
    ts = [x.astimezone(UTC) for x in cols["ts"]]
    grid, (o, h, l, c, v) = ind.to_grid(ts, unit, cols["open"], cols["high"], cols["low"], cols["close"], cols["volume"])
    return {
        "ts": grid, "open": o, "high": h, "low": l, "close": c, "volume": v,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "rows": len(ts),
    }


def signals(d: dict) -> dict:
    """Entry and exit flags per bar. B1-B4 share one `ready` mask so they differ only by the filter."""
    cfg = CONFIG
    c = d["close"]
    hi = ind.prev_max(d["high"], cfg["entry_n"])
    rv = ind.rvol(d["volume"], cfg["rvol_n"])
    em = ind.ema(c, cfg["ema_n"])
    xl = ind.prev_min_existing(d["low"], cfg["exit_n"])
    n = len(c)
    ready = [c[i] is not None and hi[i] is not None and rv[i] is not None and em[i] is not None for i in range(n)]
    brk = [ready[i] and c[i] > hi[i] for i in range(n)]
    vol = [ready[i] and rv[i] >= cfg["rvol_min"] for i in range(n)]
    trd = [ready[i] and c[i] > em[i] for i in range(n)]
    return {
        "ready": ready,
        "B1": brk,
        "B2": [brk[i] and vol[i] for i in range(n)],
        "B3": [brk[i] and trd[i] for i in range(n)],
        "B4": [brk[i] and vol[i] and trd[i] for i in range(n)],
        "exit": [c[i] is not None and xl[i] is not None and c[i] < xl[i] for i in range(n)],
        "hold": [c[i] is not None for i in range(n)],  # B0: buy at the first chance, never sell
        "never": [False] * n,
    }


def _bounds(ts: list[datetime], seg: list[str]) -> tuple[int, int]:
    a, b = (datetime.fromisoformat(s).replace(tzinfo=UTC) for s in seg)
    lo = next(i for i, t in enumerate(ts) if t >= a)
    hi = next((i for i, t in enumerate(ts) if t >= b), len(ts))
    return lo, hi


def _run(d: dict, entry: list, exit_: list, lo: int, hi: int, cost_mult: float) -> dict:
    cfg = CONFIG
    return simulate(d["ts"], d["open"], d["close"], entry, exit_, lo, hi, cfg["cash"],
                    cfg["fee"] * cost_mult, cfg["slip"] * cost_mult, cfg["min_order"])


def _breakeven(d: dict, entry: list, exit_: list, lo: int, hi: int) -> float | None:
    """Per-side cost (fee + adverse price move) at which the net return is zero. None if it loses at zero cost."""
    cfg = CONFIG

    def final(c: float) -> float:
        r = simulate(d["ts"], d["open"], d["close"], entry, exit_, lo, hi, cfg["cash"], c, 0.0, cfg["min_order"])
        return r["equity"][-1] if r["equity"] else cfg["cash"]

    if final(0.0) <= cfg["cash"]:
        return None
    a, b = 0.0, 0.05
    if final(b) > cfg["cash"]:
        return b
    for _ in range(18):
        m = (a + b) / 2
        a, b = (m, b) if final(m) > cfg["cash"] else (a, m)
    return (a + b) / 2


def _yearly(res: dict) -> dict:
    out, prev = {}, CONFIG["cash"]
    days, vals = stats.daily_equity(res["eq_ts"], res["equity"])
    last = {}
    for d_, v in zip(days, vals):
        last[d_.year] = v
    for y in sorted(last):
        out[str(y)] = last[y] / prev - 1
        prev = last[y]
    return out


def run_market(data: Path, market: str, segments: list[str]) -> dict:
    cfg = CONFIG
    d = load(data, market, cfg["unit"])
    sig = signals(d)
    out = {"sha256": d["sha256"], "rows": d["rows"], "segments": {}}
    for name in segments:
        lo, hi = _bounds(d["ts"], cfg["segments"][name])
        bars = sum(1 for i in range(lo, hi) if d["close"][i] is not None)
        seg = {
            "start": d["ts"][lo].isoformat(), "end_exclusive": cfg["segments"][name][1],
            "bars": bars, "missing_bars": (hi - lo) - bars,
            "ready_ratio": sum(sig["ready"][lo:hi]) / bars,
            "runs": {}, "comparisons": [],
        }
        daily = {}
        hold = _run(d, sig["hold"], sig["never"], lo, hi, 1.0)
        m = metrics(hold, cfg["cash"])
        _, r = stats.daily_log_returns(hold["eq_ts"], hold["equity"], cfg["cash"])
        m["sharpe"] = stats.sharpe(r)
        m["yearly"] = _yearly(hold)
        seg["runs"]["B0"] = m
        for v in VARIANTS:
            res = _run(d, sig[v], sig["exit"], lo, hi, 1.0)
            m = metrics(res, cfg["cash"])
            _, r = stats.daily_log_returns(res["eq_ts"], res["equity"], cfg["cash"])
            daily[v] = r
            m["sharpe"] = stats.sharpe(r)
            m["yearly"] = _yearly(res)
            m["signals"] = sum(sig[v][lo:hi])
            m["gross_return"] = metrics(_run(d, sig[v], sig["exit"], lo, hi, 0.0), cfg["cash"])["net_return"]
            m["net_return_2x_cost"] = metrics(_run(d, sig[v], sig["exit"], lo, hi, 2.0), cfg["cash"])["net_return"]
            m["breakeven_cost_per_side"] = _breakeven(d, sig[v], sig["exit"], lo, hi)
            seg["runs"][v] = m
        bs = cfg["bootstrap"]
        for a, b, effect in COMPARISONS:
            boot = stats.block_bootstrap_mean(daily[a] - daily[b], bs["block_days"], bs["n"], bs["seed"])
            ra, rb = seg["runs"][a], seg["runs"][b]
            seg["comparisons"].append({
                "market": market, "a": a, "b": b, "effect": effect,
                "net_return_diff": ra["net_return"] - rb["net_return"],
                "net_return_diff_2x_cost": ra["net_return_2x_cost"] - rb["net_return_2x_cost"],
                "annual_log_diff": boot["mean"] * 365,
                "ci_low": boot["ci_low"] * 365, "ci_high": boot["ci_high"] * 365, "p": boot["p"],
                "trades_a": ra["trades"], "trades_b": rb["trades"],
                "exposure_a": ra["exposure"], "exposure_b": rb["exposure"],
                "max_drawdown_a": ra["max_drawdown"], "max_drawdown_b": rb["max_drawdown"],
            })
        out["segments"][name] = seg
    return out


def verdicts(results: dict) -> list[dict]:
    """Apply the decision rule fixed in EXPERIMENTS.md section 3."""
    cfg, out = CONFIG, []
    for market, r in results["markets"].items():
        dev, val = r["segments"].get("dev"), r["segments"].get("val")
        if not dev or not val:
            continue
        for cd, cv in zip(dev["comparisons"], val["comparisons"]):
            filtered = val["runs"][cv["a"]]
            if min(cv["trades_a"], cv["trades_b"]) < cfg["min_trades"]:
                v = "데이터 부족"
            elif cd["net_return_diff"] <= 0 and cv["net_return_diff"] <= 0:
                v = "기각"
            elif (cd["net_return_diff"] > 0 and cv["net_return_diff"] > 0 and cv["p_holm"] < cfg["alpha"]
                  and cd["net_return_diff_2x_cost"] > 0 and cv["net_return_diff_2x_cost"] > 0
                  and filtered["net_return"] > 0):
                v = "모의투자 후보"
            else:
                v = "근거 부족"
            out.append({"market": market, "comparison": f"{cv['a']} - {cv['b']}", "effect": cv["effect"], "verdict": v})
    return out


def run(data: Path, segments: list[str]) -> dict:
    results = {"config": CONFIG, "segments_run": segments, "validation": {}, "markets": {},
               "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in CONFIG["markets"]:
        path = store.candle_path(data, CONFIG["exchange"], market, CONFIG["unit"])
        rep = validate_candles(store.read_candles(path), CONFIG["unit"], max_listed=3)
        results["validation"][market] = {k: rep[k] for k in ("rows", "first_ts", "last_ts", "missing_bars", "ok", "counts")}
        if not rep["ok"]:
            raise SystemExit(f"data validation failed for {market}: {rep['errors']}")
        results["markets"][market] = run_market(data, market, segments)
    for name in segments:  # Holm across the 8 comparisons of each segment
        comps = [c for m in results["markets"].values() for c in m["segments"][name]["comparisons"]]
        for c, adj in zip(comps, stats.holm([c["p"] for c in comps])):
            c["p_holm"] = adj
    results["verdicts"] = verdicts(results)
    return results


# ---------- report ----------

SEG_KO = {"dev": "개발 구간", "val": "검증 구간", "final": "최종 미사용 구간"}
EFFECT_KO = {"volume": "거래량 필터", "trend": "추세 필터"}
RULE_KO = {
    "B0": "매수 후 보유",
    "B1": "돌파",
    "B2": "돌파 + RVOL",
    "B3": "돌파 + EMA",
    "B4": "돌파 + RVOL + EMA",
}


def _pct(x, d=1):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def _num(x, d=2):
    return "–" if x is None else f"{x:.{d}f}"


def render(results: dict) -> str:
    cfg = results["config"]
    L: list[str] = []
    w = L.append
    w("# EXP-001 결과 | 돌파와 거래량 필터 제거 실험\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp001`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 3절에 고정했다. "
      "아래 수치는 과거 데이터의 모의 결과이며 실거래 수익을 보장하지 않는다.\n")
    ran = [SEG_KO[s] for s in results["segments_run"]]
    w(f"실행한 구간: {', '.join(ran)}." + ("" if "final" in results["segments_run"] else " **최종 미사용 구간(2026년)은 실행하지 않았다.**") + "\n")

    w("## 판정\n")
    w("| 종목 | 비교 | 보는 효과 | 판정 |\n|---|---|---|---|")
    for v in results["verdicts"]:
        w(f"| {v['market']} | {v['comparison']} | {EFFECT_KO[v['effect']]} | **{v['verdict']}** |")
    w("")

    w("이 판정은 **필터를 넣으면 나아지는가**에 대한 것이다. 사전 기준은 필터를 넣은 변형의 검증 구간 순수익률이 양수일 것을 요구한다.\n")
    w("## 전략 자체의 성과 (사전 판정 기준 밖의 서술)\n")
    w("| 종목 | 실험 | 개발 구간 순수익률 | 검증 구간 순수익률 | 검증 구간 비용 0 | 비고 |\n|---|---|---|---|---|---|")
    stalled = False
    for market, r in results["markets"].items():
        segs = r["segments"]
        if "dev" not in segs or "val" not in segs:
            continue
        for k in VARIANTS:
            d_, v_ = segs["dev"]["runs"][k], segs["val"]["runs"][k]
            note = []
            if v_["gross_return"] < 0:
                note.append("비용 0에서도 손실")
            if min(d_["final_equity"], v_["final_equity"]) < cfg["min_order"]:
                note.append("자금이 최소 주문 금액 아래로 내려가 거래 중단")
                stalled = True
            w(f"| {market} | {k} | {_pct(d_['net_return'])} | {_pct(v_['net_return'])} | {_pct(v_['gross_return'])} | {', '.join(note) or '–'} |")
    w("")
    w("- 순수익률이 -100%에 가까워지면 변형 간 **순수익률 차이**는 0에 붙어 정보를 잃는다. 이 경우 필터 효과는 아래 표의 **연율 로그수익률 차이**로 읽는다.")
    if stalled:
        w("- 자금이 5,000원 아래로 내려간 변형은 그 뒤 거래하지 못한다. 그 시점 이후의 연도별 수익률 0%와 거래 수는 이 때문이다.")
    w("")

    for name in results["segments_run"]:
        seg0 = next(iter(results["markets"].values()))["segments"][name]
        w(f"## {SEG_KO[name]} ({cfg['segments'][name][0]} ~ {cfg['segments'][name][1]} 직전, UTC)\n")
        for market, r in results["markets"].items():
            seg = r["segments"][name]
            w(f"### {market}\n")
            w(f"봉 {seg['bars']:,}개, 결측 {seg['missing_bars']:,}개. 세 지표가 모두 유효해 진입이 허용된 봉은 {seg['ready_ratio'] * 100:.1f}%다.\n")
            w("| 실험 | 규칙 | 순수익률 | 비용 0 | 비용 2배 | 최대 낙폭 | Sharpe | 거래 수 | 승률 | 거래당 순수익 | 평균 보유(시간) | 시장 노출 | 연 회전율 | 손익분기 비용(편도) |")
            w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
            for k in ["B0"] + VARIANTS:
                m = seg["runs"][k]
                be = m.get("breakeven_cost_per_side")
                be_s = "–" if k == "B0" else ("비용 0에서도 손실" if be is None else f"{be * 100:.3f}%")
                w(f"| {k} | {RULE_KO[k]} | {_pct(m['net_return'])} | {_pct(m.get('gross_return'))} | {_pct(m.get('net_return_2x_cost'))} | "
                  f"{_pct(-m['max_drawdown'])} | {_num(m['sharpe'])} | {m['trades']:,} | {_pct(m['win_rate']).lstrip('+')} | {_pct(m['avg_trade_return'], 3)} | "
                  f"{_num(m['avg_hold_hours'], 1)} | {m['exposure'] * 100:.1f}% | {_num(m['turnover_per_year'], 1)} | {be_s} |")
            w("")
            w("현금 보유는 순수익률 0%다. B0은 구간 첫 봉 다음 시가에 같은 비용으로 매수해 끝까지 보유한다. "
              "구간 끝에 열린 포지션은 마지막 종가로 평가했고 청산 비용은 빼지 않았다.\n")
            years = sorted(seg["runs"]["B0"]["yearly"])
            w("연도별 순수익률:\n")
            w("| 실험 | " + " | ".join(years) + " |\n|---|" + "---|" * len(years))
            for k in ["B0"] + VARIANTS:
                w(f"| {k} | " + " | ".join(_pct(seg["runs"][k]["yearly"].get(y)) for y in years) + " |")
            w("")
            w("필터 효과 비교:\n")
            w("| 비교 | 효과 | 순수익률 차이 | 비용 2배일 때 | 연율 로그수익률 차이 (95% 구간) | p | Holm p | 거래 수 | 시장 노출 | 최대 낙폭 |")
            w("|---|---|---|---|---|---|---|---|---|---|")
            for c in seg["comparisons"]:
                w(f"| {c['a']} − {c['b']} | {EFFECT_KO[c['effect']]} | {_pct(c['net_return_diff'])}p | {_pct(c['net_return_diff_2x_cost'])}p | "
                  f"{_pct(c['annual_log_diff'])} ({_pct(c['ci_low'])} ~ {_pct(c['ci_high'])}) | {c['p']:.3f} | {c['p_holm']:.3f} | "
                  f"{c['trades_b']:,} → {c['trades_a']:,} | {c['exposure_b'] * 100:.1f}% → {c['exposure_a'] * 100:.1f}% | "
                  f"{_pct(-c['max_drawdown_b'])} → {_pct(-c['max_drawdown_a'])} |")
            w("")
        del seg0

    w("## 고정 조건\n")
    w(f"- 업비트 {', '.join(cfg['markets'])}, {cfg['unit']}분 봉. 진입은 직전 {cfg['entry_n']}봉 고가 돌파, 청산은 직전 {cfg['exit_n']}봉 저가 이탈.")
    w(f"- RVOL ≥ {cfg['rvol_min']} ({cfg['rvol_n']}봉 평균 대비), EMA({cfg['ema_n']}).")
    w(f"- 수수료 편도 {cfg['fee'] * 100:.2f}%(가정), 불리한 가격 조정 편도 {cfg['slip'] * 100:.2f}%. 초기 현금 {cfg['cash']:,.0f}원.")
    w(f"- 블록 부트스트랩: 블록 {cfg['bootstrap']['block_days']}일, {cfg['bootstrap']['n']:,}회, 시드 {cfg['bootstrap']['seed']}. Holm 보정은 구간별 8건.")
    w("")
    w("| 종목 | 봉 수 | 데이터 sha256 |\n|---|---|---|")
    for market, r in results["markets"].items():
        w(f"| {market} | {r['rows']:,} | `{r['sha256']}` |")
    w("")
    w("## 한계\n")
    w("- 수수료는 공식 페이지에서 확인하지 못한 가정값이다. 불리한 가격 조정도 하루 관측에 근거한 가정이다.")
    w("- 15분 봉 시가 체결을 가정했다. 실제 호가 잔량, 부분 체결, 주문 지연은 반영하지 않았다.")
    w("- 두 종목, 한 거래소, 한 봉 주기의 결과다. 다른 종목이나 주기로 일반화할 수 없다.")
    w("- 거래소 파산, 입출금 정지, 원화 시장과 해외 가격의 괴리 같은 비체계적 위험은 모형에 없다.")
    w("- 파라미터(20, 10, 1.5, 200)는 초기 설정이며 최적화하지 않았다. 다른 값의 결과는 별도 실험으로 등록해야 한다.")
    w("- p값은 '일별 수익률 차이의 평균이 0'이라는 가설에 대한 것이다. 수익성 자체를 검정하지 않는다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path, segments: list[str]) -> dict:
    results = run(data, segments)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
