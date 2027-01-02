"""The real-order path, exercised only against a fake exchange. Nothing here touches the network."""
import base64
import hashlib
import hmac
import json

import pytest

from argus.exec import gate, upbit
from argus.exec.live import LiveBroker

ENV_OK = {gate.ACK_ENV: gate.ACK_TEXT, upbit.ENV_ACCESS: "a", upbit.ENV_SECRET: "s"}


def _cfg(**kw):
    return gate.LiveConfig(enabled=True, strategies=["S-X"], markets=["KRW-BTC"], **kw)


class FakeExchange:
    def __init__(self, state="done", trades=None, fail_post=False):
        self.calls, self.state, self.trades, self.fail_post = [], state, trades, fail_post

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, json.loads(body) if body else None))
        if method == "POST":
            if self.fail_post:
                return 400, {}, {"error": {"name": "insufficient_funds_bid", "message": "x"}}
            return 201, {}, {"uuid": "u-1", "state": "wait"}
        if "/v1/order?" in url:
            return 200, {}, {"uuid": "u-1", "state": self.state, "paid_fee": "4.5", "trades": self.trades or []}
        return 200, {}, []


def test_jwt_is_hs512_with_sha512_query_hash():
    tok = upbit.jwt_token("ak", "sk", "market=KRW-BTC&side=bid", nonce="n-1")
    head, body, sig = tok.split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)
    assert json.loads(base64.urlsafe_b64decode(pad(head))) == {"alg": "HS512", "typ": "JWT"}
    payload = json.loads(base64.urlsafe_b64decode(pad(body)))
    assert payload == {"access_key": "ak", "nonce": "n-1", "query_hash_alg": "SHA512",
                       "query_hash": hashlib.sha512(b"market=KRW-BTC&side=bid").hexdigest()}
    want = hmac.new(b"sk", f"{head}.{body}".encode(), hashlib.sha512).digest()
    assert base64.urlsafe_b64decode(pad(sig)) == want
    assert "query_hash" not in json.loads(base64.urlsafe_b64decode(pad(upbit.jwt_token("ak", "sk").split(".")[1])))


def test_ticks_number_format_and_hidden_keys():
    assert [upbit.krw_tick(p) for p in (65_000_000, 1_500_000, 700_000, 3000, 150, 55.5, 0.5)] == [1000, 1000, 500, 1, 1, 0.1, 0.001]
    assert upbit.fmt(0.00012345678) == "0.00012346" and upbit.fmt(9000.0) == "9000" and upbit.fmt(1e-8) == "0.00000001"
    api = upbit.UpbitPrivate("my-access", "my-secret")
    assert "my-" not in repr(api)


def test_place_needs_a_matching_unused_permit():
    ex = FakeExchange()
    api = upbit.UpbitPrivate("a", "s", ex)
    with pytest.raises(PermissionError):
        api.place(object(), "KRW-BTC", "bid", "price", price=9000.0)
    p = gate.Permit("KRW-BTC", "bid", "price", None, 9000.0)
    with pytest.raises(PermissionError):
        api.place(p, "KRW-BTC", "bid", "price", price=9001.0)  # not the order the permit was issued for
    api.place(p, "KRW-BTC", "bid", "price", price=9000.0, identifier="i-1")
    method, url, headers, body = ex.calls[-1]
    assert (method, url) == ("POST", "https://api.upbit.com/v1/orders")
    assert body == {"market": "KRW-BTC", "side": "bid", "ord_type": "price", "price": "9000", "identifier": "i-1"}
    assert headers["Authorization"].startswith("Bearer ")
    with pytest.raises(PermissionError):
        api.place(p, "KRW-BTC", "bid", "price", price=9000.0)  # a permit works once
    assert sum(c[0] == "POST" for c in ex.calls) == 1


def test_gate_is_closed_by_default_and_each_condition_matters(tmp_path, monkeypatch):
    assert gate.APPROVED == {}  # no strategy is approved in the shipped code
    g = gate.Gate(_cfg(), "S-X", tmp_path, ENV_OK)
    permit, why = g.permit("KRW-BTC", "bid", "price", None, 9000.0, 9000.0, 0.0, closing=False)
    assert permit is None and "전략 승인" in why
    monkeypatch.setitem(gate.APPROVED, "S-X", True)
    assert g.permit("KRW-BTC", "bid", "price", None, 9000.0, 9000.0, 0.0, closing=False)[0] is not None
    for broken, word in ((gate.LiveConfig(), "enabled"), (_cfg(), None)):
        env = ENV_OK if word else {}
        permit, why = gate.Gate(broken, "S-X", tmp_path, env).permit("KRW-BTC", "bid", "price", None, 9000.0, 9000.0, 0.0, closing=False)
        assert permit is None and (word or "확인 문구") in why
    limits = gate.Gate(_cfg(max_order_krw=10_000, max_position_krw=15_000, max_orders_per_hour=2), "S-X", tmp_path / "own-history", ENV_OK)
    ask = lambda krw, held=0.0, market="KRW-BTC": limits.permit(market, "bid", "price", None, krw, krw, held, closing=False, now=1000.0)
    assert "최소" in ask(4000)[1] and "한도" in ask(10_001)[1] and "보유 한도" in ask(9000, held=7000)[1] and "없는 종목" in ask(9000, market="KRW-ETH")[1]
    assert ask(9000)[0] and ask(9000)[0] and "시간당" in ask(9000)[1]
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "KILL").write_text("stop")
    assert g.permit("KRW-BTC", "bid", "price", None, 9000.0, 9000.0, 0.0, closing=False)[0] is None
    assert g.permit("KRW-BTC", "ask", "market", 0.1, None, 0.0, 9000.0, closing=True)[0] is not None  # closing is never trapped


def test_live_broker_round_trip_halts_on_unknown_outcome(tmp_path, monkeypatch):
    monkeypatch.setitem(gate.APPROVED, "S-X", True)
    ledger = tmp_path / "ledger.jsonl"
    ex = FakeExchange(trades=[{"volume": "0.0001", "funds": "6000"}, {"volume": "0.00005", "funds": "2990"}])
    g = gate.Gate(_cfg(), "S-X", tmp_path, ENV_OK)
    b = LiveBroker(upbit.UpbitPrivate("a", "s", ex), g, 100_000, 0.0005, ledger, sleep=lambda s: None)
    f = b.buy("KRW-BTC", 9000, [], 1)
    assert f["qty"] == pytest.approx(0.00015) and f["value"] == 8990 and f["fee"] == 4.5
    assert ex.calls[0][3]["price"] == "8995"  # 9000 / 1.0005, whole KRW
    assert b.cash == pytest.approx(100_000 - 8994.5) and LiveBroker.unresolved(ledger) == []
    ex.trades = [{"volume": "0.00015", "funds": "8000"}]
    s = b.sell("KRW-BTC", [], 2)
    assert s["trade"]["pnl"] < 0 and "KRW-BTC" not in b.pos and g.day_loss_krw == pytest.approx(-s["trade"]["pnl"])
    assert ex.calls[-2][3] == {"market": "KRW-BTC", "side": "ask", "ord_type": "market", "volume": "0.00015", "identifier": ex.calls[-2][3]["identifier"]}
    ex.state = "wait"  # the exchange never reports the order finished
    assert b.buy("KRW-BTC", 9000, [], 3) is None and g.halted and len(LiveBroker.unresolved(ledger)) == 1
    posts = sum(c[0] == "POST" for c in ex.calls)
    assert b.buy("KRW-BTC", 9000, [], 4) is None and sum(c[0] == "POST" for c in ex.calls) == posts  # halted: nothing more is sent
    restored = LiveBroker.restore_live(upbit.UpbitPrivate("a", "s", ex), g, ledger)
    assert restored.cash == pytest.approx(b.cash) and len(restored.closed) == 1


def test_live_broker_rejected_order_sends_nothing_more(tmp_path, monkeypatch):
    monkeypatch.setitem(gate.APPROVED, "S-X", True)
    ex = FakeExchange(fail_post=True)
    g = gate.Gate(_cfg(), "S-X", tmp_path, ENV_OK)
    b = LiveBroker(upbit.UpbitPrivate("a", "s", ex), g, 100_000, 0.0005, tmp_path / "l.jsonl", sleep=lambda s: None)
    assert b.buy("KRW-BTC", 9000, [], 1) is None and b.cash == 100_000 and "확인 실패" in g.halted


def test_real_mode_refuses_to_start_and_readiness_reports_it(tmp_path, monkeypatch, capsys):
    from argus import cli, readiness

    monkeypatch.chdir(tmp_path)
    for k in (gate.ACK_ENV, upbit.ENV_ACCESS, upbit.ENV_SECRET):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(upbit.UpbitPrivate, "from_env", lambda *a, **k: pytest.fail("must not build a client"))
    assert cli.main(["live", "--real", "--strategy", "S-004"]) == 2
    assert "전략 승인" in capsys.readouterr().out
    items = readiness.checks(tmp_path, env={}, measure_clock=False)
    assert any(c["blocking"] and not c["ok"] and c["name"] == "실거래 승인 전략" for c in items)
    assert "실거래 시작 가능: 아니오" in readiness.render(items)


def test_real_mode_will_not_run_a_different_strategy_than_the_approved_one(tmp_path, monkeypatch, capsys):
    from argus import cli

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "live.toml").write_text('enabled = true\nstrategies = ["S-004"]\nmarkets = ["KRW-BTC"]\n', encoding="utf-8")
    monkeypatch.setitem(gate.APPROVED, "S-004", True)
    for k, v in ENV_OK.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(upbit.UpbitPrivate, "from_env", lambda *a, **k: pytest.fail("must not build a client"))
    assert cli.main(["live", "--real", "--strategy", "S-004"]) == 2
    assert "실행 코드가 없습니다" in capsys.readouterr().out


def test_keycheck_reads_fee_and_balance_and_explains_a_refused_key(monkeypatch, capsys):
    from argus.exec import check

    sent = []

    def good(method, url, headers, body):
        sent.append(method)
        if url.endswith("/v1/accounts"):
            return 200, {}, [{"currency": "KRW", "balance": "50000.5", "locked": "0"}, {"currency": "BTC", "balance": "0.001", "locked": "0"}]
        return 200, {}, {"bid_fee": "0.0005", "ask_fee": "0.0005", "maker_bid_fee": "0.0005", "maker_ask_fee": "0.0005",
                         "market": {"bid": {"min_total": "5000"}, "ask": {"min_total": "5000"}}}

    ok, lines = check.run(upbit.UpbitPrivate("access-abc", "secret-xyz", good), "KRW-BTC")
    text = "\n".join(lines)
    assert ok and "50,000원" in text and "0.050%" in text and "5,000원" in text and "BTC" in text
    assert set(sent) == {"GET"}                      # the check never posts
    assert "access-abc" not in text and "secret-xyz" not in text

    def refused(method, url, headers, body):
        return 401, {}, {"error": {"name": "no_authorization_ip", "message": "This is not a verified IP."}}

    ok, lines = check.run(upbit.UpbitPrivate("a", "s", refused), "KRW-BTC")
    assert not ok and "허용 목록" in "\n".join(lines)

    monkeypatch.delenv(upbit.ENV_ACCESS, raising=False)
    monkeypatch.delenv(upbit.ENV_SECRET, raising=False)
    from argus import cli
    assert cli.main(["keycheck"]) == 2 and "환경 변수에 없습니다" in capsys.readouterr().out


def test_smoke_sends_one_buy_and_one_sell_and_keeps_every_other_lock(tmp_path, monkeypatch, capsys):
    from argus import cli

    posts = []

    def ex(method, url, headers, body):
        if method == "POST":
            posts.append(json.loads(body))
            return 201, {}, {"uuid": "u-1", "state": "wait"}
        if url.endswith("/v1/accounts"):
            return 200, {}, [{"currency": "KRW", "balance": "20000", "locked": "0"}]
        if "/v1/orders/chance" in url:
            return 200, {}, {"bid_fee": "0.0005", "ask_fee": "0.0005", "market": {}}
        side_buy = len(posts) == 1
        return 200, {}, {"uuid": "u-1", "state": "done", "paid_fee": "3", "trades": [{"volume": "0.0001", "funds": "5997" if side_buy else "5990"}]}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(upbit, "_http", ex)
    monkeypatch.setattr(upbit.UpbitPrivate.from_env.__func__, "__defaults__", (ex,))
    monkeypatch.setattr("time.sleep", lambda s: None)
    for k in (upbit.ENV_ACCESS, upbit.ENV_SECRET, gate.ACK_ENV):
        monkeypatch.delenv(k, raising=False)
    args = ["--data", str(tmp_path / "data"), "smoke"]

    assert cli.main(args) == 2 and not posts                      # no keys
    monkeypatch.setenv(upbit.ENV_ACCESS, "a"); monkeypatch.setenv(upbit.ENV_SECRET, "s")
    assert cli.main(args) == 2 and not posts                      # keys but no acknowledgement text
    monkeypatch.setenv(gate.ACK_ENV, gate.ACK_TEXT)
    assert cli.main(args + ["--krw", "50000"]) == 2 and not posts  # above the cap
    (tmp_path / "data").mkdir(exist_ok=True); (tmp_path / "data" / "KILL").write_text("x")
    assert cli.main(args) == 2 and not posts                      # kill file
    (tmp_path / "data" / "KILL").unlink()

    capsys.readouterr()
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert [(p["side"], p["ord_type"]) for p in posts] == [("bid", "price"), ("ask", "market")]
    assert posts[0]["price"] == "5997" and posts[1]["volume"] == "0.0001" and "왕복 완료" in out and "시험 비용 13원" in out
    assert gate.SMOKE not in gate.APPROVED                        # the test never approves a strategy
    assert cli.main(["live", "--real", "--strategy", gate.SMOKE]) == 2 and len(posts) == 2


def test_account_snapshot_values_coins_and_never_needs_order_access():
    from argus.live.account import AccountWatch, snapshot

    rows = [{"currency": "KRW", "balance": "1000.5", "locked": "0"},
            {"currency": "XRP", "balance": "10", "locked": "5", "avg_buy_price": "800"},
            {"currency": "VTHO", "balance": "100", "locked": "0", "avg_buy_price": "0"},
            {"currency": "OLD", "balance": "3", "locked": "0", "avg_buy_price": "10"},     # no KRW market any more
            {"currency": "DUST", "balance": "0", "locked": "0", "avg_buy_price": "5"}]
    s = snapshot(rows, {"KRW-XRP": 1000.0, "KRW-VTHO": 2.0}, 123)
    assert s["krw"] == 1000.5 and s["coin_value"] == 15 * 1000 + 200 and s["total"] == 1000.5 + 15200
    assert [c["currency"] for c in s["coins"]] == ["XRP", "VTHO", "OLD"]              # largest value first; zero balance dropped
    xrp, vtho, old = s["coins"]
    assert xrp["ret"] == pytest.approx(0.25) and vtho["ret"] is None                  # no average price: no return shown
    assert old["value"] is None and s["unpriced"] == ["OLD"]                          # unpriced coin is not counted as zero silently

    asked = []
    w = AccountWatch(lambda: rows, prices=lambda ms: asked.append(ms) or {"KRW-XRP": 1000.0, "KRW-VTHO": 2.0},
                     listed=lambda: {"KRW-XRP", "KRW-VTHO"})
    assert w.refresh()["total"] == 1000.5 + 15200 and asked == [["KRW-XRP", "KRW-VTHO"]]   # the unlisted market is not requested

    def boom():
        raise RuntimeError("401 no_authorization_ip")
    w._list = boom
    after = w.refresh()
    assert after["total"] == 1000.5 + 15200 and "no_authorization_ip" in after["error"]   # old numbers stay, the failure is shown


def test_account_endpoint_reports_not_linked_without_keys():
    import asyncio

    from aiohttp.test_utils import make_mocked_request

    from argus.live import engine

    class App(dict):
        pass

    async def call(account):
        req = make_mocked_request("GET", "/api/v1/accounts/upbit", app=App(account=account))
        return json.loads((await engine.account_handler(req)).body)

    assert asyncio.run(call(None)) == {"linked": False}

    class W:
        state = {"linked": True, "ts": 1, "krw": 5.0}
    assert asyncio.run(call(W()))["krw"] == 5.0


def test_terminal_refuses_requests_addressed_to_another_host_name():
    import asyncio

    from aiohttp import web
    from aiohttp.test_utils import make_mocked_request

    from argus.live import engine

    class App(dict):
        pass

    app = App(allowed_origins={"http://127.0.0.1:8787", "http://localhost:8787"})

    async def ok(_):
        return web.Response(text="ok")

    async def call(host, path="/api/v1/accounts/upbit"):
        req = make_mocked_request("GET", path, headers={"Host": host}, app=app)
        return await engine.require_local_host(req, ok)

    assert asyncio.run(call("127.0.0.1:8787")).text == "ok"
    assert "Cache-Control" not in asyncio.run(call("127.0.0.1:8787")).headers
    assert asyncio.run(call("127.0.0.1:8787", "/static/shell.js")).headers["Cache-Control"] == "no-cache"
    assert asyncio.run(call("LOCALHOST:8787")).text == "ok"
    for bad in ("evil.example:8787", "127.0.0.1:9999", "127.0.0.1"):
        with pytest.raises(web.HTTPForbidden):
            asyncio.run(call(bad))


def test_live_fill_records_exchange_delay_and_slippage_against_the_quote(tmp_path, monkeypatch):
    monkeypatch.setitem(gate.APPROVED, "S-X", True)
    ledger = tmp_path / "ledger.jsonl"
    ex = FakeExchange(trades=[{"volume": "0.00015", "funds": "8990"}])              # average price 59,933,333
    b = LiveBroker(upbit.UpbitPrivate("a", "s", ex), gate.Gate(_cfg(), "S-X", tmp_path, ENV_OK), 100_000, 0.0005, ledger, sleep=lambda s: None)
    f = b.buy("KRW-BTC", 9000, [[59_900_000.0, 1.0]], 1)
    assert f["expected_px"] == 59_900_000.0 and f["slip_bp"] == pytest.approx(5.56, abs=0.01)   # paid more than quoted: positive
    assert 0 <= f["ack_ms"] <= f["done_ms"]
    ex.trades = [{"volume": "0.00015", "funds": "8985"}]                            # average price 59,900,000
    s = b.sell("KRW-BTC", [[59_930_000.0, 1.0]], 2)
    assert s["slip_bp"] == pytest.approx(5.01, abs=0.01)                             # sold for less than quoted: positive
    rows = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()]
    assert all("slip_bp" in r and "done_ms" in r for r in rows if r["type"] == "fill")
    assert LiveBroker.restore_live(upbit.UpbitPrivate("a", "s", ex), gate.Gate(_cfg(), "S-X", tmp_path, ENV_OK), ledger).cash == pytest.approx(b.cash)
    assert "slip_bp" not in b.buy("KRW-BTC", 9000, [], 3)                             # no quote given: no slippage claimed


def test_readiness_counts_a_connection_test_only_when_both_sides_filled(tmp_path):
    import json

    from argus import readiness

    live = tmp_path / "data" / "live"
    live.mkdir(parents=True)
    row = lambda side, qty=1.0: json.dumps({"type": "fill", "side": side, "qty": qty})
    (live / "smoke-a.jsonl").write_text(row("buy") + "\n" + row("sell") + "\n", encoding="utf-8")
    (live / "smoke-b.jsonl").write_text(row("buy") + "\nnot json\n" + row("sell", 0) + "\n", encoding="utf-8")     # the sell never filled
    assert readiness.smoke_round_trips(live) == 1
    item = lambda root: next(c for c in readiness.checks(root, env={}, measure_clock=False) if c["name"] == "실제 거래소 주문 시험")
    assert item(tmp_path)["ok"] and "지정가와 취소는" in item(tmp_path)["detail"]
    assert not item(tmp_path / "empty")["ok"]


def test_gate_limits_survive_a_restart_and_reset_only_on_a_new_kst_day(tmp_path, monkeypatch):
    monkeypatch.setitem(gate.APPROVED, "S-X", True)
    cfg = _cfg(max_daily_loss_krw=5000, max_orders_per_hour=2)
    ask = lambda g, now: g.permit("KRW-BTC", "bid", "price", None, 9000.0, 9000.0, 0.0, closing=False, now=now)
    day1 = 1_800_000_000.0                                   # 2027-01-15 08:00 UTC = 17:00 KST
    g = gate.Gate(cfg, "S-X", tmp_path, ENV_OK)
    assert ask(g, day1)[0] is not None
    g.add_loss(6000, now=day1)
    assert "일 손실 한도" in ask(g, day1 + 60)[1]
    again = gate.Gate(cfg, "S-X", tmp_path, ENV_OK)          # the session is stopped and started again
    assert again.day_loss_krw == 6000 and "일 손실 한도" in ask(again, day1 + 120)[1]
    assert ask(again, day1 + 8 * 3600)[0] is not None        # 01:00 KST the next day: a new day's allowance
    assert again.day_loss_krw == 0
    hourly = gate.Gate(cfg, "S-X", tmp_path, ENV_OK)
    assert ask(hourly, day1 + 8 * 3600 + 10)[0] is not None and "시간당" in ask(hourly, day1 + 8 * 3600 + 20)[1]   # the first order of the hour was remembered
    (tmp_path / "data" / "live" / "gate-state.json").write_text("{broken", encoding="utf-8")
    bad = gate.Gate(cfg, "S-X", tmp_path, ENV_OK)
    assert "읽을 수 없음" in ask(bad, day1)[1]                 # an unreadable file halts new entries instead of resetting the limits
    assert bad.permit("KRW-BTC", "ask", "market", 0.1, None, 0.0, 9000.0, closing=True)[0] is not None


def test_readiness_says_what_clears_an_open_item_and_takes_a_known_clock_offset(tmp_path):
    from argus import readiness

    items = {c["name"]: c for c in readiness.checks(tmp_path, env={}, measure_clock=False)}
    assert items["실거래 승인 전략"]["next"].startswith("사용자 결정") and items["실거래 승인 전략"]["blocking"]
    assert items["시계 오차 측정"]["ok"] is False and items["시계 오차 측정"]["blocking"] is False
    assert all(c["next"] == "" for c in items.values() if c["ok"]) and all(c["next"] for c in items.values() if not c["ok"])
    known = {c["name"]: c for c in readiness.checks(tmp_path, env={}, measure_clock=False, clock_offset_ms=595.0)}
    assert known["시계 오차 측정"]["ok"] and "-595 ms" in known["시계 오차 측정"]["detail"]
