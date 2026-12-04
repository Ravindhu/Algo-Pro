"""Regression tests for the live-path fixes of 2026-12-04.

* ExchangeBars and LiveBars say WHY they gave no bars (the skip log used to say only "no fresh bars").
* The depth cache counts frames under its lock and the counters add up.
"""
import sys
import pathlib
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from quant.data.exchange_bars import ExchangeBars  # noqa: E402
from quant.data.live_bars import LiveBars  # noqa: E402
from quant.execution.depth_stream import DepthCache  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class _Reader:
    def __init__(self, rows):
        self._rows = rows

    def history(self, key, symbol, exchange, interval, start, end):
        return {"status": "success", "data": self._rows}


def _rows(n, last_ts):
    out = []
    for i in range(n):
        ts = last_ts - timedelta(minutes=5 * (n - 1 - i))
        out.append({"timestamp": int(ts.timestamp()), "open": 100.0, "high": 101.0,
                    "low": 99.0, "close": 100.5, "volume": 1000.0})
    return out


def test_exchange_bars_no_listing_gives_reason():
    eb = ExchangeBars({"NSE": object()}, listing=lambda sym: None)
    assert eb.bars("INFY", datetime(2026, 12, 4, 9, 45, tzinfo=IST)) is None
    assert "no listing" in eb.last_reason


def test_live_bars_too_few_bars_gives_reason():
    now = datetime(2026, 12, 4, 9, 45, tzinfo=IST)
    lb = LiveBars(_Reader(_rows(5, now)), "k", exchange="NSE")
    assert lb.bars("INFY", now) is None
    assert "only 5 bars" in lb.last_reason


def test_live_bars_stale_gives_reason():
    now = datetime(2026, 12, 4, 9, 45, tzinfo=IST)
    old_end = now - timedelta(hours=2)
    lb = LiveBars(_Reader(_rows(40, old_end)), "k", exchange="NSE")
    assert lb.bars("INFY", now) is None
    assert "older than" in lb.last_reason


def test_live_bars_fresh_clears_reason():
    now = datetime(2026, 12, 4, 9, 45, tzinfo=IST)
    lb = LiveBars(_Reader(_rows(40, now)), "k", exchange="NSE")
    lb.last_reason = "stale from an earlier call"
    assert lb.bars("INFY", now) is not None
    assert lb.last_reason == ""


def test_depth_cache_counts_every_frame():
    cache = DepthCache()
    cache.register("INFY", "100", 1)
    cache.on_quote("not a dict")
    cache.on_quote({"token": "999", "bids": [{"price": 1, "quantity": 1}]})  # unknown token
    cache.on_quote({"token": "100", "bids": [{"price": 1174.5, "quantity": 50}],
                    "asks": [{"price": 1174.6, "quantity": 40}]})
    assert cache.stats["frames"] == 3
    assert cache.stats["unknown_token"] == 1
    assert cache.stats["stored"] == 1


def test_depth_call_gets_longer_timeout_than_orders_and_quotes():
    # Measured 2026-12-04: a good depth answer takes ~12.6 s, so the old 10 s client timeout cut it.
    import importlib.util
    spec = importlib.util.spec_from_file_location("live_runner", ROOT / "scripts" / "run" / "run_strategy_bot_live.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    assert runner.timeout_for_url("http://127.0.0.1:5000/api/v1/depth") >= 30.0
    assert runner.timeout_for_url("http://127.0.0.1:5000/api/v1/quotes") == 10.0
    assert runner.timeout_for_url("http://127.0.0.1:5000/api/v1/placeorder") == 10.0
