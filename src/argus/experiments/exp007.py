"""EXP-007: the EXP-005 moving-average rule, unchanged, on the other long-listed Upbit KRW markets.

Market selection, conditions and the decision rule were fixed in
docs/research/EXPERIMENTS.md section 16 before any of this data was fetched.
Nothing from 2026 is fetched or read.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from statistics import median

from argus import indicators as ind
from argus import stats
from argus.data import daily
from argus.experiments import exp001, exp003, exp005
from argus.experiments.exp001 import UTC, _bounds, _num, _pct
from argus.sim import metrics

CONFIG = {
    "id": "EXP-007",
    "listed_before": "2018-01-01",
    "fetch_end": "2026-01-01",
    "exclude": ["KRW-BTC", "KRW-ETH"],
    "min_markets": 10,
    "support": 2 / 3,
    "against": 1 / 3,
}


def fetch(data: Path) -> list[str]:
    """Select the markets by the fixed rule and download their daily candles. KRW-BTC is fetched too, for the data check."""
    root = data / "raw" / "upbit" / "daily"
    cut = datetime.fromisoformat(CONFIG["listed_before"]).replace(tzinfo=UTC)
    end = datetime.fromisoformat(CONFIG["fetch_end"]).replace(tzinfo=UTC)
    chosen = [m for m in daily.krw_markets() if m not in CONFIG["exclude"] and daily.listed_before(m, cut)]
    for m in chosen + ["KRW-BTC"]:
        daily.save(root, m, daily.fetch_days(m, end))
    (root / "selection.json").write_text(json.dumps({"markets": chosen, "fetched_at": datetime.now(UTC).isoformat(timespec="seconds")}), encoding="utf-8")
    return chosen


def data_check(data: Path) -> dict:
    """Compare the API's KRW-BTC daily candles with daily bars built from the 15-minute candles."""
    rows, _ = daily.load(data / "raw" / "upbit" / "daily", "KRW-BTC")
    api = {r["date"]: r for r in rows}
    d15 = exp001.load(data, "KRW-BTC", 15)
    grid, (o, h, l, c, v) = ind.resample(d15["ts"], 15, 96, d15["open"], d15["high"], d15["low"], d15["close"], d15["volume"], need="ends")
    n = same_o = same_c = 0
    for t, oo, cc in zip(grid, o, c):
        r = api.get(t.strftime("%Y-%m-%d"))
        if r is None or cc is None or not ("2018-01-01" <= r["date"] < CONFIG["fetch_end"]):
            continue
        n += 1
        same_o += oo == r["open"]
        same_c += cc == r["close"]
    return {"days": n, "open_match": same_o / n, "close_match": same_c / n}


def run_market(root: Path, market: str) -> dict:
    cfg = exp005.CONFIG
    rows, sha = daily.load(root, market)
    d = daily.to_grid(rows)
    ent, ext = exp005.signals(d, cfg)["T1"]
    hold, never = [x is not None for x in d["close"]], [False] * len(d["close"])
    out = {"sha256": sha, "first": rows[0]["date"], "last": rows[-1]["date"], "days": len(rows), "segments": {}}
    for name in ("dev", "val"):
        lo, hi = _bounds(d["ts"], cfg["segments"][name])
        seg = {"missing_days": sum(1 for i in range(lo, hi) if d["close"][i] is None)}
        for key, (e, x), mult in (("B0", (hold, never), 1), ("T1", (ent, ext), 1), ("T1_2x", (ent, ext), 2)):
            r = exp003._sim(d, e, x, lo, hi, cfg["fee"] * mult, cfg["slip"] * mult)
            m = metrics(r, cfg["cash"])
            _, dr = stats.daily_log_returns(r["eq_ts"], r["equity"], cfg["cash"])
            seg[key] = {"ann_log": float(dr.mean() * 365), "sharpe": stats.sharpe(dr), "max_drawdown": m["max_drawdown"],
                        "trades": m["trades"], "net_return": m["net_return"], "exposure": m["exposure"]}
        a, b = seg["T1"], seg["B0"]
        seg["passes"] = bool(a["ann_log"] > 0 and a["sharpe"] is not None and b["sharpe"] is not None
                             and a["sharpe"] > b["sharpe"] and a["max_drawdown"] < b["max_drawdown"])
        seg["beats_hold"] = a["ann_log"] > b["ann_log"]
        out["segments"][name] = seg
    return out


def run(data: Path) -> dict:
    root = data / "raw" / "upbit" / "daily"
    chosen = json.loads((root / "selection.json").read_text(encoding="utf-8"))["markets"]
    res = {"config": CONFIG, "markets": {m: run_market(root, m) for m in chosen}, "data_check": data_check(data),
           "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "summary": {}}
    n = len(chosen)
    for name in ("dev", "val"):
        segs = [m["segments"][name] for m in res["markets"].values()]
        res["summary"][name] = {
            "pass_share": sum(s["passes"] for s in segs) / n,
            "positive_share": sum(s["T1"]["ann_log"] > 0 for s in segs) / n,
            "positive_2x_share": sum(s["T1_2x"]["ann_log"] > 0 for s in segs) / n,
            "beats_hold_share": sum(s["beats_hold"] for s in segs) / n,
            "median_diff": median(s["T1"]["ann_log"] - s["B0"]["ann_log"] for s in segs),
            "median_t1": median(s["T1"]["ann_log"] for s in segs), "median_b0": median(s["B0"]["ann_log"] for s in segs),
            "hold_positive_share": sum(s["B0"]["ann_log"] > 0 for s in segs) / n,
        }
    share = res["summary"]["val"]["pass_share"]
    res["verdict"] = ("데이터 부족" if n < CONFIG["min_markets"] else "지지" if share >= CONFIG["support"]
                      else "불지지" if share < CONFIG["against"] else "혼재")
    return res


def render(res: dict) -> str:
    L: list[str] = []
    w = L.append
    n = len(res["markets"])
    w("# EXP-007 결과 | S-004를 다른 종목에 적용\n")
    w(f"생성: {res['generated_at']}. 실행 명령: `uv run argus exp007 --fetch`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("종목 선정, 조건, 판정 기준은 데이터를 받기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 16절에 고정했다. "
      "2026년 데이터는 받지 않았다. **현재 상장된 종목만 포함해 생존 편향이 있다.**\n")
    w(f"## 판정: **{res['verdict']}**\n")
    w(f"대상 {n}개 종목. 검증 구간에서 세 조건(연율 로그수익률 > 0, Sharpe > 매수 후 보유, 최대 낙폭 < 매수 후 보유)을 모두 만족한 비율로 판정한다. "
      "2/3 이상 지지, 1/3 미만 불지지.\n")
    w("| 구간 | 세 조건 모두 만족 | 규칙 수익 양수 | 비용 2배에서도 양수 | 매수 후 보유보다 높음 | 규칙 연율 중앙값 | 매수 후 보유 연율 중앙값 | 차이 중앙값 | 매수 후 보유 양수 |\n|---|---|---|---|---|---|---|---|---|")
    for name in ("dev", "val"):
        s = res["summary"][name]
        w(f"| {exp001.SEG_KO[name]} | {s['pass_share'] * 100:.0f}% | {s['positive_share'] * 100:.0f}% | {s['positive_2x_share'] * 100:.0f}% | "
          f"{s['beats_hold_share'] * 100:.0f}% | {_pct(s['median_t1'])} | {_pct(s['median_b0'])} | {_pct(s['median_diff'])}p | {s['hold_positive_share'] * 100:.0f}% |")
    w("")
    for name in ("val", "dev"):
        w(f"## {exp001.SEG_KO[name]}: 종목별\n")
        w("| 종목 | 규칙 연율 | 매수 후 보유 연율 | 규칙 Sharpe | 보유 Sharpe | 규칙 최대 낙폭 | 보유 최대 낙폭 | 거래 수 | 비용 2배 연율 | 결측 일 | 세 조건 |\n|---|---|---|---|---|---|---|---|---|---|---|")
        for market, m in sorted(res["markets"].items(), key=lambda kv: -kv[1]["segments"][name]["T1"]["ann_log"]):
            s = m["segments"][name]
            a, b = s["T1"], s["B0"]
            w(f"| {market.replace('KRW-', '')} | {_pct(a['ann_log'])} | {_pct(b['ann_log'])} | {_num(a['sharpe'])} | {_num(b['sharpe'])} | "
              f"{_pct(-a['max_drawdown'])} | {_pct(-b['max_drawdown'])} | {a['trades']} | {_pct(s['T1_2x']['ann_log'])} | {s['missing_days']} | {'만족' if s['passes'] else '–'} |")
        w("")
    c = res["data_check"]
    w("## 데이터 대조\n")
    w(f"KRW-BTC의 API 일봉과 15분 봉 합성 일봉을 {c['days']:,}일 비교했다. 시가 일치 {c['open_match'] * 100:.2f}%, 종가 일치 {c['close_match'] * 100:.2f}%.\n")
    w("## 한계\n")
    w("- 생존 편향: 상장폐지된 종목이 빠져 매수 후 보유와 규칙 모두 실제보다 좋게 나온다.")
    w("- 종목들은 함께 움직인다. 종목 수는 독립 표본 수가 아니며 유의확률을 계산하지 않았다.")
    w("- 소형 종목의 실제 호가 차이는 가정 비용보다 클 수 있다. 일봉 시가에 원하는 수량이 체결된다고 가정했다.")
    w("- 규칙과 길이(20일)는 BTC, ETH 결과를 본 뒤에도 바꾸지 않았다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path, do_fetch: bool) -> dict:
    if do_fetch:
        fetch(data)
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "cross_market.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
