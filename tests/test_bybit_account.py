import hashlib
import hmac

import pytest

from argus.live.bybit_account import BASE, BybitError, BybitReadOnly, BybitWatch, sign, summary

KEY, SECRET = "test-key", "test-secret"

SAMPLE = {
    "retCode": 0, "retMsg": "OK", "time": 1700000000500,
    "result": {"list": [{
        "accountType": "UNIFIED", "totalEquity": "1530.25", "totalWalletBalance": "1500.00",
        "totalMarginBalance": "1530.25", "totalAvailableBalance": "1200.50", "totalPerpUPL": "30.25",
        "totalInitialMargin": "300.00", "totalMaintenanceMargin": "", "accountIMRate": "0.196", "accountMMRate": "",
        "coin": [
            {"coin": "BTC", "equity": "0.0101", "usdValue": "606.00", "walletBalance": "0.01", "locked": "0",
             "unrealisedPnl": "0.0001", "cumRealisedPnl": "0", "borrowAmount": "0", "totalOrderIM": "", "totalPositionIM": ""},
            {"coin": "USDT", "equity": "924.25", "usdValue": "924.25", "walletBalance": "894.00", "locked": "10",
             "unrealisedPnl": "30.25", "cumRealisedPnl": "-4.5", "borrowAmount": "0"},
            {"coin": "ETH", "equity": "0", "usdValue": "0", "walletBalance": "0", "locked": "", "unrealisedPnl": ""},
        ]}]},
}


def test_sign_matches_an_independent_hmac():
    ts = 1700000000000
    want = hmac.new(b"test-secret", b"1700000000000" + b"test-key" + b"5000" + b"accountType=UNIFIED", hashlib.sha256).hexdigest()
    got = sign(SECRET, ts, KEY, "5000", "accountType=UNIFIED")
    assert got == want and len(got) == 64 and got == got.lower()
    assert sign(SECRET, ts + 1, KEY, "5000", "accountType=UNIFIED") != want


def test_client_sends_one_signed_get_to_the_balance_endpoint():
    sent = []
    api = BybitReadOnly(KEY, SECRET, transport=lambda url, headers: sent.append((url, headers)) or (200, SAMPLE),
                        clock=lambda: 1700000000.0)
    assert api.wallet_balance() is SAMPLE
    (url, h), = sent
    assert url == BASE + "/v5/account/wallet-balance?accountType=UNIFIED"
    assert h["X-BAPI-API-KEY"] == KEY and h["X-BAPI-TIMESTAMP"] == "1700000000000" and h["X-BAPI-RECV-WINDOW"] == "5000"
    assert h["X-BAPI-SIGN"] == hmac.new(SECRET.encode(), b"1700000000000test-key5000accountType=UNIFIED", hashlib.sha256).hexdigest()
    assert SECRET not in url and SECRET not in "".join(h.values())


def test_client_has_no_call_but_the_balance():
    public = {n for n in dir(BybitReadOnly) if not n.startswith("_")}
    assert public == {"from_env", "wallet_balance"}


def test_errors_and_repr_never_show_the_keys():
    echo = {"retCode": 10004, "retMsg": f"error sign! origin_string[1700000000000{KEY}5000accountType=UNIFIED] {SECRET}", "result": {}}
    api = BybitReadOnly(KEY, SECRET, transport=lambda url, headers: (200, echo))
    with pytest.raises(BybitError) as e:
        api.wallet_balance()
    assert e.value.code == 10004 and "error sign" in str(e.value)
    assert KEY not in str(e.value) and SECRET not in str(e.value)
    assert KEY not in repr(api) and SECRET not in repr(api)
    with pytest.raises(BybitError) as e:
        BybitReadOnly(KEY, SECRET, transport=lambda url, headers: (403, {})).wallet_balance()
    assert e.value.status == 403
    with pytest.raises(BybitError):
        BybitReadOnly(KEY, SECRET, transport=lambda url, headers: (200, [])).wallet_balance()


def test_from_env_needs_both_keys(monkeypatch):
    monkeypatch.delenv("ARGUS_BYBIT_KEY", raising=False)
    monkeypatch.delenv("ARGUS_BYBIT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="ARGUS_BYBIT_KEY"):
        BybitReadOnly.from_env()
    monkeypatch.setenv("ARGUS_BYBIT_KEY", KEY)
    with pytest.raises(RuntimeError):
        BybitReadOnly.from_env()
    monkeypatch.setenv("ARGUS_BYBIT_SECRET", SECRET)
    assert repr(BybitReadOnly.from_env(transport=lambda url, headers: (200, SAMPLE))) == "BybitReadOnly(keys hidden)"


def test_summary_keeps_totals_and_coins_that_hold_something():
    s = summary(SAMPLE, 123)
    assert s["linked"] and s["ts"] == 123 and s["error"] is None
    assert s["total_equity"] == 1530.25 and s["wallet_balance"] == 1500.0 and s["available"] == 1200.5 and s["perp_upl"] == 30.25
    assert [c["coin"] for c in s["coins"]] == ["USDT", "BTC"]            # largest USD value first, the empty ETH row dropped
    usdt, btc = s["coins"]
    assert usdt == {"coin": "USDT", "qty": 894.0, "equity": 924.25, "usd_value": 924.25, "locked": 10.0, "upl": 30.25}
    assert btc["qty"] == 0.01 and btc["usd_value"] == 606.0


def test_summary_of_an_answer_without_an_account_fails():
    with pytest.raises(ValueError):
        summary({"retCode": 0, "result": {"list": []}}, 1)
    assert summary({"result": {"list": [{"totalEquity": "", "coin": []}]}}, 1)["total_equity"] == 0.0


def test_watch_keeps_the_last_numbers_when_a_refresh_fails():
    answers = [SAMPLE, RuntimeError("boom")]

    def balance():
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    w = BybitWatch(balance)
    assert w.state["ts"] is None and w.state["error"]
    assert w.refresh()["total_equity"] == 1530.25 and w.state["error"] is None
    s = w.refresh()
    assert s["total_equity"] == 1530.25 and s["error"] == "RuntimeError: boom"


def test_terminal_serves_the_bybit_balance_and_says_not_linked_without_keys():
    """The page asks /api/v1/accounts/bybit: a linked account answers with the watch's state, an unlinked one says so."""
    import asyncio
    import json
    from types import SimpleNamespace

    from argus.live.engine import bybit_handler

    class Watch:
        state = {"linked": True, "ts": 1, "total_equity": 12.5, "coins": [], "error": None}

    def ask(bybit):
        return json.loads(asyncio.run(bybit_handler(SimpleNamespace(app={"bybit": bybit}))).text)

    assert ask(None) == {"linked": False}
    assert ask(Watch())["total_equity"] == 12.5
