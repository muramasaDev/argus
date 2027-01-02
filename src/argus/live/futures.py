"""EXP-037: the combined score, long and short, on five Bybit USDT perpetuals, in four paper books that differ only in leverage.

Rule, sizing, costs, liquidation arithmetic and verdict were fixed in docs/research/EXPERIMENTS.md section 50 before
the record began. Nothing here can send an order and no key is used: fills are computed against the public order
book, funding and liquidation against the public mark price. The books exist to show what leverage does to one signal.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from argus import stats
from argus.live.strategy import ComboHold, ComboParams

HOUR_MS, DAY_MS = 3_600_000, 86_400_000
CONFIG = {
    "id": "EXP-037",
    "start": "2027-01-01",
    "decide_on": "2027-12-31",
    "symbols": ["BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "DOGEUSDT"],
    "leverages": [1, 3, 5, 10],
    "seed": 10_000.0,
    "slots": 5,
    "fee": 0.00055,
    "max_spread": 0.01,
    "min_notional": 5.0,
    "every_s": 600.0,
    "min_day_share": 0.8,
    "block_days": 7, "bootstrap_n": 5000, "bootstrap_seed": 20261231, "alpha": 0.05,
}
RULE_STATUS = "미검증 (매도 쪽 시험 없음)"


def _ms(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp() * 1000)


def _day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d")


# ---- public market data, parsed from Bybit's answers ----

def bars_4h(get, symbol: str, end_ms: int) -> list[dict]:
    """One page of 4-hour bars that start before end_ms, for the signal only. Kept in memory, never written."""
    rows = get("kline", {"category": "linear", "symbol": symbol, "interval": "240", "end": end_ms - 1, "limit": 1000})["list"]
    return [{"ts": int(r[0]) // 1000, "open": float(r[1]), "high": float(r[2]), "low": float(r[3]), "close": float(r[4]), "volume": float(r[5])} for r in rows]


def mark_price(get, symbol: str) -> float:
    return float(get("tickers", {"category": "linear", "symbol": symbol})["list"][0]["markPrice"])


def order_book(get, symbol: str) -> tuple[list, list]:
    """(asks, bids), best first, as (price, size)."""
    r = get("orderbook", {"category": "linear", "symbol": symbol, "limit": 50})
    return [(float(p), float(q)) for p, q in r["a"]], [(float(p), float(q)) for p, q in r["b"]]


def mark_hours(get, symbol: str, start_ms: int, end_ms: int) -> list[tuple[int, float, float, float]]:
    """(start, open, high, low) of hourly mark-price bars starting in [start_ms, end_ms], oldest first."""
    rows = get("mark-price-kline", {"category": "linear", "symbol": symbol, "interval": "60", "start": start_ms, "end": end_ms, "limit": 1000})["list"]
    return sorted((int(r[0]), float(r[1]), float(r[2]), float(r[3])) for r in rows)


def fundings(get, symbol: str, start_ms: int, end_ms: int) -> list[tuple[int, float]]:
    """(settlement time, rate) in (start_ms, end_ms], oldest first."""
    rows = get("funding/history", {"category": "linear", "symbol": symbol, "startTime": start_ms, "endTime": end_ms, "limit": 200})["list"]
    return sorted((int(r["fundingRateTimestamp"]), float(r["fundingRate"])) for r in rows if start_ms < int(r["fundingRateTimestamp"]) <= end_ms)


def maintenance_rate(get, symbol: str) -> float:
    """Maintenance margin rate of the lowest risk tier."""
    rows = get("risk-limit", {"category": "linear", "symbol": symbol})["list"]
    low = [r for r in rows if r.get("isLowestRisk") == 1] or rows[:1]
    return float(low[0]["maintenanceMargin"])


# ---- arithmetic ----

def take_value(levels: list, value: float) -> tuple[float, float] | None:
    """Walk the levels until `value` of quote currency is spent. (quantity, average price), or None when the book is too thin."""
    left, qty = value, 0.0
    for price, size in levels:
        use = min(size, left / price)
        qty, left = qty + use, left - use * price
        if left <= 1e-9 * value:
            return qty, value / qty
    return None


def take_qty(levels: list, qty: float) -> float | None:
    """Average price of walking the levels for `qty` of the base asset, or None when the book is too thin."""
    left, cost = qty, 0.0
    for price, size in levels:
        use = min(size, left)
        cost, left = cost + use * price, left - use
        if left <= 1e-12 * qty:
            return cost / qty
    return None


def liquidation_price(side: int, entry: float, leverage: float, mmr: float) -> float:
    """Isolated margin: a long is liquidated at entry x (1 - 1/L + mmr), a short at entry x (1 + 1/L - mmr)."""
    return entry * (1 - side * (1 / leverage - mmr))


class Book:
    """One leverage tier: cash, isolated positions and an append-only ledger that rebuilds both."""

    def __init__(self, path: Path, leverage: float, seed: float):
        self.path, self.leverage, self.seed = Path(path), leverage, seed
        self.cash, self.pos, self.closed = seed, {}, []
        self.fees = self.funding = 0.0
        self.liquidations = 0
        self.blocked: dict[str, str] = {}          # symbol -> UTC day of its last liquidation: no new position that day
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._apply(json.loads(line))

    def write(self, ev: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        self._apply(ev)

    def _apply(self, ev: dict) -> None:
        k, s = ev["kind"], ev["symbol"]
        if k == "open":
            self.cash -= ev["margin"] + ev["fee"]
            self.fees += ev["fee"]
            self.pos[s] = {x: ev[x] for x in ("side", "qty", "entry", "margin", "liq", "mmr")} | {"opened_at": ev["ts"], "funded_to": ev["ts"], "funding": 0.0, "fee": ev["fee"], "posted": ev["margin"]}
        elif k == "funding":
            p = self.pos[s]                 # isolated margin: funding settles against the position, never the free cash
            p["margin"] -= ev["paid"]
            self.funding += ev["paid"]
            p["funded_to"], p["funding"] = ev["settled_at"], p["funding"] + ev["paid"]
        elif k == "add":                    # a later part of the same position (EXP-061): one average entry, one liquidation price
            p = self.pos[s]
            self.cash -= ev["margin"] + ev["fee"]
            self.fees += ev["fee"]
            p.update(qty=p["qty"] + ev["qty"], entry=ev["entry"], liq=ev["liq"], mmr=ev["mmr"], margin=p["margin"] + ev["margin"],
                     posted=p["posted"] + ev["margin"], fee=p["fee"] + ev["fee"], sized_at=ev["ts"])
        elif k == "reduce":                 # part of the position closed: quantity and margin shrink by the same share, entry and liquidation price stay
            p = self.pos[s]
            self.cash += ev["payout"] - ev["fee"]
            self.fees += ev["fee"]
            p.update(qty=p["qty"] - ev["qty"], margin=p["margin"] * (1 - ev["share"]), posted=p["posted"] - ev["payout"], fee=p["fee"] + ev["fee"], sized_at=ev["ts"])
        elif k in ("close", "liquidation"):
            p = self.pos.pop(s)
            fee = ev.get("fee", 0.0)
            self.cash += ev["payout"] - fee
            self.fees += fee
            if k == "liquidation":
                self.liquidations += 1
                self.blocked[s] = _day(ev["ts"] - 1)      # found from an hourly bar the time is the bar's end: 00:00 still belongs to the day before
            self.closed.append({"symbol": s, "side": p["side"], "opened_at": p["opened_at"], "closed_at": ev["ts"], "kind": k,
                                "pnl": ev["payout"] - p["posted"] - fee - p["fee"]})      # funding is already inside the payout

    def equity(self, marks: dict[str, float]) -> float:
        """Cash plus what each position would pay back at its mark. A position never returns less than nothing."""
        return self.cash + sum(max(0.0, p["margin"] + p["side"] * p["qty"] * (marks.get(s, p["entry"]) - p["entry"])) for s, p in self.pos.items())


class FuturesLedger:
    def __init__(self, root: Path, get=None, cfg: dict = CONFIG):
        if get is None:
            from argus.live import derivs

            get = derivs._get
        self.root, self._get, self.cfg = Path(root), get, cfg
        self.books = {lev: Book(self.root / f"x{lev}" / "ledger.jsonl", lev, cfg["seed"]) for lev in cfg["leverages"]}
        self.rule = ComboHold(ComboParams(markets=tuple(cfg["symbols"])))
        self._bars: dict[str, dict[int, dict]] = {}
        self._bars_day: dict[str, str] = {}
        self._mmr: dict[str, tuple[str, float]] = {}
        self._checked: dict[tuple, int] = {}       # (leverage, symbol, opened_at) -> hourly bars checked up to here
        self.marks: dict[str, float] = {}
        self._marked: dict[str, int] = {}          # symbol -> when its mark was read: the books are valued at these, not at the live price
        self.events: deque = deque(maxlen=200)
        self.note = ""
        self._closing: dict | None = None
        self.days: list[dict] = []
        self._lock = threading.Lock()              # a pass runs in a worker thread while the screen reads the books
        if (self.root / "days.jsonl").exists():
            self.days = [json.loads(x) for x in (self.root / "days.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]

    def _say(self, now_ms: int, kind: str, symbol: str, text: str) -> None:
        self.events.append({"ts": now_ms, "kind": kind, "symbol": symbol, "text": text})

    # ---- data ----

    def _refresh(self, symbol: str, now_ms: int) -> None:
        """Daily signal of one symbol, computed once per UTC day from 4-hour bars paged back far enough for the slowest vote."""
        today = _day(now_ms)
        if self._bars_day.get(symbol) == today and self.rule.signal.get(symbol, {}).get("day") is not None:
            return
        have = self._bars.setdefault(symbol, {})
        want, end = self.rule.p.history_days * 6, now_ms
        while True:
            rows = bars_4h(self._get, symbol, end)
            fresh = [r for r in rows if r["ts"] not in have]
            for r in rows:
                have[r["ts"]] = r
            if len(rows) < 1000 or not fresh or len(have) >= want + 200:
                break
            end = min(r["ts"] for r in rows) * 1000
        self.rule.update(symbol, list(have.values()), now_ms)
        self._bars_day[symbol] = today

    def _rate(self, symbol: str, now_ms: int) -> float:
        today = _day(now_ms)
        if self._mmr.get(symbol, ("", 0.0))[0] != today:
            self._mmr[symbol] = (today, maintenance_rate(self._get, symbol))
        return self._mmr[symbol][1]

    # ---- one pass ----

    def step(self, now_ms: int) -> None:
        if now_ms < _ms(self.cfg["start"]):
            self.note = f"{self.cfg['start']} 00:00 UTC 시작 대기"
            return
        if self.closing():
            self.note = f"{self.cfg['decide_on']} 마감"
            return
        if now_ms % DAY_MS < 120_000:
            return                      # the first two minutes of a UTC day: yesterday's last bar may not be final yet
        marks = {}
        for s in self.cfg["symbols"]:
            try:
                self._refresh(s, now_ms)
                marks[s] = mark_price(self._get, s)
            except Exception as e:
                self._say(now_ms, "WARN", s, f"시세를 받지 못함 ({type(e).__name__})")
        with self._lock:
            self.marks.update(marks)
            self._marked.update(dict.fromkeys(marks, now_ms))
            cache: dict = {}
            for book in self.books.values():
                for s in list(book.pos):
                    if s in marks:
                        try:
                            self._settle(book, s, marks[s], now_ms, cache)
                        except Exception as e:      # tried again at the next pass; nothing was written for this position
                            self._say(now_ms, "WARN", s, f"x{book.leverage} 정산을 미룸 ({type(e).__name__})")
            over = not self.cfg.get("judged", True) and _day(now_ms) > self.cfg["decide_on"]      # a comparison whose last day passed while the PC was off
            decided = False if over else self._trade(marks, now_ms)
            self.note = ""
            self._record(decided, now_ms)
            self.verdict(now_ms)
            self._close_record(now_ms, over)

    def _settle(self, book: Book, s: str, mark: float, now_ms: int, cache: dict) -> None:
        """Funding and liquidation of one position since it was last looked at, in time order."""
        p = book.pos[s]
        key = (book.leverage, s, p["opened_at"])
        first_bar = -(-p.get("sized_at", p["opened_at"]) // HOUR_MS) * HOUR_MS      # bars that began after the position took its present size
        check_from = max(first_bar, self._checked.get(key, 0))
        since = min(check_from, p["funded_to"] // HOUR_MS * HOUR_MS)
        if ("h", s, since) not in cache:
            cache[("h", s, since)] = mark_hours(self._get, s, since, now_ms)
        hours = cache[("h", s, since)]
        hit = None
        for t, _, hi, lo in hours:
            if t >= check_from and t + HOUR_MS <= now_ms and (lo <= p["liq"] if p["side"] > 0 else hi >= p["liq"]):
                hit = t + HOUR_MS
                break
        if hit is None and (mark <= p["liq"] if p["side"] > 0 else mark >= p["liq"]):
            hit = now_ms
        until = hit or now_ms
        if ("f", s, p["funded_to"]) not in cache:
            cache[("f", s, p["funded_to"])] = fundings(self._get, s, p["funded_to"], now_ms)
        opens = {t: o for t, o, _, _ in hours}
        for ts, rate in cache[("f", s, p["funded_to"])]:
            if ts > until:
                break
            paid = p["side"] * p["qty"] * opens.get(ts, p["entry"]) * rate
            book.write({"kind": "funding", "symbol": s, "ts": now_ms, "settled_at": ts, "rate": rate, "paid": paid})
        if hit is not None:
            book.write({"kind": "liquidation", "symbol": s, "ts": hit, "price": p["liq"], "payout": 0.0})
            self._say(now_ms, "LIQ", s, f"x{book.leverage} 강제 청산, 증거금 {p['margin']:,.0f} USDT 손실")
            return
        done = [t + HOUR_MS for t, *_ in hours if t + HOUR_MS <= now_ms]
        if done:
            self._checked[key] = max(done)

    def _trade(self, marks: dict[str, float], now_ms: int) -> bool:
        decided, books = False, {}
        for s in self.cfg["symbols"]:
            sig = self.rule.fresh(s, now_ms)
            if not sig or s not in marks:
                continue
            decided = True
            want = 1 if sig["score"] > 0 else -1 if sig["score"] < 0 else 0
            reason = f"{sig['day']} 결합 점수 {sig['score']:+.2f}"
            for book in self.books.values():
                have = book.pos[s]["side"] if s in book.pos else 0
                if have == want:
                    continue
                if s not in books:
                    try:
                        books[s] = order_book(self._get, s)
                    except Exception:
                        books[s] = None
                if not books[s] or not books[s][0] or not books[s][1]:
                    continue
                asks, bids = books[s]
                if have:
                    self._close(book, s, asks, bids, now_ms, reason)
                if want and s not in book.pos and book.blocked.get(s) != _day(now_ms):
                    self._open(book, s, want, asks, bids, marks, now_ms, reason)
        return decided

    def _close(self, book: Book, s: str, asks: list, bids: list, now_ms: int, reason: str) -> None:
        p = book.pos[s]
        price = take_qty(bids if p["side"] > 0 else asks, p["qty"])
        if price is None:
            return
        payout = max(0.0, p["margin"] + p["side"] * p["qty"] * (price - p["entry"]))
        fee = min(p["qty"] * price * self.cfg["fee"], payout)       # the closing fee comes out of what the position returns
        book.write({"kind": "close", "symbol": s, "ts": now_ms, "price": price, "payout": payout, "fee": fee, "reason": reason})
        self._say(now_ms, "EXIT", s, f"x{book.leverage} {'매수' if p['side'] > 0 else '매도'} 포지션 청산, {reason}")

    def _margin(self, book: Book, s: str, marks: dict, now_ms: int) -> float:
        """Margin a position of this symbol should have now."""
        return book.equity(marks) / self.cfg["slots"]

    def _open(self, book: Book, s: str, side: int, asks: list, bids: list, marks: dict, now_ms: int, reason: str) -> None:
        if (asks[0][0] - bids[0][0]) / ((asks[0][0] + bids[0][0]) / 2) > self.cfg["max_spread"]:
            return
        lev = book.leverage
        margin = min(self._margin(book, s, marks, now_ms), book.cash / (1 + lev * self.cfg["fee"]))
        if margin * lev < self.cfg["min_notional"]:
            return
        got = take_value(asks if side > 0 else bids, margin * lev)
        if got is None:
            return
        qty, entry = got
        mmr = self._rate(s, now_ms)
        book.write({"kind": "open", "symbol": s, "ts": now_ms, "side": side, "qty": qty, "entry": entry, "margin": margin, "mmr": mmr,
                    "liq": liquidation_price(side, entry, lev, mmr), "fee": margin * lev * self.cfg["fee"], "reason": reason})
        self._say(now_ms, "ENTRY", s, f"x{lev} {'매수' if side > 0 else '매도'} 포지션, {reason}")

    def _record(self, decided: bool, now_ms: int) -> None:
        today = _day(now_ms)
        if not decided or any(d["day"] == today for d in self.days):
            return
        rec = {"day": today, "ts": now_ms, "equity": {str(lev): b.equity(self.marks) for lev, b in self.books.items()},
               "held": {str(lev): len(b.pos) for lev, b in self.books.items()}}
        self.days.append(rec)
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / "days.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    async def keep_running(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.step, int(time.time() * 1000))
            except Exception as e:      # a failed pass is retried at the next one; the ledgers are only written by a completed event
                self.note = f"오류: {type(e).__name__}"
            await asyncio.sleep(self.cfg["every_s"])

    # ---- reading ----

    def _curve(self, lev) -> list[float]:
        return [self.cfg["seed"]] + [d["equity"][str(lev)] for d in self.days if d["day"] <= self.cfg["decide_on"]]

    @staticmethod
    def _drawdown(curve: list[float]) -> float:
        eq = np.asarray(curve, dtype=float)
        return float((1 - eq / np.maximum.accumulate(eq)).max()) if len(eq) else 0.0

    def closing(self) -> dict | None:
        """The closing table of a book registered as a comparison. Once it exists the book no longer trades."""
        p = self.root / "closing.json"
        if self._closing is None and not self.cfg.get("judged", True) and p.exists():
            self._closing = json.loads(p.read_text(encoding="utf-8"))
            self.marks.update(self._closing["marks"])
            self._marked.update(dict.fromkeys(self._closing["marks"], self._closing["closed_at"]))
        return self._closing

    def _close_record(self, now_ms: int, over: bool) -> None:
        """On the last day, after that day's decision is recorded: final equity, drawdown, liquidations, fees and funding per book, written once."""
        if self.cfg.get("judged", True) or not (over or (_day(now_ms) == self.cfg["decide_on"] and any(d["day"] == _day(now_ms) for d in self.days))):
            return
        if any(s not in self.marks for b in self.books.values() for s in b.pos):
            return                      # a held contract without a price: the next pass tries again
        books = []
        for lev, b in self.books.items():
            eq = b.equity(self.marks)
            books.append({"leverage": lev, "equity": eq, "max_drawdown": self._drawdown(self._curve(lev) + [eq]), "liquidations": b.liquidations, "fees": b.fees, "funding": b.funding})
        out = {"closed_at": now_ms, "days": len(self.days), "books": books, "marks": {s: self.marks[s] for b in self.books.values() for s in b.pos}}
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "closing.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

    def verdict(self, now_ms: int) -> dict | None:
        """Section 50's table, formed once on the decision day from the 1x book and then kept. A book registered as a comparison has none."""
        if not self.cfg.get("judged", True):
            return None
        p = self.root / "verdict.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        if _day(now_ms) < self.cfg["decide_on"]:
            return None
        elapsed = (_ms(self.cfg["decide_on"]) - _ms(self.cfg["start"])) // DAY_MS + 1
        recorded = sum(1 for d in self.days if d["day"] <= self.cfg["decide_on"])
        out: dict = {"decided_at": now_ms, "days": recorded, "elapsed": int(elapsed), "day_share": recorded / elapsed}
        base = self.cfg["leverages"][0]
        curve = np.asarray(self._curve(base), dtype=float)
        if recorded / elapsed < self.cfg["min_day_share"] or len(curve) < 3:
            out["verdict"] = "데이터 부족"
        else:
            r = curve[1:] / curve[:-1] - 1
            boot = stats.block_bootstrap_mean(r, self.cfg["block_days"], self.cfg["bootstrap_n"], self.cfg["bootstrap_seed"])
            out.update(mean=boot["mean"], p=boot["p"], ci_low=boot["ci_low"], ci_high=boot["ci_high"])
            out["verdict"] = "기각" if boot["mean"] <= 0 else "전진 지지" if boot["p"] < self.cfg["alpha"] else "근거 부족"
        out["books"] = [{"leverage": lev, "equity": self._curve(lev)[-1], "max_drawdown": self._drawdown(self._curve(lev)),
                         "liquidations": b.liquidations, "fees": b.fees, "funding": b.funding} for lev, b in self.books.items()]
        self.root.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        return out

    @property
    def marked_at(self) -> int | None:
        """The oldest mark among the held contracts, or None while any of them has no mark yet: its value would be the entry price."""
        held = {s for b in self.books.values() for s in b.pos}
        if not held:
            return max(self._marked.values(), default=None)
        times = [self._marked.get(s) for s in held]
        return None if None in times else min(times)

    def status(self, now_ms: int) -> dict:
        with self._lock:
            return self._status(now_ms)

    def _status(self, now_ms: int) -> dict:
        head = {"id": self.cfg["id"], "rule": "결합 점수 v0, 매수·매도", "rule_status": RULE_STATUS, "start": self.cfg["start"],
                "decide_on": self.cfg["decide_on"], "note": self.note, "seed": self.cfg["seed"], "fee": self.cfg["fee"]}
        if now_ms < _ms(self.cfg["start"]) and not self.days:
            return {**head, "started": False}
        closing = self.closing()
        signals = []
        for s in self.cfg["symbols"]:
            sig = self.rule.fresh(s, now_ms)
            signals.append({"symbol": s, "day": sig["day"] if sig else None, "score": sig["score"] if sig else None,
                            "side": None if not sig else 1 if sig["score"] > 0 else -1 if sig["score"] < 0 else 0, "mark": self.marks.get(s)})
        books = []
        for lev, b in self.books.items():
            eq = b.equity(self.marks)
            pos = [{"symbol": s, "side": p["side"], "qty": p["qty"], "entry": p["entry"], "mark": self.marks.get(s), "liq": p["liq"], "margin": p["margin"],
                    "pnl": p["side"] * p["qty"] * (self.marks.get(s, p["entry"]) - p["entry"]), "funding": p["funding"], "opened_at": p["opened_at"]}
                   for s, p in sorted(b.pos.items())]
            books.append({"leverage": lev, "equity": eq, "return": eq / b.seed - 1, "cash": b.cash, "fees": b.fees, "funding": b.funding,
                          "liquidations": b.liquidations, "closed": len(b.closed), "max_drawdown": self._drawdown(self._curve(lev) + [eq]), "positions": pos})
        return {**head, "started": True, "marked_at": self.marked_at, "signals": signals, "books": books, "days": len(self.days),
                "events": list(self.events)[-50:], "verdict": self.verdict(now_ms) if (self.root / "verdict.json").exists() else None,
                **({} if self.cfg.get("judged", True) else {"closing": closing and {k: closing[k] for k in ("closed_at", "days", "books")}})}


async def handler(request):
    from aiohttp import web

    book = request.app.get("futures")
    if book is None:
        return web.json_response({"id": CONFIG["id"], "started": False, "note": "실주문 세션에서는 기록하지 않습니다"}, dumps=lambda o: json.dumps(o, ensure_ascii=False))
    return web.json_response(await asyncio.to_thread(book.status, int(time.time() * 1000)), dumps=lambda o: json.dumps(o, ensure_ascii=False))
