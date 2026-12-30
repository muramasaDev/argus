"""Broker that sends real market orders through the gate. On the real exchange it has only run the small
connection test (one buy, one sell); no strategy has traded through it.

It keeps the PaperBroker bookkeeping and ledger format, so the terminal shows a
live account the same way as a paper one. Each order is written to the ledger
before it is sent (intent) and after its outcome is known (fill), so a crash
between the two leaves a record that `unresolved` finds at the next start.
If an outcome cannot be confirmed, the broker halts new entries.
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from argus.exec.gate import Gate
from argus.exec.upbit import UpbitError, UpbitPrivate
from argus.live.paper import PaperBroker, floor8


class LiveBroker(PaperBroker):
    is_live = True

    def __init__(self, api: UpbitPrivate, gate: Gate, seed: float, fee: float, ledger: Path | None = None,
                 poll_s: float = 0.2, wait_s: float = 5.0, sleep=time.sleep):
        super().__init__(seed, fee, ledger)
        self.api, self.gate, self.poll_s, self.wait_s, self._sleep = api, gate, poll_s, wait_s, sleep

    @classmethod
    def restore_live(cls, api: UpbitPrivate, gate: Gate, ledger: Path, **kw) -> "LiveBroker":
        """Rebuild cash and positions from the ledger. Call `unresolved` first: an open intent must be settled by hand."""
        paper = PaperBroker.restore(ledger)
        b = cls(api, gate, paper.seed, paper.fee, None, **kw)
        for f in paper.fills:
            b._apply({k: v for k, v in f.items() if k not in ("avg_px", "trade")})
        b._ledger = Path(ledger)
        return b

    def _wait(self, uuid_: str) -> dict | None:
        """The finished order, or None if it did not finish in time."""
        for _ in range(max(1, int(self.wait_s / self.poll_s))):
            o = self.api.order(uuid_=uuid_)
            if o.get("state") in ("done", "cancel"):
                return o
            self._sleep(self.poll_s)
        return None

    def _send(self, market: str, side: str, ord_type: str, volume, price, krw: float, closing: bool, ts: int, reason: str,
              expected_px: float | None = None) -> dict | None:
        held = sum(p["cost"] for p in self.pos.values())
        permit, why = self.gate.permit(market, side, ord_type, volume, price, krw, held, closing)
        if permit is None:
            self.last_reject = why
            return None
        ident = f"argus-{uuid.uuid4().hex}"
        self._write({"type": "intent", "identifier": ident, "market": market, "side": side, "ord_type": ord_type,
                     "volume": volume, "price": price, "ts": ts, "reason": reason})
        t0 = time.monotonic()
        try:
            sent = self.api.place(permit, market, side, ord_type, volume=volume, price=price, identifier=ident)
            t_ack = time.monotonic()
            done = self._wait(sent["uuid"])
            t_done = time.monotonic()
        except (UpbitError, OSError, KeyError, ValueError) as e:
            self.gate.halted = f"주문 결과 확인 실패 ({type(e).__name__}): 거래소에서 {ident} 확인 필요"
            self.last_reject = self.gate.halted
            return None
        if done is None:
            self.gate.halted = f"주문이 {self.wait_s:.0f}초 안에 끝나지 않음: 거래소에서 {ident} 확인 필요"
            self.last_reject = self.gate.halted
            return None
        trades = done.get("trades") or []
        qty = sum(float(t["volume"]) for t in trades)
        value = sum(float(t["funds"]) for t in trades)
        if qty <= 0:
            self._write({"type": "nofill", "identifier": ident, "uuid": done.get("uuid"), "state": done.get("state")})
            return None
        fill = {"type": "fill", "side": "buy" if side == "bid" else "sell", "market": market, "qty": qty, "value": value,
                "fee": float(done.get("paid_fee") or 0.0), "ts": ts, "reason": reason, "identifier": ident, "uuid": done.get("uuid")}
        # How long the exchange took and how far the fill landed from the quote the decision was made on.
        # ack_ms: request sent until the order was accepted. done_ms: request sent until the fill was confirmed
        # (includes our own polling interval, so it is an upper bound).
        fill["ack_ms"], fill["done_ms"] = round((t_ack - t0) * 1000, 1), round((t_done - t0) * 1000, 1)
        if expected_px:
            got = value / qty
            fill["expected_px"] = expected_px
            fill["slip_bp"] = round((got / expected_px - 1) * (1 if side == "bid" else -1) * 1e4, 2)   # positive = worse than quoted
        if fill["side"] == "sell":
            fill["qty"] = min(qty, self.pos[market]["qty"])
        before = self.realized
        out = self._commit(fill)
        if self.realized < before:
            self.gate.day_loss_krw += before - self.realized
        return out

    def buy(self, market: str, krw: float, asks: list, ts: int, reason: str = "") -> dict | None:
        spend = float(int(min(krw, self.cash) / (1 + self.fee)))  # the fee is charged on top of a market buy's amount
        return self._send(market, "bid", "price", None, spend, spend, False, ts, reason, expected_px=asks[0][0] if asks else None)

    def sell(self, market: str, bids: list, ts: int, reason: str = "") -> dict | None:
        p = self.pos.get(market)
        if not p:
            return None
        vol = floor8(p["qty"])
        return self._send(market, "ask", "market", vol, None, 0.0, True, ts, reason, expected_px=bids[0][0] if bids else None)

    @staticmethod
    def unresolved(ledger: Path) -> list[dict]:
        """Intents in the ledger that have no recorded outcome: they must be looked up on the exchange."""
        import json

        intents, closed = {}, set()
        for line in Path(ledger).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("type") == "intent":
                intents[r["identifier"]] = r
            elif r.get("type") in ("fill", "nofill") and r.get("identifier"):
                closed.add(r["identifier"])
        return [r for k, r in intents.items() if k not in closed]
