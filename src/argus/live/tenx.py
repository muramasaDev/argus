"""EXP-055: the combined score with three conditions from earlier tests, on thirty Bybit perpetuals, at 1x and 10x.

Rule, sizing, costs and verdict were fixed in docs/research/EXPERIMENTS.md section 69 before the record began.
The fills, funding, liquidation and daily record are EXP-037's (live/futures.py); what differs is which contracts are
looked at each day and when a side is allowed. Nothing here can send an order and no key is used.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import numpy as np

from argus.live import futures
from argus.live.strategy import ComboHold, ComboParams, daily_bars

CONFIG = {
    **futures.CONFIG,
    "id": "EXP-055",
    "symbols": [],                     # set each UTC day
    "leverages": [1, 10],
    "slots": 50,                       # margin of one position = equity / 50
    "max_positions": 10,
    "universe": 30,
    "min_listed_days": 180,
    "contract_forms": ["{}USDT", "1000{}USDT"],
}
RULE_STATUS = "근거 부족 (EXP-057, 과거 시험)"

# EXP-058 (section 73): the same rule from one start day in five books that differ only in leverage. Not judged: the rule's test is EXP-055's 1x book.
TIERS = {**CONFIG, "id": "EXP-058", "start": "2027-01-02", "leverages": [1, 3, 5, 10, 20], "obey_max_leverage": True, "judged": False}
TIERS_STATUS = "배율 비교, 판정 없음"

# EXP-061 (section 76): EXP-058's rule with another size. A position is built over three days and weighted by how much the contract moves.
SPLIT = {**TIERS, "id": "EXP-061", "start": "2027-01-03", "parts": 3, "vol_days": 56, "weight_range": [0.5, 1.5], "band": 0.2}


def contracts(get) -> dict[str, dict]:
    """Every trading USDT linear perpetual: symbol -> {"launch": ms, "max_leverage": times}."""
    out, cursor = {}, ""
    while True:
        r = get("instruments-info", {"category": "linear", "limit": 1000, **({"cursor": cursor} if cursor else {})})
        for x in r["list"]:
            if x.get("status") == "Trading" and x.get("quoteCoin") == "USDT" and x.get("contractType") == "LinearPerpetual":
                out[x["symbol"]] = {"launch": int(x.get("launchTime") or 0), "max_leverage": float((x.get("leverageFilter") or {}).get("maxLeverage") or 0)}
        cursor = r.get("nextPageCursor") or ""
        if not cursor:
            return out


def quotes(get) -> dict[str, dict]:
    """symbol -> mark price, the funding rate shown now and the 24-hour turnover, from one request."""
    out = {}
    for t in get("tickers", {"category": "linear"})["list"]:
        try:
            out[t["symbol"]] = {"mark": float(t["markPrice"]), "funding": float(t["fundingRate"]), "turnover": float(t["turnover24h"])}
        except (KeyError, TypeError, ValueError):
            continue                    # a contract without a funding rate or a price is not a candidate
    return out


def universe(surge: dict, listed: dict[str, dict], quote: dict[str, dict], now_ms: int, cfg: dict = CONFIG) -> list[dict]:
    """The day's contracts: Upbit markets with a volume value, matched by name, old enough, the largest by turnover."""
    rows = []
    for market in surge["z"]:
        base = market.split("-", 1)[1]
        s = next((f.format(base) for f in cfg["contract_forms"] if f.format(base) in listed), None)
        if s is None or s not in quote or now_ms - listed[s]["launch"] < cfg["min_listed_days"] * futures.DAY_MS:
            continue
        rows.append({"symbol": s, "market": market, "surge": market in surge["top"], "turnover": quote[s]["turnover"]})
    rows.sort(key=lambda r: (-r["turnover"], r["symbol"]))
    return rows[:cfg["universe"]]


def side_allowed(score: float, surge: bool, funding: float) -> int:
    """+1 long, -1 short, 0 nothing: a long needs a positive score and no volume jump, a short a negative score and funding of zero or more."""
    if score > 0 and not surge:
        return 1
    if score < 0 and funding >= 0:
        return -1
    return 0


def daily_vol(rows: list[dict], today: str, n: int) -> float | None:
    """Sample standard deviation of the last n daily log returns up to yesterday. None unless all n + 1 closes exist on consecutive days."""
    days = daily_bars(rows, today)[-(n + 1):]
    if len(days) < n + 1:
        return None
    first, last = futures._ms(days[0]["day"]), futures._ms(days[-1]["day"])
    if futures._ms(today) - last != futures.DAY_MS or last - first != n * futures.DAY_MS:
        return None
    vol = float(np.diff(np.log([d["close"] for d in days])).std(ddof=1))
    return vol if vol > 0 else None


class TenxLedger(futures.FuturesLedger):
    def __init__(self, root: Path, market_data, get=None, cfg: dict = CONFIG):
        super().__init__(root, get, cfg)
        self.md = market_data                    # the terminal's Upbit data: only its volume table of the day is read
        self.rule = ComboHold(ComboParams(markets=()))
        self.picked: list[dict] = []
        self._picked_day = ""
        self._quote: dict[str, dict] = {}
        self._listed: dict[str, dict] = {}
        self._vol: dict[str, tuple[str, float | None]] = {}      # symbol -> (UTC day, daily volatility up to the day before)
        self._settled: set[tuple] = set()        # (leverage, symbol) whose funding and liquidation were looked at in this pass

    def _pick(self, now_ms: int) -> bool:
        """The day's contracts, chosen once a UTC day when the volume table of that day exists, and kept on disk so a restart does not choose again."""
        today, kept = futures._day(now_ms), self.root / "universe.json"
        if self._picked_day == today:
            return True
        try:
            old = json.loads(kept.read_text(encoding="utf-8"))
            if old["day"] == today:
                self.picked, self._listed, self._picked_day = old["picked"], old["listed"], today
                return True
        except (OSError, ValueError, KeyError):
            pass                        # nothing kept yet, or a write cut short: choose now
        table = getattr(self.md, "surge", None)
        if not table or table.get("day") != today or not self._quote:
            return False
        listed = contracts(self._get)
        picked = universe(table, listed, self._quote, now_ms, self.cfg)
        if not picked:
            return False                # an empty answer is missing data, not a day without contracts: what is held stays
        self.picked, self._listed, self._picked_day = picked, {r["symbol"]: listed[r["symbol"]] for r in picked}, today
        self.root.mkdir(parents=True, exist_ok=True)
        kept.write_text(json.dumps({"day": today, "picked": picked, "listed": self._listed}, ensure_ascii=False), encoding="utf-8")
        return True

    def step(self, now_ms: int) -> None:
        self._settled.clear()
        if now_ms >= futures._ms(self.cfg["start"]) and now_ms % futures.DAY_MS >= 120_000 and not self.closing():
            try:
                self._quote = quotes(self._get)
            except Exception as e:
                self._quote = {}        # the rule reads the funding rate shown now: without it this pass decides nothing
                self._say(now_ms, "WARN", "", f"시세 목록을 받지 못함 ({type(e).__name__})")
            ready = self._pick(now_ms)
            held = sorted({s for b in self.books.values() for s in b.pos})
            names = [r["symbol"] for r in self.picked] if ready else []
            self.cfg = {**self.cfg, "symbols": list(dict.fromkeys([*names, *held]))}
            self._ready = ready
        super().step(now_ms)
        if now_ms >= futures._ms(self.cfg["start"]) and not getattr(self, "_ready", True) and not self.closing():
            self.note = "오늘의 거래량 표 대기 (새 포지션 없음)"

    # ---- size (EXP-061) ----

    def _refresh(self, symbol: str, now_ms: int) -> None:
        super()._refresh(symbol, now_ms)
        today = futures._day(now_ms)
        if self.cfg.get("parts") and self._vol.get(symbol, ("",))[0] != today:
            self._vol[symbol] = (today, daily_vol(list(self._bars.get(symbol, {}).values()), today, self.cfg["vol_days"]))

    def _settle(self, book, s: str, mark: float, now_ms: int, cache: dict) -> None:
        super()._settle(book, s, mark, now_ms, cache)
        self._settled.add((book.leverage, s))

    def _weight(self, s: str, now_ms: int) -> float | None:
        """Median volatility of the day's contracts over this one's, cut to the registered range. None without a volatility for today."""
        today = futures._day(now_ms)
        vols = {r["symbol"]: self._vol[r["symbol"]][1] for r in self.picked if self._vol.get(r["symbol"], ("",))[0] == today}
        vols = {k: v for k, v in vols.items() if v}
        if s not in vols:
            return None
        lo, hi = self.cfg["weight_range"]
        return float(min(hi, max(lo, np.median(list(vols.values())) / vols[s])))

    def _part(self, opened_at: int, now_ms: int) -> int:
        return min(self.cfg["parts"], now_ms // futures.DAY_MS - opened_at // futures.DAY_MS + 1)

    def _margin(self, book, s: str, marks: dict, now_ms: int) -> float:
        full = super()._margin(book, s, marks, now_ms)
        if not self.cfg.get("parts"):
            return full
        opened = book.pos[s]["opened_at"] if s in book.pos else now_ms
        return full * (self._weight(s, now_ms) or 0.0) * self._part(opened, now_ms) / self.cfg["parts"]

    def _resize(self, book, s: str, book_of, marks: dict, now_ms: int) -> None:
        """Bring a held position to its margin for today. Its size is measured at the entry price, so a price move alone changes nothing."""
        p, lev, weight = book.pos[s], book.leverage, self._weight(s, now_ms)
        if weight is None or (lev, s) not in self._settled:
            return
        want, have = self._margin(book, s, marks, now_ms), p["qty"] * p["entry"] / lev
        gap = want - have
        if abs(gap) <= self.cfg["band"] * want or abs(gap) * lev < self.cfg["min_notional"]:
            return
        if gap > 0 and self._listed.get(s, {}).get("max_leverage", 0) < lev:
            return
        ob = book_of(s)
        if not ob:
            return
        asks, bids = ob
        part = self._part(p["opened_at"], now_ms)
        reason = f"분할 {part}/{self.cfg['parts']}, 비중 {weight:.2f}"
        if gap > 0:
            if (asks[0][0] - bids[0][0]) / ((asks[0][0] + bids[0][0]) / 2) > self.cfg["max_spread"]:
                return
            margin = min(gap, book.cash / (1 + lev * self.cfg["fee"]))
            got = futures.take_value(asks if p["side"] > 0 else bids, margin * lev) if margin * lev >= self.cfg["min_notional"] else None
            if got is None:
                return
            qty, price = got
            entry, mmr = (p["qty"] * p["entry"] + qty * price) / (p["qty"] + qty), self._rate(s, now_ms)
            book.write({"kind": "add", "symbol": s, "ts": now_ms, "qty": qty, "price": price, "entry": entry, "margin": margin, "mmr": mmr,
                        "liq": futures.liquidation_price(p["side"], entry, lev, mmr), "fee": margin * lev * self.cfg["fee"], "reason": reason})
        else:
            share = -gap / have
            qty = p["qty"] * share
            price = futures.take_qty(bids if p["side"] > 0 else asks, qty)
            if price is None:
                return
            payout = max(0.0, p["margin"] * share + p["side"] * qty * (price - p["entry"]))
            fee = min(qty * price * self.cfg["fee"], payout)
            book.write({"kind": "reduce", "symbol": s, "ts": now_ms, "qty": qty, "share": share, "price": price, "payout": payout, "fee": fee, "reason": reason})
        self._say(now_ms, "SIZE", s, f"x{lev} {'매수' if p['side'] > 0 else '매도'} 포지션 {'추가' if gap > 0 else '축소'}, {reason}")

    def _wants(self, marks: dict[str, float], now_ms: int) -> dict[str, dict]:
        """symbol -> the side the rule allows today, with what decided it. Only symbols with yesterday's score and a price."""
        if futures._day(now_ms) != self._picked_day:
            return {}
        rows = {r["symbol"]: r for r in self.picked}
        out = {}
        for s in self.cfg["symbols"]:
            sig, q = self.rule.fresh(s, now_ms), self._quote.get(s)
            if not sig or s not in marks or q is None:
                continue
            r = rows.get(s)
            side = side_allowed(sig["score"], r["surge"], q["funding"]) if r else 0      # no longer among the day's contracts: nothing is allowed
            why = f"{sig['day']} 결합 점수 {sig['score']:+.2f}" + (", 거래량 급증" if r and r["surge"] else "") + f", 펀딩비 {q['funding'] * 100:+.4f}%" + ("" if r else ", 대상에서 빠짐")
            out[s] = {"side": side, "score": sig["score"], "surge": bool(r and r["surge"]), "turnover": r["turnover"] if r else 0.0, "reason": why}
        return out

    def _trade(self, marks: dict[str, float], now_ms: int) -> bool:
        wants = self._wants(marks, now_ms)
        if not wants:
            return False
        order = sorted((s for s, w in wants.items() if w["side"]),
                       key=lambda s: (0 if wants[s]["side"] < 0 and wants[s]["surge"] else 1, -abs(wants[s]["score"]), -wants[s]["turnover"], s))
        books: dict[str, tuple | None] = {}

        def book_of(s: str):
            if s not in books:
                try:
                    books[s] = futures.order_book(self._get, s)
                except Exception:
                    books[s] = None
            b = books[s]
            return b if b and b[0] and b[1] else None

        today = futures._day(now_ms)
        for book in self.books.values():
            for s in sorted(book.pos):
                if s in wants and wants[s]["side"] != book.pos[s]["side"] and (ob := book_of(s)):
                    self._close(book, s, ob[0], ob[1], now_ms, wants[s]["reason"])
            if self.cfg.get("parts"):
                for s in sorted(book.pos):
                    if s in wants and wants[s]["side"] == book.pos[s]["side"]:
                        self._resize(book, s, book_of, marks, now_ms)
            for s in order:
                if len(book.pos) >= self.cfg["max_positions"]:
                    break
                if self.cfg.get("obey_max_leverage") and self._listed.get(s, {}).get("max_leverage", 0) < book.leverage:
                    continue                # the exchange does not offer this tier on this contract
                if s not in book.pos and book.blocked.get(s) != today and (ob := book_of(s)):
                    self._open(book, s, wants[s]["side"], ob[0], ob[1], marks, now_ms, wants[s]["reason"])
        return True

    def _status(self, now_ms: int) -> dict:
        out = super()._status(now_ms)
        out.update(rule="결합 점수 v0 + 거래량 급증·펀딩비·상장 180일 조건, 30종목", rule_status=RULE_STATUS if self.cfg.get("judged", True) else TIERS_STATUS,
                   judged=self.cfg.get("judged", True), max_positions=self.cfg["max_positions"],
                   margin_share=1 / self.cfg["slots"], universe_day=self._picked_day or None)
        if self.cfg.get("parts"):
            out.update(rule=out["rule"] + ", 3일 분할과 변동성 비중", parts=self.cfg["parts"], weight_range=self.cfg["weight_range"])
            for b in out.get("books", []):
                for p in b["positions"]:
                    p.update(part=self._part(p["opened_at"], now_ms), weight=self._weight(p["symbol"], now_ms))
        if out.get("started"):
            rows = {r["symbol"]: r for r in self.picked}
            for sg in out["signals"]:
                r, q = rows.get(sg["symbol"]), self._quote.get(sg["symbol"])
                sg.update(surge=bool(r and r["surge"]), funding=q["funding"] if q else None, market=r["market"] if r else None,
                          side=None if sg["score"] is None or q is None else side_allowed(sg["score"], r["surge"], q["funding"]) if r else 0)
        return out


async def _answer(request, key: str, cfg: dict):
    from aiohttp import web

    book = request.app.get(key)
    dumps = lambda o: json.dumps(o, ensure_ascii=False)
    if book is None:
        return web.json_response({"id": cfg["id"], "started": False, "note": "실주문 세션에서는 기록하지 않습니다"}, dumps=dumps)
    return web.json_response(await asyncio.to_thread(book.status, int(time.time() * 1000)), dumps=dumps)


async def handler(request):
    return await _answer(request, "tenx", CONFIG)


async def handler_tiers(request):
    return await _answer(request, "tiers", TIERS)


async def handler_split(request):
    return await _answer(request, "split", SPLIT)
