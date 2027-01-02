"""argus command line: data collection, validation, experiments and the terminal.

Only `smoke` and `live --real` can reach the order path, and both go through argus.exec.gate.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from argus.data import store, upbit
from argus.data.validate import validate_candles

UTC = timezone.utc


def _dt(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)


def cmd_fetch(a: argparse.Namespace) -> int:
    now = datetime.now(UTC)
    end = _dt(a.end) if a.end else now
    for market in a.market:
        for unit in a.unit:
            path = store.candle_path(a.data, "upbit", market, unit)
            old = store.read_candles(path)
            # Without --start, resume from the last stored candle, or take all history.
            start = _dt(a.start) if a.start else (old[-1]["ts"] if old else None)
            new = upbit.backfill(
                market, unit, start, end, now,
                progress=lambda oldest, n: print(f"\r{market} {unit}m back to {oldest:%Y-%m-%d %H:%M} ({n} bars)", end="", file=sys.stderr),
            )
            print(file=sys.stderr)
            manifest = store.write_candles(path, store.merge(old, new))
            print(json.dumps({"market": market, "unit": unit, "fetched": len(new), **manifest}))
    return 0


def cmd_validate(a: argparse.Namespace) -> int:
    ok = True
    for market in a.market:
        for unit in a.unit:
            path = store.candle_path(a.data, "upbit", market, unit)
            if not path.exists():
                print(json.dumps({"market": market, "unit": unit, "ok": False, "errors": [f"no file: {path}"]}))
                ok = False
                continue
            report = validate_candles(store.read_candles(path), unit, max_listed=a.list)
            path.with_suffix(".validation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps({"market": market, "unit": unit, **report}, indent=2))
            ok = ok and report["ok"]
    return 0 if ok else 1


def cmd_stream(a: argparse.Namespace) -> int:
    from argus.data import stream

    root = Path(a.data) / "raw" / "upbit" / "stream"
    try:
        counts = asyncio.run(stream.record(a.market, root, a.depth, a.seconds))
    except KeyboardInterrupt:
        return 0
    print(json.dumps(counts))
    return 0


def cmd_exp002(a: argparse.Namespace) -> int:
    from argus.experiments import exp002

    results = exp002.main(a.data, a.out, ["dev", "val"] + (["final"] if a.final else []))
    for v in results["verdicts"]:
        print(f"{v['market']} {v['variant']}: {v['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp005(a: argparse.Namespace) -> int:
    from argus.experiments import exp005

    results = exp005.main(a.data, a.out, ["dev", "val"] + (["final"] if a.final else []))
    for v in results["verdicts"]:
        print(f"{v['market']} {v['variant']}: {v['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp006(a: argparse.Namespace) -> int:
    from argus.experiments import exp006

    res = exp006.main(a.data, a.out)
    print(f"verdict: {res['verdict']}\nreport: {a.out / 'report.md'}")
    return 0


def cmd_exp007(a: argparse.Namespace) -> int:
    from argus.experiments import exp007

    res = exp007.main(a.data, a.out, a.fetch)
    print(f"markets: {len(res['markets'])}, verdict: {res['verdict']}\nreport: {a.out / 'report.md'}")
    return 0


def cmd_exp008(a: argparse.Namespace) -> int:
    from argus.experiments import exp008

    res = exp008.main(a.data / "raw" / "upbit" / "stream", a.out)
    for code, m in res["markets"].items():
        print(f"{code}: round trips {m['round_trips']}, {m['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp009(a: argparse.Namespace) -> int:
    from argus.experiments import exp009

    res = exp009.main(a.data, a.out, a.fetch)
    print(f"markets: {res['markets']}, verdicts: {res['verdicts']}\nreport: {a.out / 'report.md'}")
    return 0


def cmd_exp010(a: argparse.Namespace) -> int:
    from argus.data import tardis
    from argus.experiments import exp010

    if a.fetch:
        print(tardis.fetch(Path(a.data), exp010.CONFIG["markets"], exp010.days("dev") + exp010.days("val")))
    res = exp010.main(Path(a.data), a.out)
    for mk, m in res["passive"].items():
        print(f"{mk}: validation round trips {m['val']['round_trips']}, {m['verdict']}")
    print(f"signal entry rule: {res['signal_verdicts']['entry_rule']}; report: {a.out / 'report.md'}")
    return 0


def cmd_exp011(a: argparse.Namespace) -> int:
    from argus.experiments import exp011

    res = exp011.main(Path(a.data), a.events, a.out)
    for c in res["cells"]:
        print(f"{c['market']} {c['event']} {c['hyp']}: {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp012(a: argparse.Namespace) -> int:
    from argus.experiments import exp012

    res = exp012.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['market']} {c['variant']}: validation round trips {c['val']['round_trips']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp014(a: argparse.Namespace) -> int:
    from argus.experiments import exp014

    res = exp014.main(Path(a.data), a.out, fetch=a.fetch)
    for mk, m in res["markets"].items():
        for r in m["val"]["rules"].values():
            if "verdict" in r:
                print(f"{mk} hold {r['hold_s']}s: validation trades {r['trades']}, {r['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp026(a: argparse.Namespace) -> int:
    from argus.experiments import exp026

    res = exp026.main(Path(a.data), a.out)
    print(f"check: {'ok' if res['check']['ok'] else 'FAILED'} ({res['check']['got']:.4f} vs {res['check']['expected']:.4f})")
    for v in res["verdicts"]:
        print(f"{v['market']} {v['variant']}: {v['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0 if res["check"]["ok"] else 1


def cmd_exp027(a: argparse.Namespace) -> int:
    from argus.experiments import exp027

    res = exp027.main(Path(a.data), a.out)
    for v in res["verdicts"]:
        print(f"{v['market']} {v['variant']}: {v['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp029(a: argparse.Namespace) -> int:
    from argus.experiments import exp029

    res = exp029.main(Path(a.data), a.out)
    for v in res["verdicts"]:
        print(f"{v['market']}: {v['verdict']}")
    print(f"group: {res['group']['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp030(a: argparse.Namespace) -> int:
    from argus.experiments import exp030

    res = exp030.main(Path(a.data), a.out, download=not a.no_fetch)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp032(a: argparse.Namespace) -> int:
    from argus.experiments import exp032

    res = exp032.main(Path(a.data), a.out, fetch=not a.no_fetch)
    for c in res["cells"]:
        print(f"{c['market']} {c['state']} {c['horizon_days']}d: {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp033(a: argparse.Namespace) -> int:
    from argus.experiments import exp033

    res = exp033.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp034(a: argparse.Namespace) -> int:
    from argus.experiments import exp034

    res = exp034.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['market']} {c['horizon_bars']} bars: {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp031(a: argparse.Namespace) -> int:
    from argus.experiments import exp031

    if a.count:
        if not a.no_fetch:
            exp031.fetch(Path(a.data), a.until or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
        c = exp031.count(exp031.load(Path(a.data)))
        print(f"test days: {c['test_days']} of {c['needed']} (bars to {c['last_day_with_bars']}); run due: {c['run_due']}")
        return 0
    res = exp031.main(Path(a.data), a.out, download=not a.no_fetch, last_day=a.until)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp035(a: argparse.Namespace) -> int:
    from argus.experiments import exp035

    if a.count:
        c = exp035.count(Path(a.data) / "raw" / "bybit" / "liquidations")
        share = "-" if c["covered_share"] is None else f"{c['covered_share'] * 100:.1f}%"
        print(f"events: long {c['events']['long']}, short {c['events']['short']}; covered {c['covered_bars']} of {c['elapsed_bars']} bars ({share}); run due: {c['run_due']}")
        return 0
    res = exp035.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['side']} {c['horizon_bars']} bars: {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp060(a: argparse.Namespace) -> int:
    from argus.experiments import exp060

    if a.count:
        c = exp060.count(Path(a.data) / "raw" / "bybit" / "liquidations-alts")
        share = "-" if c["covered_share"] is None else f"{c['covered_share'] * 100:.1f}%"
        print(f"events: {c['events']}; weeks with events: {c['blocks']}; covered {share} of {c['elapsed_bars']} bars; run due: {c['run_due']}")
        return 0
    res = exp060.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['side']} {c['horizon_bars']} bars: {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp038(a: argparse.Namespace) -> int:
    from argus.experiments import exp038

    res = exp038.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp039(a: argparse.Namespace) -> int:
    from argus.experiments import exp039

    res = exp039.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp041(a: argparse.Namespace) -> int:
    from argus.experiments import exp041

    res = exp041.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp042(a: argparse.Namespace) -> int:
    from argus.experiments import exp042

    res = exp042.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp050(a: argparse.Namespace) -> int:
    from argus.experiments import exp050

    res = exp050.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp048(a: argparse.Namespace) -> int:
    from argus.experiments import exp048

    res = exp048.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp046(a: argparse.Namespace) -> int:
    from argus.experiments import exp046

    if a.fetch:
        print(exp046.fetch(Path(a.data)))
        return 0
    res = exp046.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp045(a: argparse.Namespace) -> int:
    from argus.experiments import exp045

    res = exp045.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp044(a: argparse.Namespace) -> int:
    from argus.experiments import exp044

    if a.fetch:
        print(exp044.fetch(Path(a.data)))
        return 0
    res = exp044.main(Path(a.data), a.out)
    print(f"verdict: {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_logos(a: argparse.Namespace) -> int:
    from argus.live import logos, market_api

    symbols = sorted(m[4:] for m in market_api.MarketData().listing() if m.startswith("KRW-"))
    res = logos.Logos(Path(a.data) / "external" / "upbit" / "logos").fetch_all(symbols, log=print)
    print(f"{len(symbols)} symbols: {res}")
    return 0


def cmd_exp028(a: argparse.Namespace) -> int:
    from argus.experiments import exp028

    res = exp028.main(Path(a.data), a.out, download=not a.no_fetch)
    for c in res["cells"]:
        print(f"{c['asset']} {c['horizon']}d: {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp025(a: argparse.Namespace) -> int:
    from argus.experiments import exp025

    res = exp025.main(Path(a.data), a.out, fetch=a.fetch)
    print(f"finished events {res['events']} of {res['config']['min_events']}, in progress {res['pending']}, {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp024(a: argparse.Namespace) -> int:
    from argus.experiments import exp024

    res = exp024.main(Path(a.data), a.out, fetch=a.fetch)
    print(f"validation: {res['val']['n']} round trips on {res['val']['symbol_days']} symbol-days, {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp023(a: argparse.Namespace) -> int:
    from argus.experiments import exp023

    res = exp023.main(Path(a.data), a.out, fetch=a.fetch)
    for c in res["cells"]:
        print(f"{c['horizon']}d stop={c['stop']}: validation events {c['val'].get('events', 0)}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp022(a: argparse.Namespace) -> int:
    from argus.experiments import exp022

    res = exp022.main(Path(a.data), a.out, fetch=a.fetch)
    s = res["summary"]
    print(f"matched {len(res['matched'])} of {res['upbit_coins']} coins, months {s['months']}, {s['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp021(a: argparse.Namespace) -> int:
    from argus.experiments import exp021

    res = exp021.main(Path(a.data), a.out)
    for sym, s in res["symbols"].items():
        print(f"{sym}: {s['all']['days']} days, annual on notional {s['all']['annual']:+.2%}, positive days {s['all']['positive_share']:.0%}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp020(a: argparse.Namespace) -> int:
    from argus.experiments import exp020

    res = exp020.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['window']}: validation events {c['val']['events']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp019(a: argparse.Namespace) -> int:
    from argus.experiments import exp019

    res = exp019.main(Path(a.data), a.out, fetch=a.fetch)
    for c in res["cells"]:
        print(f"{c['market']} {c['side']} {c['horizon_days']}d: validation flagged {c['val']['flagged']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp018(a: argparse.Namespace) -> int:
    from argus.experiments import exp018

    res = exp018.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['window']}: validation events {c['val']['events']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp017(a: argparse.Namespace) -> int:
    from argus.experiments import exp017

    res = exp017.main(Path(a.data), a.out, fetch=a.fetch)
    for c in res["cells"]:
        print(f"{c['market']} {c['side']} {c['horizon_days']}d: flagged {c['val']['flagged']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp059(a: argparse.Namespace) -> int:
    from argus.experiments import exp059

    res = exp059.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['side']} {c['cell']}: {c['val']['trades']} trades, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp057(a: argparse.Namespace) -> int:
    from argus.experiments import exp057

    if a.mark:
        print("mark price files:", exp057.fetch_mark(Path(a.data)), flush=True)
        res = exp057.mark_check(Path(a.data))
        (a.out / "mark.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(res["segments"], indent=1))
        return 0
    res = exp057.main(Path(a.data), a.out)
    print(f"{res['verdict']}: val {res['segments']['val']['tested']['ann']:+.4f} a year, p {res['segments']['val']['tested']['p']:.3f}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp056(a: argparse.Namespace) -> int:
    from argus.experiments import exp056

    res = exp056.main(Path(a.data), a.out)
    c = res["cells"][0]
    print(f"{c['verdict']}: val D4 {c['val']['d4'].get('mean')}, dev D4 {c['dev']['d4'].get('mean')}, markets {res['markets']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_presurge(a: argparse.Namespace) -> int:
    from argus.experiments import presurge

    res = presurge.main(Path(a.data), a.out, download=not a.no_download)
    print(f"found {res['found']}, kept {res['kept']}, with a control {res['with_control']}, windows fetched now {res['fetched_now']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp054(a: argparse.Namespace) -> int:
    from argus.experiments import exp054

    res = exp054.main(Path(a.data), a.out)
    o = res["segments"]["oos"]
    print(f"active days {o['active_days']}, {res['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp053(a: argparse.Namespace) -> int:
    from argus.experiments import exp053

    res = exp053.main(Path(a.data), a.out)
    c = res["cells"][0]
    print(f"validation days {c['val']['days']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp052(a: argparse.Namespace) -> int:
    from argus.experiments import exp052

    res = exp052.main(Path(a.data), a.out)
    c = res["cells"][0]
    print(f"validation days {c['val']['days']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp051(a: argparse.Namespace) -> int:
    from argus.experiments import exp051

    res = exp051.main(Path(a.data), a.out)
    c = res["cells"][0]
    print(f"validation days {c['val']['days']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp016(a: argparse.Namespace) -> int:
    from argus.experiments import exp016

    res = exp016.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['group']} {c['side']}: validation days {c['val']['days']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp015(a: argparse.Namespace) -> int:
    from argus.experiments import exp015

    res = exp015.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"{c['timeframe']} {c['cell']}: validation trades {c['val']['trades']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp013(a: argparse.Namespace) -> int:
    from argus.experiments import exp013

    res = exp013.main(Path(a.data), a.out)
    for c in res["cells"]:
        print(f"hold {c['hold_bars'] * 15}m: validation trades {c['val']['trades']}, {c['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_ready(a: argparse.Namespace) -> int:
    from argus import readiness

    items = readiness.checks(Path("."))
    print(readiness.render(items))
    return 0 if all(c["ok"] for c in items if c["blocking"]) else 2


def cmd_spreads(a: argparse.Namespace) -> int:
    from argus.experiments import spreads

    res = spreads.main(a.out, a.data)
    print(f"markets: {res['markets']}, candidates: {' '.join(res['candidates']) or 'none'}\nreport: {a.out}")
    return 0


def cmd_liqrates(a: argparse.Namespace) -> int:
    from argus.experiments import liqrates

    res = liqrates.main(Path(a.data), a.out)
    print(f"symbols: {res['data']['symbols']}")
    print(f"report: {a.out}")
    return 0


def cmd_hurdle(a: argparse.Namespace) -> int:
    from argus.experiments import hurdle

    hurdle.main(a.data, a.out)
    print(f"report: {a.out}")
    return 0


def cmd_exp004(a: argparse.Namespace) -> int:
    from argus.experiments import exp004

    results = exp004.main(a.data / "raw" / "upbit" / "stream", a.out)
    v = results["verdicts"]
    print(f"data sufficient: {v['data_sufficient']}; S-003 entry rule: {v['entry_rule']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp003(a: argparse.Namespace) -> int:
    from argus.experiments import exp003

    results = exp003.main(a.data, a.out, ["dev", "val"] + (["final"] if a.final else []))
    for v in results["verdicts"]:
        print(f"{v['market']} {v['unit']}m {v['variant']}: {v['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_exp001(a: argparse.Namespace) -> int:
    from argus.experiments import exp001

    segments = ["dev", "val"] + (["final"] if a.final else [])
    results = exp001.main(a.data, a.out, segments)
    for v in results["verdicts"]:
        print(f"{v['market']} {v['comparison']}: {v['verdict']}")
    print(f"report: {a.out / 'report.md'}")
    return 0


def cmd_keycheck(a: argparse.Namespace) -> int:
    """Read-only: does the exchange accept these keys, and what fee does the account pay? Sends no order."""
    from argus.exec import check, upbit

    try:
        api = upbit.UpbitPrivate.from_env()
    except RuntimeError:
        print(f"API 키가 환경 변수에 없습니다({upbit.ENV_ACCESS}, {upbit.ENV_SECRET}). scripts\\set-keys.ps1로 저장한 뒤 scripts\\start-live.ps1 -CheckOnly 를 실행하세요.")
        return 2
    ok, lines = check.run(api, a.market)
    print("\n".join(lines))
    return 0 if ok else 2


def cmd_smoke(a: argparse.Namespace) -> int:
    """Connection test with real money: one small market buy, then its market sell. Run by hand only."""
    import time

    from argus.exec import gate, upbit
    from argus.exec.live import LiveBroker

    root = Path(".")
    try:
        g = gate.SmokeGate(a.market, a.krw, root)
        api = upbit.UpbitPrivate.from_env()
    except (ValueError, RuntimeError) as e:
        print(f"시험 주문을 보내지 않았습니다: {e}")
        return 2
    failed = g._failed()
    if failed:
        print("시험 주문을 보내지 않았습니다. 충족되지 않은 조건: " + ", ".join(failed))
        print("scripts\\start-live.ps1 -Smoke 로 실행하면 키와 확인 문구를 순서대로 처리합니다.")
        return 2
    try:
        krw = next((float(x["balance"]) for x in api.accounts() if x["currency"] == "KRW"), 0.0)
        fee = float(api.chance(a.market)["bid_fee"])
    except upbit.UpbitError as e:
        print(f"시험 주문을 보내지 않았습니다. 거래소 조회 실패: {e}")
        return 2
    if krw < a.krw:
        print(f"시험 주문을 보내지 않았습니다. 주문 가능 KRW {krw:,.0f}원이 시험 금액 {a.krw:,.0f}원보다 적습니다.")
        return 2
    ledger = Path(a.data) / "live" / f"smoke-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    b = LiveBroker(api, g, a.krw, fee, ledger)
    now = lambda: int(time.time() * 1000)
    print(f"{a.market} 시장가 매수 {a.krw:,.0f}원(수수료 포함)을 보냅니다. 수수료율 {fee * 100:.3f}%")
    buy = b.buy(a.market, a.krw, [], now(), "connection test")
    if buy is None:
        print(f"매수가 체결되지 않았습니다: {getattr(b, 'last_reject', '') or '체결 수량 0'}")
        print(f"업비트 앱의 주문 내역에서 직접 확인하세요. 원장: {ledger}")
        return 2
    print(f"  매수 체결: 수량 {buy['qty']:.8f}, 금액 {buy['value']:,.0f}원, 수수료 {buy['fee']:,.2f}원")
    sell = b.sell(a.market, [], now(), "connection test")
    if sell is None:
        print(f"매도가 확인되지 않았습니다: {getattr(b, 'last_reject', '') or '체결 수량 0'}")
        print(f"{a.market} {buy['qty']:.8f}개가 계좌에 남아 있을 수 있습니다. 업비트 앱에서 확인하고 직접 매도하세요. 원장: {ledger}")
        return 2
    print(f"  매도 체결: 수량 {sell['qty']:.8f}, 금액 {sell['value']:,.0f}원, 수수료 {sell['fee']:,.2f}원")
    cost = buy["value"] + buy["fee"] - (sell["value"] - sell["fee"])
    print(f"왕복 완료. 시험 비용 {cost:,.0f}원(수수료 {buy['fee'] + sell['fee']:,.2f}원 포함). 원장: {ledger}")
    print("업비트 앱의 체결 내역과 위 수량, 금액, 수수료가 일치하는지 직접 대조하세요.")
    return 0


def _live_real(a: argparse.Namespace) -> int:
    """Start a session that sends real orders, only if every gate condition holds. Otherwise print why not."""
    from argus.exec import gate, upbit
    from argus.exec.live import LiveBroker
    from argus.live import engine

    root = Path(".")
    cfg = gate.LiveConfig.load(root / "config" / "live.toml")
    failed = [(n, d) for n, ok, d in gate.start_checks(cfg, a.strategy or "(없음)", root) if not ok]
    if failed:
        print("실거래를 시작하지 않았습니다. 충족되지 않은 조건:")
        for n, d in failed:
            print(f"  - {n}: {d}")
        print("전체 점검: uv run argus ready    절차: docs/GO_LIVE.md")
        return 2
    from argus.live.strategy import ObiScalp

    if a.strategy != ObiScalp.sid:
        # The terminal can only run the strategy it has code for. Approving another id must not start this one.
        print(f"터미널에 {a.strategy}의 실행 코드가 없습니다(현재 실행 가능한 전략: {ObiScalp.sid}). 시작하지 않았습니다.")
        return 2
    ledger = Path(a.data) / "live" / "ledger.jsonl"
    if ledger.exists() and LiveBroker.unresolved(ledger):
        print("결과가 확인되지 않은 주문이 원장에 있습니다. 거래소에서 확인한 뒤 다시 시작하세요: uv run argus ready")
        return 2
    api = upbit.UpbitPrivate.from_env()
    g = gate.Gate(cfg, a.strategy, root)
    if ledger.exists():
        broker = LiveBroker.restore_live(api, g, ledger)
    else:
        krw = next((float(x["balance"]) for x in api.accounts() if x["currency"] == "KRW"), 0.0)
        fee = float(api.chance(cfg.markets[0])["bid_fee"])
        broker = LiveBroker(api, g, min(krw, cfg.max_position_krw), fee, ledger)
    engine.serve(cfg.markets, a.data, 0, 0, a.port, False, False, auto=False, broker=broker)
    return 0


def _account_watch():
    """Read-only balance view of the real account, or None when no keys are set. Orders stay simulated."""
    import os
    import time

    from argus.data import daily
    from argus.exec import upbit
    from argus.live.account import AccountWatch

    if not os.environ.get(upbit.ENV_ACCESS) or not os.environ.get(upbit.ENV_SECRET):
        print("--account: no keys in the environment; the real account is not shown", file=sys.stderr)
        return None
    cache: dict = {"at": 0.0, "markets": set()}

    def listed() -> set[str]:
        if time.time() - cache["at"] > 3600:
            cache.update(at=time.time(), markets=set(daily.krw_markets()))
        return cache["markets"]

    # Only the balance listing is handed over: this object cannot place or cancel orders.
    return AccountWatch(upbit.UpbitPrivate.from_env().accounts, listed=listed)


def _bybit_watch():
    """Read-only wallet balance of the real Bybit account, or None when no keys are set."""
    import os

    from argus.live import bybit_account as bybit

    if not os.environ.get(bybit.ENV_KEY) or not os.environ.get(bybit.ENV_SECRET):
        print("--bybit: no keys in the environment; the Bybit balance is not shown", file=sys.stderr)
        return None
    return bybit.BybitWatch(bybit.BybitReadOnly.from_env().wallet_balance)   # the one call it can make


def cmd_live(a: argparse.Namespace) -> int:
    from argus.live import engine

    if a.real:
        return _live_real(a)
    engine.serve(a.market, a.data, a.seed, a.fee, a.port, not a.no_record, a.reset, auto=not a.no_auto,
                 account=_account_watch() if a.account else None, rule=a.rule,
                 bybit=_bybit_watch() if a.bybit else None)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="argus")
    p.add_argument("--data", type=Path, default=Path("data"), help="data root (default: ./data)")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn in (("fetch", cmd_fetch), ("validate", cmd_validate)):
        s = sub.add_parser(name)
        s.add_argument("--market", nargs="+", default=["KRW-BTC", "KRW-ETH"])
        s.add_argument("--unit", nargs="+", type=int, default=[15, 5], help="candle minutes")
        s.set_defaults(fn=fn)
        if name == "fetch":
            s.add_argument("--start", help="UTC ISO time; default resumes from stored data or takes all history")
            s.add_argument("--end", help="UTC ISO time (exclusive); default now")
        else:
            s.add_argument("--list", type=int, default=10, help="how many gaps and errors to list")
    s = sub.add_parser("stream", help="record trades and order book until Ctrl+C")
    s.add_argument("--market", nargs="+", default=["KRW-BTC", "KRW-ETH"])
    s.add_argument("--depth", type=int, default=15, choices=[1, 5, 15, 30], help="order book levels")
    s.add_argument("--seconds", type=float, help="stop after this long (default: run until Ctrl+C)")
    s.set_defaults(fn=cmd_stream)
    s = sub.add_parser("exp001", help="validate data, run B0-B4, write the report")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-001"))
    s.add_argument("--final", action="store_true", help="also run the held-out final segment (do this once, last)")
    s.set_defaults(fn=cmd_exp001)
    s = sub.add_parser("exp002", help="Strategy001 rules on 5m bars, with exit-reason counts")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-002"))
    s.add_argument("--final", action="store_true", help="also run the held-out final segment (do this once, last)")
    s.set_defaults(fn=cmd_exp002)
    s = sub.add_parser("exp003", help="EXP-001 breakout rules on 1h and 4h bars")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-003"))
    s.add_argument("--final", action="store_true", help="also run the held-out final segment (do this once, last)")
    s.set_defaults(fn=cmd_exp003)
    s = sub.add_parser("exp004", help="signal study on the recorded order book and trades")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-004"))
    s.set_defaults(fn=cmd_exp004)
    s = sub.add_parser("exp005", help="two daily trend rules from the literature")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-005"))
    s.add_argument("--final", action="store_true", help="also run the held-out final segment (do this once, last)")
    s.set_defaults(fn=cmd_exp005)
    s = sub.add_parser("exp006", help="moving-average length sensitivity of the EXP-005 rule")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-006"))
    s.set_defaults(fn=cmd_exp006)
    s = sub.add_parser("exp007", help="the EXP-005 rule on the other long-listed KRW markets")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-007"))
    s.add_argument("--fetch", action="store_true", help="select the markets and download their daily candles first")
    s.set_defaults(fn=cmd_exp007)
    s = sub.add_parser("exp008", help="passive round trips replayed on the recorded order book and trades")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-008"))
    s.set_defaults(fn=cmd_exp008)
    s = sub.add_parser("exp009", help="cross-sectional momentum on daily bars, weekly rebalance")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-009"))
    s.add_argument("--fetch", action="store_true", help="download daily candles for every KRW market first")
    s.set_defaults(fn=cmd_exp009)
    s = sub.add_parser("exp010", help="EXP-004 and EXP-008 rules on Tardis free first-of-month days")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-010"))
    s.add_argument("--fetch", action="store_true", help="download the free files first (no key, 2026 is never fetched)")
    s.set_defaults(fn=cmd_exp010)
    s = sub.add_parser("exp011", help="event study around scheduled FOMC statements and US CPI releases")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-011"))
    s.add_argument("--events", type=Path, default=Path("config/macro_events.json"))
    s.set_defaults(fn=cmd_exp011)
    s = sub.add_parser("exp012", help="walk-forward ridge filter on passive round-trip attempts (Tardis free days)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-012"))
    s.set_defaults(fn=cmd_exp012)
    s = sub.add_parser("exp014", help="does Binance lead Upbit at second scale (Tardis free days + Binance 1s klines)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-014"))
    s.add_argument("--fetch", action="store_true", help="download the Binance files that are not on disk yet")
    s.set_defaults(fn=cmd_exp014)
    s = sub.add_parser("exp026", help="the daily trend rule with its weight scaled by volatility")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-026"))
    s.set_defaults(fn=cmd_exp026)
    s = sub.add_parser("exp027", help="a combined score of fourteen indicator and pattern votes")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-027"))
    s.set_defaults(fn=cmd_exp027)
    s = sub.add_parser("exp029", help="the combined score on the sixteen altcoins of EXP-007")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-029"))
    s.set_defaults(fn=cmd_exp029)
    s = sub.add_parser("exp030", help="cross-sectional momentum, long and short, on Binance USDT perpetuals")
    s.add_argument("--no-fetch", action="store_true", help="use only the Binance files already on disk")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-030"))
    s.set_defaults(fn=cmd_exp030)
    s = sub.add_parser("exp032", help="returns after the extreme states of the Crypto Fear and Greed Index (prediction study)")
    s.add_argument("--no-fetch", action="store_true", help="use only the index file already on disk")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-032"))
    s.set_defaults(fn=cmd_exp032)
    s = sub.add_parser("exp033", help="maximum daily return, long the highest and short the lowest, on Binance USDT perpetuals")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-033"))
    s.set_defaults(fn=cmd_exp033)
    s = sub.add_parser("exp034", help="15-minute closes through round prices against placebo levels (prediction study)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-034"))
    s.set_defaults(fn=cmd_exp034)
    s = sub.add_parser("exp031", help="top traders' long-short ratio across USDT perpetuals, 2027 onward (forward test, runs once at 500 days)")
    s.add_argument("--count", action="store_true", help="print the number of test days so far; computes no correlation and no return")
    s.add_argument("--no-fetch", action="store_true", help="use only the files already on disk")
    s.add_argument("--until", default=None, help="last day to fetch, YYYY-MM-DD (default: today, UTC)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-031"))
    s.set_defaults(fn=cmd_exp031)
    s = sub.add_parser("exp035", help="returns after liquidation bursts on the terminal's own 2027 record (forward study, runs once)")
    s.add_argument("--count", action="store_true", help="print the number of events so far; reads no price")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-035"))
    s.set_defaults(fn=cmd_exp035)
    s = sub.add_parser("exp060", help="returns after liquidation bursts in fifty altcoins against bars of the same size (forward study, runs once)")
    s.add_argument("--count", action="store_true", help="print the number of events so far; reads no price")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-060"))
    s.set_defaults(fn=cmd_exp060)
    s = sub.add_parser("exp038", help="the combined score long and short on five perpetuals, 2021-2025, with leverage books (files on disk only)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-038"))
    s.set_defaults(fn=cmd_exp038)
    s = sub.add_parser("exp039", help="cross-sectional funding carry on USDT perpetuals (files on disk only)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-039"))
    s.set_defaults(fn=cmd_exp039)
    s = sub.add_parser("exp041", help="the weekly funding-carry rule of EXP-040 on Binance history (files on disk only)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-041"))
    s.set_defaults(fn=cmd_exp041)
    s = sub.add_parser("exp042", help="the weekly funding-carry rule reset to equal weight each week (files on disk only)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-042"))
    s.set_defaults(fn=cmd_exp042)
    s = sub.add_parser("exp044", help="the equal-weight weekly funding-carry rule on Bybit history (2026 is never fetched)")
    s.add_argument("--fetch", action="store_true", help="download daily bars and funding of every USDT perpetual, delisted ones included")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-044"))
    s.set_defaults(fn=cmd_exp044)
    s = sub.add_parser("exp045", help="the funding difference between two venues, hedged pair by pair, on the files already on disk")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-045"))
    s.set_defaults(fn=cmd_exp045)
    s = sub.add_parser("exp046", help="spot long against perpetual short for the tenth with the highest funding (2026 is never fetched)")
    s.add_argument("--fetch", action="store_true", help="download the spot daily bars of every perpetual on disk that has a spot pair, delisted ones included")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-046"))
    s.set_defaults(fn=cmd_exp046)
    s = sub.add_parser("exp048", help="the spot-perpetual pair held while its funding stays positive (files on disk only)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-048"))
    s.set_defaults(fn=cmd_exp048)
    s = sub.add_parser("exp050", help="the EXP-048 book with leverage on its short leg and liquidation (files on disk only)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-050"))
    s.set_defaults(fn=cmd_exp050)
    s = sub.add_parser("logos", help="keep the logo of every KRW market on this machine for the terminal")
    s.set_defaults(fn=cmd_logos)
    s = sub.add_parser("exp028", help="does the quarterly futures basis predict the next one and three months of spot returns")
    s.add_argument("--no-fetch", action="store_true", help="use only the Binance files already on disk")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-028"))
    s.set_defaults(fn=cmd_exp028)
    s = sub.add_parser("exp025", help="forward record of the listing short on 2027 listings; counts only until 100 events")
    s.add_argument("--fetch", action="store_true", help="read the site's file names and download the 2027+ files of new listings first")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-025"))
    s.set_defaults(fn=cmd_exp025)
    s = sub.add_parser("exp024", help="passive round trip on wide-tick perpetuals at maker fees (Bybit public history)")
    s.add_argument("--fetch", action="store_true", help="download the order-book and trade files of the picked symbol-days first")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-024"))
    s.set_defaults(fn=cmd_exp024)
    s = sub.add_parser("exp023", help="short new perpetual listings from day two, hedged with BTC, funding included")
    s.add_argument("--fetch", action="store_true", help="list the futures symbols and download their first three months first")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-023"))
    s.set_defaults(fn=cmd_exp023)
    s = sub.add_parser("exp022", help="altcoin funding: do last month's highest payers keep paying (descriptive)")
    s.add_argument("--fetch", action="store_true", help="download the Binance funding files for matched tickers first")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-022"))
    s.set_defaults(fn=cmd_exp022)
    s = sub.add_parser("exp021", help="daily distribution of funding received by spot long + perpetual short (descriptive)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-021"))
    s.set_defaults(fn=cmd_exp021)
    s = sub.add_parser("exp020", help="when the weakness after a KRW listing ends, against seasoned markets (predictor study)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-020"))
    s.set_defaults(fn=cmd_exp020)
    s = sub.add_parser("exp019", help="Upbit returns after an extreme kimchi premium (predictor study)")
    s.add_argument("--fetch", action="store_true", help="download Binance daily klines and the FRED won/dollar rate first (never 2026)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-019"))
    s.set_defaults(fn=cmd_exp019)
    s = sub.add_parser("exp018", help="returns right after a KRW listing, in excess of BTC (predictor study)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-018"))
    s.set_defaults(fn=cmd_exp018)
    s = sub.add_parser("exp017", help="spot returns after extreme perpetual funding (predictor study)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-017"))
    s.add_argument("--fetch", action="store_true", help="download the monthly funding files first (2020-01 to 2025-12)")
    s.set_defaults(fn=cmd_exp017)
    s = sub.add_parser("exp059", help="what follows chart patterns on perpetuals, bearish sold and bullish bought (downloads hourly bars)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-059"))
    s.set_defaults(fn=cmd_exp059)
    s = sub.add_parser("exp057", help="the tenfold paper book's rules (EXP-055) on 2021-2025 perpetual bars, at 1x and 10x")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-057"))
    s.add_argument("--mark", action="store_true", help="only the check after the run: liquidation judged on the mark price (downloads its bars)")
    s.set_defaults(fn=cmd_exp057)
    s = sub.add_parser("exp056", help="after a quarter-hour bar whose traded value lifted: the surge rate and the next hour (a prediction study)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-056"))
    s.set_defaults(fn=cmd_exp056)
    s = sub.add_parser("presurge", help="the minutes before a 5% quarter-hour bar against the same market a week earlier (a measurement)")
    s.add_argument("--out", type=Path, default=Path("docs/research/presurge"))
    s.add_argument("--no-download", action="store_true", help="use only the minute windows already on disk")
    s.set_defaults(fn=cmd_presurge)
    s = sub.add_parser("exp054", help="short the top fifth by the Upbit volume signal for a day, long the rest, with fees and funding")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-054"))
    s.set_defaults(fn=cmd_exp054)
    s = sub.add_parser("exp053", help="perpetual returns of the coins sorted by the Upbit volume signal (bars already on disk)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-053"))
    s.set_defaults(fn=cmd_exp053)
    s = sub.add_parser("exp052", help="the EXP-051 sort on Binance USDT perpetuals (bars already on disk)")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-052"))
    s.set_defaults(fn=cmd_exp052)
    s = sub.add_parser("exp051", help="next-day returns after abnormal own-volume days, Upbit KRW daily candles")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-051"))
    s.set_defaults(fn=cmd_exp051)
    s = sub.add_parser("exp016", help="daily reversal and momentum by liquidity group, long only")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-016"))
    s.set_defaults(fn=cmd_exp016)
    s = sub.add_parser("exp015", help="returns after bullish chart patterns on 15m and 60m bars")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-015"))
    s.set_defaults(fn=cmd_exp015)
    s = sub.add_parser("exp013", help="altcoin volume-surge breakout on 15m bars")
    s.add_argument("--out", type=Path, default=Path("docs/experiments/EXP-013"))
    s.set_defaults(fn=cmd_exp013)
    s = sub.add_parser("ready", help="checklist of what still blocks real trading (read-only)")
    s.set_defaults(fn=cmd_ready)
    s = sub.add_parser("keycheck", help="read-only check of the API keys, balance and fee rates (sends no order)")
    s.add_argument("--market", default="KRW-BTC")
    s.set_defaults(fn=cmd_keycheck)
    s = sub.add_parser("smoke", help="REAL money connection test: one small buy and its sell (run by hand)")
    s.add_argument("--market", default="KRW-BTC")
    s.add_argument("--krw", type=float, default=6000, help="amount including fee; above 5,000 and at most 10,000")
    s.set_defaults(fn=cmd_smoke)
    s = sub.add_parser("spreads", help="spread survey of every KRW market (about 5 minutes)")
    s.add_argument("--out", type=Path, default=Path("docs/research/SPREADS.md"))
    s.set_defaults(fn=cmd_spreads)
    s = sub.add_parser("hurdle", help="typical move per holding period next to the round-trip cost")
    s.add_argument("--out", type=Path, default=Path("docs/research/COST_HURDLE.md"))
    s.set_defaults(fn=cmd_hurdle)
    s = sub.add_parser("liqrates", help="how often a leveraged position was liquidated, by contract size, side, leverage and holding time (files on disk only)")
    s.add_argument("--out", type=Path, default=Path("docs/research/LIQUIDATION_RATES.md"))
    s.set_defaults(fn=cmd_liqrates)
    s = sub.add_parser("live", help="paper-trading terminal on live Upbit data (no real orders)")
    s.add_argument("--market", nargs="+", default=["KRW-BTC", "KRW-ETH"])
    s.add_argument("--seed", type=float, default=10_000_000, help="paper cash in KRW for a new ledger")
    s.add_argument("--fee", type=float, default=0.0005, help="fee per side for a new ledger (assumption)")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument("--no-auto", action="store_true", help="start with automatic entries off (key A turns them on)")
    s.add_argument("--rule", choices=["combo", "trend", "limit", "obi"], default="combo",
                   help="paper rule: combo = hold BTC and ETH while the combined score of fourteen votes is above zero (S-010), "
                        "trend = hold them above the 20-day mean (S-004), limit = resting limit round trips (S-006), "
                        "obi = market-order rule S-003 (rejected)")
    s.add_argument("--no-record", action="store_true", help="do not record trades and order book to disk")
    s.add_argument("--reset", action="store_true", help="archive the paper ledger and start from the seed")
    s.add_argument("--bybit", action="store_true", help="show the real Bybit wallet balance, read-only (needs keys in the environment)")
    s.add_argument("--account", action="store_true", help="show the real account balance, read-only (needs keys in the environment); orders stay simulated")
    s.add_argument("--real", action="store_true", help="send REAL orders; refuses unless every condition in docs/GO_LIVE.md holds")
    s.add_argument("--strategy", help="approved strategy id for --real")
    s.set_defaults(fn=cmd_live)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
