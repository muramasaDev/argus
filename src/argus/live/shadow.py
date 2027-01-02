"""EXP-036: the combined score run forward on ten altcoins, in a paper ledger of its own.

The same rule failed on sixteen altcoins in EXP-029, so this book is a forward check of that rejection and not a
candidate. Universe rule, sizing, fills, start and verdict were fixed in docs/research/EXPERIMENTS.md section 49
before the record began. Nothing here can send an order: fills are simulated against the quoted book.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from argus.live.paper import PaperBroker
from argus.live.strategy import ComboHold, ComboParams

CONFIG = {
    "id": "EXP-036",
    "start": "2027-01-01",
    "decide_on": "2027-12-31",
    "slots": 10,
    "seed": 10_000_000.0,
    "fee": 0.0005,
    "max_spread": 0.01,
    "every_s": 600.0,
    "excluded": ["BTC", "ETH", "USDT", "USDC", "USD1", "USDE", "DAI", "TUSD", "FDUSD", "PYUSD"],
    "min_day_share": 0.8,
    "min_winners": 7,
}
RULE_STATUS = "확장 불가 (EXP-029)"


def _ms(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp() * 1000)


def _day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d")


def fetch_4h(market: str, to: datetime) -> list[dict]:
    """One page of 4-hour bars ending before `to`, as rows with ts in UTC seconds."""
    from argus.data import upbit

    return [{"ts": int(r["ts"].timestamp()), **{k: r[k] for k in ("open", "high", "low", "close", "volume")}}
            for r in upbit.normalize(upbit.fetch_minute_candles(market, 240, to, 200))]


def parse_books(rows: list[dict]) -> dict[str, tuple[list, list]]:
    """market -> (asks, bids), best first, from the order book endpoint."""
    return {r["market"]: ([(u["ask_price"], u["ask_size"]) for u in r["orderbook_units"]],
                          [(u["bid_price"], u["bid_size"]) for u in r["orderbook_units"]]) for r in rows}


class ShadowBook:
    def __init__(self, root: Path, market_data, get=None, bars=fetch_4h, cfg: dict = CONFIG):
        from argus.live import market_api

        self.root, self.md, self.cfg = Path(root), market_data, cfg
        self._get, self._fetch = get or market_api._get, bars
        self._bars: dict[str, dict[int, dict]] = {}
        self._bars_day: dict[str, str] = {}
        self.books: dict[str, tuple[list, list]] = {}
        self.events: deque = deque(maxlen=200)
        self.note = ""
        self.universe: dict | None = None
        self.broker: PaperBroker | None = None
        self.strategy: ComboHold | None = None
        self.days: list[dict] = []
        self._lock = threading.Lock()      # a pass runs in a worker thread while the screen reads the book
        if (self.root / "universe.json").exists():
            self._open(json.loads((self.root / "universe.json").read_text(encoding="utf-8")))
        if (self.root / "days.jsonl").exists():
            self.days = [json.loads(x) for x in (self.root / "days.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]

    def _rule(self, markets) -> ComboHold:
        return ComboHold(ComboParams(markets=tuple(markets), position_frac=1 / self.cfg["slots"], max_spread=self.cfg["max_spread"]))

    def _open(self, universe: dict) -> None:
        ledger = self.root / "ledger.jsonl"
        self.universe = universe
        self.broker = PaperBroker.restore(ledger) if ledger.exists() else PaperBroker(self.cfg["seed"], self.cfg["fee"], ledger)
        self.strategy = self._rule(universe["markets"])

    def _say(self, now_ms: int, kind: str, market: str, text: str) -> None:
        self.events.append({"ts": now_ms, "kind": kind, "market": market, "text": text})

    # ---- data ----

    def _refresh(self, market: str, rule: ComboHold, now_ms: int) -> None:
        """Daily signal of one market, asked for once per UTC day. The first call pages back through the history."""
        today = _day(now_ms)
        if self._bars_day.get(market) == today and rule.signal.get(market, {}).get("day") is not None:
            return
        have = self._bars.setdefault(market, {})
        want, to = rule.p.history_days * 6, datetime.fromtimestamp(now_ms / 1000, UTC)
        while True:
            rows = self._fetch(market, to)
            fresh = [r for r in rows if r["ts"] not in have]
            for r in rows:
                have[r["ts"]] = r
            if len(rows) < 200 or not fresh or len(have) >= want + 200:
                break
            to = datetime.fromtimestamp(min(r["ts"] for r in rows), UTC)
        rule.update(market, list(have.values()), now_ms)
        self._bars_day[market] = today

    def _quotes(self, markets: list[str]) -> dict[str, tuple[list, list]]:
        """Quoted books of the markets that still have one. A market the exchange no longer quotes is simply absent."""
        try:
            return parse_books(self._get("orderbook", {"markets": ",".join(markets)}))
        except Exception:
            out = {}
            for m in markets:
                try:
                    out.update(parse_books(self._get("orderbook", {"markets": m})))
                except Exception:
                    pass
            return out

    # ---- the universe, picked once ----

    def select(self, now_ms: int) -> bool:
        tickers = sorted(self.md.tickers, key=lambda t: -t["value_24h"])
        if not tickers:
            self.note = "시세 수신 대기"
            return False
        probe, chosen, skipped = self._rule(()), [], []
        for t in tickers:
            m = t["market"]
            if m.removeprefix("KRW-") in self.cfg["excluded"]:
                continue
            if t.get("warning"):
                skipped.append([m, "유의 종목"])
                continue
            known, young = self.md.listing_age(m)
            if not known:
                self.note = "상장 경과일 확인 대기"
                return False
            if young is not None:
                skipped.append([m, "상장 180일 이하"])
                continue
            self._refresh(m, probe, now_ms)
            if not probe.fresh(m, now_ms):
                skipped.append([m, "일봉 부족"])
                continue
            chosen.append(m)
            if len(chosen) == self.cfg["slots"]:
                break
        if len(chosen) < self.cfg["slots"]:
            self.note = "조건에 맞는 종목이 10개 미만"
            return False
        books = self._quotes(chosen)
        if any(m not in books or not books[m][0] for m in chosen):
            self.note = "호가 수신 대기"
            return False
        universe = {"selected_at": now_ms, "markets": chosen, "start_ask": {m: books[m][0][0][0] for m in chosen}, "skipped": skipped}
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "universe.json").write_text(json.dumps(universe, ensure_ascii=False, indent=1), encoding="utf-8")
        with self._lock:
            self._open(universe)
            self.strategy.signal.update(probe.signal)
        self._say(now_ms, "INFO", "", "종목 선정: " + ", ".join(m.removeprefix("KRW-") for m in chosen))
        return True

    # ---- one pass ----

    def benchmark(self, bids: dict[str, float]) -> float:
        """The ten markets bought in equal amounts at the starting ask and left alone, marked at the bid."""
        u, each = self.universe, self.cfg["seed"] / self.cfg["slots"]
        return sum(each / (u["start_ask"][m] * (1 + self.cfg["fee"])) * bids.get(m, 0.0) for m in u["markets"])

    def step(self, now_ms: int) -> None:
        if now_ms < _ms(self.cfg["start"]):
            self.note = "2027-01-01 00:00 UTC 시작 대기"
            return
        if now_ms % 86_400_000 < 120_000:
            return                      # the first two minutes of a UTC day: yesterday's last bar may not be final yet
        if self.universe is None and not self.select(now_ms):
            return
        s, b, markets = self.strategy, self.broker, self.universe["markets"]
        for m in markets:
            try:
                self._refresh(m, s, now_ms)
            except Exception as e:
                self._say(now_ms, "WARN", m, f"일봉을 받지 못함 ({type(e).__name__})")
        self.books = self._quotes(markets)
        with self._lock:
            self._decide(now_ms)
            self.verdict(now_ms)

    def _decide(self, now_ms: int) -> None:
        s, b, markets = self.strategy, self.broker, self.universe["markets"]
        decided = False
        for m in markets:
            sig, book = s.fresh(m, now_ms), self.books.get(m)
            if not sig or not book or not book[0] or not book[1]:
                continue
            decided = True
            asks, bids = book
            if m in b.pos and not sig["on"]:
                fill = b.sell(m, bids, now_ms, s._reason(sig) + " ≤ 0")
                if fill:
                    self._say(now_ms, "EXIT", m, f"{fill['reason']}, 손익 {fill['trade']['pnl']:+,.0f}원")
            elif m not in b.pos and sig["on"]:
                if (asks[0][0] - bids[0][0]) / ((asks[0][0] + bids[0][0]) / 2) > self.cfg["max_spread"]:
                    continue
                fill = b.buy(m, b.equity(self.bids()) / self.cfg["slots"], asks, now_ms, s._reason(sig))
                if fill:
                    self._say(now_ms, "ENTRY", m, fill["reason"])
        self.note = ""
        today = _day(now_ms)
        if decided and all(d["day"] != today for d in self.days):
            rec = {"day": today, "ts": now_ms, "equity": b.equity(self.bids()), "benchmark": self.benchmark(self.bids()), "held": len(b.pos)}
            self.days.append(rec)
            with open(self.root / "days.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")

    def bids(self) -> dict[str, float]:
        return {m: book[1][0][0] for m, book in self.books.items() if book[1]}

    async def keep_running(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.step, int(time.time() * 1000))
            except Exception as e:      # a failed pass is retried at the next one; the ledger is only written by a completed fill
                self.note = f"오류: {type(e).__name__}"
            await asyncio.sleep(self.cfg["every_s"])

    # ---- reading ----

    def by_market(self) -> list[dict]:
        b, bids, out = self.broker, self.bids(), []
        for m in self.universe["markets"]:
            pos, sig = b.pos.get(m), self.strategy.signal.get(m)
            value = pos["qty"] * bids.get(m, 0.0) if pos else 0.0
            pnl = sum(t["pnl"] for t in b.closed if t["market"] == m) + (value - pos["cost"] if pos else 0.0)
            out.append({"market": m, "score": sig["score"] if sig else None, "on": sig["on"] if sig else None, "day": sig["day"] if sig else None,
                        "qty": pos["qty"] if pos else 0.0, "value": value, "pnl": pnl, "trades": sum(1 for t in b.closed if t["market"] == m),
                        "quoted": m in bids})
        return out

    def verdict(self, now_ms: int) -> dict | None:
        """The registered verdict, formed once on the decision day and kept in a file; None before that day."""
        path = self.root / "verdict.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        if self.universe is None or now_ms < _ms(self.cfg["decide_on"]):
            return None
        last = min(_ms(self.cfg["decide_on"]), now_ms)
        elapsed = (last - _ms(_day(self.universe["selected_at"]))) // 86_400_000 + 1
        days = sum(1 for d in self.days if d["day"] <= self.cfg["decide_on"])
        rows, equity, bench = self.by_market(), self.broker.equity(self.bids()), self.benchmark(self.bids())
        ret, winners = equity / self.cfg["seed"] - 1, sum(1 for r in rows if r["pnl"] > 0)
        if days < self.cfg["min_day_share"] * elapsed:
            word = "데이터 부족"
        elif ret <= 0:
            word = "확장 불가 재확인"
        elif equity > bench and winners >= self.cfg["min_winners"]:
            word = "확장 가능(전진)"
        else:
            word = "혼재"
        out = {"verdict": word, "formed_at": now_ms, "ret": ret, "benchmark_ret": bench / self.cfg["seed"] - 1, "winners": winners,
               "days_decided": days, "days_elapsed": int(elapsed)}
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        return out

    def status(self, now_ms: int) -> dict:
        with self._lock:
            return self._status(now_ms)

    def _status(self, now_ms: int) -> dict:
        head = {"id": self.cfg["id"], "rule": ComboHold.name, "rule_status": RULE_STATUS, "start": self.cfg["start"], "decide_on": self.cfg["decide_on"],
                "note": self.note, "started": self.universe is not None}
        if self.universe is None:
            return head
        b, bids = self.broker, self.bids()
        s = b.summary(bids)
        bench = self.benchmark(bids) if bids else None
        return {**head, "selected_at": self.universe["selected_at"], "skipped": self.universe["skipped"],
                "seed": s["seed"], "cash": s["cash"], "equity": s["equity"], "ret": s["ret"], "fees": s["fees"], "closed": s["trades"], "wins": s["wins"],
                "benchmark": bench, "benchmark_ret": bench / self.cfg["seed"] - 1 if bench else None,
                "days_decided": len(self.days), "markets": self.by_market(), "curve": self.days[-400:],
                "events": list(self.events)[-50:], "verdict": self.verdict(now_ms)}


async def handler(request):
    from aiohttp import web

    book = request.app.get("shadow")
    if book is None:
        raise web.HTTPNotFound(text="관찰 장부는 모의 계좌 실행에서만 켜집니다")
    return web.json_response(await asyncio.to_thread(book.status, int(time.time() * 1000)), dumps=lambda o: json.dumps(o, ensure_ascii=False))
