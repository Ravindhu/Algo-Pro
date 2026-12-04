"""A broker stop the broker rejected or cancelled is placed again ONLY when the broker still holds the position.

Before this fix the bot cleared the stop id and placed a new SELL (or BUY) stop for the full quantity
without looking at the broker. If the broker had already closed the position, the new stop opened a
new position in the opposite direction. Offline: fakes only, no broker calls.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from quant.core.config import RiskLimits
from quant.core.types import TradeIntent
from quant.execution.position_store import PositionStore
from quant.execution.strategy_bot import BotConfig, StrategyBot, _Parent
from quant.monitor.safe_mode import SafeMode
from quant.risk.controls import HaltHandler
from quant.risk.gate import RiskState
from quant.risk.kill_switch import KillSwitch

ROOT = Path(__file__).resolve().parents[2]
LIMITS = ROOT / "config" / "risk_limits.yaml"
NOW = datetime(2026, 12, 4, 10, 0, 0)


class FakeAudit:
    def __init__(self):
        self.rows = []

    def append(self, kind, payload):
        self.rows.append((kind, payload))
        return kind

    def alerts(self, level):
        return [p for k, p in self.rows if k == "alert" and p.get("level") == level]


class Stops:
    """Broker stop fake: records placements; the stop status is set by the test."""

    def __init__(self):
        self.placed = []
        self.status = {"order_status": "open", "avg_price": None}

    def place_stop(self, symbol, action, qty, trigger_price, strategy, product="MIS", exchange="NSE"):
        self.placed.append((symbol, action, qty, trigger_price))
        return {"status": "success", "orderid": f"S{len(self.placed)}"}

    def stop_status(self, order_id, strategy):
        return dict(self.status)

    def cancel_stop(self, order_id, strategy):
        return {"status": "success"}


class Sender:
    bot_mode = "paper"

    def place_child(self, intent, api_key, decision, price_type="MARKET", limit_price=None):
        return {"status": "success", "orderid": "O1", "avg_price": intent.ref_price, "filled_qty": intent.qty}


class NoBars:
    def bars(self, sym, now, exchange=None):
        return None

    def daily_stats(self, sym, now):
        return None


def _bot(tmp_path, stops, held):
    return StrategyBot(
        cfg=BotConfig(mode="paper"), strategies=[], bars=NoBars(), sender=Sender(), audit=FakeAudit(),
        api_key="KEY", read_funds=lambda: 1_000_000.0, limits=RiskLimits.from_yaml(LIMITS),
        kill=KillSwitch(tmp_path / "kill.json"), safe=SafeMode(), halt=HaltHandler(),
        state=RiskState(), stops=stops, broker_held=held,
        position_store=PositionStore(tmp_path / "positions.json"),
    )


def _open(bot, side="BUY", qty=10, px=100.0):
    key = f"INFY|s|{side}|t1"
    intent = TradeIntent(intent_id=key, strategy_id="s", symbol="INFY", side=side, qty=qty,
                         ref_price=px, kind="entry", trade_day=NOW.date())
    p = _Parent(key=key, intent=intent, remaining=qty, circuit_pct=0.1, stop=98.0, target=105.0,
                atr=1.0, strategy="s")
    bot._parents[key] = p
    bot._record_fill(p, qty, {"avg_price": px})
    return key


def _stop_rejected_then_resync(bot, stops, key):
    """Place the stop once, then the broker rejects it, then the bot's cycle runs both checks."""
    bot._sync_broker_stop(key)
    assert bot._positions[key].broker_stop_id, "setup: the first stop must be placed"
    stops.placed.clear()
    stops.status = {"order_status": "rejected", "avg_price": None}
    bot._check_broker_stops()
    bot._resync_stops()


def test_flat_broker_means_no_replacement_stop(tmp_path):
    stops = Stops()
    bot = _bot(tmp_path, stops, held=lambda sym, ex: 0)
    key = _open(bot, "BUY")
    _stop_rejected_then_resync(bot, stops, key)
    assert stops.placed == []                       # nothing sent: a stop here would open a short
    assert ("stop", key) in bot._faults             # entries stay blocked
    assert bot._audit.alerts("CRITICAL")            # the operator is told


def test_position_the_broker_still_holds_gets_its_stop_back(tmp_path):
    stops = Stops()
    bot = _bot(tmp_path, stops, held=lambda sym, ex: 10)
    key = _open(bot, "BUY", qty=10)
    _stop_rejected_then_resync(bot, stops, key)
    assert stops.placed == [("INFY", "SELL", 10, 98.0)]
    assert ("stop", key) not in bot._faults
    assert key not in bot._stop_lost


def test_unreadable_book_fails_closed(tmp_path):
    stops = Stops()
    bot = _bot(tmp_path, stops, held=lambda sym, ex: None)
    key = _open(bot, "BUY", qty=10)
    _stop_rejected_then_resync(bot, stops, key)
    assert stops.placed == []
    assert ("stop", key) in bot._faults


def test_short_position_needs_a_negative_holding(tmp_path):
    stops = Stops()
    bot = _bot(tmp_path, stops, held=lambda sym, ex: 10)     # broker shows LONG, we are SHORT
    key = _open(bot, "SELL", qty=10)
    _stop_rejected_then_resync(bot, stops, key)
    assert stops.placed == []

    stops2 = Stops()
    (tmp_path / "b").mkdir()
    bot2 = _bot(tmp_path / "b", stops2, held=lambda sym, ex: -10)
    key2 = _open(bot2, "SELL", qty=10)
    _stop_rejected_then_resync(bot2, stops2, key2)
    assert stops2.placed == [("INFY", "BUY", 10, 98.0)]


def test_first_placement_is_not_gated(tmp_path):
    """A fresh position with no stop on record is placed as before, with no broker read."""
    stops = Stops()
    calls = []
    bot = _bot(tmp_path, stops, held=lambda sym, ex: calls.append(1) or 0)
    key = _open(bot, "BUY", qty=10)
    bot._sync_broker_stop(key)
    assert stops.placed == [("INFY", "SELL", 10, 98.0)]
    assert calls == []
