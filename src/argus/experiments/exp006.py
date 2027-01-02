"""EXP-006: is the 20-day moving average of EXP-005 a narrow peak?

A sensitivity check, not a search for a better length. Conditions and the
plateau rule were fixed in docs/research/EXPERIMENTS.md section 14 first.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from argus import indicators as ind
from argus import stats
from argus.experiments import exp001, exp003, exp005
from argus.experiments.exp001 import UTC, _bounds, _num, _pct
from argus.sim import metrics

LENGTHS = [10, 15, 20, 30, 40, 50, 100, 200]
NEIGHBOURS = [15, 30]


def run(data: Path) -> dict:
    cfg = exp005.CONFIG
    out = {"lengths": LENGTHS, "neighbours": NEIGHBOURS, "markets": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for market in cfg["markets"]:
        d15 = exp001.load(data, market, cfg["source_unit"])
        grid, (o, h, l, c, v) = ind.resample(d15["ts"], cfg["source_unit"], cfg["unit"] // cfg["source_unit"],
                                             d15["open"], d15["high"], d15["low"], d15["close"], d15["volume"], need="ends")
        d = {"ts": grid, "open": o, "high": h, "low": l, "close": c, "volume": v}
        res = {}
        for name in ("dev", "val"):
            lo, hi = _bounds(grid, cfg["segments"][name])
            hold_sig = exp005.signals(d, cfg)
            runs = {}
            for n in ["B0"] + LENGTHS:
                if n == "B0":
                    ent, ext = hold_sig["hold"], hold_sig["never"]
                else:
                    ent, ext = exp005.signals(d, {**cfg, "sma_n": n})["T1"]
                r = exp003._sim(d, ent, ext, lo, hi, cfg["fee"], cfg["slip"])
                m = metrics(r, cfg["cash"])
                _, dr = stats.daily_log_returns(r["eq_ts"], r["equity"], cfg["cash"])
                runs[str(n)] = {"ann_log": float(dr.mean() * 365), "sharpe": stats.sharpe(dr), "max_drawdown": m["max_drawdown"],
                                "trades": m["trades"], "exposure": m["exposure"]}
            res[name] = runs
        out["markets"][market] = res
    ok = True
    for res in out["markets"].values():
        for n in NEIGHBOURS:
            ok &= res["dev"][str(n)]["ann_log"] > 0 and res["val"][str(n)]["ann_log"] > 0
            ok &= res["val"][str(n)]["sharpe"] > res["val"]["B0"]["sharpe"]
    out["verdict"] = "평탄" if ok else "봉우리"
    return out


def render(res: dict) -> str:
    L: list[str] = []
    w = L.append
    w("# EXP-006 결과 | 이동평균 길이 민감도\n")
    w(f"생성: {res['generated_at']}. 실행 명령: `uv run argus exp006`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 14절에 고정했다. "
      "20일이 좁은 봉우리인지 보는 확인이며, 더 좋은 길이를 고르기 위한 실험이 아니다. 최종 구간(2026년)은 실행하지 않았다.\n")
    w(f"## 판정: **{res['verdict']}**\n")
    w("이웃 길이 15일과 30일이 두 종목, 두 구간에서 모두 양수이고 검증 구간 Sharpe가 매수 후 보유보다 높으면 평탄이다.\n")
    for market, r in res["markets"].items():
        w(f"## {market}\n")
        w("| 길이(일) | 개발 연율 로그수익률 | 개발 Sharpe | 개발 최대 낙폭 | 검증 연율 로그수익률 | 검증 Sharpe | 검증 최대 낙폭 | 검증 거래 수 | 검증 시장 노출 |\n|---|---|---|---|---|---|---|---|---|")
        for n in ["B0"] + res["lengths"]:
            a, b = r["dev"][str(n)], r["val"][str(n)]
            label = "매수 후 보유" if n == "B0" else (f"**{n}**" if n == 20 else str(n))
            w(f"| {label} | {_pct(a['ann_log'])} | {_num(a['sharpe'])} | {_pct(-a['max_drawdown'])} | {_pct(b['ann_log'])} | {_num(b['sharpe'])} | "
              f"{_pct(-b['max_drawdown'])} | {b['trades']} | {b['exposure'] * 100:.1f}% |")
        w("")
    w("## 한계\n")
    w("- 여덟 길이의 결과는 서로 강하게 상관돼 있다. 독립된 여덟 번의 확인이 아니다.")
    w("- 이 표에서 가장 좋은 길이를 골라 쓰면 그 선택이 과최적화다. S-004는 20일로 고정한다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "sensitivity.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
