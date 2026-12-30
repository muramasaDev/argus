"""Coin logos: asked for once, kept on disk, and nothing but a PNG under a plain symbol is accepted."""
import pytest

from argus.live import logos

PNG = logos.PNG + b"rest"


def test_a_logo_is_fetched_once_and_then_read_from_disk(tmp_path):
    asked = []
    store = logos.Logos(tmp_path, fetch=lambda s: asked.append(s) or PNG)
    assert store.get("BTC") == PNG and store.get("BTC") == PNG
    assert asked == ["BTC"] and (tmp_path / "BTC.png").read_bytes() == PNG


def test_only_a_plain_symbol_reaches_the_disk_or_the_host(tmp_path):
    asked = []
    store = logos.Logos(tmp_path, fetch=lambda s: asked.append(s) or PNG)
    for bad in ("../BTC", "btc", "BTC.png", "", "A/B", "A" * 16):
        assert store.get(bad) is None
        with pytest.raises(ValueError):
            store.path(bad)
    assert asked == [] and list(tmp_path.iterdir()) == []
    assert logos.Logos(None, fetch=lambda s: PNG).get("BTC") is None       # no folder, no fetch


def test_what_is_not_a_png_is_not_kept_and_is_not_asked_for_again_for_a_day(tmp_path):
    now, asked, answer = [1000.0], [], {"X": b"<html>", "Y": None, "Z": logos.PNG + b"0" * logos.MAX_BYTES}
    store = logos.Logos(tmp_path, fetch=lambda s: asked.append(s) or answer[s], clock=lambda: now[0])
    assert [store.get(s) for s in "XYZ"] == [None, None, None]
    assert not list(tmp_path.glob("*.png"))
    assert store.get("X") is None and asked == ["X", "Y", "Z"]
    now[0] += logos.RETRY_S + 1
    answer["X"] = PNG
    assert store.get("X") == PNG


def test_fetch_all_counts_and_goes_on_after_a_failure(tmp_path):
    def fetch(s):
        if s == "BAD":
            raise OSError("unreachable")
        return PNG if s != "NONE" else None
    res = logos.Logos(tmp_path, fetch=fetch).fetch_all(["A", "BAD", "NONE", "B"], pause_s=0)
    assert res == {"on_disk": 2, "absent": 1, "failed": 1}


def test_logo_route_serves_the_image_and_refuses_other_names(tmp_path):
    import asyncio

    from aiohttp import web
    from aiohttp.test_utils import make_mocked_request

    from argus.live import market_api

    app = web.Application()
    app["logos"] = logos.Logos(tmp_path, fetch=lambda s: PNG if s == "BTC" else None)

    def ask(symbol):
        return asyncio.run(market_api.logo_handler(make_mocked_request("GET", f"/api/v1/market/logo?symbol={symbol}", app=app)))

    r = ask("BTC")
    assert r.status == 200 and r.content_type == "image/png" and r.body == PNG
    with pytest.raises(web.HTTPNotFound):
        ask("NOPE")
    with pytest.raises(web.HTTPBadRequest):
        ask("../x")
