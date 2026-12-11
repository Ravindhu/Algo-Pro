"""5-minute strategy bot: screened symbols -> strategies -> risk gate -> POV child orders.

Flow stage: Algo router, Risk gate, Approved order queue, Audit log, Strategy bot framework, Strategy bot cycle
Status: PHASE 3 IMPLEMENTED (paper and analyze/sandbox). PHASE 1 LIVE SENDER: live mode is
refused unless live_enabled is true AND the injected live startup gate passes. The live
runner (scripts/run/run_strategy_bot_live.py) is the only caller that supplies both.

One cycle (run every interval_minutes):
  1. Mode is "paper" (simulated fills) or "analyze" (OpenAlgo sandbox); live is refused. Skip the cycle unless the live data source is approved in
     config/data_sources.yaml (live_allowed: true). Both checks are fail closed.
  2. Read the screen file. Keep only fresh, selected symbols with a known circuit limit and no
     ASM/GSM flag. Anything missing or unreadable means no symbols.
  3. For each symbol: read closed bars and daily stats (ADV, previous close). No data means skip.
  4. Run each strategy's signal(df). An approved signal becomes a parent plan (full quantity
     checked by the gate). A parent is stored once, however many cycles it appears.
     Sequence strategies (is_cycle) use the cycle rules instead: one parent per HTF cycle, sized once by
     the gate at the first fresh trigger; an LTF stop-out pauses it; the next LTF touch resumes it.
     Cycle stop = HTF OCL low. Breakeven off; ATR trail only after a conservative touch.
  5. Manage open positions on their last closed bar: stop, target, breakeven and ATR trail
     (exit_manager.py). Exits go through the same gate. A stale last bar is used only for
     max_outage_cycles cycles; after that the exit is held and a CRITICAL alert is raised.
  6. Slice every open parent: child qty = pov share of the last closed bar's volume, never more
     than what is left. Each child goes through the POV executor (gate, queue, client).
  7. A parent is closed when fully sliced, when it is older than max_cycles, when its position
     exits, or when a child order gets a non-success reply (then the parent halts; never resent).
  8. Realized P&L feeds the daily and per-strategy loss counters. A daily loss over the limit
     trips the kill switch.

Every decision is written to the audit log. The bot never builds an order client. The caller
injects the sender, so this module cannot place an order by itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace as _dc_replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import copy
import math
import time

import yaml

from quant.core.config import RiskLimits
from quant.core.time_ist import naive_ist
from quant.core.types import TradeIntent
from quant.execution.exchange_router import choose_entry, quote_from_reply
from quant.execution.pnl_store import PnlStore
from quant.execution.pov_executor import PovExecutor
from quant.execution.pov_band import BandConfig, compute_target_pov_rate
from quant.execution.peg_slicer import PegAllotment, PegSlicer
from quant.monitor.broker_recon import ReconGate, startup_reconcile
from quant.monitor.feed_health import FeedHealthBook
from quant.monitor.safe_mode import SafeMode
from quant.risk.controls import HaltHandler
from quant.risk.margin_daily import DailyMarginStore
from quant.execution.order_details import OrderDetailStore, build_details
from quant.risk.margin_entry import MTF, MarginSettings, choose_product, funded_share, mtf_daily_interest, settings_from_path
from quant.risk.margin_sync import parse_mtf_rows, reconcile_mtf
from quant.risk.gate import RiskState, check_intent
from quant.risk.kill_switch import KillSwitch
from quant.risk.squareoff import session_policy
from quant.risk.pre_gate import PreGate, PreGateConfig
from quant.execution.exit_manager import ExitConfig, Position, evaluate_bar
from quant.engines.alpha.strategies.cycle import fresh_entries
from quant.engines.alpha.strategies.risk_ladder import RiskLadder
from quant.engines.alpha.strategies.signals.risk_adapter import gate_signal, levels_from_signal

ALLOWED_MODES = ("paper", "analyze", "live")


class PaperSender:
    """Sends children to the paper broker (simulated fills, no network). Injected by the caller."""

    bot_mode = "paper"

    def __init__(self, broker) -> None:
        self._broker = broker

    def place_child(self, intent, api_key, decision, price_type="MARKET", limit_price=None):
        res = self._broker.place(intent, decision)
        filled = res.get("status") == "FILLED"
        return {"status": "success" if filled else "error", "orderid": str(res.get("order_id", "")),
                "avg_price": res.get("avg_price"), "filled_qty": res.get("filled_qty", 0)}


class AnalyzeSender:
    """Sends children through the OpenAlgo sandbox (analyze mode). The caller passes the client in."""

    bot_mode = "analyze"

    def __init__(self, client) -> None:
        self._client = client
        self.limit_wait_seconds = 0.0   # peg mode sets this; 0 keeps the old immediate check
        self._sleep = time.sleep

    def place_child(self, intent, api_key, decision, price_type="MARKET", limit_price=None):
        """Place, then confirm the fill with the order status. Only 'complete' counts as filled."""
        placed = self._client.place_child(intent, api_key, decision, price_type, limit_price)
        if str(placed.get("status", "")).lower() != "success":
            return placed
        order_id = str(placed.get("orderid", ""))
        if not order_id:
            return {"status": "error", "orderid": "", "reason": "no order id; fill not confirmed"}
        if price_type == "LIMIT" and self.limit_wait_seconds > 0:
            self._sleep(self.limit_wait_seconds)
        st = self._client.get_order_status(api_key, order_id, intent.strategy_id)
        data = st.get("data") if isinstance(st, dict) and isinstance(st.get("data"), dict) else {}
        state = str(data.get("order_status", "")).lower()
        avg = data.get("average_price")
        if state == "complete" and isinstance(avg, (int, float)) and avg > 0:
            return {"status": "success", "orderid": order_id, "avg_price": float(avg),
                    "filled_qty": int(intent.qty)}
        if price_type == "LIMIT":
            return self._handle_unfilled_limit(intent, api_key, order_id, state, data)
        return {"status": "error", "orderid": order_id, "reason": f"fill not confirmed: {state or 'no status'}"}

    def _handle_unfilled_limit(self, intent, api_key, order_id, state, data) -> Dict[str, Any]:
        """An entry LIMIT that is not complete is cancelled. A partial fill is flagged, never dropped."""
        avg = data.get("average_price")
        partial = "partial" in state or (isinstance(avg, (int, float)) and avg > 0)
        try:
            cancel = self._client.cancel(order_id, intent.strategy_id, api_key)
        except Exception as exc:  # the cancel itself failed: the order may still be open
            cancel = {"status": "error", "message": repr(exc)}
        cancelled = str(cancel.get("status", "")).lower() == "success"
        if partial:
            # Fix 2026-11-20: report what filled, so the bot books it (the broker holds these shares).
            filled = int(data.get("filled_quantity") or 0)
            fill_px = float(avg) if isinstance(avg, (int, float)) and avg > 0 else None
            return {"status": "error", "orderid": order_id, "partial": True, "cancel_failed": not cancelled,
                    "filled_qty": filled, "avg_price": fill_px,
                    "reason": f"partial entry fill ({state}); {filled} booked, rest cancelled"
                    if cancelled else f"partial entry fill ({state}); cancel failed, check the broker"}
        outcome = "cancelled" if cancelled else "cancel failed"
        return {"status": "error", "orderid": order_id, "cancel_failed": not cancelled,
                "reason": f"limit not filled ({state or 'no status'}); {outcome}"}


class LiveSender(AnalyzeSender):
    """Sends children to the REAL broker through OpenAlgoClient in live mode.

    Built only by scripts/run/run_strategy_bot_live.py after the live startup gate passes.
    It inherits AnalyzeSender's fill check (only OpenAlgo status 'complete' with a positive
    average price counts as filled). Every send still runs the client's own live guard: a
    recorded LiveApproval, an unchanged limits file, the compliance gate, and an approved
    GateDecision for the same intent. If any guard fails, the order is not sent.
    """

    bot_mode = "live"


class BotRefused(RuntimeError):
    """Raised for a configuration the bot must never run with (for example live mode)."""


def bar_read_time(cycle_now: datetime, cycle_mono: float, mono_now: float) -> datetime:
    """The clock to judge bar freshness with, for one symbol inside a cycle.

    2026-12-04: the cycle's `now` is taken once at the start. A symbol read a few seconds later can
    get the bar that starts at the next boundary (e.g. 12:00) while `now` still says 11:59:5x, so the
    bar looked like it was in the future and was skipped. Adding the seconds elapsed since the cycle
    started keeps the time right, and stays exact in tests (elapsed is ~0 when the clock is faked).
    """
    return cycle_now + timedelta(seconds=max(0.0, mono_now - cycle_mono))


def _strategy_name(entry) -> str:
    """A strategies entry is a plain name or a mapping with a 'name' key."""
    return str(entry["name"]) if isinstance(entry, dict) else str(entry)


BAND_KEYS = ("vwap_ceiling_pct", "vwap_floor_pct", "min_pov", "max_pov", "passthrough_floor")
BAND_DEFAULTS = {"vwap_ceiling_pct": 0.5, "vwap_floor_pct": 3.0, "min_pov": 0.05,
                 "max_pov": 0.25, "passthrough_floor": "part_pct"}


@dataclass(frozen=True)
class BotConfig:
    mode: str = "analyze"
    live_enabled: bool = False
    interval_minutes: float = 5.0
    pov: float = 0.1
    risk_per_trade: float = 0.0025
    max_cycles: int = 12
    max_outage_cycles: int = 3   # last known bar used for exits for at most this many cycles (3 x 5 min = 15 min)
    breakeven_r: float = 1.0
    trail_mult: float = 2.0
    # POV mode: 'fixed' slices at pov (old behaviour, default). 'band' sets the POV per parent from
    # the VWAP band in pov_band.py: high of band -> lower POV, low of band -> higher POV.
    pov_mode: str = "peg_band_buyer"   # the default. Only 'peg_band_buyer' and 'fixed' are allowed
    pov_band: Dict[str, Any] = field(default_factory=dict)
    peg_wait_seconds: float = 5.0     # peg_band_buyer: wait this long before checking a peg LIMIT
    peg_tick_size: float = 0.05       # peg: BUY goes this far above the best bid (0 turns it off); never to the ask
    peg_bid_fraction: float = 0.5     # peg: a child may take at most this share of the shares at the best bid
    peg_max_attempts: int = 3         # peg_band_buyer: max LIMIT placements per child (bounded reprice)
    peg_depth_levels: int = 20        # peg: bid levels scanned for the highest-quantity level (broker may return fewer)
    peg_offset_ticks: int = 2         # peg: order goes this many ticks above the chosen level, never to the ask
    peg_absorb_ratio: float = 0.5     # peg verify: absorbed sell qty / initial bid qty must reach this
    peg_max_pull_ratio: float = 0.3   # peg verify: pulled qty / (initial + absorbed) must stay at or below this
    peg_dwell_seconds: float = 10.0   # peg verify: price must stay above the level this long after a bounce
    peg_verify_window_seconds: float = 60.0  # peg verify: depth history used for the checks
    peg_max_levels: int = 3           # peg: high-volume levels tried, in order, before the parent waits
    vwap_poll_seconds: float = 15.0   # how often the live runner polls quotes for buyer VWAP (band mode only)
    entry_max_slippage_bps: float = 20.0   # entries are LIMIT orders this far above the last close (audit fix 6)
    max_screen_age_minutes: float = 10.0
    product: str = "CNC"           # MIS, CNC, or "auto" (from the MTF timeframe: below 1d -> MIS, else CNC)
    square_off_time: str = "15:15"  # HH:MM IST. From here: no new entries (all products)
    mis_flatten_time: str = "15:10"  # HH:MM IST. MIS positions are squared off from here, before 15:15
    screen_path: str = "data/screened/latest.json"
    data_sources_path: str = "config/data_sources.yaml"
    limits_path: Optional[str] = None  # set by the live runner; None = the injected limits are trusted (tests)
    strategies: tuple = field(default_factory=lambda: ("engulfing",))
    # Per-strategy breakeven and trail. Only breakeven_r and trail_mult may be set; a strategy
    # not listed here uses the global values above. Example: {engulfing: {trail_mult: 1.5}}.
    exits: Dict[str, Dict[str, float]] = field(default_factory=dict)
    # Margin settings (owner 2026-11-25). Set only by load_bot_config from settings.yaml, never from bot.yaml.
    margin: Optional[MarginSettings] = None

    def __post_init__(self) -> None:
        def _hhmm(text, name):
            try:
                hh, mm = (int(x) for x in str(text).split(":"))
                assert 0 <= hh <= 23 and 0 <= mm <= 59
                return hh * 60 + mm
            except (ValueError, AssertionError):
                raise ValueError(f"{name} must be HH:MM, got {text!r}")
        if _hhmm(self.mis_flatten_time, "mis_flatten_time") > _hhmm(self.square_off_time, "square_off_time"):
            raise ValueError("mis_flatten_time must not be later than square_off_time")
        if self.product not in ("MIS", "CNC", "auto"):
            raise ValueError(f"product must be MIS, CNC or auto, got {self.product!r}")
        try:
            hh, mm = (int(x) for x in str(self.square_off_time).split(":"))
            assert 0 <= hh <= 23 and 0 <= mm <= 59
        except (ValueError, AssertionError):
            raise ValueError(f"square_off_time must be HH:MM, got {self.square_off_time!r}")
        if not 0 < self.entry_max_slippage_bps <= 200:
            raise ValueError("entry_max_slippage_bps must be in (0, 200]")
        names = {_strategy_name(s) for s in self.strategies}
        for name, over in (self.exits or {}).items():
            if name not in names:
                raise ValueError(f"exits names strategy {name!r} which is not in strategies")
            if not isinstance(over, dict) or not set(over) <= {"breakeven_r", "trail_mult"}:
                raise ValueError(f"exits for {name!r} may set only breakeven_r and trail_mult")
            for k, v in over.items():
                if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
                    raise ValueError(f"exits {name}.{k} must be a number > 0")
        if not 1 <= self.peg_wait_seconds <= 60:
            raise ValueError("peg_wait_seconds must be in [1, 60]")
        if not 0 <= self.peg_tick_size <= 1:
            raise ValueError("peg_tick_size must be in [0, 1]")
        if not 0 < self.peg_bid_fraction <= 1:
            raise ValueError("peg_bid_fraction must be in (0, 1]")
        if not 1 <= self.peg_max_attempts <= 5:
            raise ValueError("peg_max_attempts must be in [1, 5]")
        if not 1 <= self.peg_depth_levels <= 50:
            raise ValueError("peg_depth_levels must be in [1, 50]")
        if not 0 <= self.peg_offset_ticks <= 10:
            raise ValueError("peg_offset_ticks must be in [0, 10]")
        if not 0 < self.peg_absorb_ratio <= 1:
            raise ValueError("peg_absorb_ratio must be in (0, 1]")
        if not 0 <= self.peg_max_pull_ratio < 1:
            raise ValueError("peg_max_pull_ratio must be in [0, 1)")
        if not 1 <= self.peg_dwell_seconds <= 300:
            raise ValueError("peg_dwell_seconds must be in [1, 300]")
        if not 10 <= self.peg_verify_window_seconds <= 600:
            raise ValueError("peg_verify_window_seconds must be in [10, 600]")
        if not 1 <= self.peg_max_levels <= 10:
            raise ValueError("peg_max_levels must be in [1, 10]")
        if not 5 <= self.vwap_poll_seconds <= 300:
            raise ValueError("vwap_poll_seconds must be in [5, 300]")
        if self.pov_mode not in ("peg_band_buyer", "fixed"):
            raise ValueError("pov_mode must be 'peg_band_buyer' (default) or 'fixed'")
        bad = set(self.pov_band or {}) - set(BAND_KEYS)
        if bad:
            raise ValueError(f"pov_band may set only {sorted(BAND_KEYS)}; got {sorted(bad)}")
        b = {**BAND_DEFAULTS, **(self.pov_band or {})}
        for k in ("vwap_ceiling_pct", "vwap_floor_pct"):
            if not isinstance(b[k], (int, float)) or b[k] <= 0:
                raise ValueError(f"pov_band.{k} must be a number > 0")
        for k in ("min_pov", "max_pov"):
            if not isinstance(b[k], (int, float)) or not 0 < b[k] <= 1:
                raise ValueError(f"pov_band.{k} must be in (0, 1]")
        if b["min_pov"] > b["max_pov"]:
            raise ValueError("pov_band.min_pov must not exceed max_pov")
        if str(b["passthrough_floor"]) not in ("part_pct", "min_pov", "max_pov"):
            raise ValueError("pov_band.passthrough_floor must be part_pct, min_pov or max_pov")

    def exit_config_for(self, strategy: str) -> ExitConfig:
        """Breakeven and trail for one strategy: its own values, else the global ones."""
        over = (self.exits or {}).get(strategy, {})
        return ExitConfig(breakeven_r=float(over.get("breakeven_r", self.breakeven_r)),
                          trail_mult=float(over.get("trail_mult", self.trail_mult)))

    @classmethod
    def from_yaml(cls, path) -> "BotConfig":
        data: Dict[str, Any] = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        names = set(cls.__dataclass_fields__)
        unknown = set(data) - names
        if unknown:
            raise ValueError(f"unknown bot keys: {sorted(unknown)}")
        if "risk_per_trade" in data:
            raise ValueError("risk_per_trade is set in config/settings.yaml (sizing), not in bot.yaml")
        if "margin" in data:
            raise ValueError("margin is set in config/settings.yaml, not in bot.yaml")
        if "strategies" in data:
            data["strategies"] = tuple(data["strategies"])
        return cls(**data)


def load_bot_config(path, settings_path=None) -> BotConfig:
    """BotConfig from bot.yaml, with risk per trade read from settings.yaml (one source, 2026-11-15).

    settings_path defaults to settings.yaml in the same folder as bot.yaml.
    """
    from dataclasses import replace

    cfg = BotConfig.from_yaml(path)
    settings = Path(settings_path) if settings_path is not None else Path(path).parent / "settings.yaml"
    cfg = replace(cfg, risk_per_trade=RiskLimits.risk_per_trade(settings))
    if cfg.product == "auto":
        # Owner 2026-11-25: product follows the MTF timeframe. Missing MTF refuses the load.
        from quant.core.setup_store import load_timeframes
        from quant.risk.squareoff import product_for_mtf
        cfg = replace(cfg, product=product_for_mtf(load_timeframes(settings).get("mtf")))
    # Margin funding: off unless settings.yaml says mtf_enabled: true. Read errors mean off.
    cfg = replace(cfg, margin=settings_from_path(settings))
    return cfg


def live_feed_approved(path) -> bool:
    """True only when config/data_sources.yaml sets sources.live_feed.live_allowed to true. Any error is False."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return (data.get("sources") or {}).get("live_feed", {}).get("live_allowed") is True
    except Exception:
        return False


SANDBOX_BAND_SOURCE = "sandbox_default"


def read_screen(path, now: datetime, max_age_minutes: float, *,
                allow_sandbox_band: bool = False) -> List[Dict[str, Any]]:
    """Screened symbols that are safe to trade. Returns [] for any missing, stale or malformed file.

    File format (written by the screener):
      {"as_of": "2026-11-10T10:15:00", "results": [
         {"symbol": "INFY", "selected": true, "asm_gsm": false, "circuit_pct": 0.2,
          "band_source": "broker"}, ...]}

    A row whose band is the sandbox fallback (band_source "sandbox_default", a flat 20%) is
    skipped unless ``allow_sandbox_band`` is True. Only the analyze (sandbox) run passes True.
    The screen file is shared with the live bot, so a fallback band written while the analyzer
    was ON must never price a live order (Phase 2, audit items 10 and 13).
    """
    import json

    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        as_of = naive_ist(datetime.fromisoformat(str(data["as_of"])))
        now = naive_ist(now)
        if (now - as_of).total_seconds() > max_age_minutes * 60 or as_of > now:
            return []
        out = []
        for row in data.get("results", []):
            if row.get("selected") is not True or row.get("asm_gsm") is not False:
                continue
            if row.get("band_source") == SANDBOX_BAND_SOURCE and not allow_sandbox_band:
                continue
            circuit = row.get("circuit_pct")
            if not isinstance(circuit, (int, float)) or not 0 < float(circuit) <= 1:
                continue
            out.append({"symbol": str(row["symbol"]).upper(), "circuit_pct": float(circuit)})
        return out
    except Exception:
        return []


@dataclass
class _Parent:
    key: str
    intent: TradeIntent
    remaining: int
    circuit_pct: float
    stop: float = 0.0
    target: Optional[float] = None   # None = no fixed target (trail mode, or target not set yet)
    atr: float = 0.0
    strategy: str = ""
    adv_shares: Optional[float] = None
    prev_close: Optional[float] = None
    cycles: int = 0
    seq: int = 0
    cycle: bool = False              # one parent per HTF cycle (owner cycle rules, 2026-11-19)
    trail: bool = False              # a conservative touch happened: ATR trail from entry, no breakeven
    paused: bool = False             # LTF stop-out closed: no slicing until the next LTF OCL touch
    ladder: Any = None               # RiskLadder state of this HTF cycle (plan P3); saved with the parent
    events_done: int = 0             # how many replay events of this cycle were handled
    allocation_pct: Optional[float] = None  # owner tree: symbol allocation (percent) locked when the cycle opened
    peg: Optional[PegAllotment] = None  # 15 s PegSlicer state for this 5 min cycle (see peg_slicer.py)


class _BotBook:
    """Read-only view of the bot's open positions, shaped for monitor/broker_recon.PositionsView."""

    def __init__(self, bot: "StrategyBot") -> None:
        self._bot = bot

    def open_positions(self) -> Dict[str, Position]:
        return dict(self._bot._positions)


_TREE_TOUCH = {"aggressive": "ltf_agg_touch", "conservative": "ltf_cons_touch"}


def symbol_allocations(symbols, portfolio_pct: float, symbol_cap_pct: float) -> Dict[str, float]:
    """Per-symbol allocation in percent of equity. Equal scores, each symbol capped at symbol_cap_pct, total
    at most portfolio_pct; unused share is redistributed by the allocator (portfolio/allocator.py).
    One symbol = the cap (4); two = 2.5 each; five = 1 each (owner tree 2026-11-20)."""
    from quant.portfolio.allocator import allocate_report
    syms = list(dict.fromkeys(str(s) for s in symbols))
    if not syms:
        return {}
    rep = allocate_report(float(portfolio_pct), {s: 1.0 for s in syms},
                          {s: float(symbol_cap_pct) for s in syms})
    return {s: float(v) for s, v in rep["allocated"].items() if v > 0}


def _cap_to_owner_order(qty: int, price: float, limits=None) -> int:
    """Largest order the per-order caps allow: max_order_quantity and max_order_notional / price.
    Both the owner-cap file and the bot's own limits (limits) are applied, the same two sources the
    gate checks, so sizing never asks the gate for an order it will refuse (review S-1, 2026-11-26).
    No cap set = no clamp here (the gate's own pre-trade check still refuses unset caps)."""
    from quant.core import owner_limits_store as _ols
    owner = _ols.load()
    limit = int(qty)
    cap_qty = owner.get("max_order_quantity")
    if cap_qty is not None:
        limit = min(limit, int(float(cap_qty)))
    cap_notional = owner.get("max_order_notional")
    if cap_notional is not None and price > 0:
        limit = min(limit, int(math.floor(float(cap_notional) / price)))
    if limits is not None:
        bot_qty = getattr(limits, "max_order_quantity", None)
        if bot_qty is not None:
            limit = min(limit, int(float(bot_qty)))
        bot_notional = getattr(limits, "max_order_notional", None)
        if bot_notional is not None and price > 0:
            limit = min(limit, int(math.floor(float(bot_notional) / price)))
    return max(0, limit)


def _adv_cap_qty(max_adv_pct: Optional[float], adv_shares: Optional[float]) -> int:
    """Shares allowed by the liquidity cap: floor(max_adv_pct x average daily volume). No cap or no
    volume figure gives a very large number (the gate's own liquidity check still refuses unset caps)."""
    if max_adv_pct is None or adv_shares is None or not math.isfinite(float(adv_shares)):
        return 10**12
    return max(0, int(math.floor(float(max_adv_pct) * float(adv_shares))))


class StrategyBot:
    def __init__(
        self,
        *,
        cfg: BotConfig,
        strategies: List[Any],
        bars,
        sender,
        audit,
        api_key: str,
        read_funds: Callable[[], float],
        limits: RiskLimits,
        kill: KillSwitch,
        safe: SafeMode,
        halt: HaltHandler,
        state: Optional[RiskState] = None,
        alerts=None,
        pre_gate: Optional[PreGate] = None,
        pnl_store: Optional[PnlStore] = None,
        feed_health=None,
        history_feed=None,
        live_gate: Optional[Callable[[], Tuple[bool, List[str]]]] = None,
        stops=None,
        broker_held: Optional[Callable[[str, str], Optional[int]]] = None,
        position_store=None,
        entry_guard: Optional[Callable[[], Tuple[bool, List[str]]]] = None,
        calendar: Optional[Any] = None,   # TradingCalendar; live passes one (plan 2026-11-29 runtime check)
        vwap_provider: Optional[Callable[[str], Optional[float]]] = None,
        vwap_tick: Optional[Callable[[datetime], None]] = None,
        buyer_share_provider: Optional[Callable[[str], Optional[float]]] = None,
        depth_provider: Optional[Callable[[str], Any]] = None,
        peg_verifier: Optional[Any] = None,
        cycle_loss_ceiling: Optional[float] = None,
        cycle_portfolio_loss_ceiling: Optional[float] = None,
        cycle_symbol_allocation_pct: Optional[float] = None,
        margin_check: Optional[Callable[[TradeIntent], Any]] = None,
        margin_store: Optional[Any] = None,
        order_details: Optional[Any] = None,
        mtf_holdings: Optional[Callable[[], Any]] = None,
        quote_provider: Optional[Callable[[str, str], Any]] = None,
    ) -> None:
        if cfg.mode not in ALLOWED_MODES:
            raise BotRefused(f"bot refuses mode {cfg.mode!r}; only {ALLOWED_MODES} is allowed")
        if cfg.mode == "live":
            # Live needs three things: the config switch, a gate function, and a gate that passes.
            if not cfg.live_enabled:
                raise BotRefused("live mode needs live_enabled: true in config/bot.yaml")
            if live_gate is None:
                raise BotRefused("live mode needs the live startup gate")
            if stops is None:
                raise BotRefused("live mode needs broker stop orders (SL-M)")
            if position_store is None:
                raise BotRefused("live mode needs the position store")
            if entry_guard is None:
                raise BotRefused("live mode needs the per-cycle entry guard")
            live_ok, live_reasons = live_gate()
            if not live_ok:
                raise BotRefused("live startup gate refused: " + "; ".join(live_reasons))
        elif cfg.live_enabled:
            raise BotRefused("live_enabled needs mode live; paper and analyze never send live orders")
        if getattr(sender, "bot_mode", None) != cfg.mode:
            raise BotRefused(f"sender is for {getattr(sender, 'bot_mode', None)!r} but bot mode is {cfg.mode!r}")
        if not api_key:
            raise ValueError("bot needs an API key")
        self.cfg = cfg
        if cfg.product == "auto":
            raise BotRefused("product is 'auto' and was not resolved: load the config with load_bot_config")
        self._vwap_provider = vwap_provider  # buyer-initiated VWAP per symbol; None = not available
        self.vwap_tick = vwap_tick           # called by the runner between cycles to poll quotes
        self._buyer_share_provider = buyer_share_provider  # buyer share of volume per symbol (buyer mode)
        self._depth_provider = depth_provider              # depth reply per symbol (peg mode)
        self._entries_ok_last: bool = False                # entries were open at the last cycle
        self._strategies = list(strategies)
        self._bars = bars
        self._audit = audit
        self._read_funds = read_funds
        self._limits = limits
        self._kill = kill
        self._safe = safe
        self._halt = halt
        self.state = state or RiskState()
        self._funds = 0.0
        self._alerted: set = set()   # keys of conditions already alerted (see _alert_once)
        self._parents: Dict[str, _Parent] = {}
        self._positions: Dict[str, Position] = {}
        self._last_bar: Dict[str, Dict[str, Any]] = {}  # last closed bar per symbol, used during a feed outage
        self.recon: Optional[ReconGate] = None  # set by run_startup_recon; None = not yet run (entries blocked)
        self._exit_cfg = ExitConfig(breakeven_r=cfg.breakeven_r, trail_mult=cfg.trail_mult)
        self._done: set = set()
        # Cycle keys already opened (one parent per HTF cycle). Kept across days and restarts,
        # so an old HTF cycle can never be opened again with a second full-size quantity.
        self._cycle_done: set = set()
        # Owner tree (2026-11-20): unfilled shares of closed HTF OCLs, per MTF setup, carried into the next HTF OCL.
        self._mtf_carry: Dict[str, int] = {}
        self.alerts = alerts                     # CRITICAL/WARNING go here; None = audit log only
        self._booked: Dict[str, float] = {}       # notional added to open exposure, per position key
        self._marks: Dict[str, float] = {}        # mark-to-market P&L each open position has added to daily P&L
        self._cycle_no = 0                        # cycle counter, used to age the last known bar
        hh, mm = (int(x) for x in cfg.square_off_time.split(":"))
        from datetime import time as _time
        self._square_off_at = _time(hh, mm)       # owner 2026-11-25: no new entries from here (all products)
        fh, fm = (int(x) for x in cfg.mis_flatten_time.split(":"))
        self._flatten_at = _time(fh, fm)          # owner 2026-11-25: MIS squared off from here
        self._policy = {"block_entries": False, "flatten": False}
        self._pnl_day = None                      # day the realized P&L counters belong to
        self._pnl_store = pnl_store               # persists counters across restarts; None = in-memory only
        self._exit_held_qty: Optional[int] = None  # held qty of the exit being sent (read by _child_gate)
        self._stops = stops                        # broker SL-M stops: place / status / cancel (None = paper)
        # (symbol, exchange) -> signed net qty the broker holds, None if unreadable. Read before a stop that
        # the broker rejected or cancelled is placed again.
        self._broker_held = broker_held
        self._stop_lost: set = set()               # keys whose broker stop was rejected or cancelled outside the bot
        self._margin_check = margin_check          # broker margin for a 1-share order, read once a day per stock
        self._margin_store = margin_store if margin_store is not None else DailyMarginStore(None)
        self._order_details = order_details if order_details is not None else OrderDetailStore(None)
        self._mtf_holdings = mtf_holdings          # broker position book reader for the MTF holdings sync
        # (symbol, exchange) -> broker quote reply. None = no exchange choice (NSE, as before).
        self._quote_provider = quote_provider
        self._mtf_synced_day = None                # trade day of the last sync that matched the broker
        self._mtf_issues: List[str] = []           # mismatches from the last sync; any issue blocks MTF
        self._mtf_pct: Optional[float] = None      # borrowed / MTF holdings value, from the last sync
        self._mtf_held_value = 0.0
        self._book_day = None                      # trade day of the saved book: interest days owed after a restart
        self._mtf_read_ok = False                  # the last broker holdings read succeeded today
        self._pos_store = position_store           # restart-safe position book (None = in-memory only)
        self._entry_guard = entry_guard            # re-checked every cycle in live
        self._calendar = calendar                  # None = no holiday check (paper keeps its old behaviour)
        self._faults: set = set()                  # ("stop"|"partial", key): entries and slicing blocked while any exists
        self._restored_day = None                  # day of a restored book (keeps marks and done set on first cycle)
        # Pre-gate: capital-protection checks BEFORE the risk gate (calendar, blackout, gap,
        # handoff contract, stress/VaR, auction window, feed health). Exits bypass it; it can
        # only refuse, never approve.
        # Caps come from risk_limits.yaml through ``limits``, not from a bare
        # PreGateConfig(). With defaults, max_sector_pct/max_beta were permanently
        # None, so the book-level checks could never run in production even though
        # they were tested. Unset stays None, and the check refuses when enabled -
        # this only makes the operator's setting reachable.
        self._cycle_loss_ceiling = cycle_loss_ceiling  # None = not set = no cycle order (fail closed)
        # Owner 2026-11-19: planned risk at the HTF stops across ALL open cycles (all symbols) may not exceed this
        # fraction of equity. None = not set = no new ladder order (fail closed).
        self._cycle_portfolio_loss_ceiling = cycle_portfolio_loss_ceiling
        # Owner tree (2026-11-20): symbol cap in percent (4). Set = tree mode: each symbol's allocation comes from
        # the portfolio allocator over the screen's symbols (5 % portfolio, 4 % per symbol). None = old ladder path.
        self._cycle_symbol_cap_pct = cycle_symbol_allocation_pct
        self._alloc_map: Dict[str, float] = {}
        self._pre_gate = pre_gate if pre_gate is not None else PreGate(
            PreGateConfig(
                max_sector_pct=getattr(limits, "max_sector_pct", None),
                max_beta=getattr(limits, "max_beta", None),
                max_cvar=getattr(limits, "max_cvar", None),
                max_drawdown=getattr(limits, "max_drawdown", None),
            ))
        # Quote-feed health. One counter per symbol; a latched PAUSED symbol blocks
        # new entries for that symbol only. Exits are never blocked by it.
        self.feed_health = feed_health if feed_health is not None else FeedHealthBook()
        # MultiTimeframeBars shared with the strategies. Its per-interval history counts are closed and
        # logged once per cycle (close_history_cycle). None = not counted (paper runner, tests).
        self._history_feed = history_feed
        self._executor = PovExecutor(
            gate=self._child_gate, sender=sender, api_key=api_key, audit=audit, pov=cfg.pov,
            on_refused=self._alert,
        )
        # 15 s peg model, separate from the 5 min POV sizing. Owns the verifier and the peg allotments.
        self._peg = PegSlicer(
            cfg=cfg, executor=self._executor, verifier=peg_verifier, depth_provider=depth_provider,
            make_child=PovExecutor.make_child, log=self._log, alert=self._alert, close=self._close,
            book=self._book_child, add_fault=self._faults.add,
        )

    # --- gate used by the POV executor for every child ---
    def _child_gate(self, intent: TradeIntent):
        held = self._exit_held_qty if intent.kind == "exit" else None
        return check_intent(
            intent, self.state, self._limits, self._kill, self._safe,
            available_funds=self._funds, halt=self._halt, held_qty=held,
        )

    def _log(self, kind: str, **payload: Any) -> None:
        self._audit.append(kind, payload)

    def close_history_cycle(self) -> None:
        """Close the history-call counter for the cycle just run and log it as ``history_feed``.

        Counts only; it never changes a trade decision. Never raises: a logging problem must not stop the loop.
        """
        if self._history_feed is None:
            return
        try:
            summary = self._history_feed.finish_cycle()
        except Exception as exc:  # noqa: BLE001 - counting must never stop the loop
            self._log("history_feed_error", error=repr(exc))
            return
        self._log("history_feed", **summary)

    def _alert(self, level: str, message: str) -> None:
        self._log("alert", level=level, message=message)
        if self.alerts is not None:
            self.alerts.emit(level, "strategy_bot", message)

    def _alert_once(self, key: str, level: str, message: str) -> None:
        """Alert once per condition until it clears (Phase 3, items 3-6). No alert storm each cycle."""
        if key in self._alerted:
            return
        self._alerted.add(key)
        self._alert(level, message)

    def _clear_alert(self, key: str) -> None:
        self._alerted.discard(key)

    def _roll_day(self, now: datetime) -> None:
        """New trading day: daily and per-strategy realized P&L start again at zero."""
        if self._pnl_day == now.date():
            return
        keep = self._pnl_day is None and self._restored_day == now.date()
        prev_day = self._pnl_day or self._book_day  # the last day the book was accounted for
        self._pnl_day = now.date()
        self.state.daily_pnl = 0.0
        self.state.strategy_pnl = {}
        if not keep:  # a restored book from today keeps its marks and parents done today
            self._marks = {}
            self._done.clear()
        self._restore_counters(now)
        if not keep:  # a restart on the same day must not charge the same days twice
            # Brokers charge weekends too: Friday to Monday is three calendar days of interest.
            self._accrue_mtf_interest((now.date() - prev_day).days if prev_day else 0)
        self._persist_positions()
        self._log("pnl_day_reset", day=now.date().isoformat(), restored=keep)

    def _restore_counters(self, now: datetime) -> None:
        """Restart-safe counters: reload today's P&L from the store if it is newer.

        A process restart must not forget the morning's losses (AGENTS gap, fixed 2026-11-11).
        After restore, the kill switch is tripped again if the stored day already breached.
        """
        if self._pnl_store is None:
            return
        stored = self._pnl_store.load(now.date())
        if stored is None:
            return
        restored = stored["daily_pnl"]
        if abs(restored) > abs(self.state.daily_pnl) or \
                sum(abs(v) for v in stored["strategy_pnl"].values()) > \
                sum(abs(v) for v in self.state.strategy_pnl.values()):
            self.state.daily_pnl = stored["daily_pnl"]
            self.state.strategy_pnl = dict(stored["strategy_pnl"])
            self._log("pnl_counters_restored", daily_pnl=self.state.daily_pnl)
            limit = self._limits.max_daily_loss
            if limit is not None and self.state.daily_pnl <= -abs(float(limit)) and not self._kill.active:
                self._kill.trip(f"restored daily loss {self.state.daily_pnl:.2f} at or past limit",
                                source="automatic")
                self._alert("CRITICAL", "restored daily loss at limit: kill switch on")

    def _persist_counters(self) -> None:
        if self._pnl_store is not None and self._pnl_day is not None:
            self._pnl_store.save(self._pnl_day, self.state.daily_pnl, self.state.strategy_pnl)

    def _record_pnl(self, strategy: str, realized: float) -> None:
        """Add a realized P&L amount. Trips the kill switch when the daily loss limit is reached."""
        self.state.daily_pnl += realized
        self.state.strategy_pnl[strategy] = self.state.strategy_pnl.get(strategy, 0.0) + realized
        self._log("pnl_realized", strategy=strategy, amount=round(realized, 2),
                  daily_pnl=round(self.state.daily_pnl, 2))
        self._persist_counters()
        limit = self._limits.max_daily_loss
        if limit is not None and self.state.daily_pnl <= -abs(float(limit)):
            if not self._kill.active:
                self._kill.trip(f"daily loss {self.state.daily_pnl:.2f} reached limit {abs(float(limit)):.2f}",
                                source="automatic")
            self._alert("CRITICAL", "daily loss limit reached: kill switch on, no new entries")

    def run_startup_recon(self, fetch_broker_positions, *, require_broker: bool = False) -> ReconGate:
        """Call once at startup, after restoring state. Entries stay blocked until it allows them.

        fetch_broker_positions None in paper mode gives "skipped" (entries allowed). Live must pass a reader."""
        self.recon = startup_reconcile(_BotBook(self), fetch_broker_positions,
                                       audit=self._audit, require_broker=require_broker)
        self._log("startup_recon", status=self.recon.status, mismatches=self.recon.mismatches,
                  error=self.recon.error)
        if not self.recon.entries_allowed:
            # Phase 2 (audit items 3, 4): entries stay blocked, but the owner must see why.
            detail = f" ({self.recon.error})" if self.recon.error else ""
            self._alert("CRITICAL", f"startup reconciliation {self.recon.status}{detail}: "
                                    "new entries blocked; exits still run. Check the broker positions.")
        return self.recon

    def _entries_allowed(self) -> bool:
        return self.recon is not None and self.recon.entries_allowed

    def _refresh_limits(self, now: datetime, report: Dict[str, Any]) -> None:
        """Re-read config/risk_limits.yaml each cycle (audit fix 5, 2026-11-26).

        The dashboard writes the owner's caps to that file; a running bot must
        see them on the next cycle, not after a restart. Only the live runner
        sets cfg.limits_path; without it the injected limits are trusted (tests,
        paper mode). A change is logged; an unreadable file leaves the limits
        as they were (the gate's own owner-limits read still fails closed)."""
        if not self.cfg.limits_path:
            return
        try:
            fresh = RiskLimits.from_yaml(self.cfg.limits_path)
        except Exception as exc:
            self._log("limits_refresh_failed", error=repr(exc))
            return
        if fresh != self._limits:
            self._log("limits_refreshed", new={k: getattr(fresh, k) for k in
                                              ("max_order_quantity", "max_daily_loss",
                                               "max_open_exposure", "blocked")
                                              if getattr(fresh, k, None) is not None})
            self._limits = fresh

    # --- one cycle ---
    def cycle(self, now: datetime) -> Dict[str, Any]:
        epoch = now.timestamp()          # true epoch, for the peg timing (an aware clock keeps it exact)
        now = naive_ist(now)             # naive IST for the bars and the screen (audit 2026-11-26)
        cycle_mono = time.monotonic()    # for bar_read_time: each symbol's read uses the time it actually happens
        report: Dict[str, Any] = {"time": now.isoformat(), "parents_opened": 0, "children_sent": 0,
                                  "skipped": []}
        self._cycle_no += 1
        self._peg.start_cycle(epoch)
        self._roll_day(now)
        self._refresh_limits(now, report)
        self._update_session_policy(now, report)
        self._check_broker_stops()
        self._resync_stops()
        if not live_feed_approved(self.cfg.data_sources_path):
            self._log("cycle_skipped", reason="live data source not approved (data_sources.yaml)")
            self._alert_once("feed", "CRITICAL", "live data source not approved: this cycle is skipped")
            report["skipped"].append("data source not approved")
            if self._positions:
                # No bars means no stop checks. Open positions are unmanaged until the source is approved.
                self._log("positions_unmanaged", count=len(self._positions), keys=list(self._positions))
                self._alert("CRITICAL", f"{len(self._positions)} open position(s) unmanaged: "
                                        "live data source not approved")
            return report

        self._funds = self._safe_funds()
        self._clear_alert("feed")
        symbols = read_screen(self.cfg.screen_path, now, self.cfg.max_screen_age_minutes,
                              allow_sandbox_band=self.cfg.mode == "analyze")
        self._log("screen", count=len(symbols), symbols=[s["symbol"] for s in symbols])
        self._alloc_map = self._compute_alloc_map([s["symbol"] for s in symbols]) if self._tree_mode() else {}

        bars_cache: Dict[str, Any] = {}
        guard_ok = self._run_entry_guard()
        entries_ok = self._entries_allowed() and guard_ok and not self._faults
        self._entries_ok_last = entries_ok  # the peg tick places nothing unless entries are open
        if not entries_ok:
            if not self._entries_allowed():
                reason = "startup recon not allowed entries"
            elif not guard_ok:
                reason = "entry guard refused"
            else:
                reason = "open fault: " + ", ".join(sorted(f"{a}:{b}" for a, b in self._faults))
            self._log("entries_blocked", reason=reason, status=getattr(self.recon, "status", "not run"))
            report["skipped"].append("entries blocked: " + reason)
            symbols = []
        for item in symbols:
            sym = item["symbol"]
            df = self._bars.bars(sym, bar_read_time(now, cycle_mono, time.monotonic()))
            if df is None:
                # A symbol with no fresh bars is a FEED failure, not a quiet market.
                # Count it: enough consecutive misses latch PAUSED for this symbol
                # and the pre-gate then refuses its entries. Exits are unaffected.
                self.feed_health.record_failure(sym, "no fresh bars")
                detail = str(getattr(self._bars, "last_reason", "") or "")  # why the bar reader gave nothing
                report["skipped"].append(f"{sym}: no fresh bars")
                self._log("symbol_skipped", symbol=sym, reason="no fresh bars", detail=detail)
                continue
            self.feed_health.record_success(sym)
            bars_cache[sym] = df
            self._remember_bar(sym, df)
            stats = self._bars.daily_stats(sym, now)
            if stats is None:
                report["skipped"].append(f"{sym}: no daily stats")
                self._log("symbol_skipped", symbol=sym, reason="no daily stats")
                continue
            for strat in self._strategies:
                self._scan(strat, sym, df, item["circuit_pct"], stats, now, report)

        self._manage_exits(bars_cache, now, report)
        if entries_ok:
            self._slice_parents(bars_cache, now, report)
        report["peg_15s"] = self._peg.drain_report()  # what the 15 s pegs did since the last cycle
        self._mark_positions_to_market(bars_cache, now, report)
        return report

    def _mark_positions_to_market(self, bars_cache: Dict[str, Any], now: datetime,
                                  report: Dict[str, Any]) -> None:
        """Open positions join daily and per-strategy P&L at their last closed-bar mark, every cycle.

        Each position remembers the mark it last added (self._marks). Each cycle only the change
        is added, for that position alone, so a falling book trips the daily loss limit before a
        stop realizes the loss. A mark is reversed when the position's average entry changes or
        the position closes (fixed 2026-11-15: the old code double-counted closed trades and
        added every change to the strategy counter once per open position).
        """
        for key, pos in self._positions.items():
            df = bars_cache.get(pos.symbol)
            if df is None:
                continue  # no fresh mark without bars: keep the previous mark
            px = float(df["close"].iloc[-2])  # last closed bar
            sign = 1.0 if pos.side == "BUY" else -1.0
            new_mark = sign * (px - pos.entry) * pos.qty
            delta = new_mark - self._marks.get(key, 0.0)
            self._marks[key] = new_mark
            if abs(delta) < 0.005:
                continue
            self._apply_mark_delta(pos.strategy, delta)
            self._log("mtm_update", key=key, mark=round(new_mark, 2), delta=round(delta, 2))
        limit = self._limits.max_daily_loss
        if limit is not None and self.state.daily_pnl <= -abs(float(limit)) and not self._kill.active:
            self._kill.trip(f"daily loss incl. unrealized {self.state.daily_pnl:.2f} "
                            f"reached limit {abs(float(limit)):.2f}", source="automatic")
            self._alert("CRITICAL", "daily loss limit (mark-to-market) reached: kill switch on")
        self._persist_counters()
        self._persist_positions()

    def _safe_funds(self) -> float:
        try:
            value = float(self._read_funds())
            if value > 0:
                self._clear_alert("funds")
                return value
            reason = "available cash is zero"
        except Exception as exc:
            reason = f"available cash could not be read ({type(exc).__name__})"
        # No funds known: entries are refused. Phase 2 (item 4): say so, once, until cash is read again.
        self._alert_once("funds", "CRITICAL", f"{reason}: new entries refused")
        return 0.0

    def _read_bars(self, sym: str, now, exchange: str):
        """Bars for a position or pending entry on its own exchange. NSE keeps the old call."""
        if exchange == "NSE":
            return self._bars.bars(sym, now)
        return self._bars.bars(sym, now, exchange=exchange)

    def _entry_exchange(self, sym: str):
        """Best-quote exchange for a new long entry (owner rule, 2026-11-25). Never raises."""
        quotes = {}
        for exchange in ("NSE", "BSE"):
            try:
                quotes[exchange] = quote_from_reply(self._quote_provider(sym, exchange))
            except Exception:  # noqa: BLE001 - one failed quote must not stop the bot
                quotes[exchange] = quote_from_reply(None)
        return choose_entry(quotes["NSE"], quotes["BSE"])

    def _gate_entry(self, key: str, sig: dict, strat, sym: str, circuit_pct: float, stats, now,
                    ref_price: float, risk_fraction: Optional[float] = None,
                    equity: Optional[float] = None) -> Optional[TradeIntent]:
        """Lot check, pre-gate and the full risk gate for one new parent. Returns the sized intent or None (logged)."""
        if self._policy["block_entries"]:
            self._log("parent_skipped", strategy=strat.name, symbol=sym,
                      reason=f"at or after square-off {self._square_off_at.isoformat()}: no new entries")
            return None
        if self.cfg.product == "CNC" and str(sig.get("side", "")).upper() == "SELL":
            self._log("parent_skipped", strategy=strat.name, symbol=sym,
                      reason="CNC is delivery: no short (SELL) entries")
            return None
        lot = stats.get("lot_size", 1)
        if not isinstance(lot, (int, float)) or lot < 1 or int(lot) != lot:
            self._log("parent_skipped", strategy=strat.name, symbol=sym, reason=f"bad lot size {lot!r}")
            return None
        if self._quote_provider is not None:
            choice = self._entry_exchange(sym)
            self._log("exchange_choice", strategy=strat.name, symbol=sym, exchange=choice.exchange,
                      price=choice.price, reason=choice.reason)
            if choice.exchange is None:
                self._log("parent_skipped", strategy=strat.name, symbol=sym, reason=choice.reason)
                return None
            # BSE entries are allowed (review gap 1, 2026-11-26). Stops, stop modifies and exits
            # already pass the position's exchange (slice 3), so the protection goes to BSE too.
        # Pre-gate (capital protection): calendar, handoff contract, auction window and
        # feed health. The overnight gap and stress/VaR checks run inside gate_signal on
        # the real intent (proper ref price + size).
        sig_side = "SELL" if str(sig.get("side", "")).upper() == "SELL" else "BUY"  # shorts get a SELL pre-gate
        pre = self._pre_gate.check(
            TradeIntent(intent_id=f"{key}-PRE", strategy_id=strat.name, symbol=sym,
                        side=sig_side, qty=1, ref_price=ref_price, kind="entry",
                        prev_close=None, trade_day=now.date(), product=self.cfg.product),
            now=now, feed_book=self.feed_health,
        )
        if not pre.ok:
            self._log("pre_gate_refused", key=key, reasons=list(pre.reasons))
            return None
        res = gate_signal(
            sig, symbol=sym, strategy_id=strat.name,
            equity=self._funds if equity is None else equity,
            risk_fraction=self.cfg.risk_per_trade if risk_fraction is None else risk_fraction,
            state=self.state, limits=self._limits,
            kill=self._kill, safe=self._safe, halt=self._halt, available_funds=self._funds,
            adv_shares=stats["adv_shares"], prev_close=stats["prev_close"],
            circuit_pct=circuit_pct, asm_gsm=False, trade_day=now.date(), lot_size=int(lot),
            pre_gate=self._pre_gate, now=now, feed_book=self.feed_health,
            product=self.cfg.product,
        )
        self._log("parent_gate", key=key, approved=res.ok, reason=res.reason)
        if not res.ok or res.intent is None:
            return None
        product, why, funded = self._entry_product(res.intent)
        if self.cfg.margin is not None and self.cfg.margin.enabled:
            self._log("margin_choice", key=key, symbol=sym, product=product, reason=why)
        if product != res.intent.product or funded != res.intent.funded_pct:
            return _dc_replace(res.intent, product=product, funded_pct=funded)
        return res.intent

    def _entry_product(self, intent: TradeIntent) -> Tuple[str, str, float]:
        """(product, reason, funded share). MTF only with a broker sync today, the limit, and today's stored reading."""
        if intent.trade_day is not None:
            self._ensure_mtf_sync(intent.trade_day)   # the broker's MTF amount counts toward the limit, so sync first
        notional = float(intent.qty) * float(intent.ref_price)
        product, why = choose_product(intent.product, intent.side, notional, self._mtf_borrowed_inr(), self.cfg.margin)
        if product != MTF:
            return product, why, 0.0
        return self._verify_margin(intent)

    def _verify_margin(self, intent: TradeIntent) -> Tuple[str, str, float]:
        """MTF only with a readable broker holdings book today and a stored reading for this stock today."""
        day = intent.trade_day
        if day is None:
            return "CNC", "margin not used: no trade day on the order", 0.0
        if self._mtf_synced_day != day:
            return "CNC", "margin not used: MTF holdings not synced today", 0.0
        if not self._mtf_read_ok:
            return "CNC", "margin not used: MTF holdings could not be read from the broker today", 0.0
        rec = self._margin_record(intent.symbol, float(intent.ref_price), day)
        if not rec.get("available"):
            return "CNC", f"margin not used: {rec.get('reason', 'not available')}", 0.0
        funded = float(rec["funded_pct"])
        return MTF, f"margin funded {funded:.0%} (today's broker reading)", funded

    def _ensure_mtf_sync(self, day) -> None:
        """Sync with the broker's MTF holdings once per trade day, before any MTF decision."""
        if self._mtf_synced_day == day or self._mtf_holdings is None:
            return
        self.sync_mtf_holdings(day)

    def _prefetch_margin(self, sym: str, df, day) -> None:
        """Every screened stock gets today's reading, not only the stocks that produce a signal."""
        m = self.cfg.margin
        if m is None or not m.enabled or self.cfg.product != "CNC" or self._margin_check is None:
            return
        try:
            ref = float(df["close"].iloc[-2])
        except Exception:  # noqa: BLE001 - no usable price means no reading today; the stock is simply not funded
            return
        if math.isfinite(ref) and ref > 0:
            self._margin_record(sym, ref, day)

    def _margin_record(self, symbol: str, ref_price: float, day) -> Dict[str, Any]:
        """Today's broker reading for this stock. Fetched at most once per trade day, then stored."""
        rec = self._margin_store.get(symbol, day)
        if rec is not None:
            return rec
        rec = self._fetch_margin_record(symbol, ref_price, day)
        self._margin_store.put(symbol, day, rec)
        self._log("margin_reading", symbol=symbol, available=rec["available"],
                  funded=rec["funded_pct"], reason=rec["reason"])
        return rec

    def _fetch_margin_record(self, symbol: str, ref_price: float, day) -> Dict[str, Any]:
        if self._margin_check is None:
            return {"available": False, "funded_pct": 0.0, "reason": "no broker margin check configured"}
        one = TradeIntent(intent_id=f"MARGIN-{symbol}-{day.isoformat()}", strategy_id="margin_reading",
                          symbol=symbol, side="BUY", qty=1, ref_price=ref_price, kind="entry",
                          prev_close=None, trade_day=day, product=MTF)
        try:
            reply = self._margin_check(one)
        except Exception as exc:  # noqa: BLE001 - a failed reading must never reach the order path
            return {"available": False, "funded_pct": 0.0, "reason": f"broker margin check failed ({type(exc).__name__})"}
        funded, reason = funded_share(reply, ref_price, self.cfg.margin.max_leverage)
        if funded is None:
            return {"available": False, "funded_pct": 0.0, "reason": reason}
        return {"available": True, "funded_pct": round(funded, 6), "reason": reason}

    def sync_mtf_holdings(self, day) -> None:
        """Read the broker's MTF holdings for this day. A mismatch is reported and the broker's amount is used.
        Only a holdings book that cannot be read blocks MTF."""
        self._mtf_synced_day = day
        try:
            broker = parse_mtf_rows(self._mtf_holdings())
        except Exception as exc:  # noqa: BLE001 - an unreadable book blocks MTF; it never guesses
            self._mtf_read_ok = False
            self._mtf_issues = [f"broker holdings unreadable ({type(exc).__name__})"]
            self._log("mtf_sync", ok=False, issues=self._mtf_issues)
            self._alert("CRITICAL", "MTF holdings could not be read from the broker: MTF entries blocked today")
            return
        self._mtf_read_ok = True
        ours: Dict[str, int] = {}
        for pos in self._positions.values():
            if pos.product == MTF:
                ours[pos.symbol] = ours.get(pos.symbol, 0) + int(pos.qty)
        _ok, issues, value = reconcile_mtf(ours, broker)
        borrowed = self._mtf_borrowed_actual()
        self._mtf_issues = issues
        self._mtf_held_value = value
        self._mtf_pct = (borrowed / value) if value > 0 else None
        self._log("mtf_sync", ok=_ok, issues=issues, borrowed=round(borrowed, 2), held_value=round(value, 2),
                  mtf_pct=None if self._mtf_pct is None else round(self._mtf_pct, 4))
        if issues:
            self._alert("WARNING", "MTF holdings differ from the broker (" + "; ".join(issues[:3])
                        + "): MTF continues on the broker's amount; check unmanaged positions")

    def _mtf_borrowed_actual(self) -> float:
        """Borrowed amount of the open MTF positions: quantity x entry x funded share."""
        return float(sum(p.qty * p.entry * p.funded_pct for p in self._positions.values() if p.product == MTF))

    def _accrue_mtf_interest(self, days: int = 1) -> float:
        """Charge interest for `days` calendar days on each open MTF position's borrowed amount (12% a year)."""
        if days <= 0:
            return 0.0
        m = self.cfg.margin
        if m is None or m.annual_rate is None:
            return 0.0
        total = 0.0
        for pos in self._positions.values():
            if pos.product != MTF or pos.funded_pct <= 0:
                continue
            interest = mtf_daily_interest(pos.qty * pos.entry * pos.funded_pct, m.annual_rate) * days
            if interest > 0:
                self._record_pnl(pos.strategy, -interest)
                total += interest
        return total

    def _mtf_borrowed_inr(self) -> float:
        """Borrowed total at full notional: open MTF positions plus unfilled MTF parents."""
        open_ = sum(p.qty * p.entry for p in self._positions.values() if p.product == MTF)
        pending = sum(p.remaining * float(p.intent.ref_price)
                      for p in self._parents.values() if p.intent.product == MTF)
        # The broker's MTF amount counts too: unmanaged MTF stock at the broker uses the same limit.
        held = self._mtf_held_value if self._mtf_read_ok else 0.0
        return float(max(open_ + pending, held))

    def _product_of(self, pos: Position) -> str:
        """A position's own order product. Positions saved before the field existed use the bot's product."""
        return pos.product or self.cfg.product

    def _scan(self, strat, sym, df, circuit_pct, stats, now, report) -> None:
        self._prefetch_margin(sym, df, now.date())
        if getattr(strat, "is_cycle", False):
            self._scan_cycle(strat, sym, df, circuit_pct, stats, now, report)
            return
        try:
            sig = (strat.signal_for(sym, df, now) if hasattr(strat, "signal_for")
                   else strat.signal(df))
        except Exception as exc:
            self._log("strategy_error", strategy=strat.name, symbol=sym, error=repr(exc))
            return
        if sig is None:
            return
        if str(sig.get("side", "")).upper() != "BUY":
            self._log("long_only_refused", strategy=strat.name, symbol=sym, side=str(sig.get("side")))
            return
        if not isinstance(sig.get("atr"), (int, float)) or float(sig["atr"]) <= 0:
            self._log("parent_skipped", strategy=strat.name, symbol=sym, reason="no ATR in signal")
            return
        key = f"{sym}|{strat.name}|{str(sig.get('side'))}|{sig.get('time')}"
        if key in self._parents or key in self._done:
            return
        intent = self._gate_entry(key, sig, strat, sym, circuit_pct, stats, now,
                                  ref_price=float(df["close"].iloc[-2]))
        if intent is None:
            return
        self.state.seen_ids.add(intent.intent_id)
        self._done.add(key)
        _, stop, target = levels_from_signal(sig)
        self._parents[key] = _Parent(key=key, intent=intent, remaining=intent.qty,
                                     circuit_pct=circuit_pct, stop=stop, target=target,
                                     atr=float(sig["atr"]), strategy=strat.name,
                                     adv_shares=stats["adv_shares"], prev_close=stats["prev_close"])
        report["parents_opened"] += 1

    @staticmethod
    def _cycle_key(strat, sym: str, res) -> Optional[str]:
        """One key per HTF cycle: the HTF bar that touched the OCL key identifies the cycle."""
        if res.htf_key_time is None:
            return None
        return f"{sym}|{strat.name}|BUY|cycle|{res.htf_key_time}"

    def _scan_cycle(self, strat, sym, df, circuit_pct, stats, now, report) -> None:
        """Cycle rules (owner 2026-11-19; rules doc sections 11 and 14; plan P3).

        One parent per HTF cycle. Each LTF event from the replay (aggressive touch, conservative touch,
        stop-out) goes through the risk ladder (strategies/risk_ladder.py). The ladder sizes each new order
        at its own price against the HTF OCL low, and the full risk gate must approve it. The gate sees the
        whole order (fresh shares plus carried shares). Only events on the newest closed LTF bar can act
        (freshness); older events are skipped. The HTF OCL low is the stop for every order."""
        cfg_tree = self._tree_mode()  # bot configured with a symbol cap (owner tree)
        alloc = self._alloc_map.get(sym) if cfg_tree else None
        try:
            view = strat.cycle_for(sym, now, allocation_pct=alloc) if cfg_tree else strat.cycle_for(sym, now)
        except Exception as exc:
            self._log("strategy_error", strategy=strat.name, symbol=sym, error=repr(exc))
            return
        if view is None or not view.results:
            # feed_reason: why the bars were not usable ("mtf:bad_status" etc.); "" = bars were fine, no setup.
            feed_reason = strat.feed_reason() if hasattr(strat, "feed_reason") else ""
            self._log("cycle_status", strategy=strat.name, symbol=sym, status="no_view", mode=None,
                      feed_reason=feed_reason)
            return
        cur = view.results[-1]
        # One line per strategy and symbol per cycle: why a setup did or did not act.
        self._log("cycle_status", strategy=strat.name, symbol=sym, status=cur.status,
                  mode=getattr(cur, "mode", None), htf_key_time=str(getattr(cur, "htf_key_time", None)),
                  entries=len(getattr(cur, "entries", ()) or ()))
        tree_mode = any(r.tree_decisions for r in view.results)
        mtf_id = self._mtf_id(view)
        if tree_mode:  # the carry pool belongs to the newest MTF setup only
            self._mtf_carry = {k: v for k, v in self._mtf_carry.items() if k == mtf_id}
        for old in view.results[:-1]:  # earlier HTF cycles have ended
            old_key = self._cycle_key(strat, sym, old)
            if old_key is not None and old_key in self._parents:
                self._close_htf(old_key, mtf_id if tree_mode else None,
                                "HTF cycle ended: unfilled quantity carried to the next HTF OCL" if tree_mode
                                else "HTF cycle ended: unfilled quantity dropped")
        key = self._cycle_key(strat, sym, cur)
        if key is None:
            return
        if cur.status == "htf_invalidated":
            if key in self._parents:
                self._close_htf(key, mtf_id if tree_mode else None,
                                "HTF invalidated: unfilled quantity carried to the next HTF OCL" if tree_mode
                                else "HTF invalidated: unfilled quantity dropped")
            return
        if cur.mode == "target_pending" and key not in self._parents:
            # Fail closed (rules doc 11.7): no exit rule means no trade. N is set in settings.yaml cycle.target_r.
            self._log("parent_skipped", strategy=strat.name, symbol=sym, reason="target N not set")
            return
        parent = self._parents.get(key)
        if tree_mode and parent is not None and parent.allocation_pct is not None \
                and alloc != parent.allocation_pct:  # tree_mode here = this cycle carries tree decisions
            # Lock (owner tree): an open cycle keeps the allocation it opened with, even if the screen changed.
            view = strat.cycle_for(sym, now, allocation_pct=parent.allocation_pct)
            if view is None or not view.results:
                return
            cur = view.results[-1]
            alloc = parent.allocation_pct
        if parent is None and (key in self._cycle_done or key in self._positions):
            return  # never a second parent for the same HTF cycle
        if parent is None and view.atr is None:
            if cur.events:
                self._log("parent_skipped", strategy=strat.name, symbol=sym, reason="no ATR for cycle")
            return
        ladder = parent.ladder if parent is not None else None
        tree_idx = self._tree_index(cur)  # owner tree (2026-11-20): budgets come from risk_tree.plan
        if tree_mode and cur.events and (alloc is None or alloc <= 0):
            self._log("tree_no_allocation", strategy=strat.name, symbol=sym)  # fail closed
            return
        if tree_mode and tree_idx is None and cur.events:
            self._log("tree_missing", strategy=strat.name, symbol=sym)  # fail closed: no old-ladder fallback
            return
        pool_in = int(self._mtf_carry.get(mtf_id, 0)) if (tree_idx is not None and parent is None and mtf_id) else 0
        if ladder is None:
            if tree_idx is None and self._cycle_loss_ceiling is None:
                if cur.events:  # fail closed: no loss ceiling set, no ladder order
                    self._log("parent_skipped", strategy=strat.name, symbol=sym,
                              reason="cycle loss ceiling not set")
                return
            ladder = RiskLadder(equity=float(self._funds), htf_low=float(cur.htf_low),
                                loss_ceiling=self._cycle_loss_ceiling)
            ladder.carry = pool_in  # shares carried from the closed HTF OCLs of this MTF setup (not consumed yet)
        newest = view.newest_ltf_time
        done = parent.events_done if parent is not None else 0
        for idx in range(done, len(cur.events)):
            kind, ocl_id, price, t = cur.events[idx]
            done = idx + 1
            if t != newest:
                self._log("cycle_event_stale", key=key, event=kind, ocl=ocl_id, time=str(t))
                continue  # freshness: a touch on an older bar never becomes an order
            if kind == "invalidated":
                carried = ladder.invalidate(ocl_id)
                if parent is not None:
                    parent.paused = True  # LTF stop-out: pause slicing until the next LTF touch
                self._log("ladder_invalidated", key=key, ocl=ocl_id, carried=carried)
                continue
            if kind not in ("aggressive", "conservative"):
                continue
            if view.hm_buy_ok is not True:
                # Hilega-Milega buy rule (owner 2026-12-07, MTF only from 2026-12-11): MTF must pass. No new buy touch then.
                self._log("hm_gate_blocked", key=key, trigger=kind, ocl=ocl_id, time=str(t))
                continue
            dec = None
            fraction = None
            if tree_idx is not None:
                dec = tree_idx.get((_TREE_TOUCH[kind], ocl_id, str(t)))
                if dec is None or dec.refused is not None or dec.fraction <= 0:
                    self._log("tree_refused", key=key, trigger=kind, ocl=ocl_id,
                              reason=(dec.refused if dec is not None else "no_decision"))
                    continue
                fraction = dec.fraction
            trial = copy.deepcopy(ladder)
            # Sizing stop (owner 2026-11-20): the ladder uses max(ATR floor, stop + 0.05 % of price); ATR is the view's.
            if tree_idx is not None:
                trial_order = trial.tree_order(ocl_id, price, fraction, view.atr, dec.stage)
            else:
                trial_order = (trial.aggressive_touch(ocl_id, price, view.atr) if kind == "aggressive"
                               else trial.conservative_touch(ocl_id, price, view.atr))
            if trial_order is None:
                if trial.last_refused:  # audit: an order was wanted but the owner loss ceiling refused it
                    self._log("ladder_refused", key=key, trigger=kind, ocl=ocl_id, reason=trial.last_refused,
                              planned_risk_inr=round(trial.planned_risk_inr(), 2),
                              ceiling_inr=round(float(trial.loss_ceiling or 0.0) * float(trial.equity), 2))
                continue  # nothing to size: wrong stage, same OCL, pair not armed, or ceiling
            ok_port, port_used, port_cap = self._portfolio_ceiling_check(
                key, ladder, trial_order.qty, float(price), trial_order.stop)
            if not ok_port:
                self._log("ladder_refused", key=key, trigger=kind, ocl=ocl_id, reason="portfolio_loss_ceiling",
                          planned_risk_inr=round(port_used, 2), ceiling_inr=round(port_cap, 2))
                continue
            total = int(trial_order.qty)
            sl_dist = float(trial_order.stop)  # sizing stop = max(ATR floor, (price - HTF L) + 0.05 % of price)
            # tp_dist is a placeholder that only the gate copies (fix 2026-11-20). Exits come from the parent's
            # stop, target and trail, so a fixed 3R here would look like a real target. 1R keeps it > 0.
            sig = {"side": "BUY", "entry": float(price), "sl_dist": sl_dist, "tp_dist": 1.0 * sl_dist,
                   "atr": view.atr, "time": str(t), "strategy": strat.name}
            # The gate sizes floor(equity * risk / sl_dist). Passing the whole order as the risk
            # fraction makes the gate size exactly `total` shares (tiny margin for float rounding).
            # Owner 2026-11-19 (rule 26): per-order caps CLAMP the child; the rest is carried below.
            # The gate is asked for the capped size, so it approves that size instead of refusing.
            sized = _cap_to_owner_order(total, float(price), self._limits)
            # Liquidity (owner 2026-11-20): at most max_adv_pct of the average daily volume, clamped the same way.
            sized = min(sized, _adv_cap_qty(self._limits.max_adv_pct, stats.get("adv_shares")))
            risk_frac = sized * sl_dist / float(ladder.equity) * (1.0 + 1e-9)
            intent = self._gate_entry(key, sig, strat, sym, circuit_pct, stats, now, ref_price=float(price),
                                      risk_fraction=risk_frac, equity=float(ladder.equity))
            if intent is None or intent.qty < 1:
                continue
            if tree_idx is not None:
                # Owner log details: strategy, the risk % this order was sized on, and its MTF/HTF/LTF levels.
                details = build_details(strat.name, risk_frac * 100.0, dec.context, ltf_budget=dec.fraction)
                order = ladder.tree_order(ocl_id, price, fraction, view.atr, dec.stage, details=details)
                if order is not None and order.carry and parent is None and mtf_id:
                    self._mtf_carry.pop(mtf_id, None)  # the pool is now inside an order, so it is consumed
            else:
                order = (ladder.aggressive_touch(ocl_id, price, view.atr) if kind == "aggressive"
                         else ladder.conservative_touch(ocl_id, price, view.atr))
            if order is None:
                continue  # cannot happen: the trial said yes on the same state
            planned_qty = order.qty
            if int(intent.qty) < order.qty:
                order.qty = int(intent.qty)  # the gate or a cap clamped the order
            if order.qty < planned_qty:
                # Owner 2026-11-19: shares a cap blocks are carried, like unfilled shares (never dropped).
                shortfall = planned_qty - order.qty
                ladder.carry += shortfall
                self._log("ladder_clamp", key=key, trigger=kind, ocl=ocl_id, planned=planned_qty,
                          placed=order.qty, carried=shortfall, price=float(price))
            fresh = max(0, order.qty - order.carry)
            if parent is None:
                parent = _Parent(key=key, intent=intent, remaining=int(order.carry), circuit_pct=circuit_pct,
                                 allocation_pct=alloc,
                                 stop=float(cur.htf_low), target=cur.target, atr=view.atr,
                                 strategy=strat.name, adv_shares=stats["adv_shares"],
                                 prev_close=stats["prev_close"], cycle=True, trail=False, paused=False,
                                 ladder=ladder)
                self._parents[key] = parent
                self._cycle_done.add(key)
                report["parents_opened"] += 1
            parent.remaining += fresh
            parent.paused = False
            parent.ladder = ladder
            if kind == "conservative":
                parent.trail = True  # a conservative touch switches the exit to the ATR trail
            self.state.seen_ids.add(intent.intent_id)
            self._log("ladder_order", key=key, trigger=kind, ocl=ocl_id, qty=order.qty, carry=order.carry,
                      price=float(price), reason=order.reason)
        if parent is None:
            return
        parent.events_done = done
        parent.ladder = ladder
        parent.target = cur.target
        parent.trail = parent.trail or cur.mode == "trail"
        pos = self._positions.get(key)
        if pos is not None:
            pos.target = cur.target
            pos.trail_from_start = parent.trail
        self._persist_positions()

    def _tree_mode(self) -> bool:
        return self._cycle_symbol_cap_pct is not None

    def _compute_alloc_map(self, symbols: List[str]) -> Dict[str, float]:
        """Per-symbol allocation (percent of equity) for this cycle, from the portfolio allocator."""
        if not symbols or self._cycle_portfolio_loss_ceiling is None:
            return {}  # portfolio cap not set: no allocation, so no tree order (fail closed)
        return symbol_allocations(symbols, float(self._cycle_portfolio_loss_ceiling) * 100.0,
                                  float(self._cycle_symbol_cap_pct))

    @staticmethod
    def _tree_index(cur) -> Optional[dict]:
        """(event, ocl id, time text) -> risk_tree decision for the leaf touches. None when the cycle has no tree
        decisions (tree not configured): the old ladder path runs then."""
        if not getattr(cur, "tree_decisions", None):
            return None
        idx = {}
        for d in cur.tree_decisions:
            ev = d.event
            if ev[0] in ("ltf_agg_touch", "ltf_cons_touch") and len(ev) >= 3:
                idx[(ev[0], ev[1], str(ev[2]))] = d
        return idx

    def _portfolio_ceiling_check(self, key: str, ladder, qty: int, price: float,
                                 stop: Optional[float] = None) -> Tuple[bool, float, float]:
        """(allowed, planned risk in use across all open cycles, cap in INR). Fail closed when the cap is unset.
        stop = the order's sizing stop distance (per share); None falls back to price - HTF L."""
        cap = self._cycle_portfolio_loss_ceiling
        used = sum(p.ladder.planned_risk_inr() for p in self._parents.values() if p.ladder is not None)
        if cap is None:
            return False, used, 0.0
        cap_inr = float(cap) * float(ladder.equity)
        dist = (float(price) - float(ladder.htf_low)) if stop is None else float(stop)
        added = int(qty) * dist
        return used + added <= cap_inr + 1e-9, used, cap_inr

    def _pov_for(self, symbol: str, df, side: str) -> Tuple[float, str]:
        """POV fraction for one parent's child. Fixed mode: cfg.pov. Band mode: the VWAP band from
        pov_band.py, using the last closed close. No verified VWAP -> cfg.pov (logged)."""
        if self.cfg.pov_mode not in ("band", "band_buyer", "peg_band_buyer"):
            return self.cfg.pov, "fixed"
        vwap = self._vwap_provider(symbol) if self._vwap_provider is not None else None
        if vwap is None or not vwap > 0:
            self._log("pov_band_fallback", symbol=symbol, reason="no verified buyer VWAP")
            return self.cfg.pov, "fallback"
        b = {**BAND_DEFAULTS, **(self.cfg.pov_band or {})}
        band = BandConfig(
            vwap=float(vwap),
            vwap_ceiling_pct=float(b["vwap_ceiling_pct"]),
            vwap_floor_pct=float(b["vwap_floor_pct"]),
            min_pov_pct=float(b["min_pov"]) * 100.0,
            max_pov_pct=float(b["max_pov"]) * 100.0,
            part_pct=self.cfg.pov * 100.0,
            passthrough_floor=str(b["passthrough_floor"]),
            action=str(side).upper(),
        )
        ltp = float(df["close"].iloc[-2])  # last closed bar
        decision = compute_target_pov_rate(ltp=ltp, config=band)
        self._log("pov_band", symbol=symbol, ltp=ltp, vwap=float(vwap), reason=decision.reason,
                  rate=decision.rate / 100.0)
        return decision.rate / 100.0, decision.reason

    def _slice_volume(self, symbol: str, bar_volume: float) -> Tuple[float, str]:
        """Volume the POV applies to. Buyer mode: last bar volume x buyer share of volume today.
        No share known -> the full bar volume (logged). Other modes: unchanged."""
        if self.cfg.pov_mode not in ("buyer", "band_buyer", "peg_band_buyer"):
            return bar_volume, "volume"
        share = self._buyer_share_provider(symbol) if self._buyer_share_provider is not None else None
        if share is None:
            self._log("pov_buyer_fallback", symbol=symbol, reason="no buyer share yet")
            return bar_volume, "fallback"
        return bar_volume * share, "buyer"

    def _peg_on(self, p: "_Parent") -> bool:
        """Peg applies to BUY entries only. Exits stay MARKET so they always try to fill."""
        return self.cfg.pov_mode == "peg_band_buyer" and p.intent.kind == "entry" and p.intent.side == "BUY"

    def _peg_clear_allotments(self) -> None:
        """Drop every parent's peg allotment: after the cut-off no peg child may be placed."""
        for p in self._parents.values():
            if p.peg is not None:
                p.peg = None

    def peg_slicer_tick(self, now: datetime) -> None:
        """15 s tick between cycles (runner). The PegSlicer places pegs only when entries are open, nothing is
        faulted, the mode is peg and the square-off cut-off has not passed; it spends only each parent's
        allotment for this cycle."""
        if self.cfg.pov_mode != "peg_band_buyer" or not self._entries_ok_last or self._faults:
            return
        # Review W-1 (2026-11-26): decide from the clock now. The saved _policy is set once per cycle,
        # so it could lag the cut-off by a whole cycle (5 min).
        from quant.risk.squareoff import DEFAULT_MIS_CUTOFF
        policy = session_policy(naive_ist(now).time(), getattr(self.cfg, "product", "MIS"),
                                getattr(self, "_square_off_at", DEFAULT_MIS_CUTOFF), getattr(self, "_flatten_at", None))
        if policy.get("block_entries"):  # audit fix 4: no peg buys after the cut-off
            return
        self._peg.tick(self._parents, now)

    def _slice_parents(self, bars_cache: Dict[str, Any], now: datetime, report: Dict[str, Any]) -> None:
        if self._policy["block_entries"]:
            # Audit fix 4 (2026-11-26): entry parents keep slicing only BEFORE the cut-off.
            # Exits never go through here, so the flatten path is unaffected.
            return
        for key, p in list(self._parents.items()):
            if self._faults:
                report["skipped"].append("slicing paused: open fault")
                break  # never add exposure while a stop or a fill is unresolved
            if p.paused:
                continue  # LTF stop-out: no slicing until the next LTF OCL touch (owner rule 11.8)
            p.cycles += 1
            # A cycle parent waits for its next LTF OCL, which can take hours, so the age limit does
            # not apply to it. It ends only when fully filled, or when its HTF cycle is invalidated.
            if p.remaining <= 0 and not p.cycle:
                self._close(key, "fully sliced")
                continue
            if not p.cycle and p.cycles > self.cfg.max_cycles:
                self._close(key, "max cycles reached")
                continue
            if p.remaining <= 0:
                continue  # cycle parent: waits for the next ladder order, closed only at HTF invalidation
            active = None
            slice_intent = p.intent
            ref_px = float(p.intent.ref_price)
            if p.cycle and p.ladder is not None:
                active = p.ladder.active_order()
                if active is None:
                    continue  # every ladder order is filled or closed; the next touch adds one
                ref_px = float(active.price)
                slice_intent = _dc_replace(p.intent, ref_price=ref_px)
            df = bars_cache.get(p.intent.symbol)
            if df is None:
                df = self._read_bars(p.intent.symbol, now, p.intent.exchange)
            if df is None:
                report["skipped"].append(f"{p.intent.symbol}: no bars for slice")
                continue
            if p.intent.kind == "entry":
                pov, why = self._pov_for(p.intent.symbol, df, p.intent.side)
            else:
                pov, why = self.cfg.pov, "exit_fixed"  # exits are never banded, bought-share sized or halted
            if pov <= 0:
                self._log("pov_band_halt", key=key, reason=why)
                continue
            raw_volume = float(df["volume"].iloc[-2])  # last closed bar
            if p.intent.kind == "entry":
                bar_volume, _vol_why = self._slice_volume(p.intent.symbol, raw_volume)
            else:
                bar_volume, _vol_why = raw_volume, "exit_fixed"
            peg_px = None
            peg_bid_qty = 0
            cap = None
            if self._peg_on(p):
                cap = self._entry_price(p, df)[1]
                level = self._peg.price_now(p.intent.symbol, cap)
                peg_px = level[0] if level is not None else None
                peg_bid_qty = level[1] if level is not None else 0
                if level is None and self._peg.status == "unverified":
                    # No high-volume level verified yet: the parent waits, and the 15 s tick checks again.
                    self._log("peg_wait_verify", key=key)
                    self._peg.arm(p, cap, self._executor.child_qty(p.remaining, bar_volume, pov))
                    continue
                if why == "fallback" or _vol_why == "fallback" or peg_px is None:
                    # Single fallback for peg mode: fixed POV on full bar volume, old entry price.
                    self._log("peg_fallback_fixed", key=key, band=why, volume=_vol_why, peg=peg_px is not None)
                    pov = self.cfg.pov
                    bar_volume = raw_volume
                    peg_px = None
            qty = self._executor.child_qty(p.remaining, bar_volume, pov)
            pov_qty = qty  # POV size of this slice, before the ladder and peg caps below (owner log details)
            if self._peg_on(p):
                self._peg.arm(p, cap, qty)  # this cycle's allotment; the 15 s tick spends what is left of it
            if active is not None:
                qty = min(qty, active.unfilled)  # one child belongs to one ladder order
            if qty < 1:
                self._log("child_zero", key=key, remaining=p.remaining, bar_volume=bar_volume)
                continue
            if peg_px is not None:
                qty = min(qty, int(peg_bid_qty * self.cfg.peg_bid_fraction))  # best-bid size cap
                if qty < 1:
                    self._log("peg_thin_bid", key=key, bid_qty=peg_bid_qty)
                    continue
            p.seq += 1
            try:
                if peg_px is not None:
                    outcome, child, sent_qty = self._peg.submit(p, qty, peg_px, cap)
                else:
                    child = PovExecutor.make_child(slice_intent, qty, p.seq)
                    price_type, limit_px = self._entry_price(p, df)
                    outcome = self._executor.submit_child(child, price_type, limit_px)
            except Exception as exc:
                self._close(key, f"child error: {exc!r}")
                continue
            if not outcome.sent:
                self._log("child_not_sent", key=key, reasons=list(outcome.reasons))
                continue
            resp = outcome.response or {}
            status = str(resp.get("status", "")).lower()
            if peg_px is not None and status != "success" and "limit not filled" in str(resp.get("reason", "")) \
                    and not resp.get("partial") and not resp.get("cancel_failed"):
                self._log("peg_unfilled", key=key)  # cancelled cleanly; parent stays open for the next cycle
                continue
            if status != "success":
                filled = int(resp.get("filled_qty") or 0) if resp.get("partial") else 0
                if resp.get("partial") and filled > 0 and resp.get("avg_price"):
                    # Fix 2026-11-20: book the shares that filled; the rest is cancelled (or flagged below).
                    filled = min(filled, qty)
                    self._book_child(p, key, active, filled, ref_px,
                                     {"avg_price": resp.get("avg_price")}, report,
                                     sent_qty=qty, pov_qty=pov_qty)
                    if resp.get("cancel_failed"):
                        self._faults.add(("partial", key))
                        self._alert("CRITICAL", f"{p.intent.symbol}: {filled} booked; the unfilled rest could not be "
                                                "cancelled. Entries blocked until checked with the broker")
                    else:
                        self._log("partial_fill_booked", key=key, filled=filled, unfilled=qty - filled)
                    continue
                if resp.get("partial"):
                    self._faults.add(("partial", key))
                    self._alert("CRITICAL", f"{p.intent.symbol}: partial entry fill with no fill quantity; "
                                            "entries blocked until reconciled with the broker")
                if resp.get("cancel_failed"):
                    self._alert("CRITICAL", f"{p.intent.symbol}: unfilled entry could not be cancelled; check the broker")
                self._close(key, f"order reply not success: {status or 'missing'}; parent halted")
                continue
            self._book_child(p, key, active, qty, ref_px, outcome.response or {}, report,
                             sent_qty=sent_qty if peg_px is not None else qty, pov_qty=pov_qty)

    def _book_child(self, p: _Parent, key: str, active, qty: int, ref_px: float,
                    response: Dict[str, Any], report: Dict[str, Any], sent_qty: Optional[int] = None,
                    pov_qty: Optional[int] = None) -> None:
        """Book shares that filled on one child: parent remaining, ladder order, exposure and position."""
        p.remaining -= qty
        if p.peg is not None:
            p.peg.spent += qty  # shares filled from this cycle's peg allotment
        if active is not None:
            p.ladder.record_fill(active, qty)  # FIFO: this child filled the oldest open ladder order
            if active.details and response.get("orderid"):
                # Sizes for the log: whole ladder order, the POV slice, the slice sent, and what filled.
                self._order_details.put(str(response["orderid"]), {
                    **active.details, "qty": int(qty), "total_qty": int(active.qty),
                    "pov_qty": None if pov_qty is None else int(pov_qty),
                    "slicer_qty": int(sent_qty if sent_qty is not None else qty)})
        # Review P-1 (2026-11-26): book at the worse of the reference and the fill price, so a buy that
        # fills above the reference is not understated. Sent shares count as exposure (conservative).
        try:
            fill_px = float(response.get("avg_price") or 0.0)
        except (TypeError, ValueError):
            fill_px = 0.0
        px = max(float(ref_px), fill_px) if fill_px > 0 else float(ref_px)
        added = qty * px
        self.state.open_notional += added
        self._booked[key] = self._booked.get(key, 0.0) + added  # released by the same amount on exit
        self._record_fill(p, qty, response)
        report["children_sent"] += 1

    def _record_fill(self, p: _Parent, qty: int, response: Dict[str, Any]) -> None:
        """First accepted child opens the position. Later children add quantity.

        Entry is the volume-weighted average fill price. It drives breakeven, the risk unit R and P&L."""
        avg = response.get("avg_price")
        fill = float(avg) if isinstance(avg, (int, float)) and avg > 0 else float(p.intent.ref_price)
        pos = self._positions.get(p.key)
        if pos is None:
            self._positions[p.key] = Position(
                key=p.key, symbol=p.intent.symbol, side=p.intent.side, qty=qty, entry=fill,
                stop=p.stop, target=p.target, atr=p.atr, adv_shares=p.adv_shares,
                prev_close=p.prev_close, circuit_pct=p.circuit_pct, strategy=p.strategy,
                # cycle positions: no breakeven (owner 11.9); ATR trail from entry after a conservative touch
                breakeven_enabled=not p.cycle, trail_from_start=bool(p.cycle and p.trail),
                product=p.intent.product, funded_pct=p.intent.funded_pct, exchange=p.intent.exchange,
            )
            self._log("position_open", key=p.key, qty=qty, entry=fill, stop=p.stop, target=p.target)
        else:
            self._reverse_mark(p.key, pos)  # the old mark used the old average entry
            pos.entry = (pos.entry * pos.qty + fill * qty) / (pos.qty + qty)
            pos.qty += qty
            self._log("position_add", key=p.key, qty=qty, total=pos.qty, avg_entry=round(pos.entry, 4))
        self._sync_broker_stop(p.key)
        self._persist_positions()

    def _remember_bar(self, sym: str, df) -> Dict[str, Any]:
        """Store the last closed bar of a symbol, with the cycle it was seen in. Used only when the feed is down."""
        bar = {"open": float(df["open"].iloc[-2]), "high": float(df["high"].iloc[-2]),
               "low": float(df["low"].iloc[-2]), "close": float(df["close"].iloc[-2]),
               "time": str(df.index[-2]), "cycle": self._cycle_no}
        self._last_bar[sym] = bar
        return bar

    def _holiday_block(self, now: datetime) -> Optional[str]:
        """Runtime holiday check (plan 2026-11-29). Returns the reason to block entries, or None.

        ``now`` is naive IST. A calendar that does not cover today plus 7 days is stale.
        """
        if self._calendar is None:
            return None
        day = now.date()
        if not self._calendar.covers_window(day):
            return f"holiday calendar does not cover {day.isoformat()} plus 7 days: no new entries until it is refreshed"
        if not self._calendar.is_trading_day(day):
            return f"{day.isoformat()} is not an NSE trading day: no new entries"
        return None

    def _update_session_policy(self, now: datetime, report: Dict[str, Any]) -> None:
        """Set the entry block and the MIS flatten for this cycle, and log when either turns on."""
        policy = session_policy(now.time(), self.cfg.product, self._square_off_at, self._flatten_at)
        holiday = self._holiday_block(now)
        if holiday is not None:
            # Holiday or stale calendar: no new entries. Exits and stops keep running.
            policy = dict(policy, block_entries=True)
            self._alert_once(f"holiday-{now.date().isoformat()}", "WARNING", holiday)
        if policy != self._policy:
            self._log("session_policy", **policy, cutoff=self._square_off_at.isoformat(), product=self.cfg.product)
            if policy["flatten"] and self._positions:
                self._alert("WARNING", f"square-off {self._square_off_at.isoformat()} reached: flattening MIS positions")
        self._policy = policy
        if policy["block_entries"]:
            # Audit fix 4 (2026-11-26): the cut-off applies to EVERY new buy, not only new parents.
            # Slicing open entry parents and the 15 s peg tick are new exposure, so they stop too.
            self._peg_clear_allotments()
            report["skipped"].append("entries blocked: at or after square-off time (slicing and peg stopped)")

    def _manage_exits(self, bars_cache: Dict[str, Any], now: datetime, report: Dict[str, Any]) -> None:
        """Check each open position on its last closed bar. Stop, target, breakeven and trail."""
        for key, pos in list(self._positions.items()):
            if pos.exit_halted:
                continue
            df = bars_cache.get(pos.symbol)
            if df is None:
                df = self._read_bars(pos.symbol, now, pos.exchange)
            if df is not None:
                bar = self._remember_bar(pos.symbol, df)
            else:
                # Feed outage: manage the position on the last known closed bar (owner decision 2026-11-10).
                bar = self._last_bar.get(pos.symbol)
                if self._policy["flatten"]:
                    # Audit fix 2 (2026-11-26): MIS square-off must not depend on bars. With no bar at all,
                    # send the market exit at the entry price (MARKET orders do not use it as a limit).
                    if bar is None:
                        self._log("flatten_no_bars", key=key, symbol=pos.symbol)
                        self._send_exit(key, pos, float(pos.entry), "square_off", now, report)
                        continue
                if bar is None:
                    self._log("exit_no_bars", key=key, symbol=pos.symbol, note="no bar ever seen; held")
                    self._alert("WARNING", f"{pos.symbol}: no bar seen; position held")
                    report["skipped"].append(f"{pos.symbol}: no bars to manage position")
                    continue
                age = self._cycle_no - int(bar.get("cycle", self._cycle_no))
                if age > self.cfg.max_outage_cycles and not self._policy["flatten"]:  # fix 2: flatten is not held
                    # Old prices are not used for a stop. The position is held and a person is alerted.
                    self._log("exit_held_stale_bar", key=key, symbol=pos.symbol, bar_time=bar["time"],
                              age_cycles=age, max_outage_cycles=self.cfg.max_outage_cycles)
                    self._alert("CRITICAL", f"{pos.symbol}: bar feed down {age} cycles; exit held, check the position")
                    report["skipped"].append(f"{pos.symbol}: feed down too long, exit held")
                    continue
                self._log("exit_used_last_bar", key=key, symbol=pos.symbol, bar_time=bar["time"], age_cycles=age)
                report["skipped"].append(f"{pos.symbol}: feed down, managed on last known bar")
            if self._policy["flatten"]:
                # Owner 2026-11-25: MIS is closed by the bot before the broker square-off. The normal exit path runs.
                self._send_exit(key, pos, float(bar["close"]), "square_off", now, report)
                continue
            if pos.last_bar_time == bar["time"]:
                continue  # this bar was already evaluated for this position
            pos.last_bar_time = bar["time"]
            old_stop = pos.stop
            price, reason = evaluate_bar(pos, bar["open"], bar["high"], bar["low"],
                                         self.cfg.exit_config_for(pos.strategy))
            if price is None:
                if pos.stop != old_stop:
                    self._log("stop_moved", key=key, old=old_stop, new=pos.stop, be=pos.be_done)
                    # The trail or breakeven moved the bot's stop: the broker stop must follow it.
                    self._sync_broker_stop(key)
                continue
            self._send_exit(key, pos, price, reason, now, report)

    def _send_exit(self, key: str, pos: Position, price: float, reason: str,
                   now: datetime, report: Dict[str, Any]) -> None:
        intent = TradeIntent(
            intent_id=f"{key}-EXIT", strategy_id=pos.strategy, symbol=pos.symbol,
            side=pos.exit_side, qty=pos.qty, ref_price=float(price), kind="exit",
            prev_close=pos.prev_close, circuit_pct=pos.circuit_pct, adv_shares=pos.adv_shares,
            trade_day=now.date(), product=self._product_of(pos), exchange=pos.exchange,
        )
        self._exit_held_qty = pos.qty  # the gate refuses a SELL larger than this
        try:
            # Audit fix 6 (2026-11-26): run the gate BEFORE cancelling the broker stop.
            # A refusal (unreadable limits, kill switch, funds) must leave the stop in place,
            # so the position stays protected instead of sitting bare for up to one cycle.
            decision = self._child_gate(intent)
            self._log("gate", intent_id=intent.intent_id, approved=decision.approved,
                      reasons=list(decision.reasons))
            if not decision.approved:
                self._log("exit_not_sent", key=key, reason=reason, reasons=list(decision.reasons),
                          note="gate refused BEFORE the broker stop was touched; stop still active")
                return
            if pos.broker_stop_id:
                # The broker stop must go before the bot sells, or the two could both fill.
                res = self._cancel_stop(key, pos)
                if res == "closed":
                    return  # the broker stop had already filled: the position is closed
                if res == "failed":
                    self._log("exit_held_stop_cancel", key=key, reason=reason)
                    self._alert("CRITICAL", f"{pos.symbol}: broker stop could not be cancelled; exit held, check the broker")
                    report["skipped"].append(f"{pos.symbol}: stop cancel unclear, exit held")
                    return
            outcome = self._executor.submit_child(intent, decision=decision)
        except Exception as exc:
            pos.exit_halted = True
            self._restore_stop_fault(key, pos)
            self._alert("CRITICAL", f"{pos.symbol}: exit error, position halted: {exc!r}")
            self._log("exit_halted", key=key, error=repr(exc))
            return
        finally:
            self._exit_held_qty = None
        if not outcome.sent:
            self._restore_stop_fault(key, pos)
            self._log("exit_not_sent", key=key, reason=reason, reasons=list(outcome.reasons))
            self._alert("WARNING", f"{pos.symbol}: exit not sent ({reason}); will retry on next bar")
            return
        response = outcome.response or {}
        status = str(response.get("status", "")).lower()
        if status != "success":
            pos.exit_halted = True
            self._restore_stop_fault(key, pos)
            self._alert("CRITICAL", f"{pos.symbol}: exit reply unclear, position halted; check the broker")
            self._log("exit_halted", key=key, status=status or "missing",
                      note="exit reply unclear; not resent; check the broker")
            return
        fill = response.get("avg_price")
        fill_px = float(fill) if isinstance(fill, (int, float)) and fill > 0 else float(price)
        self._finish_exit(key, pos, fill_px, reason, price)
        report["exits_sent"] = report.get("exits_sent", 0) + 1

    def _finish_exit(self, key: str, pos: Position, fill_px: float, reason: str, price: float) -> None:
        """A position is closed (by the bot's exit or by its broker stop): books, P&L, parent, save."""
        self._positions.pop(key, None)
        # The mark is part of daily P&L until now. Reverse it, so the realized P&L below replaces it.
        self._reverse_mark(key, pos)
        parent = self._parents.get(key)
        if parent is not None and parent.cycle and parent.remaining > 0:
            # A cycle keeps its unfilled quantity after a stop-out: the next LTF OCL touch refills it (owner rule).
            parent.paused = True  # no slicing until the next fresh LTF OCL touch (even if the replay has not flagged it yet)
            self._log("cycle_position_exited", key=key, remaining=parent.remaining, reason=reason)
            self._persist_positions()
        else:
            self._close(key, f"position exited ({reason}); parent closed")
        booked = self._booked.pop(key, pos.qty * pos.entry)
        self.state.open_notional = max(0.0, self.state.open_notional - booked)
        sign = 1.0 if pos.side == "BUY" else -1.0
        self._record_pnl(pos.strategy, sign * (fill_px - pos.entry) * pos.qty)
        self._faults.discard(("stop", key))
        self._log("exit_sent", key=key, reason=reason, qty=pos.qty, price=price, fill=fill_px)
        self._persist_positions()

    def _restore_stop_fault(self, key: str, pos: Position) -> None:
        """A failed exit may have cancelled the broker stop. If so, the stop must be placed again."""
        if not pos.broker_stop_id:
            self._faults.add(("stop", key))

    def _entry_price(self, p: _Parent, df) -> Tuple[str, Optional[float]]:
        """Entries are LIMIT orders a set band above the last close. Exits are never limited."""
        if p.intent.kind != "entry" or p.intent.side != "BUY":
            return "MARKET", None
        last_close = float(df["close"].iloc[-2])
        band = self.cfg.entry_max_slippage_bps / 10_000
        return "LIMIT", round(last_close * (1 + band), 2)

    def _run_entry_guard(self) -> bool:
        """Per-cycle guard (optional; live passes none). A refusal blocks new entries only; exits still run."""
        if self._entry_guard is None:
            return True
        try:
            ok, reasons = self._entry_guard()
        except Exception as exc:
            ok, reasons = False, [f"entry guard error: {exc!r}"]
        if not ok:
            self._log("entry_guard_refused", reasons=list(reasons))
            self._alert("CRITICAL", "new entries blocked: " + "; ".join(reasons))
        return bool(ok)

    @staticmethod
    def _parent_doc(p: "_Parent") -> Dict[str, Any]:
        """A cycle parent as plain JSON: its unfilled quantity and state survive a restart (owner: refill)."""
        from dataclasses import fields as _fields
        intent = {f.name: getattr(p.intent, f.name) for f in _fields(p.intent)}
        if intent.get("trade_day") is not None:
            intent["trade_day"] = intent["trade_day"].isoformat()
        # peg is transient: it is re-armed by the next cycle, so it is not saved (and not JSON)
        d = {f.name: getattr(p, f.name) for f in _fields(p) if f.name not in ("intent", "ladder", "peg")}
        d["intent"] = intent
        d["ladder"] = p.ladder.to_doc() if p.ladder is not None else None
        return d

    @staticmethod
    def _parent_from_doc(d: Dict[str, Any], default_product: str = "MIS") -> "_Parent":
        from datetime import date as _date
        from dataclasses import fields as _fields
        intent = dict(d["intent"])
        intent.setdefault("product", default_product)  # docs saved before the product field: use config
        if intent.get("trade_day") is not None:
            intent["trade_day"] = _date.fromisoformat(intent["trade_day"])
        from quant.engines.alpha.strategies.risk_ladder import RiskLadder as _RiskLadder
        names = {f.name for f in _fields(_Parent)}
        kwargs = {k: v for k, v in d.items() if k in names and k not in ("intent", "ladder")}
        ladder_doc = d.get("ladder")
        ladder = _RiskLadder.from_doc(ladder_doc) if ladder_doc else None
        return _Parent(intent=TradeIntent(**intent), ladder=ladder, **kwargs)

    def _persist_positions(self) -> None:
        """Save the open book (positions, stop ids, exposure, marks, parents done today, cycle parents)."""
        if self._pos_store is None:
            return
        from dataclasses import fields as _fields
        positions = [{f.name: getattr(pos, f.name) for f in _fields(pos) if f.init}
                     for pos in self._positions.values()]
        self._pos_store.save({
            "day": self._pnl_day.isoformat() if self._pnl_day else None,
            "open_notional": round(float(self.state.open_notional), 2),
            "booked": {k: round(float(v), 2) for k, v in self._booked.items()},
            "marks": {k: round(float(v), 2) for k, v in self._marks.items()},
            "done": sorted(self._done),
            "cycle_done": sorted(self._cycle_done),
            "mtf_carry": {str(k): int(v) for k, v in self._mtf_carry.items()},
            "cycle_parents": [self._parent_doc(p) for p in self._parents.values() if p.cycle],
            "positions": positions,
        })

    def restore_positions(self, now: datetime) -> int:
        """Load the saved book. Call once at start, before run_startup_recon. Returns positions restored."""
        if self._pos_store is None:
            return 0
        doc = self._pos_store.load()
        if doc is None:
            return 0
        same_day = doc.get("day") == now.date().isoformat()
        restored: Dict[str, Position] = {}
        for d in doc.get("positions", []):
            try:
                pos = Position(**d)
            except (TypeError, ValueError) as exc:
                self._log("position_restore_refused", error=repr(exc))
                self._alert("CRITICAL", "a saved position could not be read; check the broker before entries")
                self._faults.add(("partial", "restore"))
                continue
            restored[pos.key] = pos
        self._positions = restored
        self.state.open_notional = float(doc.get("open_notional", 0.0))
        self._booked = {str(k): float(v) for k, v in doc.get("booked", {}).items()}
        self._cycle_done = set(str(k) for k in doc.get("cycle_done", []))  # all days, not only today
        from datetime import date as _date
        self._book_day = _date.fromisoformat(doc["day"]) if doc.get("day") else None
        self._mtf_carry = {str(k): int(v) for k, v in (doc.get("mtf_carry") or {}).items()}
        for d in doc.get("cycle_parents", []):
            try:
                parent = self._parent_from_doc(d, self.cfg.product)
            except (TypeError, ValueError, KeyError) as exc:
                self._log("cycle_parent_restore_refused", error=repr(exc))
                self._alert("CRITICAL", "a saved cycle could not be read; check the broker before entries")
                self._faults.add(("partial", "restore"))
                continue
            self._parents[parent.key] = parent
        if same_day:
            self._marks = {str(k): float(v) for k, v in doc.get("marks", {}).items()}
            self._done = set(str(k) for k in doc.get("done", []))
            self._restored_day = now.date()
        for key, pos in restored.items():
            # Paper mode has no broker stops (self._stops is None), so there is nothing to place.
            # Without this check a paper restart would block slicing for good.
            if self._stops is not None and not pos.broker_stop_id:
                self._faults.add(("stop", key))  # no broker stop on record: place one before anything else
        self._log("positions_restored", count=len(restored), same_day=same_day)
        return len(restored)

    def _sync_broker_stop(self, key: str) -> None:
        """Make the broker stop cover the position's full quantity at the bot's stop price.

        Audit fix 1 (2026-11-26): an existing stop is MODIFIED in place, never cancelled first, so a
        position is not left without a broker stop during a trail or breakeven move.
        """
        if self._stops is None:
            return
        pos = self._positions.get(key)
        if pos is None:
            return
        if (pos.broker_stop_id and pos.broker_stop_qty == pos.qty
                and round(pos.broker_stop_trigger, 2) == round(pos.stop, 2)):
            self._faults.discard(("stop", key))
            return
        if pos.broker_stop_id and hasattr(self._stops, "modify_stop"):
            self._modify_broker_stop(key, pos)
            return
        if pos.broker_stop_id:
            res = self._cancel_stop(key, pos)
            if res == "closed":
                return
            if res == "failed":
                self._faults.add(("stop", key))
                self._alert("CRITICAL", f"{pos.symbol}: cannot replace the broker stop; new entries blocked")
                return
        exit_side = "SELL" if pos.side == "BUY" else "BUY"
        if key in self._stop_lost and not self._broker_still_holds(pos):
            # A stop lost outside the bot is placed again only when the broker still holds this position.
            # A stop placed on a flat position opens a new one, so this waits (entries stay blocked).
            self._alert("CRITICAL", f"{pos.symbol}: broker stop lost and the broker does not show this position; "
                                    "no stop placed. Check the broker position before trading this symbol.")
            self._faults.add(("stop", key))
            return
        try:
            # NSE keeps the call exactly as before; other exchanges name theirs.
            extra = {} if pos.exchange == "NSE" else {"exchange": pos.exchange}
            res = self._stops.place_stop(pos.symbol, exit_side, pos.qty, pos.stop, pos.strategy,
                                         product=self._product_of(pos), **extra)
        except Exception as exc:
            res = {"status": "error", "reason": repr(exc)}
        order_id = str(res.get("orderid", "")) if str(res.get("status", "")).lower() == "success" else ""
        if order_id:
            pos.broker_stop_id = order_id
            pos.broker_stop_qty = pos.qty
            pos.broker_stop_trigger = round(pos.stop, 2)
            self._faults.discard(("stop", key))
            self._stop_lost.discard(key)
            self._log("stop_placed", key=key, order_id=order_id, qty=pos.qty, trigger=pos.stop)
        else:
            self._faults.add(("stop", key))
            self._alert("CRITICAL", f"{pos.symbol}: broker stop not placed ({res.get('reason', 'no order id')}); "
                                    "new entries blocked; bot-side stop still active")
        self._persist_positions()

    def _modify_broker_stop(self, key: str, pos: Position) -> None:
        """Move the live broker stop to the bot's stop price and quantity. On refusal the OLD stop stays live
        (it is never cancelled first) and entries are blocked until a later cycle gets the modify through."""
        exit_side = "SELL" if pos.side == "BUY" else "BUY"
        extra = {} if pos.exchange == "NSE" else {"exchange": pos.exchange}
        try:
            res = self._stops.modify_stop(pos.broker_stop_id, pos.symbol, exit_side, pos.qty, pos.stop,
                                          pos.strategy, product=self._product_of(pos), **extra)
        except Exception as exc:
            res = {"status": "error", "reason": repr(exc)}
        if str(res.get("status", "")).lower() == "success":
            pos.broker_stop_qty = pos.qty
            pos.broker_stop_trigger = round(pos.stop, 2)
            self._faults.discard(("stop", key))
            self._log("stop_modified", key=key, order_id=pos.broker_stop_id, qty=pos.qty, trigger=pos.stop)
        else:
            self._faults.add(("stop", key))
            self._log("stop_modify_failed", key=key, order_id=pos.broker_stop_id, qty=pos.qty,
                      trigger=pos.stop, reason=res.get("reason"))
            self._alert("CRITICAL", f"{pos.symbol}: broker stop could not be moved to {round(pos.stop, 2)}; "
                                    "old stop kept, new entries blocked, retrying next cycle")
        self._persist_positions()

    def _cancel_stop(self, key: str, pos: Position) -> str:
        """Cancel the broker stop. Returns 'cancelled', 'closed' (it had already filled) or 'failed'."""
        if self._stops is None or not pos.broker_stop_id:
            return "cancelled"
        res = self._stops.cancel_stop(pos.broker_stop_id, pos.strategy)
        if str(res.get("status", "")).lower() == "success":
            self._log("stop_cancelled", key=key, order_id=pos.broker_stop_id)
            pos.broker_stop_id = ""
            pos.broker_stop_qty = 0
            self._persist_positions()
            return "cancelled"
        st = self._stops.stop_status(pos.broker_stop_id, pos.strategy)
        avg = st.get("avg_price")
        if str(st.get("order_status", "")).lower() == "complete" and isinstance(avg, (int, float)) and avg > 0:
            self._alert("WARNING", f"{pos.symbol}: broker stop had already filled at {avg}")
            self._finish_exit(key, pos, float(avg), "broker stop filled", float(avg))
            return "closed"
        self._log("stop_cancel_failed", key=key, order_id=pos.broker_stop_id, reason=res.get("reason"))
        return "failed"

    def _check_broker_stops(self) -> None:
        """Each cycle: a broker stop that filled closes its position; a rejected one is placed again."""
        if self._stops is None:
            return
        for key, pos in list(self._positions.items()):
            if not pos.broker_stop_id:
                continue
            try:
                st = self._stops.stop_status(pos.broker_stop_id, pos.strategy)
            except Exception as exc:
                self._log("stop_status_error", key=key, error=repr(exc))
                continue
            state = str(st.get("order_status", "")).lower()
            avg = st.get("avg_price")
            if state == "complete" and isinstance(avg, (int, float)) and avg > 0:
                self._alert("WARNING", f"{pos.symbol}: broker stop filled at {avg}")
                self._finish_exit(key, pos, float(avg), "broker stop filled", float(avg))
            elif state in ("rejected", "cancelled", "canceled"):
                self._alert("CRITICAL", f"{pos.symbol}: broker stop {state}; checking the broker position before placing it again")
                pos.broker_stop_id = ""
                pos.broker_stop_qty = 0
                self._stop_lost.add(key)   # the placement below must confirm the broker still holds this position
                self._faults.add(("stop", key))
                self._persist_positions()

    def _broker_still_holds(self, pos: Position) -> bool:
        """True only when the broker shows this position with the same side and at least its quantity.

        An unreadable book, a flat book or a short where we are long all give False (fail closed).
        """
        if self._broker_held is None:
            return False
        try:
            held = self._broker_held(pos.symbol, pos.exchange)
        except Exception:  # noqa: BLE001 - unknown is not held
            return False
        if held is None:
            return False
        if pos.side == "BUY":
            return held >= pos.qty > 0
        return held <= -pos.qty < 0

    def _resync_stops(self) -> None:
        """Place any missing broker stop again (a fault from an earlier cycle)."""
        for kind, key in list(self._faults):
            if kind != "stop":
                continue
            if key not in self._positions:
                self._faults.discard((kind, key))
                self._stop_lost.discard(key)
                continue
            self._sync_broker_stop(key)

    def _apply_mark_delta(self, strategy: str, delta: float) -> None:
        """Add a mark-to-market change to the daily and per-strategy counters."""
        self.state.daily_pnl += delta
        self.state.strategy_pnl[strategy] = self.state.strategy_pnl.get(strategy, 0.0) + delta

    def _reverse_mark(self, key: str, pos: Position) -> None:
        """Take back the mark a position added, so its realized P&L can replace it."""
        old = self._marks.pop(key, 0.0)
        if old:
            self._apply_mark_delta(pos.strategy, -old)

    def _close(self, key: str, reason: str) -> None:
        self._parents.pop(key, None)
        self._log("parent_closed", key=key, reason=reason)
        self._persist_positions()

    @staticmethod
    def _mtf_id(view) -> Optional[str]:
        """Identity of the newest MTF setup: the first HTF cycle of the replay (stable while the setup lives)."""
        if not view.results:
            return None
        k = view.results[0].htf_key_time
        return None if k is None else str(k)

    def _close_htf(self, key: str, mtf_id: Optional[str], reason: str) -> None:
        """Close an HTF cycle's parent. In tree mode its unfilled shares go to the MTF carry pool first."""
        p = self._parents.get(key)
        if mtf_id is not None and p is not None and p.remaining > 0:
            self._mtf_carry[mtf_id] = int(self._mtf_carry.get(mtf_id, 0)) + int(p.remaining)
            self._log("mtf_carry", key=key, mtf=mtf_id, carried=int(p.remaining),
                      pool=int(self._mtf_carry[mtf_id]))
        self._close(key, reason)


def run_loop(bot: StrategyBot, *, clock: Callable[[], datetime], sleep: Callable[[float], None],
             max_cycles: Optional[int] = None) -> int:
    """Run cycles every interval_minutes. An error in one cycle is logged and the loop goes on."""
    done = 0
    while max_cycles is None or done < max_cycles:
        try:
            bot.cycle(clock())
        except BotRefused:
            raise
        except Exception as exc:
            bot._log("cycle_error", error=repr(exc))
        bot.close_history_cycle()
        done += 1
        if max_cycles is None or done < max_cycles:
            sleep(bot.cfg.interval_minutes * 60)
    return done
