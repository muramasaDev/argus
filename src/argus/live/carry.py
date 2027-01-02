"""EXP-040: funding carry across Bybit USDT perpetuals, in one paper book that measures what each fill really costs.

Once a week the book ranks the contracts by the funding of the last seven days, holds the lowest tenth long and the
highest tenth short, and fills every change against the public order book. Rule, sizing and verdict were fixed in
docs/research/EXPERIMENTS.md section 53 before the record began. Nothing here can send an order and no key is used.
The verdict is about the cost assumption of EXP-039 (15 basis points one way), not about the return.

EXP-043 is a second book with one more step: at each formation a position that stays is traded back to this
week's size, and only the difference is filled (section 56). The two books do not read each other.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from pathlib import Path

from argus.experiments import exp030
from argus.live import futures
from argus.live.futures import DAY_MS, HOUR_MS, _day, _ms

WEEK_MS = 7 * DAY_MS
CONFIG = {
    "id": "EXP-040",
    "start": "2027-01-04",              # the first Monday of 2027, 00:00 UTC
    "decide_on": "2027-12-31",
    "seed": 10_000.0,
    "fee": 0.00055,
    "fee_innovation": 0.0011,           # the exchange's taker rate for a contract in its Innovation Zone
    "crypto_kinds": ["", "innovation"],  # the exchange also lists perpetuals on stocks, funds, commodities and currencies; those are left out
    "groups": 10,
    "min_symbols": 50,
    "min_listed_days": 180,
    "min_turnover": 1_000_000.0,
    "funding_hours": 168,
    "assumed_cost": 0.0015,
    "min_fills": 200,
    "max_failed_share": 0.05,           # more funding requests than this failing: the week is formed at a later pass
    "excluded_bases": exp030.CONFIG["excluded_bases"],
    "every_s": 600.0,
    "settle_s": 300.0,
}
EW_CONFIG = {**CONFIG, "id": "EXP-043", "equal_weight": True}
CORE_CONFIG = {**EW_CONFIG, "id": "EXP-047", "crypto_kinds": [""]}      # the same book without the contracts of the Innovation Zone
RULE = "7일 펀딩비 하위 10분의 1 롱, 상위 10분의 1 숏, 주 1회"
RULE_EW = RULE + ", 매주 동일가중"


def week_start(ms: int) -> int:
    """Monday 00:00 UTC of the week that holds `ms`."""
    d = ms // DAY_MS
    return (d - (d + 3) % 7) * DAY_MS          # 1970-01-01 was a Thursday


def _f(x) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---- public market data, parsed from Bybit's answers ----

def instruments(get) -> list[dict]:
    """Every linear contract the exchange lists: symbol, status, contract type, quote coin and launch time."""
    out, cursor = [], ""
    while True:
        params = {"category": "linear", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        r = get("instruments-info", params)
        out += [{"symbol": i["symbol"], "status": i.get("status"), "type": i.get("contractType"), "quote": i.get("quoteCoin"),
                 "launch": int(i.get("launchTime") or 0), "kind": i.get("symbolType") or "",
                 "max_leverage": _f((i.get("leverageFilter") or {}).get("maxLeverage"))} for i in r["list"]]
        cursor = r.get("nextPageCursor") or ""
        if not cursor or not r["list"]:
            return out


def tickers(get) -> dict[str, dict]:
    """symbol -> mark price, best bid, best ask and 24-hour turnover in USDT. A field the exchange left empty is None."""
    rows = get("tickers", {"category": "linear"})["list"]
    return {r["symbol"]: {"mark": _f(r.get("markPrice")), "bid": _f(r.get("bid1Price")), "ask": _f(r.get("ask1Price")),
                          "turnover": _f(r.get("turnover24h")) or 0.0} for r in rows}


def fundings(get, symbol: str, start_ms: int, end_ms: int) -> list[tuple[int, float]]:
    """(settlement time, rate) in (start_ms, end_ms], oldest first. The exchange answers 200 at a time, newest first."""
    out, end = [], end_ms
    while end > start_ms:
        page = futures.fundings(get, symbol, start_ms, end)
        out = page + out
        if len(page) < 200:
            break
        end = page[0][0] - 1
    return out


def eligible(insts: list[dict], ticks: dict[str, dict], now_ms: int, cfg: dict = CONFIG) -> list[str]:
    """Contracts that may be ranked now, before their funding history is asked for."""
    oldest = now_ms - cfg["min_listed_days"] * DAY_MS
    out = []
    for i in insts:
        t = ticks.get(i["symbol"])
        if (i["type"] == "LinearPerpetual" and i["quote"] == "USDT" and i["status"] == "Trading" and exp030.in_universe(i["symbol"], cfg)
                and i.get("kind", "") in cfg["crypto_kinds"]
                and 0 < i["launch"] <= oldest and t and t["mark"] and t["turnover"] >= cfg["min_turnover"]):
            out.append(i["symbol"])
    return sorted(out)


def rank(signals: dict[str, float], groups: int) -> tuple[list[str], list[str]]:
    """(longs, shorts): the tenth with the lowest funding and the tenth with the highest. Ties go by name."""
    order = sorted(signals, key=lambda s: (signals[s], s))
    k = len(order) // groups
    return order[:k], order[len(order) - k:] if k else []


class Book:
    """Cash, positions and an append-only ledger that rebuilds both. No leverage and no margin: a position is its profit and loss."""

    def __init__(self, path: Path, seed: float, fee: float):
        self.path, self.seed, self.fee = Path(path), seed, fee
        self.cash, self.pos = seed, {}
        self.fees = self.funding = 0.0
        self.closed = self.skips = self.resized = 0
        self.resized_value = 0.0
        self.fills: list[tuple[int, float, float]] = []      # (time, notional, one-way cost as a share of the notional)
        self.formed: dict[str, dict] = {}                    # Monday (UTC day) -> the formation of that week
        self.target: dict[str, int] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._apply(json.loads(line))

    def write(self, ev: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        self._apply(ev)

    def _fill(self, ev: dict) -> None:
        self.cash -= ev["fee"]
        self.fees += ev["fee"]
        self.fills.append((ev["ts"], ev["notional"], ev["fee"] / ev["notional"] + abs(ev["price"] - ev["mid"]) / ev["mid"]))

    def _apply(self, ev: dict) -> None:
        k, s = ev["kind"], ev.get("symbol")
        if k == "open":
            self._fill(ev)
            self.pos[s] = {"side": ev["side"], "qty": ev["qty"], "entry": ev["price"], "signal": ev.get("signal"),
                           "opened_at": ev["ts"], "funded_to": ev["ts"], "funding": 0.0, "kind": ev.get("zone", "")}
        elif k == "close":
            p = self.pos.pop(s)
            self._fill(ev)
            self.cash += p["side"] * p["qty"] * (ev["price"] - p["entry"])
            self.closed += 1
        elif k == "resize":      # dqty above zero adds at the fill price, below zero closes that much and realises its result
            p = self.pos[s]
            self._fill(ev)
            if ev["dqty"] > 0:
                p["entry"] = (p["entry"] * p["qty"] + ev["price"] * ev["dqty"]) / (p["qty"] + ev["dqty"])
            else:
                self.cash += p["side"] * -ev["dqty"] * (ev["price"] - p["entry"])
            p["qty"] += ev["dqty"]
            self.resized += 1
            self.resized_value += ev["notional"]
        elif k == "funding":
            p = self.pos[s]
            self.cash -= ev["paid"]
            self.funding += ev["paid"]
            p["funded_to"], p["funding"] = ev["settled_at"], p["funding"] + ev["paid"]
        elif k == "skip":
            self.skips += 1
        elif k == "form":
            self.formed[ev["week"]] = ev
            self.target = {**{x: 1 for x in ev["longs"]}, **{x: -1 for x in ev["shorts"]}}

    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + sum(p["side"] * p["qty"] * ((marks.get(s) or p["entry"]) - p["entry"]) for s, p in self.pos.items())

    def cost(self, until_day: str | None = None) -> tuple[int, float | None]:
        """(fills, notional-weighted one-way cost) over the fills on or before `until_day`."""
        rows = [(n, c) for ts, n, c in self.fills if until_day is None or _day(ts) <= until_day]
        total = sum(n for n, _ in rows)
        return len(rows), (sum(n * c for n, c in rows) / total if total > 0 else None)


class CarryLedger:
    def __init__(self, root: Path, get=None, cfg: dict = CONFIG, pause: float | None = None):
        if get is None:
            from argus.live import derivs

            get, pause = derivs._get, 0.05 if pause is None else pause
        self.root, self._raw, self.cfg, self.pause = Path(root), get, cfg, pause or 0.0
        self.book = Book(self.root / "ledger.jsonl", cfg["seed"], cfg["fee"])
        self.marks: dict[str, float] = {}
        self.kinds: dict[str, str] = {}            # symbol -> the exchange's zone, as of the last formation
        self.events: deque = deque(maxlen=200)
        self.note = ""
        self.days: list[dict] = []
        self._daily = ""                           # the UTC day whose once-a-day work is done
        self._told: set[tuple[str, str]] = set()   # (day, symbol) of a close that found no book: written once a day
        self._lock = threading.Lock()              # a pass runs in a worker thread while the screen reads the book
        if (self.root / "days.jsonl").exists():
            self.days = [json.loads(x) for x in (self.root / "days.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]

    def _get(self, path: str, params: dict) -> dict:
        if self.pause:
            time.sleep(self.pause)                 # the weekly pass asks for a few hundred symbols one after another
        return self._raw(path, params)

    def _say(self, now_ms: int, kind: str, symbol: str, text: str) -> None:
        self.events.append({"ts": now_ms, "kind": kind, "symbol": symbol, "text": text})

    # ---- what the network is asked, before the book is touched ----

    def _plan(self, now_ms: int, ticks: dict[str, dict]) -> dict:
        """This week's legs. Raises when too many funding requests failed, so that an outage cannot empty the book."""
        insts = instruments(self._get)
        if not insts:
            raise RuntimeError("the exchange listed no instrument")
        names = eligible(insts, ticks, now_ms, self.cfg)
        self.kinds = {i["symbol"]: i.get("kind", "") for i in insts}
        signals, failed = {}, 0
        for s in names:
            try:
                rows = fundings(self._get, s, now_ms - self.cfg["funding_hours"] * HOUR_MS, now_ms)
            except Exception:
                failed += 1
                continue
            if rows:
                signals[s] = sum(r for _, r in rows)
        if names and failed / len(names) > self.cfg["max_failed_share"]:
            raise RuntimeError(f"funding history failed for {failed} of {len(names)} symbols")
        longs, shorts = rank(signals, self.cfg["groups"]) if len(signals) >= self.cfg["min_symbols"] else ([], [])
        return {"instruments": len(insts), "candidates": len(names), "eligible": len(signals), "k": len(longs), "longs": longs, "shorts": shorts,
                "signals": signals, "target": {**{s: 1 for s in longs}, **{s: -1 for s in shorts}}}

    def _due(self, s: str, p: dict, now_ms: int) -> list[tuple[int, float, float]]:
        """(settlement time, rate, mark price at that hour) of the funding a position has not been charged yet."""
        rows = fundings(self._get, s, p["funded_to"], now_ms)
        if not rows:
            return []
        opens = {t: o for t, o, _, _ in futures.mark_hours(self._get, s, rows[0][0] // HOUR_MS * HOUR_MS, now_ms)}
        return [(ts, rate, opens.get(ts // HOUR_MS * HOUR_MS, p["entry"])) for ts, rate in rows]

    # ---- one pass ----

    def step(self, now_ms: int) -> None:
        cfg, book = self.cfg, self.book
        if now_ms < _ms(cfg["start"]):
            self.note = "2027-01-04 00:00 UTC 시작 대기"
            return
        ticks = tickers(self._get)
        settle, today, monday = int(cfg["settle_s"] * 1000), _day(now_ms), week_start(now_ms)
        forming = _day(monday) not in book.formed and now_ms >= monday + settle
        plan = self._plan(now_ms, ticks) if forming else None
        target = plan["target"] if plan else book.target
        leaving = [s for s, p in book.pos.items() if target.get(s) != p["side"]]
        daily = self._daily != today and now_ms % DAY_MS >= settle
        due = {}
        for s in (list(book.pos) if daily or forming else leaving):
            try:
                due[s] = self._due(s, book.pos[s], now_ms)
            except Exception as e:      # tried again at the next pass; a position whose funding is unknown is not closed
                self._say(now_ms, "WARN", s, f"펀딩비 정산을 미룸 ({type(e).__name__})")
        joining = [s for s in target if s not in book.pos or s in leaving] if plan else []
        staying = [s for s in target if s in book.pos and s not in leaving] if plan and cfg.get("equal_weight") else []
        books = {}
        for s in dict.fromkeys([x for x in leaving if x in due] + joining + staying):
            try:
                books[s] = futures.order_book(self._get, s)
            except Exception:
                books[s] = None
        with self._lock:
            self.marks = {s: t["mark"] for s, t in ticks.items() if t["mark"]}
            for s, rows in due.items():
                p = book.pos[s]
                for ts, rate, mark in rows:
                    book.write({"kind": "funding", "symbol": s, "ts": now_ms, "settled_at": ts, "rate": rate, "mark": mark,
                                "paid": p["side"] * p["qty"] * mark * rate})
            if daily:
                if now_ms % DAY_MS < settle + HOUR_MS:      # a pass later in the day would not be the close of yesterday
                    self._record(now_ms)
                self._daily = today
            closed = sum(self._close(s, books.get(s), now_ms, "편입 종목에서 빠짐") for s in leaving if s in due)
            if plan:
                self._form(plan, books, closed, now_ms)
            self.note = ""
            self.verdict(now_ms)

    def _form(self, plan: dict, books: dict, closed: int, now_ms: int) -> None:
        book, k = self.book, plan["k"]
        kept = sum(1 for s, side in plan["target"].items() if s in book.pos and book.pos[s]["side"] == side)
        opened = resized = 0
        if not k:
            book.write({"kind": "skip", "symbol": None, "ts": now_ms, "reason": f"편입 종목 {plan['eligible']}개 ({self.cfg['min_symbols']}개 미만)"})
            self._say(now_ms, "SKIP", "", f"편입 종목 {plan['eligible']}개: 이번 주는 열지 않음")
        else:
            notional = book.equity(self.marks) * 0.5 / k      # one size for every position opened this week
            if self.cfg.get("equal_weight"):
                for s, side in plan["target"].items():
                    if s in book.pos and book.pos[s]["side"] == side:
                        resized += self._resize(s, notional, books.get(s), now_ms)
            for s, side in plan["target"].items():
                if s not in book.pos:
                    opened += self._open(s, side, notional, plan["signals"][s], books.get(s), now_ms)
        book.write({"kind": "form", "ts": now_ms, "week": _day(week_start(now_ms)), "instruments": plan["instruments"], "candidates": plan["candidates"],
                    "eligible": plan["eligible"], "k": k, "longs": plan["longs"], "shorts": plan["shorts"], "kept": kept, "opened": opened, "closed": closed,
                    **({"resized": resized} if self.cfg.get("equal_weight") else {})})
        self._say(now_ms, "FORM", "", f"편입 {plan['eligible']}종목, 한쪽 {k}종목, 유지 {kept}, 신규 {opened}, 청산 {closed}"
                  + (f", 크기 맞춤 {resized}" if self.cfg.get("equal_weight") else ""))

    @staticmethod
    def _quote(ob) -> tuple[float, float, float] | None:
        """(mid, best bid, best ask) of an order book, or None when a side is empty."""
        if not ob or not ob[0] or not ob[1]:
            return None
        ask, bid = ob[0][0][0], ob[1][0][0]
        return (ask + bid) / 2, bid, ask

    def _open(self, s: str, side: int, notional: float, signal: float, ob, now_ms: int) -> int:
        q = self._quote(ob)
        got = futures.take_value(ob[0] if side > 0 else ob[1], notional) if q else None
        if got is None:
            self.book.write({"kind": "skip", "symbol": s, "ts": now_ms, "side": side, "notional": notional, "reason": "호가 없음" if q is None else "호가 부족"})
            self._say(now_ms, "SKIP", s, "호가가 모자라 열지 못함")
            return 0
        qty, price = got
        self.book.write({"kind": "open", "symbol": s, "ts": now_ms, "side": side, "qty": qty, "price": price, "mid": q[0], "bid": q[1], "ask": q[2],
                         "notional": notional, "fee": notional * self._fee(s), "signal": signal, "zone": self.kinds.get(s, "")})
        self._say(now_ms, "ENTRY", s, f"{'롱' if side > 0 else '숏'} {notional:,.0f} USDT, 7일 펀딩비 {signal * 100:+.3f}%")
        return 1

    def _fee(self, s: str) -> float:
        """The taker rate of a symbol: the zone the exchange gave at the last formation, or the zone it was opened in."""
        kind = self.kinds.get(s, self.book.pos.get(s, {}).get("kind", ""))
        return self.cfg["fee_innovation"] if kind == "innovation" else self.cfg["fee"]

    def _resize(self, s: str, notional: float, ob, now_ms: int) -> int:
        """Trade a position that stays back to this week's size at the order book. Only the difference is filled."""
        p, q = self.book.pos[s], self._quote(ob)
        diff = notional - p["qty"] * q[0] if q else 0.0
        if q and abs(diff) <= 1e-9 * notional:
            return 0
        dqty = price = None
        if q and diff > 0:
            got = futures.take_value(ob[0] if p["side"] > 0 else ob[1], diff)
            dqty, price = got if got else (None, None)
        elif q:
            dqty = -min(-diff / q[0], p["qty"])
            price = futures.take_qty(ob[1] if p["side"] > 0 else ob[0], -dqty)
        if price is None:
            self.book.write({"kind": "skip", "symbol": s, "ts": now_ms, "side": p["side"] if diff >= 0 else -p["side"], "notional": abs(diff),
                             "reason": "크기 맞춤 호가 없음" if q is None else "크기 맞춤 호가 부족"})
            self._say(now_ms, "SKIP", s, "호가가 모자라 크기를 맞추지 못함")
            return 0
        value = abs(dqty) * price
        self.book.write({"kind": "resize", "symbol": s, "ts": now_ms, "side": p["side"], "dqty": dqty, "price": price, "mid": q[0], "bid": q[1], "ask": q[2],
                         "notional": value, "fee": value * self._fee(s), "target": notional})
        return 1

    def _top_weight(self, equity: float) -> float:
        """The largest position as a share of the equity, at the marks."""
        sizes = [p["qty"] * (self.marks.get(s) or p["entry"]) for s, p in self.book.pos.items()]
        return max(sizes) / equity if sizes and equity > 0 else 0.0

    def _close(self, s: str, ob, now_ms: int, reason: str) -> int:
        p = self.book.pos[s]
        q = self._quote(ob)
        price = futures.take_qty(ob[1] if p["side"] > 0 else ob[0], p["qty"]) if q else None
        if price is None:
            if (_day(now_ms), s) not in self._told:      # tried again at every pass, written once a day
                self._told.add((_day(now_ms), s))
                self.book.write({"kind": "skip", "symbol": s, "ts": now_ms, "side": -p["side"], "notional": p["qty"] * (self.marks.get(s) or p["entry"]),
                                 "reason": "닫는 호가 없음" if q is None else "닫는 호가 부족"})
                self._say(now_ms, "SKIP", s, "호가가 모자라 닫지 못함")
            return 0
        notional = p["qty"] * price
        self.book.write({"kind": "close", "symbol": s, "ts": now_ms, "side": p["side"], "qty": p["qty"], "price": price, "mid": q[0], "bid": q[1], "ask": q[2],
                         "notional": notional, "fee": notional * self._fee(s), "reason": reason})
        self._say(now_ms, "EXIT", s, f"{'롱' if p['side'] > 0 else '숏'} 포지션 청산, {reason}")
        return 1

    def _record(self, now_ms: int) -> None:
        """One line for the UTC day that has just ended, at the marks of the first pass after it."""
        day = _day(now_ms - DAY_MS)
        if day < self.cfg["start"] or any(d["day"] == day for d in self.days):
            return
        eq = self.book.equity(self.marks)
        rec = {"day": day, "ts": now_ms, "equity": eq, "cash": self.book.cash, "held": len(self.book.pos), "top_weight": self._top_weight(eq)}
        self.days.append(rec)
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / "days.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    async def keep_running(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.step, int(time.time() * 1000))
            except Exception as e:      # a failed pass is retried at the next one; the ledger is only written by a completed event
                self.note = f"오류: {type(e).__name__}"
            await asyncio.sleep(self.cfg["every_s"])

    # ---- reading ----

    def _drawdown(self, last: float | None = None) -> float:
        curve = [self.cfg["seed"]] + [d["equity"] for d in self.days if d["day"] <= self.cfg["decide_on"]] + ([last] if last is not None else [])
        peak, worst = curve[0], 0.0
        for x in curve:
            peak = max(peak, x)
            worst = max(worst, 1 - x / peak) if peak > 0 else worst
        return worst

    def verdict(self, now_ms: int) -> dict | None:
        """Section 53's table, formed once on the decision day and then kept. The return is described, not tested."""
        p = self.root / "verdict.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        if _day(now_ms) < self.cfg["decide_on"]:
            return None
        n, cost = self.book.cost(self.cfg["decide_on"])
        out: dict = {"decided_at": now_ms, "fills": n, "cost": cost, "assumed_cost": self.cfg["assumed_cost"]}
        out["verdict"] = "데이터 부족" if n < self.cfg["min_fills"] or cost is None else "비용 가정 성립" if cost <= self.cfg["assumed_cost"] else "비용 가정 불성립"
        days = [d for d in self.days if d["day"] <= self.cfg["decide_on"]]
        forms = [f for f in self.book.formed.values() if f["k"]]
        out.update(equity=days[-1]["equity"] if days else self.cfg["seed"], days=len(days), funding_income=-self.book.funding, fees=self.book.fees,
                   max_drawdown=self._drawdown(), weeks=len(self.book.formed), resized=self.book.resized, resized_value=self.book.resized_value,
                   top_weight_max=max((d.get("top_weight", 0.0) for d in days), default=0.0),
                   turnover=(sum(f["opened"] for f in forms) / sum(2 * f["k"] for f in forms)) if forms else None)
        out["return"] = out["equity"] / self.cfg["seed"] - 1
        self.root.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        return out

    def status(self, now_ms: int) -> dict:
        with self._lock:
            return self._status(now_ms)

    def _status(self, now_ms: int) -> dict:
        cfg, book = self.cfg, self.book
        zone = "innovation" in cfg["crypto_kinds"]
        head = {"id": cfg["id"], "rule": (RULE_EW if cfg.get("equal_weight") else RULE) + ("" if zone else ", 혁신 구역 제외"), "equal_weight": bool(cfg.get("equal_weight")), "innovation": zone, "start": cfg["start"], "decide_on": cfg["decide_on"], "note": self.note, "seed": cfg["seed"],
                "fee": cfg["fee"], "fee_innovation": cfg["fee_innovation"], "assumed_cost": cfg["assumed_cost"]}
        if now_ms < _ms(cfg["start"]) and not book.fills and not self.days:
            return {**head, "started": False}
        eq = book.equity(self.marks)
        n, cost = book.cost()
        last = max(book.formed.values(), key=lambda f: f["ts"]) if book.formed else None
        pos = [{"symbol": s, "side": p["side"], "signal": p["signal"], "qty": p["qty"], "entry": p["entry"], "mark": self.marks.get(s),
                "pnl": p["side"] * p["qty"] * ((self.marks.get(s) or p["entry"]) - p["entry"]), "funding": p["funding"], "opened_at": p["opened_at"]}
               for s, p in sorted(book.pos.items(), key=lambda x: (-x[1]["side"], x[0]))]
        return {**head, "started": True, "equity": eq, "return": eq / book.seed - 1, "cash": book.cash, "fees": book.fees, "funding_income": -book.funding,
                "fills": n, "cost": cost, "skips": book.skips, "closed": book.closed, "held": len(book.pos), "max_drawdown": self._drawdown(eq),
                "resized": book.resized, "resized_value": book.resized_value, "top_weight": self._top_weight(eq),
                "weeks": len(book.formed), "days": len(self.days), "positions": pos,
                "last_form": None if last is None else {x: last[x] for x in ("week", "ts", "instruments", "candidates", "eligible", "k", "kept", "opened", "closed")},
                "events": list(self.events)[-50:], "verdict": self.verdict(now_ms) if (self.root / "verdict.json").exists() else None}


async def _answer(request, key: str, cfg: dict):
    from aiohttp import web

    book = request.app.get(key)
    if book is None:
        return web.json_response({"id": cfg["id"], "started": False, "note": "실주문 세션에서는 기록하지 않습니다"}, dumps=lambda o: json.dumps(o, ensure_ascii=False))
    return web.json_response(await asyncio.to_thread(book.status, int(time.time() * 1000)), dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def handler(request):
    return await _answer(request, "carry", CONFIG)


async def handler_ew(request):
    return await _answer(request, "carry_ew", EW_CONFIG)


async def handler_core(request):
    return await _answer(request, "carry_core", CORE_CONFIG)

