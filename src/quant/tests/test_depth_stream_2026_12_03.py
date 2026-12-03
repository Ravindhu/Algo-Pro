"""Depth wrapper (2026-12-03): cache keyed by token, freshness, provider fallback, checked quote."""
import pytest

from quant.execution.depth_stream import DepthCache, DepthProvider, checked_quote


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def _frame(token, bids, asks=((101.0, 5),)):
    return {
        "token": token,
        "bids": [{"price": p, "quantity": q, "orders": 1} for p, q in bids],
        "asks": [{"price": p, "quantity": q, "orders": 1} for p, q in asks],
    }


def _cache(clock=None):
    c = DepthCache(max_age_s=5.0, clock=clock or Clock())
    c.register("INFY", "1594", 1)
    c.register("TCS", "11536", 1)
    return c


def test_subscriptions_carry_symbol_token_and_exchange():
    subs = _cache().subscriptions()
    assert {"correlation_id": "INFY", "token": "1594", "exchange_type": 1} in subs


def test_stores_depth_for_known_token_in_openalgo_shape():
    c = _cache()
    assert c.on_quote(_frame("1594", [(100.0, 50), (99.95, 20)])) is True
    reply = c.reply("INFY")
    assert reply["status"] == "success"
    assert reply["data"]["bids"][0] == {"price": 100.0, "quantity": 50.0}
    assert len(reply["data"]["asks"]) == 1


def test_unknown_token_is_dropped_and_counted():
    c = _cache()
    assert c.on_quote(_frame("9999", [(10.0, 1)])) is False
    assert c.stats["unknown_token"] == 1
    assert c.reply("INFY") is None


def test_frame_without_depth_keeps_older_book():
    clock = Clock()
    c = _cache(clock)
    c.on_quote(_frame("1594", [(100.0, 50)]))
    assert c.on_quote(_frame("1594", [])) is False
    assert c.reply("INFY")["data"]["bids"][0]["price"] == 100.0


def test_stale_depth_is_not_returned():
    clock = Clock()
    c = _cache(clock)
    c.on_quote(_frame("1594", [(100.0, 50)]))
    clock.t += 5.5
    assert c.reply("INFY") is None


def test_bad_levels_are_skipped():
    c = _cache()
    c.on_quote({"token": "1594", "bids": [{"price": 0, "quantity": 5}, {"price": "x"}, {"price": 99.0, "quantity": 3}], "asks": None})
    bids = c.reply("INFY")["data"]["bids"]
    assert bids == [{"price": 99.0, "quantity": 3.0}]


def test_provider_uses_cache_then_falls_back():
    clock = Clock()
    c = _cache(clock)
    calls = []

    def fallback(sym):
        calls.append(sym)
        return {"status": "success", "data": {"bids": [], "asks": []}}

    p = DepthProvider(c, fallback)
    assert p("INFY")["data"]["bids"] == []  # no cache entry yet: fallback answers
    assert calls == ["INFY"]
    c.on_quote(_frame("1594", [(100.0, 50)]))
    assert p("INFY")["data"]["bids"][0]["price"] == 100.0
    assert calls == ["INFY"]  # cache hit did not call the fallback


def test_provider_without_cache_is_the_old_behaviour():
    p = DepthProvider(None, lambda sym: {"status": "error", "sym": sym})
    assert p("TCS") == {"status": "error", "sym": "TCS"}


def test_checked_quote_accepts_only_the_asked_token():
    answers = iter([{"token": "7777", "bids": []}, {"token": "1594", "bids": [{"price": 1, "quantity": 1}]}])
    quote, reason = checked_quote(lambda tok, et, mode: next(answers), "1594", 1,
                                  attempts=2, sleep=lambda s: None)
    assert reason == "ok" and quote["token"] == "1594"


def test_checked_quote_reports_mismatch_and_none():
    quote, reason = checked_quote(lambda tok, et, mode: {"token": "7777"}, "1594", 1,
                                  attempts=2, sleep=lambda s: None)
    assert quote is None and reason == "token_mismatch"
    quote, reason = checked_quote(lambda tok, et, mode: None, "1594", 1,
                                  attempts=2, sleep=lambda s: None)
    assert quote is None and reason == "no_quote"


def test_checked_quote_stops_at_deadline():
    clock = Clock()
    calls = []

    def fetch(tok, et, mode):
        calls.append(1)
        clock.t += 10.0
        return None

    quote, reason = checked_quote(fetch, "1594", 1, attempts=3, deadline_s=5.0, clock=clock,
                                  sleep=lambda s: None)
    assert quote is None and reason == "deadline"
    assert len(calls) == 1


def test_checked_quote_passes_mode_three():
    seen = {}

    def fetch(tok, et, mode):
        seen["mode"] = mode
        return {"token": tok}

    checked_quote(fetch, "1594", 1)
    assert seen["mode"] == 3
