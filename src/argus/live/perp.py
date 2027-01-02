"""A paper account for perpetual contracts that takes orders typed on the order screen: side, leverage, isolated margin.

It follows what the exchange does with an isolated position. An order is filled against the public order book of
the contract, rounded down to the contract's quantity step, and pays the taker fee. The position posts its value
divided by the leverage as margin and is closed at a loss of that margin when the mark price reaches its
liquidation price. Funding is settled into the margin at every settlement the exchange reports.
A stop and a target can be set on a position: the mark price reaching one closes all of it at the market.

This is a practice account, not an experiment: an order typed by hand is no evidence for or against a rule, so no
verdict is attached and no study may read this ledger. Nothing here can send an order and no key is used.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from argus.experiments import liqrates
from argus.live import carry, futures

MINUTE_MS, HOUR_MS = 60_000, 3_600_000
BOARD_TTL_S = 0.8                # two open pages share one read of the public book
SYMBOL = re.compile(r"^[A-Z0-9]{2,20}USDT$")
CONFIG = {
    "seed": 10_000.0,                   # USDT, on paper
    "fee": 0.00055,                     # perpetual, taker
    "fee_innovation": 0.0011,           # perpetual in the exchange's Innovation Zone
    "min_notional": 5.0,                # the exchange's smallest order value, USDT
    "max_positions": 10,
    "leverages": [1, 3, 5, 10, 20],     # the steps offered on the screen; any whole number up to the contract's limit is taken
    "trigger_slip": 0.0003,             # assumed slippage of a stop or target found in a finished bar, where no book can be read
    "every_s": 15,                      # how often open positions are looked at
    "instruments_s": 600,               # how long the contract list is kept
    "instruments_retry_s": 30,          # after a failed refresh the last list stays in use this long before the next try
}
SIDES = {"long": 1, "short": -1}


def liquidation_price(side: int, entry: float, qty: float, margin: float, mmr: float) -> float:
    """Mark price at which the margin left equals the maintenance margin: entry -/+ margin/qty +/- mmr x entry."""
    return entry - side * (margin / qty - mmr * entry)


def level(x) -> float | None:
    """A typed stop or target: a positive price, None when left empty. Anything else raises ValueError."""
    if x is None or x == "":
        return None
    v = float(x)
    if not math.isfinite(v) or v <= 0:
        raise ValueError(x)
    return v


def levels_refused(side: int, bid: float, ask: float, liq: float, stop: float | None, target: float | None) -> str | None:
    """Why a stop or target cannot stand at these prices, or None. Both must lie on their own side of the market, the stop before the liquidation price."""
    if stop is not None and side * (stop - (bid if side > 0 else ask)) >= 0:
        return f"손절가는 현재가보다 {'낮아야' if side > 0 else '높아야'} 합니다"
    if stop is not None and side * (stop - liq) <= 0:
        return f"손절가가 강제 청산가({liq:,.6g})보다 멉니다"
    if target is not None and side * (target - (ask if side > 0 else bid)) <= 0:
        return f"목표가는 현재가보다 {'높아야' if side > 0 else '낮아야'} 합니다"
    return None


def round_down(qty: float, step: float) -> float:
    """`qty` rounded down to a multiple of the contract's quantity step."""
    if not step or step <= 0:
        return qty
    return math.floor(qty / step + 1e-9) * step


def mark_bars(get, symbol: str, start_ms: int, end_ms: int) -> list[tuple[int, int, float, float, float]]:
    """(start, length, open, high, low) of mark-price bars starting in [start_ms, end_ms], oldest first.

    Minutes; over a long gap hours, with minutes for the part hours at both ends. The exchange answers 1,000 bars at a time.
    """
    def read(size: int, a: int, b: int) -> list[tuple[int, int, float, float, float]]:
        out = []
        while a <= b:
            rows = get("mark-price-kline", {"category": "linear", "symbol": symbol, "interval": "60" if size == HOUR_MS else "1",
                                            "start": a, "end": min(b, a + 999 * size), "limit": 1000})["list"]
            out += [(int(r[0]), size, float(r[1]), float(r[2]), float(r[3])) for r in rows]
            a += 1000 * size
        return sorted(out)

    if end_ms - start_ms <= 900 * MINUTE_MS:
        return read(MINUTE_MS, start_ms, end_ms)
    first, last = -(-start_ms // HOUR_MS) * HOUR_MS, end_ms // HOUR_MS * HOUR_MS
    return read(MINUTE_MS, start_ms, first - 1) + read(HOUR_MS, first, last - 1) + read(MINUTE_MS, last, end_ms)


def decimals(price: str) -> int:
    """Digits after the point that carry a figure: '46765.10' has one."""
    return len(price.partition(".")[2].rstrip("0"))


class PerpAccount:
    def __init__(self, root: Path, get=None, cfg: dict = CONFIG):
        if get is None:
            from argus.live import derivs

            get = derivs._get
        self.root, self._get, self.cfg = Path(root), get, cfg
        self.path = self.root / "ledger.jsonl"
        self.cash = cfg["seed"]                    # wallet balance that is not posted as margin
        self.pos: dict[str, dict] = {}
        self.realized = self.fees = self.funding = 0.0
        self.liquidations = 0
        self.marks: dict[str, float] = {}
        self.events: deque = deque(maxlen=100)
        self.last: dict | None = None              # how the last typed order ended
        self.note = ""
        self.halted = lambda: False                # the terminal's emergency stop: no new exposure while it is on
        self.history = None                        # past liquidation rates by leverage (docs/research/liquidation_rates.json), shown on the form
        self._insts: tuple[float, dict[str, dict]] = (0.0, {})
        self._mmr: dict[str, float] = {}
        self._bars_at: dict[str, int] = {}         # symbol -> when its mark bars were last read
        self._boards: dict[str, tuple[float, dict]] = {}      # symbol -> when read, the board shown on the order screen
        self._board_locks: dict[str, threading.Lock] = {}     # one per contract: a slow answer for one must not hold up another
        self._insts_lock = threading.Lock()
        self._lock = threading.Lock()              # orders and the periodic pass run in worker threads
        self._tasks: set = set()                   # orders that are being worked on
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._apply(json.loads(line))

    # ---- the ledger: every change of the account is one line ----

    def _write(self, ev: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        self._apply(ev)

    def _apply(self, ev: dict) -> None:
        s, kind = ev["symbol"], ev["kind"]
        p = self.pos.get(s)
        if kind == "open":
            self.cash -= ev["margin"] + ev["fee"]
            self.fees += ev["fee"]
            if p is None:
                self.pos[s] = {"side": ev["side"], "qty": ev["qty"], "entry": ev["price"], "margin": ev["margin"], "leverage": ev["leverage"],
                               "mmr": ev["mmr"], "zone": ev.get("zone", ""), "step": ev.get("step", 0.0), "opened_at": ev["ts"], "since": ev["ts"],
                               "funded_to": ev["ts"], "checked_to": ev["ts"], "funding": 0.0, "fee": ev["fee"],
                               "stop": ev.get("stop"), "target": ev.get("target"), "armed_at": dict.fromkeys(("stop", "target"), ev["ts"])}
            else:      # the same side again: one position at the average price
                qty = p["qty"] + ev["qty"]
                p.update(entry=(p["entry"] * p["qty"] + ev["price"] * ev["qty"]) / qty, qty=qty, margin=p["margin"] + ev["margin"],
                         mmr=ev["mmr"], since=ev["ts"], checked_to=ev["ts"], fee=p["fee"] + ev["fee"])
                p.update({k: ev[k] for k in ("stop", "target") if ev.get(k) is not None})      # a level left empty stays as it was
        elif kind == "levels" and p:
            for k in ("stop", "target"):
                if ev[k] != p[k]:
                    p[k], p["armed_at"][k] = ev[k], ev["ts"]
            p["checked_to"] = max(p["checked_to"], ev["ts"] // MINUTE_MS * MINUTE_MS)      # every finished bar was judged before this line was written
        elif kind == "funding" and p:
            p["margin"] += ev["paid"]
            p["funding"] += ev["paid"]
            p["funded_to"] = ev["settled_at"]
            p["checked_to"] = max(p["checked_to"], ev["settled_at"])      # bars before it were judged with the margin of their time; a restart must not repeat that with today's
            self.funding += ev["paid"]
        elif kind == "close" and p:
            self.cash += ev["returned"]
            self.fees += ev["fee"]
            self.realized += ev["pnl"]
            if ev["qty"] >= p["qty"] * (1 - 1e-9):
                del self.pos[s]
            else:
                share = ev["qty"] / p["qty"]
                p.update(qty=p["qty"] - ev["qty"], margin=p["margin"] * (1 - share), since=ev["ts"], checked_to=ev["ts"])
        elif kind == "liquidation" and p:
            self.realized -= ev["margin"]
            self.liquidations += 1
            del self.pos[s]

    def _say(self, now_ms: int, kind: str, symbol: str, text: str) -> None:
        self.events.append({"ts": now_ms, "kind": kind, "symbol": symbol, "text": text})

    # ---- what the exchange says about a contract ----

    def _instruments(self) -> dict[str, dict]:
        """Every contract the exchange lists. One thread refreshes it; the others, and everyone after a failure, use the last full list."""
        keep = self.cfg["instruments_s"]
        at, rows = self._insts
        if rows and time.time() - at <= keep:
            return rows
        if not self._insts_lock.acquire(blocking=not rows):
            return rows
        try:
            at, rows = self._insts
            if not rows or time.time() - at > keep:
                try:
                    self._insts = (time.time(), self._read_instruments())
                except Exception:
                    if not rows:
                        raise
                    self._insts = (time.time() - keep + self.cfg["instruments_retry_s"], rows)
            return self._insts[1]
        finally:
            self._insts_lock.release()

    def _read_instruments(self) -> dict[str, dict]:
        rows, cursor = {}, ""
        while True:
            params = {"category": "linear", "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            r = self._get("instruments-info", params)
            for i in r["list"]:
                lot = i.get("lotSizeFilter") or {}
                rows[i["symbol"]] = {"status": i.get("status"), "type": i.get("contractType"), "quote": i.get("quoteCoin"),
                                     "zone": i.get("symbolType") or "", "max_leverage": carry._f((i.get("leverageFilter") or {}).get("maxLeverage")) or 1.0,
                                     "step": carry._f(lot.get("qtyStep")) or 0.0, "min_qty": carry._f(lot.get("minOrderQty")) or 0.0,
                                     "base": i.get("baseCoin") or ""}
            cursor = r.get("nextPageCursor") or ""
            if not cursor or not r["list"]:
                return rows

    def _contract(self, symbol: str) -> dict | None:
        """The contract when it is a USDT perpetual that trades now, else None."""
        if not SYMBOL.match(symbol or ""):
            return None
        i = self._instruments().get(symbol)
        return i if i and i["status"] == "Trading" and i["type"] == "LinearPerpetual" and i["quote"] == "USDT" else None

    def _rate(self, zone: str) -> float:
        return self.cfg["fee_innovation"] if zone == "innovation" else self.cfg["fee"]

    def _maintenance(self, symbol: str) -> float:
        if symbol not in self._mmr:
            self._mmr[symbol] = futures.maintenance_rate(self._get, symbol)
        return self._mmr[symbol]

    def _ticker(self, symbol: str) -> dict:
        t = self._get("tickers", {"category": "linear", "symbol": symbol})["list"][0]
        return {"mark": carry._f(t.get("markPrice")), "bid": carry._f(t.get("bid1Price")), "ask": carry._f(t.get("ask1Price")),
                "funding_rate": carry._f(t.get("fundingRate")), "next_funding_ms": int(t["nextFundingTime"]) if t.get("nextFundingTime") else None,
                "turnover_24h": carry._f(t.get("turnover24h"))}

    def _past(self, symbol: str, turnover: float | None) -> dict | None:
        """How often a position of this size of contract was liquidated in the past, by side, leverage and holding days. Facts for the form; nothing here limits an order."""
        res = self.history
        group = liqrates.group_of(symbol, turnover, res["config"]) if res else None
        if group is None:
            return None
        rows = {side: {str(lev): row["holds"] for lev in res["config"]["leverages"] if (row := liqrates.lookup(res, group, side, lev))} for side in SIDES}
        return {"group": group, "mmr": res["config"]["shown_mmr"][group], "from": res["data"]["first_entry"][:4], "to": res["data"]["last_day"][:4],
                **{side: {lev: {h: c["rate"] for h, c in holds.items()} for lev, holds in by.items()} for side, by in rows.items()}}

    def quote(self, symbol: str) -> dict:
        """What the order form needs to estimate a fill: prices, the leverage limit, the fee rate and the quantity step."""
        c = self._contract(symbol)
        if c is None:
            return {"symbol": symbol, "listed": False}
        t = self._ticker(symbol)
        return {"symbol": symbol, "listed": True, **t, "max_leverage": c["max_leverage"], "mmr": self._maintenance(symbol),
                "fee": self._rate(c["zone"]), "zone": c["zone"], "step": c["step"], "min_qty": c["min_qty"], "min_notional": self.cfg["min_notional"],
                "past": self._past(symbol, t["turnover_24h"])}

    def board(self, symbol: str) -> dict:
        """The contract's public book, last trades and 24-hour figures for the order screen. Read at most once a second per contract; nothing is saved."""
        if self._contract(symbol) is None:
            return {"symbol": symbol, "listed": False}
        with self._board_locks.setdefault(symbol, threading.Lock()):
            at, data = self._boards.get(symbol, (0.0, None))
            if data and time.monotonic() - at < BOARD_TTL_S:
                return data
            q = {"category": "linear", "symbol": symbol}
            with ThreadPoolExecutor(3) as pool:
                book, trades, t = (f.result() for f in [pool.submit(self._get, "orderbook", {**q, "limit": 25}), pool.submit(self._get, "recent-trade", {**q, "limit": 60}), pool.submit(self._get, "tickers", q)])
            t = t["list"][0]
            data = {"symbol": symbol, "listed": True, "ts": int(time.time() * 1000), "decimals": max((decimals(p) for p, _ in book["a"] + book["b"]), default=2),
                    "a": [[float(p), float(s)] for p, s in book["a"]], "b": [[float(p), float(s)] for p, s in book["b"]],
                    "trades": [{"ts": int(x["time"]), "p": float(x["price"]), "v": float(x["size"]), "b": x["side"] == "Buy"} for x in reversed(trades["list"])],      # oldest first
                    "price": carry._f(t.get("lastPrice")), "prev": carry._f(t.get("prevPrice24h")), "high": carry._f(t.get("highPrice24h")), "low": carry._f(t.get("lowPrice24h")),
                    "value_24h": carry._f(t.get("turnover24h")), "mark": carry._f(t.get("markPrice"))}
            self._boards[symbol] = (time.monotonic(), data)
            return data

    # ---- orders typed on the screen ----

    def order(self, symbol: str, side: str, margin, leverage, now_ms: int, stop=None, target=None) -> tuple[bool, str]:
        """Open or add to a position with `margin` USDT at `leverage`, with a stop and a target when given. Returns (done, message)."""
        with self._lock:
            done, text = self._order(symbol, side, margin, leverage, now_ms, stop, target)
            self.last = {"ts": now_ms, "ok": done, "text": text}
            self._say(now_ms, "ENTRY" if done else "WARN", symbol if SYMBOL.match(symbol or "") else "", text if done else "주문 거절: " + text)
            return done, text

    def _order(self, symbol: str, side: str, margin, leverage, now_ms: int, stop=None, target=None) -> tuple[bool, str]:
        sign = SIDES.get(side)
        try:
            margin, leverage = float(margin), float(leverage)
        except (TypeError, ValueError):
            return False, "증거금과 배율을 입력하세요"
        if sign is None or not math.isfinite(margin) or not math.isfinite(leverage) or margin <= 0:
            return False, "증거금과 배율을 입력하세요"
        try:
            stop, target = level(stop), level(target)
        except (TypeError, ValueError):
            return False, "손절가와 목표가는 0보다 큰 가격입니다"
        if self.halted():
            return False, "비상 정지 중에는 포지션을 열 수 없습니다"
        c = self._contract(symbol)
        if c is None:
            return False, "거래 중인 USDT 무기한 계약이 아닙니다"
        if leverage < 1 or leverage > c["max_leverage"] or leverage != int(leverage):
            return False, f"배율은 1배부터 {c['max_leverage']:g}배까지 정수로 고릅니다"
        if symbol in self.pos:
            self._settle(symbol, now_ms, bars=True)        # funding and liquidation up to now belong to the position as it was
            if symbol not in self.pos:
                return False, self._gone(symbol)
        p = self.pos.get(symbol)
        if p and p["side"] != sign:
            return False, "반대 방향 포지션이 있습니다. 먼저 청산하세요"
        if p and p["leverage"] != leverage:
            return False, f"이 종목은 {p['leverage']:g}배로 열려 있습니다. 같은 배율로 추가하세요"
        if p is None and len(self.pos) >= self.cfg["max_positions"]:
            return False, f"포지션은 {self.cfg['max_positions']}개까지 엽니다"
        rate = self._rate(c["zone"])
        if margin * (1 + leverage * rate) > self.cash + 1e-9:
            return False, "가용 증거금이 모자랍니다"
        asks, bids = futures.order_book(self._get, symbol)
        levels = asks if sign > 0 else bids
        got = futures.take_value(levels, margin * leverage)
        if got is None:
            return False, "호가 잔량이 모자랍니다"
        qty = round_down(got[0], c["step"])
        price = futures.take_qty(levels, qty) if qty > 0 else None
        if price is None or qty < c["min_qty"] or qty * price < self.cfg["min_notional"]:
            return False, "최소 주문 수량에 못 미칩니다"
        value = qty * price
        in_force = [x if x is not None or p is None else p[k] for k, x in (("stop", stop), ("target", target))]      # a level left empty stays as it is
        if any(x is not None for x in in_force):
            mark = self._ticker(symbol)["mark"] or price      # the levels are watched on the mark price, which can stand away from the book
            held_q, held_v, held_m = (p["qty"], p["qty"] * p["entry"], p["margin"]) if p else (0.0, 0.0, 0.0)      # the whole position, as it will be
            liq = liquidation_price(sign, (held_v + value) / (held_q + qty), held_q + qty, held_m + value / leverage, self._maintenance(symbol))
            why = levels_refused(sign, min(mark, bids[0][0] if bids else price), max(mark, asks[0][0] if asks else price), liq, *in_force)
            if why:
                return False, why
        self._write({"kind": "open", "symbol": symbol, "ts": now_ms, "side": sign, "qty": qty, "price": price, "leverage": leverage,
                     "margin": value / leverage, "fee": value * rate, "mmr": self._maintenance(symbol), "zone": c["zone"], "step": c["step"],
                     "bid": bids[0][0] if bids else None, "ask": asks[0][0] if asks else None, "stop": stop, "target": target})
        if p is None:
            self.marks[symbol] = price      # not the mark of an earlier position in the same contract
        return True, f"{symbol} {'롱' if sign > 0 else '숏'} {leverage:g}배 {qty:g} @ {price:,.6g}"

    def protect(self, symbol: str, levels: dict, now_ms: int) -> tuple[bool, str]:
        """Set, move or clear the stop and the target of a position. A key left out keeps its level, None or an empty text clears it."""
        with self._lock:
            done, text = self._protect(symbol, levels, now_ms)
            self.last = {"ts": now_ms, "ok": done, "text": text}
            self._say(now_ms, "LEVEL" if done else "WARN", symbol if SYMBOL.match(symbol or "") else "", text if done else "손절·목표 거절: " + text)
            return done, text

    def _protect(self, symbol: str, levels: dict, now_ms: int) -> tuple[bool, str]:
        if symbol not in self.pos:
            return False, "보유 포지션이 없습니다"
        try:
            new = {k: level(levels[k]) for k in ("stop", "target") if k in levels}
        except (TypeError, ValueError):
            return False, "손절가와 목표가는 0보다 큰 가격입니다"
        self._settle(symbol, now_ms, bars=True)        # what the old levels and the liquidation price already took comes first
        p = self.pos.get(symbol)
        if p is None:
            return False, self._gone(symbol)
        mark, liq = self.marks.get(symbol, p["entry"]), liquidation_price(p["side"], p["entry"], p["qty"], p["margin"], p["mmr"])
        why = levels_refused(p["side"], mark, mark, liq, new.get("stop"), new.get("target"))
        if why:
            return False, why
        now = {"stop": p["stop"], "target": p["target"], **new}
        self._write({"kind": "levels", "symbol": symbol, "ts": now_ms, **now})
        return True, f"{symbol} " + ", ".join(f"{name} {now[k]:,.10g}" if now[k] is not None else f"{name} 없음" for k, name in (("stop", "손절가"), ("target", "목표가")))

    def _gone(self, symbol: str) -> str:
        """What the pass just before an order did to the position the order was for."""
        how = next((e["kind"] for e in reversed(self.events) if e["symbol"] == symbol and e["kind"] in ("LIQ", "STOP", "TARGET")), "LIQ")
        return {"LIQ": "이미 강제 청산된 포지션입니다", "STOP": "이미 손절가에서 닫힌 포지션입니다", "TARGET": "이미 목표가에서 닫힌 포지션입니다"}[how]

    def close(self, symbol: str, share, now_ms: int) -> tuple[bool, str]:
        """Close `share` of a position (1 = all) against the order book. Returns (done, message)."""
        with self._lock:
            done, text = self._close(symbol, share, now_ms)
            self.last = {"ts": now_ms, "ok": done, "text": text}
            self._say(now_ms, "EXIT" if done else "WARN", symbol if SYMBOL.match(symbol or "") else "", text if done else "청산 거절: " + text)
            return done, text

    def _close(self, symbol: str, share, now_ms: int) -> tuple[bool, str]:
        try:
            share = float(share)
        except (TypeError, ValueError):
            share = 1.0
        if symbol not in self.pos or not 0 < share <= 1:
            return False, "청산할 포지션이 없습니다"
        self._settle(symbol, now_ms, bars=True)        # a position the mark price already took is not closed at a better price
        p = self.pos.get(symbol)
        if p is None:
            return False, self._gone(symbol)
        qty = p["qty"] if share >= 1 else round_down(p["qty"] * share, p["step"])
        if qty <= 0:
            return False, "청산 수량이 수량 단위에 못 미칩니다"
        asks, bids = futures.order_book(self._get, symbol)
        price = futures.take_qty(bids if p["side"] > 0 else asks, qty)
        if price is None:
            return False, "호가 잔량이 모자랍니다"
        got = self._exit(symbol, qty, price, now_ms)
        return True, f"{symbol} 청산 {qty:g} @ {price:,.6g}, 손익 {got:+,.2f} USDT"

    def _exit(self, symbol: str, qty: float, price: float, ts: int, **extra) -> float:
        """Write the close of `qty` at `price` and return what it gained after the fee."""
        p = self.pos[symbol]
        zone = (self._instruments().get(symbol) or {}).get("zone", p["zone"])
        part = qty / p["qty"]
        pnl, fee = p["side"] * (price - p["entry"]) * qty, qty * price * self._rate(zone)
        returned = max(0.0, p["margin"] * part + pnl - fee)      # isolated: a position cannot lose more than its margin
        gain = returned - p["margin"] * part
        self._write({"kind": "close", "symbol": symbol, "ts": ts, "qty": qty, "price": price, "pnl": gain + fee, "fee": fee, "returned": returned, **extra})
        return gain

    def _trigger(self, symbol: str, why: str, ts: int, now_ms: int, bar_open: float | None) -> bool:
        """Close the whole position because its stop or target was reached. False when the book is too thin for it now; the next pass tries again.

        In a finished bar the fill is the level, or the bar's open when that is already past it, less the assumed slippage. Now it is the public book.
        """
        p = self.pos[symbol]
        if ts == now_ms and bar_open is None:
            asks, bids = futures.order_book(self._get, symbol)
            price = futures.take_qty(bids if p["side"] > 0 else asks, p["qty"])
            if price is None:
                self.note = f"{symbol} 호가 잔량 부족, 다음 확인에서 다시 시도"
                return False
        else:
            past = p["side"] * (bar_open - p[why]) * (-1 if why == "stop" else 1) > 0
            price = (bar_open if past else p[why]) * (1 - p["side"] * self.cfg["trigger_slip"])
        at, qty = p[why], p["qty"]
        gain = self._exit(symbol, qty, price, ts, why=why, level=at, seen_at=now_ms)
        self._say(now_ms, why.upper(), symbol, f"{symbol} {'손절' if why == 'stop' else '목표 도달'} {qty:g} @ {price:,.6g}, 손익 {gain:+,.2f} USDT")
        return True

    # ---- funding and liquidation of open positions ----

    def _settle(self, symbol: str, now_ms: int, bars: bool) -> None:
        """Funding, liquidation, stop and target of one position since it was last looked at, in time order."""
        p = self.pos[symbol]
        mark = self._ticker(symbol)["mark"]
        if mark is not None:
            self.marks[symbol] = mark
        funds = carry.fundings(self._get, symbol, p["funded_to"], now_ms) if now_ms // HOUR_MS > p["funded_to"] // HOUR_MS else []
        rows = []
        if bars or funds:      # a settlement changes the margin, so the bars before it are judged first
            rows = mark_bars(self._get, symbol, p["checked_to"], now_ms)
            self._bars_at[symbol] = now_ms
        opens = {t: o for t, _, o, _, _ in rows}
        # Bars that began after the position last changed. The bar in which it changed also holds prices from before the change.
        # Each step is (time, order at the same time, high, low, funding rate, start): a finished bar, then a settlement, then the price now.
        steps = [(t + length, 0, hi, lo, None, t) for t, length, _, hi, lo in rows if t >= p["since"] and t + length <= now_ms]
        steps += [(ts, 1, None, None, rate, ts) for ts, rate in funds]
        if mark is not None:
            steps.append((now_ms, 2, mark, mark, None, now_ms))
        done_to = p["checked_to"]
        for ts, kind, hi, lo, rate, start in sorted(steps, key=lambda x: x[:2]):
            if rate is not None:
                m = opens.get(ts // MINUTE_MS * MINUTE_MS) or self.marks.get(symbol) or p["entry"]
                self._write({"kind": "funding", "symbol": symbol, "ts": now_ms, "settled_at": ts, "rate": rate, "mark": m, "paid": -p["side"] * p["qty"] * m * rate})
                continue
            liq = liquidation_price(p["side"], p["entry"], p["qty"], p["margin"], p["mmr"])
            worst, best = (lo, hi) if p["side"] > 0 else (hi, lo)
            bar_open = opens[start] if kind == 0 else None
            # A bar that began before a level was set holds older prices.
            hit = {k: start >= p["armed_at"][k] and p[k] is not None and p["side"] * (x - p[k]) * s >= 0 for k, x, s in (("stop", worst, -1), ("target", best, 1))}
            dead = p["side"] * (worst - liq) <= 0
            if dead and hit["stop"] and kind == 0 and p["side"] * (p["stop"] - liq) > 0 and p["side"] * (bar_open - liq) > 0:
                dead = False      # the bar opened short of both, so the price passed the stop first
            if dead:
                lost = p["margin"]
                self._write({"kind": "liquidation", "symbol": symbol, "ts": ts, "seen_at": now_ms, "price": liq, "margin": lost})
                self._say(now_ms, "LIQ", symbol, f"{symbol} 강제 청산 @ {liq:,.6g}, 증거금 {lost:,.2f} USDT 손실")
                return
            # A bar that touched both counts as stopped.
            why = next((k for k in ("stop", "target") if hit[k]), None)
            if why and self._trigger(symbol, why, ts, now_ms, bar_open):
                return
            if kind == 0:
                done_to = max(done_to, ts)
        p["checked_to"] = max(p["checked_to"], done_to)

    def step(self, now_ms: int) -> None:
        with self._lock:
            self.note = ""
            for s in list(self.pos):
                try:
                    self._settle(s, now_ms, bars=now_ms - self._bars_at.get(s, 0) >= MINUTE_MS)
                except Exception as e:      # one contract that cannot be read must not leave the others unwatched
                    self.note = f"{s} 확인 실패: {type(e).__name__}"

    async def keep_running(self) -> None:
        while True:
            if self.pos:
                try:
                    await asyncio.to_thread(self.step, int(time.time() * 1000))
                except Exception as e:      # a failed pass is retried at the next one
                    self.note = f"오류: {type(e).__name__}"
            await asyncio.sleep(self.cfg["every_s"])

    def spawn(self, msg: dict) -> None:
        """Work on a typed order without holding up the socket it came through."""
        task = asyncio.get_running_loop().create_task(self.command(msg))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def command(self, msg: dict) -> None:
        """An order or a close typed on the screen, sent over the terminal's socket."""
        now = int(time.time() * 1000)
        try:
            if msg.get("cmd") == "perp_order":
                await asyncio.to_thread(self.order, str(msg.get("symbol", "")), str(msg.get("side", "")), msg.get("margin"), msg.get("leverage"), now,
                                        msg.get("stop"), msg.get("target"))
            elif msg.get("cmd") == "perp_levels":
                await asyncio.to_thread(self.protect, str(msg.get("symbol", "")), msg, now)
            elif msg.get("cmd") == "perp_close":
                await asyncio.to_thread(self.close, str(msg.get("symbol", "")), msg.get("share", 1), now)
        except Exception as e:      # the exchange did not answer: nothing was written
            self.last = {"ts": now, "ok": False, "text": f"거래소 조회 실패 ({type(e).__name__})"}
            self._say(now, "WARN", "", "주문 거절: " + self.last["text"])

    # ---- reading ----

    def status(self, now_ms: int) -> dict:
        with self._lock:
            rows, used, open_pnl = [], 0.0, 0.0
            for s, p in sorted(self.pos.items(), key=lambda kv: kv[1]["opened_at"]):
                mark = self.marks.get(s, p["entry"])
                liq = liquidation_price(p["side"], p["entry"], p["qty"], p["margin"], p["mmr"])
                pnl = p["side"] * (mark - p["entry"]) * p["qty"]
                used, open_pnl = used + p["margin"], open_pnl + pnl
                rows.append({"symbol": s, "side": "long" if p["side"] > 0 else "short", "leverage": p["leverage"], "qty": p["qty"], "entry": p["entry"],
                             "mark": mark, "value": mark * p["qty"], "liquidation": liq, "distance": p["side"] * (mark - liq) / mark if mark else None,
                             "margin": p["margin"], "funding": p["funding"], "pnl": pnl, "roe": pnl / p["margin"] if p["margin"] > 0 else None,
                             "opened_at": p["opened_at"], "stop": p["stop"], "target": p["target"]})
            return {"seed": self.cfg["seed"], "equity": self.cash + used + open_pnl, "available": self.cash, "margin": used, "open_pnl": open_pnl,
                    "realized": self.realized, "fees": self.fees, "funding": self.funding, "liquidations": self.liquidations,
                    "positions": rows, "max_positions": self.cfg["max_positions"], "leverages": self.cfg["leverages"],
                    "events": list(self.events)[-50:], "last": self.last, "note": self.note, "halted": bool(self.halted()), "ts": now_ms}


def load_history(path: Path) -> dict | None:
    """The table `argus liqrates` wrote, or None when the file is absent or is not that table."""
    try:
        res = json.loads(Path(path).read_text(encoding="utf-8"))
        return res if {"config", "data", "rates"} <= set(res) else None
    except (OSError, ValueError):
        return None


def _json(data):
    from aiohttp import web

    return web.json_response(data, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def handler(request):
    acct = request.app.get("perp")
    if acct is None:
        return _json({"enabled": False, "note": "실주문 세션에서는 선물 모의 계좌를 쓰지 않습니다"})
    return _json({"enabled": True, **await asyncio.to_thread(acct.status, int(time.time() * 1000))})


async def handler_board(request):
    return await _symbol(request, "board")


async def handler_quote(request):
    return await _symbol(request, "quote")


async def _symbol(request, what: str):
    from aiohttp import web

    acct, symbol = request.app.get("perp"), request.query.get("symbol", "")
    if acct is None:
        return _json({"symbol": symbol, "listed": False})
    if not SYMBOL.match(symbol):
        raise web.HTTPBadRequest(text="symbol must look like BTCUSDT")
    try:
        return _json(await asyncio.to_thread(getattr(acct, what), symbol))
    except Exception as e:
        raise web.HTTPBadGateway(text=f"exchange did not answer ({type(e).__name__})")
