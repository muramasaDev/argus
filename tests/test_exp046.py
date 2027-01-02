"""EXP-046: spot against perpetual. The top tenth by funding, a price that cancels, squeeze days counted, and no file from 2026."""
import io
import zipfile

import numpy as np
import pytest

from argus.data import binance
from argus.experiments import exp030, exp041, exp045, exp046

CFG = {**exp046.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30,
       "segments": {"oos": ["2024-01-01", "2024-07-18"], "first": ["2024-01-01", "2024-04-09"], "second": ["2024-04-10", "2024-07-18"]}}
MON = 35      # 2024-02-05, the first Monday whose Sunday is thirty days after the first bar
N = 60
RATES = 0.0001 * (np.arange(N) - 20)      # the perpetual of pair j pays (j - 20) hundredths of a percent a day


def _side(rates, seed=None, n_days=200):
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    n = len(rates)
    c = np.full((n_days, n), 100.0) if seed is None else 100.0 * np.cumprod(1 + np.random.default_rng(seed).normal(0, 0.05, (n_days, n)), axis=0)
    f = np.tile(np.asarray(rates, dtype=float), (n_days, 1))
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n)], "open": np.vstack([c[:1], c[:-1]]), "close": c,
            "volume": np.full((n_days, n), 5e6), "funding": f, "funding_midnight": f / 3, "first": np.zeros(n, dtype=int)}


def _book(seed=None):
    return exp045.stack(_side(np.zeros(N), seed), _side(RATES, seed))      # spot first, perpetual second, one price path


def test_the_config_is_the_rule_of_the_last_test_with_another_ranking():
    drop = ("id", "former", "trials", "squeeze")
    assert {k: v for k, v in exp046.CONFIG.items() if k not in drop} == {k: v for k, v in exp045.CONFIG.items() if k not in drop}
    assert exp046.CONFIG["former"] == "top_funding" and exp046.CONFIG["trials"] == 45 and exp046.CONFIG["squeeze"] == 0.5


def test_the_tenth_with_the_highest_funding_is_long_spot_and_short_the_perpetual():
    el, longs, shorts = exp046.top_funding(_book(), MON - 1, CFG)
    assert len(el) == N and sorted(longs) == list(range(54, 60)) and sorted(shorts) == [N + j for j in range(54, 60)]


def test_a_pair_needs_spot_and_perpetual_to_pass_and_both_to_trade_on_monday():
    p = _book()
    p["volume"][MON - 1, 59] = 1e5                       # the spot pair is too thin on the Sunday
    p["first"][58] = MON - 10                            # the spot pair is too young
    p["open"][MON, N + 57] = np.nan                      # the perpetual has no bar on the Monday
    el, longs, shorts = exp046.top_funding(p, MON - 1, CFG)
    assert len(el) == N - 2 and 59 not in el and 58 not in el and 57 in el
    assert sorted(longs) == [53, 54, 55, 56] and sorted(shorts) == [N + j for j in (53, 54, 55, 56)]      # k = 58 // 10 = 5, one of them dropped
    few = exp045.stack(_side(np.zeros(40)), _side(RATES[:40]))
    assert len(exp046.top_funding(few, MON - 1, CFG)[1]) == 0


def test_the_price_cancels_and_the_book_collects_the_funding_of_half_its_equity():
    noisy = exp041.simulate(_book(seed=11), CFG, cost=0.0)
    week = slice(MON + 1, MON + 7)
    assert noisy["active"][MON] and not noisy["active"][:MON].any()
    assert np.allclose(noisy["price"][week], 0, atol=1e-12)
    flat = exp041.simulate(_book(), CFG, cost=0.0)
    assert flat["funding"][MON + 1] == pytest.approx(0.5 * RATES[54:].mean(), rel=3e-3)      # the short perpetual receives positive funding; Monday's funding has grown the equity a little
    assert flat["funding"][MON] == pytest.approx(0.5 * RATES[54:].mean() * 2 / 3, rel=1e-3)  # nothing was held at 00:00 on the first Monday
    paid = exp041.simulate(_book(), CFG)
    assert paid["cost"][MON] == pytest.approx(0.0015, rel=1e-6) and paid["cost"][week].sum() == 0
    assert flat["top_weight"][MON + 1] == pytest.approx(1 / 12, rel=1e-2)                     # twelve legs share the equity


def test_a_day_on_which_a_shorted_perpetual_jumps_is_counted_and_others_are_not():
    p = _book()
    p["close"][MON + 2, N + 59] *= 1.8                   # held short: counted
    p["close"][MON + 2, N + 10] *= 1.8                   # not held: not counted
    p["close"][MON + 3, N + 58] *= 1.4                   # held, but under the threshold
    got = exp046.squeezes(p, CFG)
    assert [(x["day"], x["symbol"]) for x in got] == [("2024-02-07", "S59USDT")] and got[0]["move"] == pytest.approx(0.8)


def _zip(rows):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "\n".join(",".join(str(v) for v in r) for r in rows))
    return buf.getvalue()


def test_spot_bars_are_read_from_their_own_folder_and_a_day_of_2026_is_dropped(tmp_path):
    ms = lambda day: int(np.datetime64(day, "ms").astype(int))      # noqa: E731
    row = lambda day, o, c, qv: [ms(day), o, 0, 0, c, 0, 0, qv]     # noqa: E731
    p = binance.daily_path(tmp_path, "AAAUSDT", "2025-12")
    p.parent.mkdir(parents=True)
    p.write_bytes(_zip([row("2025-12-30", 1.0, 1.1, 2e6), row("2025-12-31", 1.1, 1.2, 3e6)]))
    binance.daily_path(tmp_path, "AAAUSDT", "2026-01").write_bytes(_zip([row("2026-01-01", 1.2, 1.3, 4e6)]))
    spot = exp046.spot_panel(tmp_path, ["AAAUSDT", "BBBUSDT"], {**exp046.CONFIG, "first_day": "2025-12-01", "last_day": "2025-12-31"})
    assert spot["symbols"] == ["AAAUSDT"] and spot["days"][-1] == "2025-12-31"
    assert spot["close"][-1, 0] == 1.2 and spot["volume"][-2, 0] == 2e6 and np.isnan(spot["close"][0, 0])
    assert not spot["funding"].any() and not spot["funding_midnight"].any()
    assert exp030.read_bars(tmp_path, "AAAUSDT") == {}              # the default folder is still the futures one


def test_the_month_listing_and_the_fetch_never_ask_for_2026(monkeypatch, tmp_path):
    names = "".join(f"<Key>data/spot/monthly/klines/AAAUSDT/1d/AAAUSDT-1d-{m}.zip</Key>" for m in ("2025-11", "2025-12", "2026-01", "2026-11"))
    monkeypatch.setattr(binance, "_listing", lambda prefix, pattern, pause_s=0.05: __import__("re").findall(pattern, names))
    assert binance.spot_months("AAAUSDT") == ["2025-11", "2025-12"]
    with pytest.raises(ValueError):
        binance.fetch_daily(tmp_path, ["AAAUSDT"], ["2026-01"])
    asked = []
    binance.um_daily_path(tmp_path, "AAAUSDT", "2025-01").parent.mkdir(parents=True)
    binance.um_daily_path(tmp_path, "CCCUSDT", "2025-01").parent.mkdir(parents=True)
    monkeypatch.setattr(binance, "spot_symbols", lambda: ["AAAUSDT", "ZZZUSDT"])
    monkeypatch.setattr(binance, "fetch_daily", lambda data, syms, months, pause_s=0.2, log=print: asked.append((syms, months)) or {"downloaded": len(months)})
    assert exp046.fetch(tmp_path, workers=1) == {"symbols": 1, "bar_files": 2}
    assert asked == [(["AAAUSDT"], ["2025-11", "2025-12"])]          # a perpetual without a spot pair is not asked for


def test_run_reports_the_table_and_refuses_a_panel_with_2026(monkeypatch, tmp_path):
    p = _book(seed=5)
    monkeypatch.setattr(exp046, "load", lambda data, cfg: p)
    res = exp046.run(tmp_path, CFG)
    assert res["experiment"] == "EXP-046" and res["data"] == {"pairs": N, "first_active_day": "2024-02-05"} and isinstance(res["squeezes"], list)
    text = exp046.render(res)
    assert "EXP-046" in text and "59절" in text and "| 전체 |" in text and "50% 넘게" in text
    monkeypatch.setattr(exp046, "load", lambda data, cfg: {**p, "days": p["days"][:-1] + ["2026-01-01"]})
    with pytest.raises(ValueError):
        exp046.run(tmp_path, CFG)
