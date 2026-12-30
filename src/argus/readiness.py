"""What still stands between this installation and real trading, as a checklist.

Read-only: it sends no order and needs no API key. `blocking` marks the items
that must be true before a live session may start.
"""
from __future__ import annotations

import json

import os
import time
from pathlib import Path

from argus import clock
from argus.exec import gate
from argus.live import research

MIN_RECORDED_DAYS = 7


def _recorder(root: Path) -> tuple[bool, str, int]:
    ob = root / "data" / "raw" / "upbit" / "stream" / "orderbook"
    days = sorted(d.name for d in ob.iterdir() if d.is_dir()) if ob.exists() else []
    files = [f for d in days[-2:] for f in (ob / d).glob("*.jsonl.gz")]
    if not files:
        return False, "기록 파일 없음", 0
    age = time.time() - max(f.stat().st_mtime for f in files)
    return age < 120, f"마지막 기록 {age:.0f}초 전, 기록한 날 {len(days)}일", len(days)


def checks(root: Path, env: dict | None = None, measure_clock: bool = True) -> list[dict]:
    root = Path(root)
    out: list[dict] = []

    def add(group: str, name: str, ok: bool, detail: str, blocking: bool = True) -> None:
        out.append({"group": group, "name": name, "ok": bool(ok), "detail": detail, "blocking": blocking})

    exps = research.summary(root / "docs" / "experiments")
    rows = [r for x in exps for r in x["rows"]]
    cand = sum(r["verdict"] == "모의투자 후보" for r in rows)
    add("연구", "사전 기준을 통과한 전략", cand > 0, f"판정 {len(rows)}건 중 모의투자 후보 {cand}건")
    approved = [k for k, v in gate.APPROVED.items() if v]
    add("연구", "실거래 승인 전략", bool(approved), ", ".join(approved) if approved else "승인된 전략 없음. 주문 경로가 잠겨 있음")
    add("연구", "최종 미사용 구간(2026년)", not any(x["final_run"] for x in exps), "아직 열지 않음(보존 중)", blocking=False)

    cfg = gate.LiveConfig.load(root / "config" / "live.toml")
    strategy = approved[0] if approved else "(없음)"
    for name, ok, detail in gate.start_checks(cfg, strategy, root, env)[1:]:
        add("잠금 장치", name, ok, detail)
    add("잠금 장치", "주문 한도", True, f"1건 {cfg.max_order_krw:,.0f}원, 보유 {cfg.max_position_krw:,.0f}원, 일 손실 {cfg.max_daily_loss_krw:,.0f}원, "
        f"시간당 {cfg.max_orders_per_hour}회", blocking=False)

    ok, detail, days = _recorder(root)
    add("운영", "기록기 동작", ok, detail, blocking=False)
    add("운영", f"호가·체결 기록 {MIN_RECORDED_DAYS}일", days >= MIN_RECORDED_DAYS, f"{days}일 / {MIN_RECORDED_DAYS}일 (EXP-004, EXP-008 판정 조건)", blocking=False)
    m = clock.measure() if measure_clock else None
    if m:
        add("운영", "시계 오차 측정", True, f"PC 시계가 NTP보다 {-m['offset_ms']:+.0f} ms. 프로그램 안에서 보정 중", blocking=False)
    else:
        add("운영", "시계 오차 측정", False, "NTP 서버 응답 없음 또는 서버 간 불일치", blocking=False)
    ledger = root / "data" / "live" / "ledger.jsonl"
    if ledger.exists():
        from argus.exec.live import LiveBroker

        open_ = LiveBroker.unresolved(ledger)
        add("운영", "결과 미확인 주문 없음", not open_, f"{len(open_)}건: 거래소에서 확인 필요" if open_ else "없음")
    done = smoke_round_trips(root / "data" / "live")
    add("운영", "실제 거래소 주문 시험", done > 0,
        f"소액 왕복 {done}건 기록 있음(시장가 매수·매도). 지정가와 취소는 실제 거래소에서 미확인" if done
        else "주문 모듈은 가짜 거래소로만 시험함. 첫 실행은 최소 금액으로 직접 확인 필요")
    return out


def smoke_round_trips(folder: Path) -> int:
    """Connection-test ledgers (smoke-*.jsonl) that hold both a filled buy and a filled sell."""
    n = 0
    for path in sorted(folder.glob("smoke-*.jsonl")):
        sides = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("type") == "fill" and row.get("qty"):
                sides.add(row.get("side"))
        n += {"buy", "sell"} <= sides
    return n


def render(items: list[dict]) -> str:
    lines, group = [], None
    for c in items:
        if c["group"] != group:
            group = c["group"]
            lines.append(f"\n[{group}]")
        mark = "충족  " if c["ok"] else ("미충족" if c["blocking"] else "주의  ")
        lines.append(f"  {mark}  {c['name']}: {c['detail']}")
    blocking = [c for c in items if c["blocking"] and not c["ok"]]
    lines.append(f"\n실거래 시작 가능: {'예' if not blocking else '아니오'} (막는 항목 {len(blocking)}개)")
    return "\n".join(lines).lstrip("\n")
