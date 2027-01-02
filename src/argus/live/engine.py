"""Live paper-trading engine and local terminal server.

Upbit public WebSocket -> market state -> strategy -> risk gate -> paper broker,
pushed to the browser terminal over a local WebSocket. Market data is also
recorded to disk. The server has no order endpoint. With --account it also shows the real
balance read-only; the broker is the paper one unless the gated real broker is passed in.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import websockets
from aiohttp import WSMsgType, web

from argus import clock
from argus.data import upbit
from argus.data.stream import BookDedup, HourlyWriter
from argus.live import depth_api
from argus.live.paper import PaperBroker
from argus.live.limit import LimitBook
from argus.live.strategy import ComboHold, ObiScalp, PassiveRoundTrip, Risk, TrendHold

UPBIT_WS = "wss://api.upbit.com/websocket/v1"
MANUAL = "수동"      # how a hand-typed paper order is marked in the ledger
STATIC = Path(__file__).parent / "static"
UTC = timezone.utc


MAX_MARKETS = 16                                  # book, tape and candles are kept for each one
MARKET_CODE = re.compile(r"^KRW-[A-Z0-9]{1,12}$")


def recorded_within(stream_dir: Path | None, seconds: float, now_s: float) -> bool:
    """Whether any recorder has written an order-book file lately. The recorder is a separate process, so its files are the evidence."""
    try:
        day = max((d for d in (Path(stream_dir) / "orderbook").iterdir() if d.is_dir()), key=lambda d: d.name)
        return now_s - max(f.stat().st_mtime for f in day.iterdir()) <= seconds
    except (OSError, TypeError, ValueError):               # no folder, or an empty one
        return False


def now_ms() -> int:
    return clock.now_ms()  # PC time corrected by the measured NTP offset


class Market:
    def __init__(self, code: str):
        self.code = code
        self.asks: list = []
        self.bids: list = []
        self.book_ts = 0
        self.book_recv = 0
        self.book_seen = 0.0
        self.book_dirty = False
        self.trades: deque = deque(maxlen=200)
        self.new_trades: list = []
        self.candles: list[dict] = []  # 1-minute bars, time in seconds
        self.candle_dirty = False
        self.ticker: dict = {}
        self.ticker_dirty = False
        self._seen: deque = deque(maxlen=2000)
        self.depth_hist: deque = deque(maxlen=depth_api.KEEP_S)   # one book a second, for the depth heatmap
        self.trade_hist: deque = deque(maxlen=depth_api.KEEP_TRADES)      # and the trades of the same half hour

    def add_trade(self, ts: int, price: float, vol: float, is_buy: bool, seq) -> bool:
        if seq in self._seen:  # the snapshot on (re)connect repeats the last trade
            return False
        self._seen.append(seq)
        t = {"ts": ts, "p": price, "v": vol, "b": is_buy}
        self.trades.append(t)
        depth_api.keep_trade(self.trade_hist, t)
        self.new_trades.append(t)
        minute = ts // 60000 * 60
        c = self.candles[-1] if self.candles else None
        if c is None or minute > c["time"]:
            self.candles.append({"time": minute, "open": price, "high": price, "low": price, "close": price, "volume": vol})
            del self.candles[:-600]
        elif minute == c["time"]:
            c["high"], c["low"], c["close"] = max(c["high"], price), min(c["low"], price), price
            c["volume"] += vol
        self.candle_dirty = True
        return True


class Engine:
    def __init__(self, markets: list[str], broker: PaperBroker, data_root: Path | None, depth: int = 15, strategy=None):
        self.markets = {m: Market(m) for m in markets}
        self.broker = broker
        self.strategy = strategy or ObiScalp()
        self.hands_off: dict[str, object] = {}   # market -> UTC day of a manual sale
        self.limits = LimitBook()    # resting paper orders; only a passive strategy places any
        self.risk = Risk()
        if hasattr(self.strategy, "position_frac"):      # a rule that sets its own allocation: one place holds the number shown and used
            self.risk.limits.position_frac = self.strategy.position_frac
        self.auto = True
        self._bars4h: dict[str, dict] = {}
        self._bars4h_full: dict[str, bool] = {}
        self.listing_age = None      # market -> (looked up, days since a recent listing); set when the market overview is attached
        self.is_listed = None        # market -> True, False, or None while the listing is not loaded; set with the market overview
        self.added: set[str] = set()     # markets put on watch from the screen, after start
        self._feed_ws = None
        self.depth = depth
        self.connected = False
        self.reconnects = 0
        self.started = now_ms()
        self.msg_times: deque = deque(maxlen=4000)
        self.lag_ms: deque = deque(maxlen=200)
        self.logs: deque = deque(maxlen=500)
        self.new_logs: list = []
        self.equity_curve: deque = deque(maxlen=4000)
        self.clients: set = set()
        self._reject_seen: dict = {}
        self._writer = HourlyWriter(data_root) if data_root else None
        self.stream_dir = data_root
        self._recorded = (0, False)                # when the recorder's files were last looked at, and the answer
        self._dedup = BookDedup()
        self._log_file = (Path(data_root).parent.parent.parent / "paper" / "decisions.jsonl") if data_root else None
        if self._log_file:
            self._log_file.parent.mkdir(parents=True, exist_ok=True)

    # ---- decision log ----

    def log(self, kind: str, market: str, text: str, **data) -> None:
        rec = {"ts": now_ms(), "kind": kind, "market": market, "text": text, **data}
        self.logs.append(rec)
        self.new_logs.append(rec)
        if self._log_file:
            with open(self._log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _reject(self, market: str, why: str) -> None:
        key = (market, why.split(" ")[0])
        t = now_ms()
        if t - self._reject_seen.get(key, 0) > 15000:  # one line per reason every 15 s
            self._reject_seen[key] = t
            self.log("REJECT", market, why)

    # ---- valuation ----

    def bids(self) -> dict[str, float]:
        return {m: s.bids[0][0] for m, s in self.markets.items() if s.bids}

    # ---- feed handling ----

    def on_message(self, msg: dict, recv: int) -> None:
        kind = msg.get("type")
        m = self.markets.get(msg.get("code", ""))
        if m is None:
            return
        self.msg_times.append(recv)
        if kind == "orderbook":
            m.asks = [(u["ask_price"], u["ask_size"]) for u in msg["orderbook_units"]]
            m.bids = [(u["bid_price"], u["bid_size"]) for u in msg["orderbook_units"]]
            m.book_ts, m.book_recv, m.book_dirty = msg["timestamp"], recv, True
            m.book_seen = time.monotonic()
            depth_api.sample(m.depth_hist, recv, m.asks, m.bids)
            self.lag_ms.append(recv - msg["timestamp"])
            if self._writer and self._dedup.is_new(msg):
                self._writer.write("orderbook", datetime.fromtimestamp(recv / 1000, UTC), {**msg, "recv_ts": recv})
            # Decide on exchange time, the same clock the trade timestamps use, so local clock skew cannot bend the windows.
            self.step(m, msg["timestamp"])
        elif kind == "trade":
            is_buy = msg["ask_bid"] == "BID"
            if m.add_trade(msg["trade_timestamp"], msg["trade_price"], msg["trade_volume"], is_buy, msg["sequential_id"]):
                self.strategy.on_trade(m.code, msg["trade_timestamp"], is_buy, msg["trade_price"] * msg["trade_volume"])
                self._book_fills(m, self.limits.on_trade(m.code, msg["trade_timestamp"], msg["trade_price"], msg["trade_volume"], is_buy))
                if self._writer:
                    self._writer.write("trade", datetime.fromtimestamp(recv / 1000, UTC), {**msg, "recv_ts": recv})
        elif kind == "ticker":
            m.ticker = {
                "price": msg["trade_price"], "chg": msg["signed_change_rate"], "chg_abs": msg["signed_change_price"],
                "high": msg["high_price"], "low": msg["low_price"], "prev": msg["prev_closing_price"],
                "vol24": msg["acc_trade_volume_24h"], "val24": msg["acc_trade_price_24h"],
            }
            m.ticker_dirty = True

    def step(self, m: Market, t: int) -> None:
        """One decision per order book update. Exits first, and they are never blocked by the risk gate."""
        if not m.asks or not m.bids:
            return
        b = self.broker
        pos = b.pos.get(m.code)
        if pos and pos["reason"].startswith(MANUAL):
            return                      # a position opened by hand is left to the hand that opened it
        if getattr(self.strategy, "passive", False):
            self.step_passive(m, t)
            return
        if pos:
            out, why = self.strategy.exit(m.code, m.asks, m.bids, t, pos)
            if out:
                self._sell(m, t, why)
            return
        if not self.auto or self.hands_off.get(m.code) == datetime.fromtimestamp(t / 1000, UTC).date():
            return                      # sold by hand today: the rule does not buy it straight back
        go, why, feats = self.strategy.entry(m.code, m.asks, m.bids, t, b.fee)
        if not go:
            if why:
                self._reject(m.code, why)
            return
        equity = b.equity(self.bids())
        self._roll_day(datetime.fromtimestamp(t / 1000, UTC).date(), equity)
        backlog_ms = (time.monotonic() - m.book_seen) * 1000  # how long this update waited inside the engine
        known, listed = self.listing_age(m.code) if self.listing_age else (True, None)
        ok, block = self.risk.check_entry(t, equity, feats["spread"], backlog_ms, listed, known)
        if not ok:
            self._reject(m.code, block)
            return
        fill = b.buy(m.code, equity * self.risk.limits.position_frac, m.asks, t, why)
        if fill is None:
            self._reject(m.code, "주문 금액이 최소 주문 5,000원 미만이거나 현금 부족")
            return
        self.risk.note_entry(t)
        self.log("ENTRY", m.code, why, px=fill["avg_px"], qty=fill["qty"], value=fill["value"], fee=fill["fee"])

    # ---- resting limit orders (paper) ----

    HOW = {"queue used up": "대기열 소진", "trade through the price": "가격 관통 체결", "quote reached the price": "반대 호가 도달"}

    def step_passive(self, m: Market, t: int) -> None:
        """One pass for a strategy that rests limit orders: fills, expiries, the exit order, then a new attempt."""
        s, b, lb = self.strategy, self.broker, self.limits
        self._book_fills(m, lb.on_book(m.code, t, m.bids, m.asks))
        for o in lb.expire(t):
            if o.side == "buy":
                self.log("CANCEL", m.code, f"매수 지정가 {o.price:,.10g} 취소: {s.p.entry_wait_s:.0f}초 안에 다 체결되지 않음 (체결 {o.filled / o.qty:.0%})")
                s.note_exit(m.code, t)
            else:
                self._sell(m, t, f"매도 지정가 {s.p.exit_wait_s:.0f}초 미체결, 시장가 청산")
        resting = lb.open(m.code)
        if resting and resting[0].side == "buy" and (self.risk.kill or not self.auto):
            for o in resting:                      # switching entries off pulls the bid; what already filled is kept and sold
                lb.cancel(o.oid)
            self.log("CANCEL", m.code, "매수 지정가 취소: 자동 진입 꺼짐 또는 비상 정지")
            resting = []
        pos = b.pos.get(m.code)
        if pos:
            if not resting:
                left = max(pos["entry_ts"] + int(s.p.exit_wait_s * 1000) - t, 0)
                price = s.exit_price(m.asks, pos)
                if lb.place(m.code, "sell", price, pos["qty"], t, m.bids, m.asks, ttl_ms=left, reason="지정가 매도") is None:
                    self._sell(m, t, "매도 지정가를 걸 수 없음, 시장가 청산")
            return
        if resting or not self.auto:
            return
        go, why, feats = s.entry(m.code, m.asks, m.bids, t, b.fee)
        if not go:
            return
        equity = b.equity(self.bids())
        self._roll_day(datetime.fromtimestamp(t / 1000, UTC).date(), equity)
        backlog_ms = (time.monotonic() - m.book_seen) * 1000
        known, listed = self.listing_age(m.code) if self.listing_age else (True, None)
        ok, block = self.risk.check_entry(t, equity, 0.0, backlog_ms, listed, known)   # a resting order does not pay the spread
        if not ok:
            self._reject(m.code, block)
            s.note_exit(m.code, t)
            return
        price = m.bids[0][0]
        krw = min(equity * self.risk.limits.position_frac, b.cash / (1 + b.fee))
        qty = math.floor(krw / price * 1e8) / 1e8
        if qty * price < b.min_order:
            self._reject(m.code, "주문 금액이 최소 주문 5,000원 미만이거나 현금 부족")
            s.note_exit(m.code, t)
            return
        o = lb.place(m.code, "buy", price, qty, t, m.bids, m.asks, ttl_ms=int(s.p.entry_wait_s * 1000), reason=why)
        if o:
            self.log("ORDER", m.code, f"매수 지정가 {price:,.10g} × {qty:.8g} 대기 (앞 물량 {o.queue:.8g}). {why}", px=price, qty=qty)

    def _book_fills(self, m: Market, fills: list[dict]) -> None:
        """Book what the paper matcher filled. A buy that cannot be paid for is cancelled."""
        for f in fills:
            how = self.HOW.get(f["how"], f["how"])
            first = m.code not in self.broker.pos
            fill = self.broker.fill_at(m.code, f["side"], f["qty"], f["price"], f["ts"], f["reason"] if f["side"] == "buy" else f"지정가 매도 체결 ({how})")
            if fill is None:
                self.limits.cancel(f["oid"])
                continue
            if f["side"] == "buy":
                if first:
                    self.risk.note_entry(f["ts"])
                self.log("ENTRY", m.code, f"지정가 매수 체결 ({how}, 대기 {f['waited_ms'] / 1000:.1f}초)", px=fill["avg_px"], qty=fill["qty"],
                         value=fill["value"], fee=fill["fee"])
            else:
                tr = fill["trade"]
                if m.code not in self.broker.pos:
                    self.strategy.note_exit(m.code, f["ts"])
                self.log("EXIT", m.code, f"지정가 매도 체결 ({how}, {tr['ret']:+.2%})", px=fill["avg_px"], qty=fill["qty"], value=fill["value"],
                         fee=fill["fee"], pnl=tr["pnl"], ret=tr["ret"], trade=tr)

    def _sell(self, m: Market, t: int, why: str) -> None:
        for o in self.limits.open(m.code):         # a market sale replaces whatever was resting
            self.limits.cancel(o.oid)
        fill = self.broker.sell(m.code, m.bids, t, why)
        if fill is None:
            return
        self.strategy.note_exit(m.code, t)
        tr = fill["trade"]
        self.log("EXIT", m.code, why, px=fill["avg_px"], qty=fill["qty"], value=fill["value"], fee=fill["fee"],
                 pnl=tr["pnl"], ret=tr["ret"], trade=tr)

    def manual_order(self, code: str, side: str, krw: float | None = None, share: float | None = None) -> tuple[bool, str]:
        """A market order typed by the user, on paper only. Buy spends `krw`; sell closes `share` of the position (1 = all).

        Returns (done, message). The risk gate's kill switch blocks a buy; nothing blocks a sale.
        """
        if getattr(self.broker, "is_live", False):
            return False, "실주문 세션에서는 수동 주문을 받지 않습니다"
        m = self.markets.get(code)
        if m is None or not m.asks or not m.bids:
            return False, "이 종목의 호가가 아직 없습니다"
        t = now_ms()
        if t - m.book_recv > self.risk.limits.stale_ms:
            return False, "호가가 오래되어 주문하지 않았습니다"
        if side == "buy":
            if self.risk.kill:
                return False, "비상 정지 중에는 매수할 수 없습니다"
            if not krw or krw <= 0:
                return False, "주문 금액을 입력하세요"
            fill = self.broker.buy(code, float(krw), m.asks, t, MANUAL + " 매수")
            if fill is None:
                return False, "주문 금액이 최소 주문 5,000원 미만이거나 현금이 부족합니다"
            self.log("ENTRY", code, MANUAL + " 매수", px=fill["avg_px"], qty=fill["qty"], value=fill["value"], fee=fill["fee"])
            return True, f"{code} 매수 {fill['qty']:.8g} @ {fill['avg_px']:,.0f}"
        if side == "sell":
            pos = self.broker.pos.get(code)
            if not pos:
                return False, "보유 수량이 없습니다"
            share = 1.0 if share is None else float(share)
            if not 0 < share <= 1:
                return False, "매도 비율은 0보다 크고 100% 이하여야 합니다"
            for o in self.limits.open(code):
                self.limits.cancel(o.oid)
            fill = self.broker.sell(code, m.bids, t, MANUAL + " 매도", None if share == 1.0 else pos["qty"] * share)
            if fill is None:
                return False, "매도할 수 있는 호가 잔량이 없습니다"
            self.hands_off[code] = datetime.fromtimestamp(t / 1000, UTC).date()
            self.strategy.note_exit(code, t)
            tr = fill["trade"]
            self.log("EXIT", code, MANUAL + " 매도", px=fill["avg_px"], qty=fill["qty"], value=fill["value"], fee=fill["fee"],
                     pnl=tr["pnl"], ret=tr["ret"], trade=tr)
            return True, f"{code} 매도 {fill['qty']:.8g} @ {fill['avg_px']:,.0f}"
        return False, "매수 또는 매도만 받습니다"

    def flatten(self) -> None:
        for code in list(self.broker.pos):
            m = self.markets[code]
            if m.bids:
                self._sell(m, m.book_ts, "수동 전량 매도")

    # ---- upbit feed task ----

    def _subscription(self) -> str:
        codes = list(self.markets)
        return json.dumps([{"ticket": uuid.uuid4().hex}, {"type": "ticker", "codes": codes}, {"type": "trade", "codes": codes},
                           {"type": "orderbook", "codes": [f"{c}.{self.depth}" for c in codes]}, {"format": "DEFAULT"}])

    async def feed(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(UPBIT_WS, ping_interval=30, ping_timeout=20) as ws:
                    await ws.send(self._subscription())
                    self._feed_ws = ws
                    self.connected, backoff = True, 1.0
                    self.log("INFO", "", "거래소 시세 연결됨")
                    async for raw in ws:
                        self.on_message(json.loads(raw), now_ms())
            except asyncio.CancelledError:
                raise
            except (OSError, websockets.WebSocketException) as e:
                self.log("WARN", "", f"거래소 연결 끊김, {backoff:.0f}초 뒤 재연결 ({type(e).__name__})")
            self._feed_ws = None
            self.connected = False
            self.reconnects += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    # ---- the watch list can grow and shrink while the terminal runs ----

    def watch(self, code: str) -> tuple[bool, str]:
        """Start following one more market. The rule's own markets do not change: this adds quotes and manual paper orders."""
        if not MARKET_CODE.match(code):
            return False, "종목 코드는 KRW-BTC 형식이어야 합니다"
        if code in self.markets:
            return True, "이미 감시 중"
        if self.is_listed is not None and self.is_listed(code) is False:
            return False, "거래소 종목 목록에 없습니다"
        if len(self.markets) >= MAX_MARKETS:
            return False, f"감시 종목은 {MAX_MARKETS}개까지입니다. 하나를 해제한 뒤 추가하세요"
        self.markets[code] = Market(code)
        self.added.add(code)
        self.log("INFO", code, "감시 종목 추가")
        return True, ""

    def unwatch(self, code: str) -> tuple[bool, str]:
        """Stop following a market that was added from the screen. A market with a position or an open order stays."""
        if code not in self.added:
            return False, "시작할 때 지정한 종목은 해제할 수 없습니다"
        if code in self.broker.pos:
            return False, "보유 중인 종목입니다. 청산한 뒤 해제하세요"
        if any(o.market == code for o in self.limits.open()):
            return False, "미체결 주문이 있습니다"
        del self.markets[code]
        self.added.discard(code)
        self.log("INFO", code, "감시 종목 해제")
        return True, ""

    async def resync(self, seed: str | None = None) -> None:
        """After the watch list changed: subscribe again, load the new market's recent bars, and send every page a fresh start."""
        ws = self._feed_ws
        if ws is not None:
            try:
                await ws.send(self._subscription())
            except (OSError, websockets.WebSocketException):
                pass          # the feed loop reconnects by itself and subscribes with the new list
        if seed in self.markets:
            await self._seed(self.markets[seed])
        text = json.dumps(self.init_payload(), separators=(",", ":"), ensure_ascii=False)
        for client in list(self.clients):
            try:
                await client.send_str(text)
            except Exception:
                self.clients.discard(client)

    async def _seed(self, m: Market) -> None:
        try:
            raw = await asyncio.to_thread(upbit.fetch_minute_candles, m.code, 1, datetime.now(UTC), 200)
        except Exception as e:  # history is a convenience; live bars still build without it
            self.log("WARN", m.code, f"과거 1분 봉을 받지 못함 ({type(e).__name__})")
            return
        hist = [{"time": int(r["ts"].timestamp()), "open": r["open"], "high": r["high"], "low": r["low"],
                 "close": r["close"], "volume": r["volume"]} for r in upbit.normalize(raw)]
        hist.sort(key=lambda c: c["time"])
        live = {c["time"]: c for c in m.candles}
        m.candles = [c for c in hist if c["time"] not in live] + m.candles
        m.candles.sort(key=lambda c: c["time"])

    async def seed_candles(self) -> None:
        for m in list(self.markets.values()):
            await self._seed(m)

    async def _feed_ohlcv(self, code: str) -> None:
        """4-hour bars for a rule that needs open, high, low and volume. The first call pages back through the history; later calls take the newest page."""
        have = self._bars4h.setdefault(code, {})
        want = self.strategy.p.history_days * 6
        to = datetime.now(UTC)
        while True:
            raw = await asyncio.to_thread(upbit.fetch_minute_candles, code, 240, to, 200)
            rows = upbit.normalize(raw)
            for r in rows:
                have[int(r["ts"].timestamp())] = {"ts": int(r["ts"].timestamp()), **{k: r[k] for k in ("open", "high", "low", "close", "volume")}}
            if len(rows) < 200 or len(have) >= want + 200 or self._bars4h_full.get(code):
                break
            to = min(r["ts"] for r in rows)
        self._bars4h_full[code] = True
        for ts in sorted(have)[:-(want + 400)]:
            del have[ts]
        await asyncio.to_thread(self.strategy.update, code, list(have.values()), now_ms())   # pattern search takes about a second once a day

    async def keep_trend(self, every_s: float = 600.0) -> None:
        """Daily closes for the trend rule, from 4-hour bars. A failed request leaves the last signal as it is; it goes stale by date."""
        while True:
            for code in self.strategy.p.markets:
                if code not in self.markets:
                    continue
                try:
                    if getattr(self.strategy, "ohlcv", False):
                        await self._feed_ohlcv(code)
                        continue
                    raw = await asyncio.to_thread(upbit.fetch_minute_candles, code, 240, datetime.now(UTC), 200)
                    self.strategy.update(code, [(int(r["ts"].timestamp()), r["close"]) for r in upbit.normalize(raw)], now_ms())
                except Exception as e:
                    self.log("WARN", code, f"일봉 추세 자료를 받지 못함 ({type(e).__name__})")
                await asyncio.sleep(0.3)
            await asyncio.sleep(every_s)

    # ---- browser side ----

    def recording(self, t: int) -> bool:
        """This process writes, or the recorder task has written in the last two minutes. The files are looked at every ten seconds."""
        if self._writer is not None:
            return True
        if t - self._recorded[0] >= 10_000:
            self._recorded = (t, recorded_within(self.stream_dir, 120, t / 1000))
        return self._recorded[1]

    def status(self) -> dict:
        t = now_ms()
        lag = sorted(self.lag_ms)
        stale = [m.code for m in self.markets.values() if m.book_recv and t - m.book_recv > self.risk.limits.stale_ms]
        return {
            "connected": self.connected, "reconnects": self.reconnects, "stale": stale,
            "msgs_per_s": sum(1 for x in self.msg_times if x > t - 1000),
            "lag_ms": lag[len(lag) // 2] if lag else None,
            "uptime_s": (t - self.started) // 1000, "auto": self.auto, "now": t,
            "recording": self.recording(t), "live": bool(getattr(self.broker, "is_live", False)),
            "clock_offset_ms": round(clock.offset_ms) if clock.measured_at else None,
            **({"trend": self.strategy.signals(t)} if hasattr(self.strategy, "signals") else {}),
        }

    def _roll_day(self, day, equity: float) -> None:
        """Start a new risk day. Profit already realised today is taken back out, so that a
        restart in the middle of a losing day does not hand the strategy a fresh loss allowance."""
        if self.risk._day == day:
            return
        bids = self.bids()
        if any(code not in bids for code in self.broker.pos):
            return      # after a restart a held market has no quote yet: equity would count it as zero and set a false base
        base = self._day_base(day)
        if base is None:
            # No record of how this day began. Taking today's closed trades back out keeps a mid-day restart from
            # granting a fresh allowance; for a position carried over from an earlier day it overstates today's loss.
            today = sum(t["pnl"] for t in self.broker.closed if datetime.fromtimestamp(t["exit_ts"] / 1000, UTC).date() == day)
            base = equity - today
            self._keep_day_base(day, base)
        self.risk.roll_day(day, base)

    def _day_file(self) -> Path | None:
        ledger = getattr(self.broker, "_ledger", None)
        return ledger.with_suffix(".day.json") if ledger else None

    def _day_base(self, day) -> float | None:
        """Equity at the start of this risk day as written when the day began, so a restart measures the same day."""
        path = self._day_file()
        if not path or not path.exists():
            return None
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
            return float(rec["equity"]) if rec.get("day") == str(day) and float(rec["equity"]) > 0 else None
        except (ValueError, KeyError, TypeError, OSError):
            return None

    def _keep_day_base(self, day, equity: float) -> None:
        path = self._day_file()
        if path:
            path.write_text(json.dumps({"day": str(day), "equity": equity}), encoding="utf-8")

    def restore_risk(self, now: int) -> None:
        """Re-count the entries of the last hour from the ledger after a restart."""
        for f in self.broker.fills:
            if f["side"] == "buy" and f["ts"] > now - 3_600_000:
                self.risk.note_entry(f["ts"])

    def account(self) -> dict:
        bids = self.bids()
        acct = self.broker.summary(bids)
        self._roll_day(datetime.now(UTC).date(), acct["equity"])
        acct["risk"] = self.risk.state(acct["equity"])
        acct["orders"] = [o.view() for o in self.limits.open()]
        return acct

    def init_payload(self) -> dict:
        return {
            "t": "init",
            "markets": list(self.markets),
            "added": sorted(self.added),
            "fee": self.broker.fee,
            "strategy": self.strategy.describe(),
            "candles": {c: m.candles[-600:] for c, m in self.markets.items()},
            "trades": {c: list(m.trades)[-60:] for c, m in self.markets.items()},
            "books": {c: {"a": m.asks, "b": m.bids, "ts": m.book_ts} for c, m in self.markets.items() if m.asks},
            "tickers": {c: m.ticker for c, m in self.markets.items()},
            "logs": list(self.logs)[-200:],
            "blotter": self.broker.closed[-200:],
            "equity": list(self.equity_curve),
            "account": self.account(),
            "status": self.status(),
        }

    def tick_payload(self) -> dict:
        out: dict = {"t": "tick", "status": self.status(), "account": self.account()}
        books, trades, candles, tickers = {}, {}, {}, {}
        for c, m in self.markets.items():
            if m.book_dirty:
                books[c] = {"a": m.asks, "b": m.bids, "ts": m.book_ts}
                m.book_dirty = False
            if m.new_trades:
                trades[c], m.new_trades = m.new_trades, []
            if m.candle_dirty and m.candles:
                candles[c] = m.candles[-1]
                m.candle_dirty = False
            if m.ticker_dirty:
                tickers[c] = m.ticker
                m.ticker_dirty = False
        if books:
            out["books"] = books
        if trades:
            out["trades"] = trades
        if candles:
            out["candles"] = candles
        if tickers:
            out["tickers"] = tickers
        if self.new_logs:
            out["logs"], self.new_logs = self.new_logs, []
        return out

    async def broadcast(self) -> None:
        last_eq = 0
        while True:
            await asyncio.sleep(0.1)
            t = now_ms()
            if t - last_eq >= 5000 and self.bids():
                last_eq = t
                self.equity_curve.append([t // 1000, self.broker.equity(self.bids())])
                if self._writer:
                    self._writer.flush()
            payload = self.tick_payload()
            if not self.clients:
                continue
            payload["eq"] = self.equity_curve[-1] if self.equity_curve else None
            text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
            for ws in list(self.clients):
                try:
                    await ws.send_str(text)
                except Exception:
                    self.clients.discard(ws)

    def command(self, msg: dict) -> None:
        cmd = msg.get("cmd")
        if cmd == "kill":
            self.risk.kill = bool(msg.get("on"))
            self.log("RISK", "", "비상 정지 켜짐: 신규 진입 차단" if self.risk.kill else "비상 정지 해제")
        elif cmd == "auto":
            self.auto = bool(msg.get("on"))
            self.log("INFO", "", "자동 진입 켜짐" if self.auto else "자동 진입 꺼짐: 보유 포지션의 청산 규칙은 유지")
        elif cmd == "flatten":
            self.flatten()
        elif cmd == "order":
            done, text = self.manual_order(str(msg.get("market", "")), str(msg.get("side", "")), msg.get("krw"), msg.get("share"))
            if not done:
                self.log("WARN", str(msg.get("market", "")), "수동 주문 거절: " + text)
        elif cmd in ("watch", "unwatch"):
            code = str(msg.get("market", ""))
            done, text = self.watch(code) if cmd == "watch" else self.unwatch(code)
            if not done:
                self.log("WARN", code if MARKET_CODE.match(code) else "", ("감시 추가 거절: " if cmd == "watch" else "감시 해제 거절: ") + text)
            elif not text:
                try:
                    self._resync_task = asyncio.get_running_loop().create_task(self.resync(code if cmd == "watch" else None))
                except RuntimeError:
                    pass      # no event loop (a direct call in a test): the list itself has changed


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    engine: Engine = request.app["engine"]
    # Only pages served by this terminal may connect. Without this, any web page open in the
    # browser could reach ws://127.0.0.1 and send commands. A fixed allowlist, not the Host
    # header, so DNS rebinding does not get through.
    if request.headers.get("Origin") not in request.app["allowed_origins"]:
        raise web.HTTPForbidden(text="origin not allowed")
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    await ws.send_str(json.dumps(engine.init_payload(), separators=(",", ":"), ensure_ascii=False))
    engine.clients.add(ws)
    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    cmd = json.loads(msg.data)
                except ValueError:
                    continue
                if isinstance(cmd, dict) and str(cmd.get("cmd", "")).startswith("perp_"):
                    if request.app.get("perp"):      # the paper account for perpetuals asks the exchange, so it answers in its own task
                        request.app["perp"].spawn(cmd)
                elif isinstance(cmd, dict):
                    engine.command(cmd)
    finally:
        engine.clients.discard(ws)
    return ws


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "index.html")


async def _start(app: web.Application) -> None:
    e: Engine = app["engine"]
    app["tasks"] = [asyncio.create_task(e.feed()), asyncio.create_task(e.broadcast()), asyncio.create_task(e.seed_candles()),
                        asyncio.create_task(clock.keep_measuring())]
    if hasattr(e.strategy, "update"):
        app["tasks"].append(asyncio.create_task(e.keep_trend()))
    for name in ("account", "bybit"):
        if app.get(name):
            app["tasks"].append(asyncio.create_task(app[name].keep_refreshing()))
    if app.get("market_data"):
        app["tasks"].append(asyncio.create_task(app["market_data"].keep_polling()))
        app["tasks"].append(asyncio.create_task(app["market_data"].keep_checking_listings()))
        app["tasks"].append(asyncio.create_task(app["market_data"].keep_checking_surge()))
    if app.get("derivs"):
        app["tasks"].append(asyncio.create_task(app["derivs"].keep_streaming()))
        app["tasks"].append(asyncio.create_task(app["derivs_wide"].keep_streaming()))
    if app.get("shadow"):
        app["tasks"].append(asyncio.create_task(app["shadow"].keep_running()))
    if app.get("futures"):
        app["tasks"].append(asyncio.create_task(app["futures"].keep_running()))
    if app.get("tenx"):
        app["tasks"].append(asyncio.create_task(app["tenx"].keep_running()))
    for key in ("tiers", "split", "carry", "carry_ew", "carry_core", "hedge", "perp"):
        if app.get(key):
            app["tasks"].append(asyncio.create_task(app[key].keep_running()))
    if app.get("census"):
        app["tasks"].append(asyncio.create_task(app["census"].keep_running()))


async def _stop(app: web.Application) -> None:
    for t in app["tasks"]:
        t.cancel()
    e: Engine = app["engine"]
    if e._writer:
        e._writer.close()


async def research_handler(request: web.Request) -> web.Response:
    from argus.live import research

    cache = request.app.setdefault("research_cache", {})
    if time.monotonic() - cache.get("at", -1e9) > 600:                     # the liquidation record is counted at most every ten minutes
        cache["body"] = await asyncio.to_thread(research.summary, Path("docs/experiments"), request.app.get("liquidation_dir"))
        cache["at"] = time.monotonic()
    return web.json_response(cache["body"], dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def trades_handler(request: web.Request) -> web.Response:
    """Closed paper trades of this terminal with their summary figures."""
    from argus.live import perf

    broker = request.app["engine"].broker
    closed = list(broker.closed)
    body = {"seed": broker.seed, "stats": perf.trade_stats(closed, broker.seed), "trades": closed[-500:]}
    return web.json_response(body, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def readiness_handler(request: web.Request) -> web.Response:
    from argus import readiness

    items = await asyncio.to_thread(readiness.checks, Path("."), None, False, clock.offset_ms if clock.measured_at else None)
    return web.json_response(items, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def account_handler(request: web.Request) -> web.Response:
    """Balances of the real account, read-only. Without keys the terminal says the account is not linked."""
    w = request.app.get("account")
    return web.json_response(w.state if w else {"linked": False}, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def bybit_handler(request: web.Request) -> web.Response:
    """Wallet balance of the real Bybit account, read-only. Without keys it says the account is not linked."""
    w = request.app.get("bybit")
    return web.json_response(w.state if w else {"linked": False}, dumps=lambda o: json.dumps(o, ensure_ascii=False))


@web.middleware
async def require_local_host(request: web.Request, handler):
    """Refuse any request whose Host is not this terminal's own loopback address.

    Without this, a web page on another site could point its own domain name at 127.0.0.1 (DNS rebinding)
    and read the balance or the readiness list through the visitor's browser.
    """
    if f"http://{(request.host or '').lower()}" not in request.app["allowed_origins"]:
        raise web.HTTPForbidden(text="this terminal answers only on its own local address")
    response = await handler(request)
    if request.path.startswith("/static/") or request.path == "/":
        # The browser must revalidate scripts and styles on every load; an edited module is otherwise served stale.
        response.headers["Cache-Control"] = "no-cache"
    return response


def make_app(engine: Engine, port: int, account=None, liquidation_dir: Path | None = None, bybit=None, logo_dir: Path | None = None,
             shadow_dir: Path | None = None, census_dir: Path | None = None,
             futures_dir: Path | None = None, carry_dir: Path | None = None) -> web.Application:
    from argus.live import api, logos

    app = web.Application(middlewares=[require_local_host, api.json_errors])
    app["engine"] = engine
    app["account"] = account
    app["bybit"] = bybit
    app["logos"] = logos.Logos(logo_dir)
    app["allowed_origins"] = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    from argus.analysis import outcomes
    from argus.live import market_api

    app["market_data"] = market_api.MarketData()
    app["market_data"].outcomes = outcomes.load(Path("docs/experiments/EXP-015/results.json"))
    app["market_data"].perp_outcomes = outcomes.load(Path("docs/experiments/EXP-059/results.json"))
    app["market_data"].priority = list(engine.markets)
    engine.listing_age = app["market_data"].listing_age
    engine.is_listed = app["market_data"].is_listed
    from argus.live import derivs

    app["derivs"] = derivs.Derivs(record_dir=liquidation_dir)
    app["derivs_wide"] = derivs.wide_stream(app["derivs"], liquidation_dir.with_name("liquidations-alts") if liquidation_dir else None)
    app["liquidation_dir"] = liquidation_dir
    from argus.live import shadow

    app["shadow"] = shadow.ShadowBook(shadow_dir, app["market_data"]) if shadow_dir else None    # a second paper ledger; it shares nothing with the broker
    from argus.live import futures

    app["futures"] = futures.FuturesLedger(futures_dir) if futures_dir else None    # four paper books on Bybit perpetuals (EXP-037); no order, no key
    from argus.live import tenx

    # the same engine on thirty contracts with three conditions, at 1x and 10x (EXP-055); no order, no key
    app["tenx"] = tenx.TenxLedger(futures_dir.parent / "tenx", app["market_data"]) if futures_dir else None
    app["tiers"] = tenx.TenxLedger(futures_dir.parent / "tiers", app["market_data"], cfg=tenx.TIERS) if futures_dir else None    # the same rule at 1, 3, 5, 10 and 20x (EXP-058)
    app["split"] = tenx.TenxLedger(futures_dir.parent / "split", app["market_data"], cfg=tenx.SPLIT) if futures_dir else None    # that rule entered in three parts, weighted by volatility (EXP-061)
    from argus.live import carry

    app["carry"] = carry.CarryLedger(carry_dir) if carry_dir else None    # a funding-carry paper book on Bybit perpetuals (EXP-040); no order, no key
    app["carry_ew"] = carry.CarryLedger(Path(carry_dir).with_name("carry-ew"), cfg=carry.EW_CONFIG) if carry_dir else None    # the same book reset to equal weight each week (EXP-043)
    app["carry_core"] = carry.CarryLedger(Path(carry_dir).with_name("carry-core"), cfg=carry.CORE_CONFIG) if carry_dir else None    # the equal-weight book without Innovation Zone contracts (EXP-047)
    from argus.live import hedge

    app["hedge"] = hedge.HedgeLedger(Path(carry_dir).with_name("hedge")) if carry_dir else None    # spot bought, perpetual sold, four leverage tiers (EXP-049); no order, no key
    from argus.live import perp

    app["perp"] = perp.PerpAccount(Path(carry_dir).with_name("perp")) if carry_dir else None    # orders typed on the screen for perpetuals, on paper; no order, no key
    if app["perp"]:
        app["perp"].halted = lambda: engine.risk.kill
        app["perp"].history = perp.load_history(Path("docs/research/liquidation_rates.json"))      # past liquidation rates by leverage, shown next to the estimate
    from argus.live import census

    app["census"] = census.Census(census_dir) if census_dir else None    # one file a day of every KRW market; no order, no key
    api.register(app, [
        ("GET", f"{api.PREFIX}/research/experiments", research_handler),
        ("GET", f"{api.PREFIX}/system/readiness", readiness_handler),
        ("GET", f"{api.PREFIX}/paper/trades", trades_handler),
        ("GET", f"{api.PREFIX}/paper/shadow", shadow.handler),
        ("GET", f"{api.PREFIX}/paper/futures", futures.handler),
        ("GET", f"{api.PREFIX}/paper/futures/tenfold", tenx.handler),
        ("GET", f"{api.PREFIX}/paper/futures/tiers", tenx.handler_tiers),
        ("GET", f"{api.PREFIX}/paper/futures/split", tenx.handler_split),
        ("GET", f"{api.PREFIX}/paper/carry", carry.handler),
        ("GET", f"{api.PREFIX}/paper/carry/equal", carry.handler_ew),
        ("GET", f"{api.PREFIX}/paper/carry/core", carry.handler_core),
        ("GET", f"{api.PREFIX}/paper/hedge", hedge.handler),
        ("GET", f"{api.PREFIX}/paper/perp", perp.handler),
        ("GET", f"{api.PREFIX}/paper/perp/quote", perp.handler_quote),
        ("GET", f"{api.PREFIX}/paper/perp/board", perp.handler_board),
        ("GET", f"{api.PREFIX}/accounts/upbit", account_handler),
        ("GET", f"{api.PREFIX}/accounts/bybit", bybit_handler),
    ])
    app.router.add_static("/static", STATIC)
    app.on_startup.append(_start)
    app.on_cleanup.append(_stop)
    return app


def serve(markets: list[str], data: Path, seed: float, fee: float, port: int, record: bool, reset: bool, auto: bool = True, broker=None,
          account=None, rule: str = "limit", bybit=None) -> None:
    ledger = Path(data) / "paper" / "ledger.jsonl"
    if reset and ledger.exists():
        ledger.rename(ledger.with_name(f"ledger.{datetime.now():%Y%m%d-%H%M%S}.jsonl"))
    if broker is None:
        broker = PaperBroker.restore(ledger) if ledger.exists() else PaperBroker(seed, fee, ledger)
    # Resting orders exist on paper only. A real-order session keeps the market-order rule it was approved for.
    passive = rule == "limit" and not getattr(broker, "is_live", False)
    paper = not getattr(broker, "is_live", False)
    engine = Engine(markets, broker, Path(data) / "raw" / "upbit" / "stream" if record else None,
                    strategy=ComboHold() if rule == "combo" and paper else TrendHold() if rule in ("trend", "combo") and paper
                    else PassiveRoundTrip() if passive else ObiScalp())
    engine.stream_dir = Path(data) / "raw" / "upbit" / "stream"
    engine.auto = auto
    engine.restore_risk(now_ms())
    if broker.fills:
        engine.log("INFO", "", f"원장 복구: 체결 {len(broker.fills)}건, 현금 {broker.cash:,.0f}원")
    print(f"ARGUS terminal ({'REAL ORDERS' if getattr(broker, 'is_live', False) else 'PAPER'}): http://127.0.0.1:{port}")
    web.run_app(make_app(engine, port, account, Path(data) / "raw" / "bybit" / "liquidations", bybit,
                         Path(data) / "external" / "upbit" / "logos", Path(data) / "paper" / "shadow" if paper else None,
                         Path(data) / "raw" / "upbit" / "census", Path(data) / "paper" / "futures" if paper else None,
                         Path(data) / "paper" / "carry" if paper else None),
                host="127.0.0.1", port=port, print=None)
