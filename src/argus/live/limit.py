"""Paper matching for resting limit orders. It cannot send a real order.

The exchange does not publish queue positions, so a resting order's place is modelled, with the same rule
EXP-008 registered for its replay (docs/research/EXPERIMENTS.md section 18):

- When the order is placed, everything displayed at its price is ahead of it.
- A trade at that price from the opposite taker side eats the queue. A later snapshot showing less than the
  queue lowers it to what is shown (cancellations ahead). If the price is no longer shown and it is now inside
  the spread, nobody is ahead.
- The order fills when the queue is used up and more trades arrive, when a trade prints through its price,
  or when the opposite best quote reaches it.

One thing is stricter than the replay: a trade that only partly overflows the queue fills only that part.
Known limits: no order entry delay, no exchange rejects, and the order of a snapshot and a trade that share
a timestamp is not known.
"""
from __future__ import annotations

from dataclasses import dataclass, field

Level = tuple[float, float]  # (price, size)
EPS = 1e-12


@dataclass
class Resting:
    oid: int
    market: str
    side: str            # "buy" rests on the bid side, "sell" on the ask side
    price: float
    qty: float
    queue: float         # size assumed to be ahead of this order at its price
    placed_ts: int
    expires_ts: int | None = None
    reason: str = ""
    filled: float = 0.0

    @property
    def left(self) -> float:
        return self.qty - self.filled

    def view(self) -> dict:
        return {"oid": self.oid, "market": self.market, "side": self.side, "price": self.price, "qty": self.qty,
                "filled": self.filled, "queue": self.queue, "placed_ts": self.placed_ts, "expires_ts": self.expires_ts}


def size_at(levels: list[Level], price: float) -> float | None:
    for p, s in levels:
        if p == price:
            return s
    return None


@dataclass
class LimitBook:
    """Resting paper orders and the events that fill them. Each call returns the fills it caused."""
    orders: dict[int, Resting] = field(default_factory=dict)
    _next: int = 1

    def place(self, market: str, side: str, price: float, qty: float, ts: int, bids: list[Level], asks: list[Level],
              ttl_ms: int | None = None, reason: str = "") -> Resting | None:
        """Rest an order. One that would cross the spread is refused: that is a market order, and the broker has those."""
        if side not in ("buy", "sell") or qty <= 0 or price <= 0:
            return None
        if side == "buy" and asks and price >= asks[0][0]:
            return None
        if side == "sell" and bids and price <= bids[0][0]:
            return None
        own = bids if side == "buy" else asks
        o = Resting(self._next, market, side, price, qty, size_at(own, price) or 0.0, ts,
                    ts + ttl_ms if ttl_ms is not None else None, reason)
        self.orders[o.oid] = o
        self._next += 1
        return o

    def cancel(self, oid: int) -> Resting | None:
        return self.orders.pop(oid, None)

    def open(self, market: str | None = None) -> list[Resting]:
        return [o for o in self.orders.values() if market is None or o.market == market]

    def expire(self, ts: int) -> list[Resting]:
        """Remove and return the orders whose time is up."""
        gone = [o for o in self.orders.values() if o.expires_ts is not None and ts >= o.expires_ts]
        for o in gone:
            del self.orders[o.oid]
        return gone

    def _fill(self, o: Resting, qty: float, ts: int, how: str) -> dict:
        qty = min(qty, o.left)
        o.filled += qty
        if o.left <= EPS:
            self.orders.pop(o.oid, None)
        return {"oid": o.oid, "market": o.market, "side": o.side, "price": o.price, "qty": qty, "ts": ts,
                "how": how, "done": o.left <= EPS, "reason": o.reason, "waited_ms": ts - o.placed_ts}

    def on_book(self, market: str, ts: int, bids: list[Level], asks: list[Level]) -> list[dict]:
        fills = []
        for o in self.open(market):
            own, other = (bids, asks) if o.side == "buy" else (asks, bids)
            crossed = bool(other) and (other[0][0] <= o.price if o.side == "buy" else other[0][0] >= o.price)
            if crossed:
                fills.append(self._fill(o, o.left, ts, "quote reached the price"))
                continue
            shown = size_at(own, o.price)
            if shown is not None:
                o.queue = min(o.queue, shown)
            elif own and (o.price > own[0][0] if o.side == "buy" else o.price < own[0][0]):
                o.queue = 0.0        # the price is inside the spread now: nobody else is quoting it
        return fills

    def on_trade(self, market: str, ts: int, price: float, volume: float, taker_buys: bool) -> list[dict]:
        fills = []
        for o in self.open(market):
            if (o.side == "buy") == taker_buys:      # a resting buy is hit by taker sells, a resting sell by taker buys
                continue
            through = price < o.price if o.side == "buy" else price > o.price
            if through:
                fills.append(self._fill(o, o.left, ts, "trade through the price"))
            elif price == o.price:
                over = volume - o.queue
                o.queue = max(o.queue - volume, 0.0)
                if over > EPS:
                    fills.append(self._fill(o, over, ts, "queue used up"))
        return fills
