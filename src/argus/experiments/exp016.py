"""EXP-016: daily reversal and momentum among altcoins, by liquidity group, long only.

Registered in docs/research/EXPERIMENTS.md section 26 before anything here was computed.
Signal: the previous day's close-to-close return. Trade: buy at the day's open, sell at the next open.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.exec.upbit import krw_tick
from argus.experiments import exp009, exp013

CONFIG = {
    "id": "EXP-016",
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "window_days": 30,
    "min_listed_days": 60,
    "min_value_krw": 1e9,
    "groups": {"top": [0, 20], "lower": [20, 60]},
    "min_group": 10,
    "share": 0.2,
    "sides": ["reversal", "momentum"],
    "fee": 0.0005,
    "min_slip": 0.0005,
    "block_days": 7,
    "bootstrap_n": 5000,
    "seed": 20261229,
    "min_days": 300,
    "alpha": 0.05,
}
GROUP_KO = {"top": "상위 (1~20위)", "lower": "하위 (21~60위)"}
SIDE_KO = {"reversal": "반전 (내린 종목)", "momentum": "모멘텀 (오른 종목)"}


def groups(p: dict, d: int, cfg: dict = CONFIG) -> dict[str, np.ndarray]:
    """Market indices of each liquidity group on day d, ranked by mean traded value over the 30 days before d."""
    w = cfg["window_days"]
    if d < max(w, cfg["min_listed_days"]):
        return {}
    c = p["close"]
    value = (c * p["volume"])[d - w:d]
    first = np.argmax(np.isfinite(c), axis=0)
    ok = np.isfinite(value).all(axis=0) & np.isfinite(c).any(axis=0) & (d - first >= cfg["min_listed_days"])
    idx = np.flatnonzero(ok)
    mean = value[:, idx].mean(axis=0)
    keep = mean >= cfg["min_value_krw"]
    ranked = idx[keep][np.argsort(-mean[keep], kind="stable")]
    out = {}
    for name, (a, b) in cfg["groups"].items():
        g = ranked[a:b]
        if len(g) >= cfg["min_group"]:
            out[name] = g
    return out


def picks(p: dict, d: int, members: np.ndarray, side: str, cfg: dict = CONFIG) -> np.ndarray:
    """The fifth of the group with the lowest (reversal) or highest (momentum) return on day d-1. Ties keep rank order."""
    c = p["close"]
    sig = c[d - 1, members] / c[d - 2, members] - 1
    known = np.isfinite(sig)
    members, sig = members[known], sig[known]
    k = int(len(members) * cfg["share"])
    order = np.argsort(sig if side == "reversal" else -sig, kind="stable")
    return members[order[:k]]


def cost_side(px: np.ndarray, cfg: dict, slip_x: float = 1.0) -> np.ndarray:
    tick = np.array([krw_tick(float(x)) for x in px])
    return cfg["fee"] + slip_x * np.maximum(cfg["min_slip"], tick / px)


def day_returns(p: dict, d: int, held: np.ndarray, cfg: dict = CONFIG) -> dict | None:
    """Equal-weight open-to-open return of `held` from day d to d+1: gross, net, and net with doubled slippage."""
    o0, o1 = p["open"][d, held], p["open"][d + 1, held]
    ok = np.isfinite(o0) & np.isfinite(o1)
    if not ok.any():
        return None
    o0, o1 = o0[ok], o1[ok]
    net = lambda x: float((o1 * (1 - cost_side(o1, cfg, x)) / (o0 * (1 + cost_side(o0, cfg, x))) - 1).mean())
    return {"gross": float((o1 / o0 - 1).mean()), "net": net(1.0), "net2": net(2.0), "names": int(ok.sum()), "skipped": int((~ok).sum())}


def week_boot(x: np.ndarray, day_index: np.ndarray, cfg: dict = CONFIG) -> dict:
    """Mean per day with whole 7-day blocks resampled together."""
    out = exp013.day_boot(x, day_index // cfg["block_days"], cfg)
    out["blocks"] = out.pop("days")
    return out


def summarise(rows: list[dict], cfg: dict = CONFIG) -> dict:
    if not rows:
        return {"days": 0}
    col = lambda k: np.array([r[k] for r in rows])
    di, net = col("d"), col("net")
    eq = np.cumprod(1 + net)
    span = (di[-1] - di[0] + 1) / 365.25
    return {"days": len(rows), "net": week_boot(net, di, cfg), "gross": float(col("gross").mean()), "net_2x_slip": float(col("net2").mean()),
            "excess": week_boot(net - col("base"), di, cfg), "base": float(col("base").mean()), "win_share": float((net > 0).mean()),
            "names_per_day": float(col("names").mean()), "skipped_names": int(col("skipped").sum()),
            "annual_log": float(np.log(eq[-1]) / span), "max_drawdown": float((eq / np.maximum.accumulate(eq) - 1).min()),
            "base_annual_log": float(np.log1p(col("base")).sum() / span)}


def verdict(val: dict, dev: dict, cfg: dict = CONFIG) -> str:
    if val["days"] < cfg["min_days"]:
        return "데이터 부족"
    n, e = val["net"], val["excess"]
    if n["mean"] <= 0:
        return "기각"
    if (n.get("p_holm") is not None and n["p_holm"] < cfg["alpha"] and dev["days"] and dev["net"]["mean"] > 0 and val["net_2x_slip"] > 0
            and e["mean"] > 0 and e["p"] is not None and e["p"] < cfg["alpha"]):
        return "모의투자 후보"
    return "근거 부족"


def run(data: Path) -> dict:
    cfg = CONFIG
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    dates = [x.date() for x in p["dates"]]
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    rows = {(g, s): [] for g in cfg["groups"] for s in cfg["sides"]}
    spread = {g: [] for g in cfg["groups"]}
    skipped_days = {g: 0 for g in cfg["groups"]}
    for d in range(2, len(dates) - 1):
        if not seg["dev"][0] <= dates[d] < seg["val"][1]:
            continue
        gs = groups(p, d, cfg)
        for g in cfg["groups"]:
            if g not in gs:
                skipped_days[g] += 1
                continue
            base = day_returns(p, d, gs[g], cfg)
            got = {}
            for s in cfg["sides"]:
                held = picks(p, d, gs[g], s, cfg)
                r = day_returns(p, d, held, cfg) if len(held) else None
                if r is None or base is None:
                    continue
                got[s] = r
                rows[(g, s)].append({"d": d, "date": dates[d], "base": base["gross"], **r})
            if len(got) == 2:
                spread[g].append((dates[d], got["reversal"]["gross"] - got["momentum"]["gross"]))
    res = {"config": cfg, "markets": len(p["markets"]), "cells": [], "skipped_days": skipped_days, "reference": {},
           "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for (g, s), rs in rows.items():
        cell = {"group": g, "side": s}
        for k, (a, z) in seg.items():
            cell[k] = summarise([r for r in rs if a <= r["date"] < z], cfg)
        res["cells"].append(cell)
    cs = [c["val"]["net"] for c in res["cells"] if c["val"]["days"] and c["val"]["net"]["p"] is not None]
    for c, adj in zip(cs, stats.holm([c["p"] for c in cs])):
        c["p_holm"] = adj
    for c in res["cells"]:
        c["verdict"] = verdict(c["val"], c["dev"], cfg)
    for g, xs in spread.items():
        res["reference"][g] = {k: (float(np.mean([v for dt, v in xs if a <= dt < z])) if any(a <= dt < z for dt, _ in xs) else None)
                               for k, (a, z) in seg.items()}
    return res


def _pc(x, d=3):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    L = ["# EXP-016 알트코인 일간 반전과 모멘텀 (유동성 그룹별, 매수만)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 26절. 일봉이 있는 종목 {res['markets']}개. 2026년은 쓰지 않았다.",
         "전일 수익률로 정렬한 5분의 1을 시가에 사서 다음 날 시가에 판다. 지금 상장된 종목만 있어, 내린 종목을 사는 쪽이 실제보다 좋게 나온다.", "",
         "| 그룹 | 방향 | 구간 | 매매일 | 하루 평균 순수익 | 95% 구간 | p (Holm) | 비용 전 | 미끄러짐 2배 | 그룹 전체(비용 없음) | 초과분 (p) | 승률 | 하루 종목 수 | 연율 로그수익률 | 최대 낙폭 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k in ("dev", "val"):
            s = c[k]
            head = f"| {GROUP_KO[c['group']]} | {SIDE_KO[c['side']]} | {'개발' if k == 'dev' else '검증'} "
            if not s["days"]:
                L.append(head + f"| 0 | – | – | – | – | – | – | – | – | – | – | – | {c['verdict'] if k == 'val' else ''} |")
                continue
            n, e = s["net"], s["excess"]
            pv = "–" if n["p"] is None else f"{n['p']:.3f}" + (f" ({n['p_holm']:.3f})" if "p_holm" in n else "")
            L.append(head + f"| {s['days']:,} | {_pc(n['mean'])} | {_pc(n['ci_low'])} ~ {_pc(n['ci_high'])} | {pv} | {_pc(s['gross'])} | {_pc(s['net_2x_slip'])} | {_pc(s['base'])} | "
                     f"{_pc(e['mean'])} ({'–' if e['p'] is None else format(e['p'], '.3f')}) | {s['win_share']:.0%} | {s['names_per_day']:.1f} | {_pc(s['annual_log'], 0)} | "
                     f"{_pc(s['max_drawdown'], 0)} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "연율과 낙폭은 자산 전부를 그날 종목에 나눠 건 결과다. 초과분은 비용을 뺀 수익에서 같은 날 그룹 전체의 비용 없는 수익을 뺀 값이다.", "",
          "## 참고: 비용 전 '내린 5분의 1 − 오른 5분의 1' (판정 없음)", "", "| 그룹 | 개발 | 검증 |", "|---|---|---|"]
    for g, r in res["reference"].items():
        L.append(f"| {GROUP_KO[g]} | {_pc(r['dev'])} | {_pc(r['val'])} |")
    L += ["", "양수면 전일에 내린 종목이 오른 종목보다 다음 날 더 올랐다는 뜻이다(문헌의 반전 방향).",
          "그룹을 건너뛴 날(종목 10개 미만): " + ", ".join(f"{GROUP_KO[g]} {n:,}일" for g, n in res["skipped_days"].items()) + ".", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
