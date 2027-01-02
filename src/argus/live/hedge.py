"""EXP-049: a coin bought on the spot market and sold as its perpetual, kept while the funding stays positive, in four
paper books that differ only in the leverage of the short leg.

Every Monday the pairs whose perpetual paid the most funding over seven days join, and a pair that is held stays
until that funding is zero or less. The spot leg is paid in full; the short posts isolated margin of its value
divided by the leverage and is liquidated when the mark price reaches its liquidation price. Rule, sizing, costs,
liquidation arithmetic and verdict were fixed in docs/research/EXPERIMENTS.md section 62 before the record began.
Nothing here can send an order and no key is used: fills are computed against the public order books.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from pathlib import Path

from argus.experiments import exp030
from argus.live import carry, futures
from argus.live.futures import DAY_MS, HOUR_MS, _day, _ms

CONFIG = {
    "id": "EXP-049",
    "start": "2027-01-04",              # the first Monday of 2027, 00:00 UTC
    "decide_on": "2027-12-31",
    "leverages": [1, 3, 5, 10],
    "seed": 10_000.0,
    "fee": 0.00055,                     # perpetual, taker
    "fee_innovation": 0.0011,           # perpetual in the exchange's Innovation Zone
    "fee_spot": 0.001,                  # spot, taker
    "fee_spot_adventure": 0.002,        # spot pair in the exchange's Adventure Zone
    "crypto_kinds": ["", "innovation"],
    "groups": 10,
    "min_symbols": 50,
    "min_listed_days": 180,
    "min_turnover": 1_000_000.0,
    "funding_hours": 168,
    "cash_buffer": 0.005,               # share of the equity left unspent, so that the fees of a formation can be paid
    "min_notional": 5.0,                # a leg is not traded back to size for less than the exchange's smallest order
    "assumed_cost": 0.0015,
    "min_fills": 200,
    "max_failed_share": 0.05,
    "excluded_bases": exp030.CONFIG["excluded_bases"],
    "every_s": 600.0,
    "settle_s": 300.0,
}
RULE = "현물 매수 + 무기한 매도, 7일 펀딩비 상위 10분의 1 진입, 양수인 동안 보유"


# ---- public market data of the spot market, parsed from Bybit's answers ----

def spot_instruments(get) -> dict[str, dict]:
    """USDT spot pairs that trade now: symbol -> whether the pair sits in the Adventure Zone."""
    out, cursor = {}, ""
    while True:
        params = {"category": "spot", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        r = get("instruments-info", params)
        for i in r["list"]:
            if i.get("quoteCoin") == "USDT" and i.get("status") == "Trading":
                out[i["symbol"]] = {"adventure": str(i.get("innovation") or "0") == "1"}
        cursor = r.get("nextPageCursor") or ""
        if not cursor or not r["list"]:
            return out


def spot_tickers(get) -> dict[str, dict]:
    """symbol -> last price, best bid, best ask and 24-hour turnover in USDT."""
    rows = get("tickers", {"category": "spot"})["list"]
    return {r["symbol"]: {"last": carry._f(r.get("lastPrice")), "bid": carry._f(r.get("bid1Price")), "ask": carry._f(r.get("ask1Price")),
                          "turnover": carry._f(r.get("turnover24h")) or 0.0} for r in rows}


def spot_book(get, symbol: str) -> tuple[list, list]:
    """(asks, bids), best first, as (price, size)."""
    r = get("orderbook", {"category": "spot", "symbol": symbol, "limit": 50})
    return [(float(p), float(q)) for p, q in r["a"]], [(float(p), float(q)) for p, q in r["b"]]


def spot_listed(get, symbol: str, before_ms: int) -> bool:
    """True when the pair has a daily bar that began at or before `before_ms`."""
    return bool(get("kline", {"category": "spot", "symbol": symbol, "interval": "D", "end": before_ms, "limit": 1})["list"])


def liquidation_price(entry: float, qty: float, margin: float, mmr: float) -> float:
    """Isolated short: the mark price at which the margin left equals the maintenance margin."""
    return entry + margin / qty - mmr * entry


def leg_size(equity: float, pairs: int, leverage: float, buffer: float) -> float:
    """Value of one leg when `pairs` are held: the spot leg is paid in full, the short posts its value / leverage."""
    return equity * (1 - buffer) / (pairs * (1 + 1 / leverage))


class TierBook:
    """One leverage tier: cash, hedged pairs and an append-only ledger that rebuilds both."""

    def __init__(self, path: Path, leverage: float, seed: float):
        self.path, self.leverage, self.seed = Path(path), leverage, seed
        self.cash, self.pos = seed, {}
        self.fees = self.funding = self.lost = 0.0
        self.closed = self.skips = self.resized = self.liquidations = 0
        self.fills: list[tuple[int, float, float]] = []      # (time, value, one-way cost as a share of the value)
        self.formed: dict[str, dict] = {}                    # Monday (UTC day) -> the formation of that week
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._apply(json.loads(line))

    def write(self, ev: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        self._apply(ev)

    def _fill(self, ts: int, leg: dict | None) -> None:
        if leg:
            self.cash -= leg["fee"]
            self.fees += leg["fee"]
            self.fills.append((ts, leg["notional"], leg["fee"] / leg["notional"] + abs(leg["price"] - leg["mid"]) / leg["mid"]))

    def _apply(self, ev: dict) -> None:
        k, s = ev["kind"], ev.get("symbol")
        sp, pp = ev.get("spot"), ev.get("perp")
        if k == "open":
            self.cash -= sp["qty"] * sp["price"] + pp["margin"]
            self.pos[s] = {"sqty": sp["qty"], "sentry": sp["price"], "pqty": pp["qty"], "pentry": pp["price"], "margin": pp["margin"], "mmr": pp["mmr"],
                           "signal": ev.get("signal"), "zone": ev.get("zone", ""), "adventure": bool(ev.get("adventure")),
                           "opened_at": ev["ts"], "since": ev["ts"], "funded_to": ev["ts"], "funding": 0.0}
        elif k == "resize":         # dqty above zero adds at the fill price, below zero gives that much back
            p = self.pos[s]
            if sp:
                if sp["dqty"] > 0:
                    p["sentry"] = (p["sentry"] * p["sqty"] + sp["price"] * sp["dqty"]) / (p["sqty"] + sp["dqty"])
                self.cash -= sp["dqty"] * sp["price"]
                p["sqty"] += sp["dqty"]
            if pp:
                if pp["dqty"] > 0:
                    p["pentry"] = (p["pentry"] * p["pqty"] + pp["price"] * pp["dqty"]) / (p["pqty"] + pp["dqty"])
                    self.cash -= pp["margin"]
                    p["margin"] += pp["margin"]
                else:               # the closed share of the margin comes back with that share's result
                    self.cash += pp["release"]
                    p["margin"] -= pp["margin"]
                p["pqty"] += pp["dqty"]
            p["since"] = ev["ts"]
            self.resized += 1
        elif k == "funding":        # isolated margin: funding settles against the position, never the free cash
            p = self.pos[s]
            p["margin"] -= ev["paid"]
            self.funding += ev["paid"]
            p["funded_to"], p["funding"] = ev["settled_at"], p["funding"] + ev["paid"]
        elif k == "liquidation":    # the short is gone with its margin; the coin stays until it is sold
            p = self.pos[s]
            self.lost += p["margin"]
            p["pqty"], p["margin"] = 0.0, 0.0
            self.liquidations += 1
        elif k == "close":
            self.pos.pop(s)
            self.cash += sp["qty"] * sp["price"] + (pp["payout"] if pp else 0.0)
            self.closed += 1
        elif k == "skip":
            self.skips += 1
        elif k == "form":
            self.formed[ev["week"]] = ev
        if k in ("open", "resize", "close"):
            self._fill(ev["ts"], sp)
            self._fill(ev["ts"], pp)

    def equity(self, spot: dict[str, float], marks: dict[str, float]) -> float:
        """Cash, the coins at their last price, and what each short would pay back at its mark: never less than nothing."""
        total = self.cash
        for s, p in self.pos.items():
            total += p["sqty"] * (spot.get(s) or p["sentry"])
            if p["pqty"] > 0:
                total += max(0.0, p["margin"] + p["pqty"] * (p["pentry"] - (marks.get(s) or p["pentry"])))
        return total

    def cost(self, until_day: str | None = None) -> tuple[int, float | None]:
        """(fills, value-weighted one-way cost) over the fills on or before `until_day`."""
        rows = [(n, c) for ts, n, c in self.fills if until_day is None or _day(ts) <= until_day]
        total = sum(n for n, _ in rows)
        return len(rows), (sum(n * c for n, c in rows) / total if total > 0 else None)


def _quote(ob) -> float | None:
    """Mid price of an order book, or None when a side is empty."""
    return (ob[0][0][0] + ob[1][0][0]) / 2 if ob and ob[0] and ob[1] else None


class HedgeLedger:
    def __init__(self, root: Path, get=None, cfg: dict = CONFIG, pause: float | None = None):
        if get is None:
            from argus.live import derivs

            get, pause = derivs._get, 0.05 if pause is None else pause
        self.root, self._raw, self.cfg, self.pause = Path(root), get, cfg, pause or 0.0
        self.books = {lev: TierBook(self.root / f"x{lev}" / "ledger.jsonl", lev, cfg["seed"]) for lev in cfg["leverages"]}
        self.spot: dict[str, float] = {}
        self.marks: dict[str, float] = {}
        self.zones: dict[str, str] = {}            # perpetual -> the exchange's zone, as of the last formation
        self.adventure: dict[str, bool] = {}       # spot pair -> Adventure Zone, as of the last formation
        self.limit: dict[str, float] = {}          # perpetual -> the highest leverage the exchange allows on it
        self._old: set[str] = set()                # spot pairs already seen to be listed long enough
        self._mmr: dict[str, tuple[str, float]] = {}
        self._checked: dict[tuple, int] = {}       # (leverage, symbol, since) -> hourly bars checked up to here
        self.events: deque = deque(maxlen=200)
        self.note = ""
        self.days: list[dict] = []
        self._daily = ""                           # the UTC day whose once-a-day work is done
        self._told: set[tuple] = set()             # (day, leverage, symbol) of a close that found no book: written once a day
        self._lock = threading.Lock()              # a pass runs in a worker thread while the screen reads the books
        if (self.root / "days.jsonl").exists():
            self.days = [json.loads(x) for x in (self.root / "days.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]

    def _get(self, path: str, params: dict) -> dict:
        if self.pause:
            time.sleep(self.pause)
        return self._raw(path, params)

    def _say(self, now_ms: int, kind: str, symbol: str, text: str) -> None:
        self.events.append({"ts": now_ms, "kind": kind, "symbol": symbol, "text": text})

    def _rate(self, symbol: str, now_ms: int) -> float:
        today = _day(now_ms)
        if self._mmr.get(symbol, ("", 0.0))[0] != today:
            self._mmr[symbol] = (today, futures.maintenance_rate(self._get, symbol))
        return self._mmr[symbol][1]

    def _fees(self, s: str, p: dict | None = None) -> tuple[float, float]:
        """(spot rate, perpetual rate) of a pair: the zones of the last formation, or the ones it was opened in."""
        p = p or {}
        adventure = self.adventure.get(s, p.get("adventure", False))
        zone = self.zones.get(s, p.get("zone", ""))
        return (self.cfg["fee_spot_adventure"] if adventure else self.cfg["fee_spot"],
                self.cfg["fee_innovation"] if zone == "innovation" else self.cfg["fee"])

    # ---- what the network is asked, before the books are touched ----

    def _plan(self, now_ms: int, ticks: dict, sticks: dict) -> dict:
        """This week's pairs. Raises when too many requests failed, or one for a held pair did, so that an outage closes nothing."""
        cfg = self.cfg
        insts = carry.instruments(self._get)
        if not insts:
            raise RuntimeError("the exchange listed no instrument")
        spots = spot_instruments(self._get)
        self.zones = {i["symbol"]: i.get("kind", "") for i in insts}
        self.adventure = {s: v["adventure"] for s, v in spots.items()}
        self.limit = {i["symbol"]: i["max_leverage"] for i in insts if i.get("max_leverage")}
        names = [s for s in carry.eligible(insts, ticks, now_ms, cfg)
                 if s in spots and (t := sticks.get(s)) and t["bid"] and t["ask"] and t["turnover"] >= cfg["min_turnover"]]
        oldest, signals, failed = now_ms - cfg["min_listed_days"] * DAY_MS, {}, []
        for s in names:
            try:
                if s not in self._old:
                    if not spot_listed(self._get, s, oldest):
                        continue
                    self._old.add(s)
                rows = carry.fundings(self._get, s, now_ms - cfg["funding_hours"] * HOUR_MS, now_ms)
            except Exception:
                failed.append(s)
                continue
            if rows:
                signals[s] = sum(r for _, r in rows)
        held = {s for b in self.books.values() for s, p in b.pos.items() if p["pqty"] > 0}
        if (names and len(failed) / len(names) > cfg["max_failed_share"]) or held & set(failed):
            raise RuntimeError(f"requests failed for {len(failed)} of {len(names)} pairs")
        order = sorted(signals, key=lambda s: (signals[s], s))
        k = len(order) // cfg["groups"] if len(order) >= cfg["min_symbols"] else 0
        return {"instruments": len(insts), "candidates": len(names), "eligible": len(signals), "k": k, "top": order[len(order) - k:] if k else [], "signals": signals}

    def _books_for(self, symbols, spot_only=()) -> dict:
        """symbol -> (spot order book, perpetual order book); a book that could not be read is None."""
        out = {}
        for s in sorted(set(symbols) | set(spot_only)):
            try:
                sb = spot_book(self._get, s)
            except Exception:
                sb = None
            pb = None
            if s in symbols:
                try:
                    pb = futures.order_book(self._get, s)
                except Exception:
                    pb = None
            out[s] = (sb, pb)
        return out

    # ---- one pass ----

    def step(self, now_ms: int) -> None:
        cfg, books = self.cfg, list(self.books.values())
        if now_ms < _ms(cfg["start"]):
            self.note = "2027-01-04 00:00 UTC 시작 대기"
            return
        ticks, sticks = carry.tickers(self._get), spot_tickers(self._get)
        settle, today, monday = int(cfg["settle_s"] * 1000), _day(now_ms), carry.week_start(now_ms)
        week = _day(monday)
        forming = any(week not in b.formed for b in books) and now_ms >= monday + settle
        plan = self._plan(now_ms, ticks, sticks) if forming else None
        daily = self._daily != today and now_ms % DAY_MS >= settle
        hours, funds = {}, {}
        for s in sorted({s for b in books for s, p in b.pos.items() if p["pqty"] > 0}):
            legs = [(b.leverage, b.pos[s]) for b in books if s in b.pos and b.pos[s]["pqty"] > 0]
            since = min(min(max(p["since"], self._checked.get((lev, s, p["since"]), 0)), p["funded_to"]) for lev, p in legs)
            try:
                hours[s] = futures.mark_hours(self._get, s, since // HOUR_MS * HOUR_MS, now_ms)
                if daily or forming:
                    funds[s] = carry.fundings(self._get, s, min(p["funded_to"] for _, p in legs), now_ms)
            except Exception as e:      # tried again at the next pass; nothing is written for this pair now
                hours.pop(s, None)
                self._say(now_ms, "WARN", s, f"정산을 미룸 ({type(e).__name__})")
        with self._lock:
            self.marks = {s: t["mark"] for s, t in ticks.items() if t["mark"]}
            self.spot = {s: t["last"] for s, t in sticks.items() if t["last"]}
            for b in books:
                for s in list(b.pos):
                    if s in hours:
                        self._settle(b, s, now_ms, hours[s], funds.get(s))
            if daily:
                if now_ms % DAY_MS < settle + HOUR_MS:      # a pass later in the day would not be the close of yesterday
                    self._record(now_ms)
                self._daily = today
        naked = {s for b in books for s, p in b.pos.items() if p["pqty"] <= 0}
        targets = {}
        if plan:
            sig = plan["signals"]
            for b in books:
                if week not in b.formed:
                    stay = [s for s, p in b.pos.items() if p["pqty"] > 0 and s in hours and sig.get(s, 0.0) > 0]
                    targets[b.leverage] = sorted(set(stay) | set(plan["top"]))
        both = {s for t in targets.values() for s in t} | {s for b in books if b.leverage in targets for s, p in b.pos.items() if p["pqty"] > 0 and s in hours}
        obs = self._books_for(both, naked) if both or naked else {}
        with self._lock:
            for b in books:
                for s in [s for s, p in b.pos.items() if p["pqty"] <= 0]:
                    self._close(b, s, obs.get(s), now_ms, "매도 다리 강제 청산")
                if b.leverage in targets:
                    self._form(b, plan, targets[b.leverage], obs, hours, week, now_ms)
            self.note = ""
            self.verdict(now_ms)

    def _settle(self, book: TierBook, s: str, now_ms: int, hours: list, funds: list | None) -> None:
        """Funding and liquidation of one short since it was last looked at, in time order."""
        p = book.pos[s]
        if p["pqty"] <= 0:
            return
        key = (book.leverage, s, p["since"])
        # Bars that began after the position last changed. Those before the last booked settlement were judged, with the margin of their
        # time, before that line was written: after a restart they must not be judged again with the margin of today.
        check_from = max(-(-max(p["since"], p["funded_to"]) // HOUR_MS) * HOUR_MS, self._checked.get(key, 0))
        liq, mark, hit = liquidation_price(p["pentry"], p["pqty"], p["margin"], p["mmr"]), self.marks.get(s), None
        for t, _, hi, _lo in hours:
            if t >= check_from and t + HOUR_MS <= now_ms and hi >= liq:
                hit = t + HOUR_MS
                break
        if hit is None and mark is not None and mark >= liq:
            hit = now_ms
        opens = {t: o for t, o, _, _ in hours}
        for ts, rate in funds or []:
            if ts <= p["funded_to"]:
                continue
            if ts > (hit or now_ms):
                break
            m = opens.get(ts // HOUR_MS * HOUR_MS, p["pentry"])
            book.write({"kind": "funding", "symbol": s, "ts": now_ms, "settled_at": ts, "rate": rate, "mark": m, "paid": -p["pqty"] * m * rate})
        if hit is not None:
            lost = p["margin"]
            book.write({"kind": "liquidation", "symbol": s, "ts": hit, "seen_at": now_ms, "price": liq, "margin": lost})
            self._say(now_ms, "LIQ", s, f"x{book.leverage} 매도 다리 강제 청산, 증거금 {lost:,.0f} USDT 손실")
            return
        done = [t + HOUR_MS for t, *_ in hours if t + HOUR_MS <= now_ms]
        if done:
            self._checked[key] = max(done)

    def _form(self, book: TierBook, plan: dict, target: list[str], obs: dict, hours: dict, week: str, now_ms: int) -> None:
        sig = plan["signals"]
        leaving = [s for s, p in book.pos.items() if p["pqty"] > 0 and s in hours and s not in target]
        closed = sum(self._close(book, s, obs.get(s), now_ms, "7일 펀딩비 0 이하" if s in sig else "편입 쌍에서 빠짐") for s in leaving)
        kept = [s for s in target if s in book.pos]
        opened = resized = 0
        if target:
            size = leg_size(book.equity(self.spot, self.marks), len(target), book.leverage, self.cfg["cash_buffer"])
            plans = {s: self._resize_plan(book, s, size, obs.get(s)) for s in kept}
            for s in sorted(kept, key=lambda s: plans[s]["cash"] if plans[s] else 0.0):      # the ones that give cash back go first
                resized += self._resize(book, s, size, plans[s], now_ms)
            for s in target:
                if s not in book.pos:
                    opened += self._open(book, s, size, sig[s], obs.get(s), now_ms)
        elif not plan["k"] and not book.pos:
            book.write({"kind": "skip", "symbol": None, "ts": now_ms, "reason": f"편입 쌍 {plan['eligible']}개 ({self.cfg['min_symbols']}개 미만)"})
        book.write({"kind": "form", "ts": now_ms, "week": week, "instruments": plan["instruments"], "candidates": plan["candidates"], "eligible": plan["eligible"],
                    "k": plan["k"], "top": plan["top"], "pairs": len(target), "kept": len(kept), "opened": opened, "closed": closed, "resized": resized})
        self._say(now_ms, "FORM", "", f"x{book.leverage} 편입 {plan['eligible']}쌍, 보유 {len(target)}쌍, 유지 {len(kept)}, 신규 {opened}, 청산 {closed}, 크기 맞춤 {resized}")

    def _skip(self, book: TierBook, s: str, now_ms: int, reason: str, value: float) -> int:
        book.write({"kind": "skip", "symbol": s, "ts": now_ms, "notional": value, "reason": reason})
        self._say(now_ms, "SKIP", s, f"x{book.leverage} {reason}")
        return 0

    def _open(self, book: TierBook, s: str, size: float, signal: float, ob, now_ms: int) -> int:
        if self.limit.get(s, book.leverage) < book.leverage:      # the exchange would refuse this leverage on this contract
            return self._skip(book, s, now_ms, "배율 한도", size)
        sb, pb = ob or (None, None)
        ms, mp = _quote(sb), _quote(pb)
        if ms is None or mp is None:
            return self._skip(book, s, now_ms, "호가 없음", size)
        bought, sold = futures.take_value(sb[0], size), futures.take_value(pb[1], size)
        if bought is None or sold is None:
            return self._skip(book, s, now_ms, "호가 부족", size)
        fs, fp = self._fees(s)
        margin = size / book.leverage
        if book.cash < size + margin + size * (fs + fp):
            return self._skip(book, s, now_ms, "현금 부족", size)
        mmr = self._rate(s, now_ms)
        book.write({"kind": "open", "symbol": s, "ts": now_ms, "signal": signal, "zone": self.zones.get(s, ""), "adventure": self.adventure.get(s, False),
                    "spot": {"qty": bought[0], "price": bought[1], "mid": ms, "notional": size, "fee": size * fs},
                    "perp": {"qty": sold[0], "price": sold[1], "mid": mp, "notional": size, "fee": size * fp, "margin": margin, "mmr": mmr,
                             "liq": liquidation_price(sold[1], sold[0], margin, mmr)}})
        self._say(now_ms, "ENTRY", s, f"x{book.leverage} 현물 매수 + 무기한 매도 {size:,.0f} USDT, 7일 펀딩비 {signal * 100:+.3f}%")
        return 1

    def _close(self, book: TierBook, s: str, ob, now_ms: int, reason: str) -> int:
        p = book.pos[s]
        sb, pb = ob or (None, None)
        ms, mp = _quote(sb), _quote(pb)
        sold = futures.take_qty(sb[1], p["sqty"]) if ms is not None else None
        bought = futures.take_qty(pb[0], p["pqty"]) if mp is not None and p["pqty"] > 0 else None
        if sold is None or (p["pqty"] > 0 and bought is None):
            if (_day(now_ms), book.leverage, s) not in self._told:      # tried again at every pass, written once a day
                self._told.add((_day(now_ms), book.leverage, s))
                self._skip(book, s, now_ms, "닫는 호가 부족", p["sqty"] * (self.spot.get(s) or p["sentry"]))
            return 0
        fs, fp = self._fees(s, p)
        ev = {"kind": "close", "symbol": s, "ts": now_ms, "reason": reason,
              "spot": {"qty": p["sqty"], "price": sold, "mid": ms, "notional": p["sqty"] * sold, "fee": p["sqty"] * sold * fs}, "perp": None}
        if p["pqty"] > 0:
            value = p["pqty"] * bought
            ev["perp"] = {"qty": p["pqty"], "price": bought, "mid": mp, "notional": value, "fee": value * fp,
                          "payout": max(0.0, p["margin"] + p["pqty"] * (p["pentry"] - bought))}
        book.write(ev)
        self._say(now_ms, "EXIT", s, f"x{book.leverage} 쌍 청산, {reason}")
        return 1

    def _resize_plan(self, book: TierBook, s: str, size: float, ob) -> dict | None:
        """The two fills that bring a pair that stays to this week's size, and the cash they take. None when a book is too thin."""
        p = book.pos[s]
        sb, pb = ob or (None, None)
        ms, mp = _quote(sb), _quote(pb)
        if ms is None or mp is None:
            return None
        fs, fp = self._fees(s, p)
        out, cash = {"spot": None, "perp": None}, 0.0
        ds, dp = size - p["sqty"] * ms, size - p["pqty"] * mp
        if abs(ds) >= self.cfg["min_notional"]:
            if ds > 0:
                got = futures.take_value(sb[0], ds)
                dqty, price = got if got else (None, None)
            else:
                dqty = -min(-ds / ms, p["sqty"])
                price = futures.take_qty(sb[1], -dqty)
            if price is None:
                return None
            value = abs(dqty) * price
            out["spot"] = {"dqty": dqty, "price": price, "mid": ms, "notional": value, "fee": value * fs}
            cash += dqty * price + value * fs
        if abs(dp) >= self.cfg["min_notional"]:
            if dp > 0:
                got = futures.take_value(pb[1], dp)
                dqty, price = got if got else (None, None)
            else:
                dqty = -min(-dp / mp, p["pqty"])
                price = futures.take_qty(pb[0], -dqty)
            if price is None:
                return None
            value = abs(dqty) * price
            leg = {"dqty": dqty, "price": price, "mid": mp, "notional": value, "fee": value * fp}
            if dqty > 0:
                leg["margin"] = value / book.leverage
                cash += leg["margin"]
            else:
                leg["margin"] = p["margin"] * -dqty / p["pqty"]
                leg["release"] = max(0.0, leg["margin"] + -dqty * (p["pentry"] - price))
                cash -= leg["release"]
            out["perp"] = leg
            cash += value * fp
        return {**out, "cash": cash}

    def _resize(self, book: TierBook, s: str, size: float, plan: dict | None, now_ms: int) -> int:
        if plan is None:
            return self._skip(book, s, now_ms, "크기 맞춤 호가 부족", size)
        if not plan["spot"] and not plan["perp"]:
            return 0
        if plan["cash"] > book.cash:
            return self._skip(book, s, now_ms, "크기 맞춤 현금 부족", size)
        book.write({"kind": "resize", "symbol": s, "ts": now_ms, "target": size, "spot": plan["spot"], "perp": plan["perp"]})
        return 1

    def _record(self, now_ms: int) -> None:
        """One line for the UTC day that has just ended, at the prices of the first pass after it."""
        day = _day(now_ms - DAY_MS)
        if day < self.cfg["start"] or any(d["day"] == day for d in self.days):
            return
        rec = {"day": day, "ts": now_ms, "equity": {str(lev): b.equity(self.spot, self.marks) for lev, b in self.books.items()},
               "held": {str(lev): len(b.pos) for lev, b in self.books.items()}}
        self.days.append(rec)
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / "days.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    async def keep_running(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.step, int(time.time() * 1000))
            except Exception as e:      # a failed pass is retried at the next one; a ledger is only written by a completed event
                self.note = f"오류: {type(e).__name__}"
            await asyncio.sleep(self.cfg["every_s"])

    # ---- reading ----

    def _drawdown(self, lev, last: float | None = None) -> float:
        curve = [self.cfg["seed"]] + [d["equity"][str(lev)] for d in self.days if d["day"] <= self.cfg["decide_on"]] + ([last] if last is not None else [])
        peak, worst = curve[0], 0.0
        for x in curve:
            peak = max(peak, x)
            worst = max(worst, 1 - x / peak) if peak > 0 else worst
        return worst

    def verdict(self, now_ms: int) -> dict | None:
        """Section 62's table, formed once on the decision day and then kept. The returns are described, not tested."""
        path = self.root / "verdict.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        if _day(now_ms) < self.cfg["decide_on"]:
            return None
        cfg = self.cfg
        n, cost = self.books[cfg["leverages"][0]].cost(cfg["decide_on"])
        days = [d for d in self.days if d["day"] <= cfg["decide_on"]]
        out = {"decided_at": now_ms, "fills": n, "cost": cost, "assumed_cost": cfg["assumed_cost"], "days": len(days),
               "verdict": "데이터 부족" if n < cfg["min_fills"] or cost is None else "비용 가정 성립" if cost <= cfg["assumed_cost"] else "비용 가정 불성립",
               "books": [{"leverage": lev, "return": (days[-1]["equity"][str(lev)] if days else cfg["seed"]) / cfg["seed"] - 1, "max_drawdown": self._drawdown(lev),
                          "liquidations": b.liquidations, "lost": b.lost, "funding_income": -b.funding, "fees": b.fees, "weeks": len(b.formed)}
                         for lev, b in self.books.items()]}
        self.root.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        return out

    def status(self, now_ms: int) -> dict:
        with self._lock:
            return self._status(now_ms)

    def _status(self, now_ms: int) -> dict:
        cfg = self.cfg
        head = {"id": cfg["id"], "rule": RULE, "leverages": cfg["leverages"], "start": cfg["start"], "decide_on": cfg["decide_on"], "note": self.note,
                "seed": cfg["seed"], "fee": cfg["fee"], "fee_spot": cfg["fee_spot"], "fee_innovation": cfg["fee_innovation"], "assumed_cost": cfg["assumed_cost"]}
        if now_ms < _ms(cfg["start"]) and not self.days and not any(b.fills for b in self.books.values()):
            return {**head, "started": False}
        books = []
        for lev, b in self.books.items():
            eq = b.equity(self.spot, self.marks)
            n, cost = b.cost()
            pos = []
            for s, p in sorted(b.pos.items()):
                last, mark = self.spot.get(s), self.marks.get(s)
                short = p["pqty"] > 0
                pos.append({"symbol": s, "signal": p["signal"], "spot_qty": p["sqty"], "spot_entry": p["sentry"], "spot_last": last,
                            "perp_qty": p["pqty"], "perp_entry": p["pentry"], "mark": mark, "margin": p["margin"],
                            "liq": liquidation_price(p["pentry"], p["pqty"], p["margin"], p["mmr"]) if short else None,
                            "value": p["sqty"] * (last or p["sentry"]),
                            "pnl": p["sqty"] * ((last or p["sentry"]) - p["sentry"]) + (p["pqty"] * (p["pentry"] - (mark or p["pentry"])) if short else 0.0),
                            "funding": p["funding"], "opened_at": p["opened_at"], "hedged": short})
            last_form = max(b.formed.values(), key=lambda f: f["ts"]) if b.formed else None
            books.append({"leverage": lev, "equity": eq, "return": eq / b.seed - 1, "cash": b.cash, "fees": b.fees, "funding_income": -b.funding,
                          "fills": n, "cost": cost, "skips": b.skips, "closed": b.closed, "resized": b.resized, "held": len(b.pos),
                          "liquidations": b.liquidations, "lost": b.lost, "max_drawdown": self._drawdown(lev, eq), "weeks": len(b.formed), "positions": pos,
                          "last_form": None if last_form is None else {x: last_form[x] for x in ("week", "ts", "candidates", "eligible", "k", "pairs", "kept", "opened", "closed", "resized")}})
        return {**head, "started": True, "days": len(self.days), "books": books, "events": list(self.events)[-50:],
                "verdict": self.verdict(now_ms) if (self.root / "verdict.json").exists() else None}


async def handler(request):
    from aiohttp import web

    dumps = lambda o: json.dumps(o, ensure_ascii=False)
    book = request.app.get("hedge")
    if book is None:
        return web.json_response({"id": CONFIG["id"], "started": False, "note": "실주문 세션에서는 기록하지 않습니다"}, dumps=dumps)
    return web.json_response(await asyncio.to_thread(book.status, int(time.time() * 1000)), dumps=dumps)
