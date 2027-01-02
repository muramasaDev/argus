"""Paper broker: simulated fills against the live order book. It cannot send a real order.

Buys lift the ask levels and sells hit the bid levels that are actually
quoted, so spread and depth are paid for. Every fill is appended to a ledger
file, and replaying the ledger restores cash and positions after a restart.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

Level = tuple[float, float]  # (price, size)


def floor8(x: float) -> float:
    return math.floor(x * 1e8) / 1e8


class PaperBroker:
    def __init__(self, seed: float, fee: float, ledger: Path | None = None, min_order: float = 5000.0):
        self.seed = seed
        self.fee = fee
        self.min_order = min_order
        self.cash = seed
        self.pos: dict[str, dict] = {}  # market -> qty, cost, entry_ts, fees
        self.fees_paid = 0.0
        self.realized = 0.0
        self.closed: list[dict] = []
        self.fills: list[dict] = []
        self._ledger = Path(ledger) if ledger else None
        if self._ledger:
            self._ledger.parent.mkdir(parents=True, exist_ok=True)
            if not self._ledger.exists():
                self._write({"type": "seed", "cash": seed, "fee": fee})

    # ---- persistence ----

    def _write(self, rec: dict) -> None:
        if self._ledger:
            with open(self._ledger, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    @classmethod
    def restore(cls, ledger: Path, min_order: float = 5000.0) -> "PaperBroker":
        """Rebuild state by replaying the ledger. Nothing is written while replaying."""
        lines = [json.loads(x) for x in Path(ledger).read_text(encoding="utf-8").splitlines() if x.strip()]
        head = lines[0]
        if head.get("type") != "seed":
            raise ValueError(f"ledger does not start with a seed record: {ledger}")
        b = cls(head["cash"], head["fee"], None, min_order)
        for rec in lines[1:]:
            if rec["type"] == "fill":
                b._apply(rec)
        b._ledger = Path(ledger)
        return b

    # ---- orders ----

    def buy(self, market: str, krw: float, asks: list[Level], ts: int, reason: str = "") -> dict | None:
        """Spend up to `krw` (fee included) walking up the asks. Returns the fill, or None if rejected."""
        budget = min(krw, self.cash)
        qty = value = 0.0
        for price, size in asks:
            left = budget - value * (1 + self.fee)
            take = min(size, floor8(left / (price * (1 + self.fee))))
            if take <= 0:
                break
            qty += take
            value += take * price
        qty = floor8(qty)
        if value < self.min_order:
            return None
        return self._commit({"type": "fill", "side": "buy", "market": market, "qty": qty, "value": value,
                             "fee": value * self.fee, "ts": ts, "reason": reason})

    def sell(self, market: str, bids: list[Level], ts: int, reason: str = "", qty: float | None = None) -> dict | None:
        """Sell the position down the bids: all of it, or `qty` of it. If the quoted depth is too thin, the rest stays open."""
        p = self.pos.get(market)
        if not p:
            return None
        want = p["qty"] if qty is None else min(floor8(qty), p["qty"])
        if want <= 0:
            return None
        left, value = want, 0.0
        for price, size in bids:
            take = min(size, left)
            value += take * price
            left -= take
            if left <= 1e-12:
                break
        sold = want - max(left, 0.0)
        if sold <= 0:
            return None
        return self._commit({"type": "fill", "side": "sell", "market": market, "qty": sold, "value": value,
                             "fee": value * self.fee, "ts": ts, "reason": reason})

    def fill_at(self, market: str, side: str, qty: float, price: float, ts: int, reason: str = "") -> dict | None:
        """Book a fill of a resting limit order at its own price (argus.live.limit decides when and how much).

        A part fill may be smaller than the minimum order: the exchange's minimum applies to the order, not to its fills.
        """
        qty = floor8(qty)
        if qty <= 0 or price <= 0:
            return None
        value = qty * price
        if side == "buy":
            if value * (1 + self.fee) > self.cash + 1e-9:
                return None
        else:
            held = self.pos.get(market, {}).get("qty", 0.0)
            qty = min(qty, held)
            if qty <= 0:
                return None
            value = qty * price
        return self._commit({"type": "fill", "side": side, "market": market, "qty": qty, "value": value,
                             "fee": value * self.fee, "ts": ts, "reason": reason, "limit": True})

    def _commit(self, fill: dict) -> dict:
        self._apply(fill)
        self._write(fill)
        return fill

    def _apply(self, f: dict) -> None:
        m = f["market"]
        f["avg_px"] = f["value"] / f["qty"]
        self.fees_paid += f["fee"]
        if f["side"] == "buy":
            spent = f["value"] + f["fee"]
            self.cash -= spent
            p = self.pos.setdefault(m, {"qty": 0.0, "cost": 0.0, "fees": 0.0, "entry_ts": f["ts"], "reason": f["reason"]})
            p["qty"] += f["qty"]
            p["cost"] += spent  # what was paid, entry fee included
            p["fees"] += f["fee"]
        else:
            p = self.pos[m]
            got = f["value"] - f["fee"]
            self.cash += got
            share = f["qty"] / p["qty"]
            cost = p["cost"] * share
            pnl = got - cost
            self.realized += pnl
            trade = {
                "market": m, "qty": f["qty"], "entry_ts": p["entry_ts"], "exit_ts": f["ts"],
                "entry_px": (cost - p["fees"] * share) / f["qty"], "exit_px": f["avg_px"],
                "cost": cost, "proceeds": got, "pnl": pnl, "ret": got / cost - 1,
                "fees": p["fees"] * share + f["fee"],
                "entry_reason": p["reason"], "exit_reason": f["reason"],
            }
            self.closed.append(trade)
            f["trade"] = trade
            p["qty"] -= f["qty"]
            p["cost"] -= cost
            p["fees"] -= p["fees"] * share
            if p["qty"] <= 1e-12:
                del self.pos[m]
        self.fills.append(f)

    # ---- valuation ----

    def position_value(self, bids: dict[str, float]) -> float:
        """Positions marked at the best bid: what a sale would start at, before fees."""
        return sum(p["qty"] * bids.get(m, 0.0) for m, p in self.pos.items())

    def equity(self, bids: dict[str, float]) -> float:
        return self.cash + self.position_value(bids)

    def summary(self, bids: dict[str, float]) -> dict:
        pv = self.position_value(bids)
        cost_open = sum(p["cost"] for p in self.pos.values())
        wins = sum(1 for t in self.closed if t["pnl"] > 0)
        return {
            "seed": self.seed,
            "cash": self.cash,
            "position_value": pv,
            "equity": self.cash + pv,
            "ret": (self.cash + pv) / self.seed - 1,
            "realized": self.realized,
            "unrealized": pv - cost_open,
            "fees": self.fees_paid,
            "trades": len(self.closed),
            "wins": wins,
            "win_rate": wins / len(self.closed) if self.closed else None,
            "positions": [
                {"market": m, "qty": p["qty"], "avg_cost": p["cost"] / p["qty"], "cost": p["cost"],
                 "value": p["qty"] * bids.get(m, 0.0), "entry_ts": p["entry_ts"],
                 "ret": p["qty"] * bids.get(m, 0.0) * (1 - self.fee) / p["cost"] - 1 if bids.get(m) else None}
                for m, p in self.pos.items()
            ],
        }
