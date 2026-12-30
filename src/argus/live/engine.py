"""Live paper-trading engine and local terminal server.

Upbit public WebSocket -> market state -> strategy -> risk gate -> paper broker,
pushed to the browser terminal over a local WebSocket. Market data is also
recorded to disk. The server has no order endpoint. With --account it also shows the real
balance read-only; the broker is the paper one unless the gated real broker is passed in.
"""
from __future__ import annotations

import asyncio
import json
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
from argus.live.strategy import ObiScalp, Risk

UPBIT_WS = "wss://api.upbit.com/websocket/v1"
STATIC = Path(__file__).parent / "static"
UTC = timezone.utc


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

    def add_trade(self, ts: int, price: float, vol: float, is_buy: bool, seq) -> bool:
        if seq in self._seen:  # the snapshot on (re)connect repeats the last trade
            return False
        self._seen.append(seq)
        t = {"ts": ts, "p": price, "v": vol, "b": is_buy}
        self.trades.append(t)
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
    def __init__(self, markets: list[str], broker: PaperBroker, data_root: Path | None, depth: int = 15):
        self.markets = {m: Market(m) for m in markets}
        self.broker = broker
        self.strategy = ObiScalp()
        self.risk = Risk()
        self.auto = True
        self.listing_age = None      # market -> (looked up, days since a recent listing); set when the market overview is attached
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
        if pos:
            out, why = self.strategy.exit(m.code, m.asks, m.bids, t, pos)
            if out:
                self._sell(m, t, why)
            return
        if not self.auto:
            return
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

    def _sell(self, m: Market, t: int, why: str) -> None:
        fill = self.broker.sell(m.code, m.bids, t, why)
        if fill is None:
            return
        self.strategy.note_exit(m.code, t)
        tr = fill["trade"]
        self.log("EXIT", m.code, why, px=fill["avg_px"], qty=fill["qty"], value=fill["value"], fee=fill["fee"],
                 pnl=tr["pnl"], ret=tr["ret"], trade=tr)

    def flatten(self) -> None:
        for code in list(self.broker.pos):
            m = self.markets[code]
            if m.bids:
                self._sell(m, m.book_ts, "수동 전량 청산")

    # ---- upbit feed task ----

    async def feed(self) -> None:
        codes = list(self.markets)
        sub = [{"ticket": uuid.uuid4().hex}, {"type": "ticker", "codes": codes}, {"type": "trade", "codes": codes},
               {"type": "orderbook", "codes": [f"{c}.{self.depth}" for c in codes]}, {"format": "DEFAULT"}]
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(UPBIT_WS, ping_interval=30, ping_timeout=20) as ws:
                    await ws.send(json.dumps(sub))
                    self.connected, backoff = True, 1.0
                    self.log("INFO", "", "거래소 시세 연결됨")
                    async for raw in ws:
                        self.on_message(json.loads(raw), now_ms())
            except asyncio.CancelledError:
                raise
            except (OSError, websockets.WebSocketException) as e:
                self.log("WARN", "", f"거래소 연결 끊김, {backoff:.0f}초 뒤 재연결 ({type(e).__name__})")
            self.connected = False
            self.reconnects += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    async def seed_candles(self) -> None:
        for m in self.markets.values():
            try:
                raw = await asyncio.to_thread(upbit.fetch_minute_candles, m.code, 1, datetime.now(UTC), 200)
            except Exception as e:  # history is a convenience; live bars still build without it
                self.log("WARN", m.code, f"과거 1분 봉을 받지 못함 ({type(e).__name__})")
                continue
            hist = [{"time": int(r["ts"].timestamp()), "open": r["open"], "high": r["high"], "low": r["low"],
                     "close": r["close"], "volume": r["volume"]} for r in upbit.normalize(raw)]
            hist.sort(key=lambda c: c["time"])
            live = {c["time"]: c for c in m.candles}
            m.candles = [c for c in hist if c["time"] not in live] + m.candles
            m.candles.sort(key=lambda c: c["time"])

    # ---- browser side ----

    def status(self) -> dict:
        t = now_ms()
        lag = sorted(self.lag_ms)
        stale = [m.code for m in self.markets.values() if m.book_recv and t - m.book_recv > self.risk.limits.stale_ms]
        return {
            "connected": self.connected, "reconnects": self.reconnects, "stale": stale,
            "msgs_per_s": sum(1 for x in self.msg_times if x > t - 1000),
            "lag_ms": lag[len(lag) // 2] if lag else None,
            "uptime_s": (t - self.started) // 1000, "auto": self.auto, "now": t,
            "recording": self._writer is not None, "live": bool(getattr(self.broker, "is_live", False)),
            "clock_offset_ms": round(clock.offset_ms) if clock.measured_at else None,
        }

    def _roll_day(self, day, equity: float) -> None:
        """Start a new risk day. Profit already realised today is taken back out, so that a
        restart in the middle of a losing day does not hand the strategy a fresh loss allowance."""
        if self.risk._day == day:
            return
        today = sum(t["pnl"] for t in self.broker.closed if datetime.fromtimestamp(t["exit_ts"] / 1000, UTC).date() == day)
        self.risk.roll_day(day, equity - today)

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
        return acct

    def init_payload(self) -> dict:
        return {
            "t": "init",
            "markets": list(self.markets),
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
                if isinstance(cmd, dict):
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
    if app.get("account"):
        app["tasks"].append(asyncio.create_task(app["account"].keep_refreshing()))
    if app.get("market_data"):
        app["tasks"].append(asyncio.create_task(app["market_data"].keep_polling()))
        app["tasks"].append(asyncio.create_task(app["market_data"].keep_checking_listings()))
    if app.get("derivs"):
        app["tasks"].append(asyncio.create_task(app["derivs"].keep_streaming()))


async def _stop(app: web.Application) -> None:
    for t in app["tasks"]:
        t.cancel()
    e: Engine = app["engine"]
    if e._writer:
        e._writer.close()


async def research_handler(request: web.Request) -> web.Response:
    from argus.live import research

    return web.json_response(research.summary(Path("docs/experiments")), dumps=lambda o: json.dumps(o, ensure_ascii=False))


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


def make_app(engine: Engine, port: int, account=None, liquidation_dir: Path | None = None) -> web.Application:
    app = web.Application(middlewares=[require_local_host])
    app["engine"] = engine
    app["account"] = account
    app["allowed_origins"] = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/api/research", research_handler)
    app.router.add_get("/api/readiness", readiness_handler)
    app.router.add_get("/api/trades", trades_handler)
    app.router.add_get("/api/account", account_handler)
    from argus.live import market_api

    app["market_data"] = market_api.MarketData()
    app["market_data"].priority = list(engine.markets)
    engine.listing_age = app["market_data"].listing_age
    from argus.analysis import api as analysis_api

    from argus.live import derivs

    app["derivs"] = derivs.Derivs(record_dir=liquidation_dir)
    for method, path, handler in market_api.routes() + market_api.analysis_routes() + analysis_api.routes() + derivs.routes() + depth_api.routes():
        app.router.add_route(method, path, handler)
    app.router.add_static("/static", STATIC)
    app.on_startup.append(_start)
    app.on_cleanup.append(_stop)
    return app


def serve(markets: list[str], data: Path, seed: float, fee: float, port: int, record: bool, reset: bool, auto: bool = True, broker=None,
          account=None) -> None:
    ledger = Path(data) / "paper" / "ledger.jsonl"
    if reset and ledger.exists():
        ledger.rename(ledger.with_name(f"ledger.{datetime.now():%Y%m%d-%H%M%S}.jsonl"))
    if broker is None:
        broker = PaperBroker.restore(ledger) if ledger.exists() else PaperBroker(seed, fee, ledger)
    engine = Engine(markets, broker, Path(data) / "raw" / "upbit" / "stream" if record else None)
    engine.auto = auto
    engine.restore_risk(now_ms())
    if broker.fills:
        engine.log("INFO", "", f"원장 복구: 체결 {len(broker.fills)}건, 현금 {broker.cash:,.0f}원")
    print(f"ARGUS terminal ({'REAL ORDERS' if getattr(broker, 'is_live', False) else 'PAPER'}): http://127.0.0.1:{port}")
    web.run_app(make_app(engine, port, account, Path(data) / "raw" / "bybit" / "liquidations"), host="127.0.0.1", port=port, print=None)
