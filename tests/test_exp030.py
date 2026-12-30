"""EXP-030: universe, ranking and the tranche arithmetic, on made-up prices."""
import numpy as np

from argus.experiments import exp030

CFG = {**exp030.CONFIG, "first_day": "2024-01-01", "last_day": "2024-04-30"}


def _panel(n_sym=25, drift=None, n_days=121, funding=0.0, volume=5e6):
    """Every symbol opens where it closed the day before and moves by its own steady drift from open to close."""
    drift = np.linspace(-0.01, 0.01, n_sym) if drift is None else np.asarray(drift, dtype=float)
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    c = 100.0 * np.cumprod(np.tile(1 + drift, (n_days, 1)), axis=0)
    o = np.vstack([np.full(n_sym, 100.0), c[:-1]])
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n_sym)], "open": o, "close": c,
            "volume": np.full((n_days, n_sym), volume), "funding": np.full((n_days, n_sym), funding), "first": np.zeros(n_sym, dtype=int)}


def test_universe_keeps_perpetuals_and_drops_dated_contracts_stablecoins_and_indices():
    keep = [s for s in ("BTCUSDT", "1000PEPEUSDT", "BTCUSDT_250328", "USDCUSDT", "BTCDOMUSDT", "ETHBUSD", "ETHUSDC") if exp030.in_universe(s)]
    assert keep == ["BTCUSDT", "1000PEPEUSDT"]


def test_ranking_takes_the_top_and_bottom_fifth_of_the_eligible_and_needs_twenty():
    p = _panel()
    longs, shorts = exp030.form(p, 40, CFG)
    assert sorted(longs) == [20, 21, 22, 23, 24] and sorted(shorts) == [0, 1, 2, 3, 4]
    assert exp030.form(_panel(n_sym=19), 40, CFG) is None
    p["first"][24] = 20                                   # listed twenty days before: too young to rank
    p["volume"][30:41, 23] = 1e5                          # too thin
    p["close"][35, 22] = np.nan                           # a day without a bar inside the look-back
    p["funding"][41, 21] = np.nan                         # no funding file for the first held day
    assert sorted(exp030.eligible(p, 40, CFG)) == list(range(21))
    assert exp030.form(p, 20, CFG) is None or 24 not in exp030.eligible(p, 20, CFG)


def test_steady_winners_and_losers_pay_the_spread_between_the_fifths_less_costs():
    p = _panel()
    free, paid = exp030.simulate(p, CFG, cost=0.0), exp030.simulate(p, CFG)
    mid = slice(60, 100)                                  # seven tranches are running
    drift = np.linspace(-0.01, 0.01, 25)
    spread = 0.5 * drift[-5:].mean() - 0.5 * drift[:5].mean()
    assert abs(free["net"][mid].mean() - spread) < 0.0005 and (free["net"][mid] > 0).all()
    assert abs((free["net"][mid] - paid["net"][mid]).mean() - 2 * CFG["cost"] / CFG["hold"]) < 0.0001
    assert free["active"][mid].all() and (free["long"][mid] > 0).all() and (free["short"][mid] > 0).all()
    assert abs(free["bench"][mid].mean()) < 1e-9          # the equal-weight universe goes nowhere


def test_positive_funding_is_paid_by_the_long_leg_and_received_by_the_short_leg():
    flat = _panel(drift=np.linspace(-1e-9, 1e-9, 25), funding=0.001)
    r = exp030.simulate(flat, CFG, cost=0.0)
    assert abs(r["funding"][60:100]).max() < 1e-6         # equal notional both ways: it cancels
    flat["funding"][:, 20:] = 0.002                       # the longs pay more than the shorts receive
    assert exp030.simulate(flat, CFG, cost=0.0)["funding"][60:100].mean() < -0.0004


def test_the_trade_is_made_at_the_next_open_and_a_contract_that_stops_trading_is_settled_at_its_last_close():
    p = _panel(drift=np.linspace(-1e-9, 1e-9, 25))
    p["first"][24] = 20                                   # rankable from day 50 on: no earlier tranche holds it over the gap
    p["open"][51, 24] = p["close"][50, 24] * 2            # a gap between the signal's close and the entry's open
    p["close"][51:, 24] = p["open"][51, 24]
    p["open"][52:, 24] = p["open"][51, 24]
    r = exp030.simulate(p, CFG, cost=0.0)
    assert 24 in exp030.form(p, 50, CFG)[0]
    assert abs(r["net"][51]) < 1e-6                       # the tranche formed at day 50 buys at the open, after the gap
    gone = _panel()
    gone["close"][70:, 24] = np.nan
    gone["open"][70:, 24] = np.nan
    assert np.isfinite(exp030.simulate(gone, CFG, cost=0.0)["net"]).all()


def test_verdict_follows_the_registered_order_and_nothing_from_2026_is_configured():
    def seg(mean, p=0.01, days=600, mean2=None, sharpe=1.0, bench=0.5):
        return {"active_days": days, "net": {"mean": mean, "p": p, "sharpe": sharpe}, "net_2x_cost": {"mean": mean if mean2 is None else mean2}, "bench": {"sharpe": bench}}
    good = {"oos": seg(0.001), "first": seg(0.001), "second": seg(0.001)}
    assert exp030.verdict(good) == "모의투자 후보"
    assert exp030.verdict({**good, "oos": seg(0.001, days=400)}) == "데이터 부족"
    assert exp030.verdict({**good, "oos": seg(-0.001)}) == "기각"
    assert exp030.verdict({**good, "second": seg(-0.001)}) == "근거 부족"
    assert exp030.verdict({**good, "oos": seg(0.001, p=0.2)}) == "근거 부족"
    assert exp030.verdict({**good, "oos": seg(0.001, mean2=-0.0001)}) == "근거 부족"
    assert exp030.verdict({**good, "oos": seg(0.001, sharpe=0.4)}) == "근거 부족"
    assert exp030.CONFIG["last_day"] < "2026" and all(b < "2026" for s in exp030.CONFIG["segments"].values() for b in s)
