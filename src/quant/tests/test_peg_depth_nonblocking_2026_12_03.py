"""Depth sampling for the peg verifier must not block the live bot's 1 s loop (bug 2026-12-03).

OpenAlgo's depth call can wait its full 10 s timeout per symbol. The sampler used to run inline in
vwap_tick, so three slow symbols stalled the loop for 30 s per tick. These tests pin that the tick
returns at once, that samples still arrive, and that a sampler error still reaches the audit log.
"""
import importlib.util
import json
import time
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 3, 10, 0, 0)


def _runner():
    spec = importlib.util.spec_from_file_location(
        "run_strategy_bot_live", ROOT / "scripts" / "run" / "run_strategy_bot_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Reader:
    """Read-only stand-in. depth() is the slow call under test; quotes() answers at once."""

    def __init__(self, depth_delay=0.0, depth_error=None):
        self.depth_delay = depth_delay
        self.depth_error = depth_error
        self.depth_calls = []

    def funds(self, key):
        return {"status": "success", "data": {"availablecash": "100000"}}

    def positionbook(self, key):
        return {"status": "success", "data": []}

    def quotes(self, key, symbol, exchange):
        return {"status": "success", "data": {"bid": 100.0, "ask": 100.5, "ltp": 100.2, "volume": 1000}}

    def depth(self, key, symbol, exchange):
        self.depth_calls.append(symbol)
        time.sleep(self.depth_delay)
        if self.depth_error is not None:
            raise self.depth_error
        return {"status": "success", "data": {"bids": [{"price": 100.0, "quantity": 500}],
                                              "asks": [{"price": 100.5, "quantity": 500}]}}


def _build(tmp_path, reader):
    screen = tmp_path / "latest.json"
    screen.write_text(json.dumps({"as_of": NOW.isoformat(), "results": [
        {"symbol": s, "selected": True, "asm_gsm": False, "circuit_pct": 0.2, "band_source": "broker"}
        for s in ("INFY", "TCS", "ITC")]}), encoding="utf-8")
    settings = tmp_path / "settings.yaml"
    settings.write_text("live:\n  max_capital_inr: 500000\n"
                        "trade_setup:\n  timeframes:\n    htf: 1h\n    mtf: 1d\n    ltf: 5m\n", encoding="utf-8")
    limits = tmp_path / "risk_limits.yaml"
    limits.write_text("max_order_quantity: 10\nmax_order_notional: 10000\nmax_open_exposure: 20000\n"
                      "max_daily_loss: 1000\nmax_strategy_loss: 500\nmax_adv_pct: 0.01\n"
                      "max_symbols_per_portfolio: 5\nblocked: false\n", encoding="utf-8")
    cfg = tmp_path / "bot.yaml"
    cfg.write_text(yaml.safe_dump({"mode": "live", "live_enabled": True,
                                   "pov_mode": "peg_band_buyer", "screen_path": str(screen)}),
                   encoding="utf-8")
    run = _runner()
    bot, audit = run.build_live_bot(
        bot_cfg_path=cfg, limits_path=limits, state_dir=tmp_path / "s", base_url="http://x",
        api_key="K", transport=lambda url, payload, **kw: (_ for _ in ()).throw(
            AssertionError("building the bot must not call the broker")),
        reader=reader, startup_fn=lambda **kw: {"ok": True, "reasons": [], "capital_cap": 500000.0},
        settings_path=settings)
    return bot, audit


def _wait_until(predicate, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def test_slow_depth_does_not_block_the_tick(tmp_path):
    reader = _Reader(depth_delay=3.0)
    bot, _ = _build(tmp_path, reader)
    started = time.monotonic()
    bot.vwap_tick(NOW)
    elapsed = time.monotonic() - started
    assert elapsed < 1.0, f"vwap_tick waited {elapsed:.2f}s on depth; the loop would stall"
    # The samples still run in the background, one per symbol.
    assert _wait_until(lambda: sorted(reader.depth_calls) == ["INFY", "ITC", "TCS"], 5.0)


def test_a_symbol_with_a_sample_in_flight_is_not_queued_again(tmp_path):
    reader = _Reader(depth_delay=2.0)
    bot, _ = _build(tmp_path, reader)
    bot.vwap_tick(NOW)
    bot.vwap_tick(NOW)  # the first samples are still sleeping: no second call per symbol
    assert _wait_until(lambda: len(reader.depth_calls) >= 3, 5.0)
    time.sleep(0.2)
    assert sorted(reader.depth_calls) == ["INFY", "ITC", "TCS"]


def test_a_sampler_error_reaches_the_audit_on_the_next_tick(tmp_path):
    reader = _Reader(depth_error=TimeoutError("timed out"))
    bot, audit = _build(tmp_path, reader)
    bot.vwap_tick(NOW)
    assert _wait_until(lambda: len(reader.depth_calls) == 3, 5.0)
    time.sleep(0.2)
    bot.vwap_tick(NOW)  # errors gathered by the sampler are written on the loop thread
    kinds = [e for e in audit.read_all() if e.get("kind") == "peg_sample_error"]
    assert len(kinds) == 3
    assert all("timed out" in e["payload"]["error"] for e in kinds)
