"""Broker adapters. The only module that talks to OpenAlgo, and the only one that names the order call.

Flow stage: OpenAlgo
Status: PHASE 1 IMPLEMENTED
Existing code to reuse or wrap (do not copy): src/quant/blue_engine/core/client.py load_env_file (ported to quant/core/env.py; no Blue import).
Kept local on purpose: the injected-transport order path and PaperBroker. See docs/audits/PHASE0_REUSE_AUDIT.md step 6.

Modes (decision 0026, docs/ANALYZER_MODE_PLAN.md):
  "live"    Live order guard. OpenAlgo's analyzer must be OFF (2026-11-25: the OpenAlgo
    switch is the live control; LiveApproval was removed). While the analyzer is on
    (sandbox), live orders are refused even when the bot is set to live. Unclear
    answers are refused. The compliance gate must also pass.
  "analyze" OpenAlgo analyzer (sandbox). Before every send the client asks OpenAlgo
    whether analyze mode is on. If it is not on (or the answer is unclear), the send
    is refused, because the order could reach the broker.
  Both modes:
    1. A GateDecision that is approved and has the same intent_id must be passed in.
       A string or a missing decision is refused.
  "paper" is refused here. Paper fills use PaperBroker, which never calls this client.
"""
from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, Optional

from quant.core.types import GateDecision, TradeIntent
from quant.execution.retry import retry_exit
from quant.monitor.throttle import TokenBucket, acquire

Transport = Callable[[str, Dict], Dict]
MODES = ("live", "analyze")


def http_transport(url: str, payload: Dict, timeout: float = 10.0) -> Dict:
    """POST JSON to OpenAlgo using only the standard library. Returns the parsed body.

    An HTTP error body is returned as-is when it is JSON (OpenAlgo sends errors that way).
    Network errors are raised. The payload is never logged: it holds the API key.
    """
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {"status": "error", "message": f"http {exc.code}"}


class PaperBroker:
    """Simulated fills at the reference price plus slippage. No network."""

    def __init__(self, slippage_bps: float = 5.0) -> None:
        self.slippage_bps = slippage_bps
        self._n = 0

    def place(self, intent: TradeIntent, decision: Optional[GateDecision] = None) -> Dict:
        self._n += 1
        slip = self.slippage_bps / 10_000
        px = intent.ref_price * (1 + slip if intent.side == "BUY" else 1 - slip)
        return {"order_id": f"PAPER-{self._n}", "status": "FILLED", "filled_qty": intent.qty, "avg_price": px}


def _order_product(value) -> str:
    """MIS, CNC or MTF (margin-funded delivery), upper-cased. Anything else is refused: never send an unknown product."""
    code = str(value or "").strip().upper()
    if code not in ("MIS", "CNC", "MTF"):
        raise ValueError(f"order product must be MIS, CNC or MTF, got {value!r}")
    return code


class OpenAlgoClient:
    """Sends orders to OpenAlgo. Refuses unless every guard for its mode passes (see module doc)."""

    PLACE_PATH = "/api/v1/placeorder"
    CANCEL_PATH = "/api/v1/cancelorder"
    MODIFY_PATH = "/api/v1/modifyorder"
    ANALYZER_PATH = "/api/v1/analyzer"
    ORDERSTATUS_PATH = "/api/v1/orderstatus"
    HOLDINGS_PATH = "/api/v1/holdings"
    FUNDS_PATH = "/api/v1/funds"
    TRADEBOOK_PATH = "/api/v1/tradebook"

    def __init__(
        self,
        base_url: str,
        transport: Transport,
        mode: str,
        compliance: Optional[object] = None,
        exchange: str = "NSE",
        require_trading_lock: bool = False,
    ) -> None:
        if exchange not in ("NSE", "BSE"):
            raise ValueError(f"unsupported exchange: {exchange!r}")
        # Every order names its exchange. OpenAlgo's placeorder requires it (audit fix 9, 2026-11-15).
        self.exchange = exchange
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self.mode = mode
        # Live-only compliance gate (audit storage, NTP clock; owner removed the algo-ID
        # ID/registration fields, 2026-11-11). None means "not configured", which refuses
        # live orders (fail closed).
        self.compliance = compliance
        # Item E (2026-12-01): when True, every send needs THIS process to hold bot.lock, so a
        # second process cannot place orders even if its mode guard passes.
        self.require_trading_lock = require_trading_lock

    @staticmethod
    def api_key_from_env() -> str:
        """Read OPENALGO_API_KEY. Loads the repo-root .env first (quant.core.env, no Blue import).

        Does NOT call Blue's resolve_api_key: that also decrypts keys from the OpenAlgo
        database. This path reads the environment only, so no stored secret is opened.
        """
        from quant.core.env import load_env_file
        load_env_file()
        key = os.environ.get("OPENALGO_API_KEY", "")
        if not key:
            raise RuntimeError("OPENALGO_API_KEY is not set")
        return key

    def _check_mode(self) -> None:
        if self.mode not in MODES:
            raise PermissionError("OpenAlgoClient refuses to send orders unless mode is live or analyze")

    def _require_analyzer_off(self, api_key: str) -> None:
        """Live only: OpenAlgo's analyzer (sandbox) must be OFF. Anything unclear is refused.

        The OpenAlgo analyzer switch is the live control (2026-11-25). While the sandbox is on,
        no live order may reach the broker, even when the bot is set to live.
        """
        if not api_key:
            raise PermissionError("live refused: empty API key")
        resp = self._transport(self.base_url + self.ANALYZER_PATH, {"apikey": api_key})
        data = resp.get("data") if isinstance(resp, dict) else None
        known = (isinstance(resp, dict) and resp.get("status") == "success"
                 and isinstance(data, dict) and isinstance(data.get("analyze_mode"), bool))
        if not known:
            raise PermissionError("live refused: OpenAlgo analyzer status is unclear")
        if data["analyze_mode"] is True:
            raise PermissionError("live refused: OpenAlgo analyzer (sandbox) is on; orders stay in the sandbox")

    def _check_live_session(self, api_key: str = "") -> None:
        """Live only: OpenAlgo analyzer must be off, and the compliance gate must pass."""
        self._require_analyzer_off(api_key)
        # Compliance: audit-log storage, NTP clock sync. Fail closed.
        if self.compliance is None:
            raise PermissionError("live refused: compliance gate not configured")
        result = self.compliance.check()
        if not getattr(result, "ok", False):
            raise PermissionError("live refused: compliance - " + "; ".join(getattr(result, "reasons", ())))

    def _require_analyzer_on(self, api_key: str) -> None:
        """Analyze only: ask OpenAlgo to confirm the sandbox is on. Anything unclear is refused."""
        if not api_key:
            raise PermissionError("analyze refused: empty API key")
        resp = self._transport(self.base_url + self.ANALYZER_PATH, {"apikey": api_key})
        data = resp.get("data") if isinstance(resp, dict) else None
        on = (isinstance(resp, dict) and resp.get("status") == "success"
              and isinstance(data, dict) and data.get("analyze_mode") is True)
        if not on:
            raise PermissionError("analyze refused: OpenAlgo analyzer is not on; the order could reach the broker")

    def _check_session_guard(self, api_key: str = "") -> None:
        """Mode checks shared by every send. No intent needed."""
        self._check_mode()
        if self.require_trading_lock:
            from quant.core import single_instance as si
            if not si.holds(si.bot_lock_path()):
                raise PermissionError("order refused: this process does not hold bot.lock "
                                      "(only the single trading process may send orders)")
        if self.mode == "live":
            self._check_live_session(api_key)
        else:
            self._require_analyzer_on(api_key)

    def _check_live_guard(self, intent: TradeIntent, decision: GateDecision, api_key: str = "") -> None:
        """Raise PermissionError on the first failed guard. Pure checks, no I/O except the limits hash and analyzer query."""
        self._check_session_guard(api_key)
        if not isinstance(decision, GateDecision) or not decision.approved:
            raise PermissionError("order refused: no approved gate decision")
        if decision.intent_id != intent.intent_id:
            raise PermissionError("order refused: gate decision does not match the intent")

    def place(self, intent: TradeIntent, api_key: str, decision: GateDecision) -> Dict:
        self._check_live_guard(intent, decision, api_key)
        if not api_key:
            raise PermissionError("order refused: empty API key")
        payload = {
            "apikey": api_key,
            "exchange": intent.exchange,
            "symbol": intent.symbol,
            "action": intent.side,
            "quantity": intent.qty,
            "pricetype": "MARKET",
            "product": _order_product(intent.product),
            "strategy": intent.strategy_id,
            "tag": intent.intent_id,
        }
        return self._transport(self.base_url + self.PLACE_PATH, payload)

    def place_child(
        self,
        intent: TradeIntent,
        api_key: str,
        decision: GateDecision,
        price_type: str = "MARKET",
        limit_price: Optional[float] = None,
    ) -> Dict:
        """Send one child order from the POV engine (decision 0021). Same guard as place().

        price_type is MARKET or LIMIT. LIMIT needs a finite, positive limit_price.
        PEG is not supported yet: it needs its own design note.
        """
        if price_type not in ("MARKET", "LIMIT"):
            raise ValueError(f"unsupported price_type: {price_type!r}")
        if price_type == "LIMIT" and (limit_price is None or not math.isfinite(limit_price) or limit_price <= 0):
            raise ValueError("LIMIT child order needs a finite, positive limit_price")
        self._check_live_guard(intent, decision, api_key)
        if not api_key:
            raise PermissionError("order refused: empty API key")
        payload = {
            "apikey": api_key,
            "exchange": intent.exchange,
            "symbol": intent.symbol,
            "action": intent.side,
            "quantity": intent.qty,
            "pricetype": price_type,
            "product": _order_product(intent.product),
            "strategy": intent.strategy_id,
            "tag": intent.intent_id,
        }
        if price_type == "LIMIT":
            payload["price"] = limit_price
        return self._transport(self.base_url + self.PLACE_PATH, payload)

    def place_stop(self, symbol: str, action: str, qty: int, trigger_price: float,
                   strategy: str, api_key: str, product: str = "MIS", exchange: str = "NSE") -> Dict:
        """Place a broker-side stop-loss (SL-M, market after trigger) for an open position.

        Protective order: it only reduces risk, so there is no GateDecision here. The same session
        guard as cancel() applies (live: analyzer off and compliance; analyze: analyzer on). Refused
        when the trigger is not a finite positive number.
        """
        if action not in ("BUY", "SELL"):
            raise ValueError(f"bad stop action: {action!r}")
        if not isinstance(qty, int) or qty < 1:
            raise ValueError("stop needs a whole quantity of at least 1")
        if not isinstance(trigger_price, (int, float)) or not math.isfinite(trigger_price) or trigger_price <= 0:
            raise ValueError("stop needs a finite, positive trigger price")
        self._check_session_guard(api_key)
        if not api_key:
            raise PermissionError("stop refused: empty API key")
        if exchange not in ("NSE", "BSE"):
            raise ValueError(f"bad stop exchange: {exchange!r}")
        payload = {
            "apikey": api_key,
            "exchange": exchange,
            "symbol": symbol,
            "action": action,
            "quantity": qty,
            "pricetype": "SL-M",
            "price": "0",
            "trigger_price": round(float(trigger_price), 2),
            "product": _order_product(product),
            "strategy": strategy,
        }
        return self._transport(self.base_url + self.PLACE_PATH, payload)

    def modify_stop(self, order_id: str, symbol: str, action: str, qty: int, trigger_price: float,
                    strategy: str, api_key: str, product: str = "MIS", exchange: str = "NSE") -> Dict:
        """Move an open broker SL-M stop to a new trigger and quantity in ONE request (audit fix 1, 2026-11-26).

        Used for trailing and breakeven moves. The old stop stays live until the broker accepts the
        change, so a position is never without a broker stop. Same session guard as place_stop.
        """
        if not order_id:
            raise ValueError("modify needs the stop's order_id")
        if action not in ("BUY", "SELL"):
            raise ValueError(f"bad stop action: {action!r}")
        if not isinstance(qty, int) or qty < 1:
            raise ValueError("stop needs a whole quantity of at least 1")
        if not isinstance(trigger_price, (int, float)) or not math.isfinite(trigger_price) or trigger_price <= 0:
            raise ValueError("stop needs a finite, positive trigger price")
        if exchange not in ("NSE", "BSE"):
            raise ValueError(f"bad stop exchange: {exchange!r}")
        self._check_session_guard(api_key)
        if not api_key:
            raise PermissionError("stop modify refused: empty API key")
        payload = {
            "apikey": api_key,
            "orderid": str(order_id),
            "strategy": strategy,
            "symbol": symbol,
            "exchange": exchange,
            "action": action,
            "product": _order_product(product),
            "pricetype": "SL-M",
            "price": "0",
            "quantity": str(qty),
            "disclosed_quantity": "0",
            "trigger_price": str(round(float(trigger_price), 2)),
        }
        # Field names and string types match the vendored OpenAlgo SDK (Temp/openalgo/orders.py modifyorder).
        return self._transport(self.base_url + self.MODIFY_PATH, payload)

    def cancel(self, order_id: str, strategy: str, api_key: str) -> Dict:
        """Cancel one child order (decision 0021).

        Cancels reduce risk, so there is no GateDecision here. The session guard still applies:
        live mode with the OpenAlgo analyzer off, or analyze mode with the sandbox confirmed on.
        """
        self._check_session_guard(api_key)
        if not api_key:
            raise PermissionError("cancel refused: empty API key")
        if not order_id:
            raise ValueError("cancel needs an order_id")
        payload = {"apikey": api_key, "orderid": str(order_id), "strategy": strategy}
        return self._transport(self.base_url + self.CANCEL_PATH, payload)

    def get_order_status(self, api_key: str, order_id: str, strategy: str) -> Dict:
        """Read one order's status (a read, not an order). Used by AnalyzeBroker to confirm a fill."""
        if not api_key:
            raise ValueError("order status needs an API key")
        if not order_id:
            raise ValueError("order status needs an order_id")
        payload = {"apikey": api_key, "orderid": str(order_id), "strategy": strategy}
        return self._transport(self.base_url + self.ORDERSTATUS_PATH, payload)

    def get_holdings(self, api_key: str) -> Dict:
        """Read broker holdings (a read, not an order). Used only by the dashboard portfolio header."""
        if not api_key:
            raise ValueError("holdings needs an API key")
        return self._transport(self.base_url + self.HOLDINGS_PATH, {"apikey": api_key})

    def get_funds(self, api_key: str) -> Dict:
        """Read broker funds (a read, not an order). Used only by the dashboard capital header."""
        if not api_key:
            raise ValueError("funds needs an API key")
        return self._transport(self.base_url + self.FUNDS_PATH, {"apikey": api_key})

    def get_tradebook(self, api_key: str) -> Dict:
        """Read today's trade list (a read, not an order). Used only for holding days in the portfolio header."""
        if not api_key:
            raise ValueError("tradebook needs an API key")
        return self._transport(self.base_url + self.TRADEBOOK_PATH, {"apikey": api_key})


class AnalyzeBroker:
    """Adapter for run_paper: sends through OpenAlgo analyze mode, then reads the order status.

    Result status is one of:
      FILLED    OpenAlgo says "complete" with a positive average price.
      REJECTED  The guard refused, OpenAlgo returned an error, or the order was rejected/cancelled.
      UNKNOWN   Network error, timeout, or an order still open. The order may exist: do not resend.
                An exit is retried only when the broker confirms no open order and the position is still open
                (execution/retry.py). Orders are limited to 8 per second.
    """

    ORDER_RATE_PER_SEC = 8  # 80% of OpenAlgo's documented 10 per second for placeorder

    def __init__(self, client: OpenAlgoClient, api_key: str, alerts=None,
                 order_not_placed=None, position_still_open=None) -> None:
        if not api_key:
            raise ValueError("AnalyzeBroker needs an API key")
        self._client = client
        self._api_key = api_key
        self._alerts = alerts
        self._order_not_placed = order_not_placed
        self._position_still_open = position_still_open
        self._bucket = TokenBucket(self.ORDER_RATE_PER_SEC, self.ORDER_RATE_PER_SEC)

    def attach_alerts(self, alerts) -> None:
        """Set where CRITICAL alerts go (run_paper sends them to the audit log)."""
        self._alerts = alerts

    def place(self, intent: TradeIntent, decision: GateDecision) -> Dict:
        if not acquire(self._bucket):
            return {"order_id": "", "status": "REJECTED", "filled_qty": 0, "avg_price": None,
                    "reason": "order-rate throttle: not sent (no token within 2 s)"}
        result = self._place_once(intent, decision)
        if intent.kind == "exit":
            result = retry_exit(
                lambda i, d: self._place_once(i, d), intent, decision,
                order_not_placed=self._order_not_placed,
                position_still_open=self._position_still_open,
                alerts=self._alerts,
            )
        return result

    def _place_once(self, intent: TradeIntent, decision: GateDecision) -> Dict:
        def out(status: str, order_id: str = "", reason: str = "", avg: Optional[float] = None, qty: int = 0) -> Dict:
            return {"order_id": order_id, "status": status, "filled_qty": qty, "avg_price": avg, "reason": reason}

        try:
            resp = self._client.place(intent, self._api_key, decision)
        except PermissionError as exc:
            return out("REJECTED", reason=str(exc))
        except Exception as exc:  # network or parse error: the order state is unknown
            return out("UNKNOWN", reason=repr(exc))

        order_id = str(resp.get("orderid", "")) if isinstance(resp, dict) else ""
        if not isinstance(resp, dict) or resp.get("status") != "success" or not order_id:
            return out("REJECTED", reason=str(resp.get("message", "no order id")) if isinstance(resp, dict) else "bad reply")

        try:
            st = self._client.get_order_status(self._api_key, order_id, intent.strategy_id)
        except Exception as exc:
            return out("UNKNOWN", order_id=order_id, reason=repr(exc))
        data = st.get("data") if isinstance(st, dict) and isinstance(st.get("data"), dict) else st
        if not isinstance(data, dict):
            return out("UNKNOWN", order_id=order_id, reason="status reply has no data")

        state = str(data.get("order_status", "")).lower()
        avg = data.get("average_price")
        if state == "complete" and isinstance(avg, (int, float)) and math.isfinite(avg) and avg > 0:
            return out("FILLED", order_id=order_id, avg=float(avg), qty=intent.qty)
        if state in ("rejected", "cancelled", "canceled"):
            return out("REJECTED", order_id=order_id, reason=f"order {state}")
        return out("UNKNOWN", order_id=order_id, reason=f"order state {state or 'missing'}")


# ---------------------------------------------------------------------------
# Engine order gateway
# ---------------------------------------------------------------------------
# Engine code (POV slicer, exit engine) is injected with a client and never
# imports this module. The caller builds an EngineOrderGateway, which:
#   * runs the same mode guard as OpenAlgoClient before every send and cancel
#     (live: OpenAlgo analyzer off + compliance; analyze: OpenAlgo analyzer
#     confirmed on), and refuses an empty API key;
#   * lets reads (quotes, orderbook, positionbook, analyzer status) pass through
#     to the SDK client unchanged;
#   * refuses every other order-writing method by name (WRITE_NAMES).
# Engines recognise the gateway by its ``is_order_gateway`` marker.

_PLACE_NAMES = ("place_order", "placeorder")
_CANCEL_NAMES = ("cancel_order", "cancelorder")
#: Order-writing SDK methods. Only send_order / cancel_order may reach these.
WRITE_NAMES = frozenset({
    "placeorder", "placesmartorder", "modifyorder", "cancelorder", "cancelallorder",
    "closeposition", "basketorder", "splitorder", "optionsorder", "optionsmultiorder",
    "place_order", "cancel_order",
})


def _find_method(client, names) -> Optional[Callable]:
    for name in names:
        fn = getattr(client, name, None)
        if callable(fn):
            return fn
    return None


class EngineOrderGateway:
    """Wraps an SDK-style client. Orders and cancels pass the mode guard; reads pass through."""

    is_order_gateway = True

    def __init__(self, sdk_client, guard: "OpenAlgoClient", api_key: str) -> None:
        if not isinstance(guard, OpenAlgoClient):
            raise TypeError("EngineOrderGateway needs an OpenAlgoClient guard")
        self._sdk = sdk_client
        self._guard = guard
        self._api_key = api_key

    def _guarded(self, names, kwargs):
        if not self._api_key:
            raise PermissionError("engine order refused: empty API key")
        self._guard._check_session_guard(self._api_key)  # live: analyzer off; analyze: analyzer on
        fn = _find_method(self._sdk, names)
        if fn is None:
            raise RuntimeError("engine order refused: SDK client has no such method")
        return fn(**kwargs)

    def send_order(self, **kwargs) -> Dict:
        return self._guarded(_PLACE_NAMES, kwargs)

    def cancel_order(self, **kwargs) -> Dict:
        return self._guarded(_CANCEL_NAMES, kwargs)

    def __getattr__(self, name: str):
        # Only reached for names not defined above. Private names never delegate.
        if name.startswith("_"):
            raise AttributeError(name)
        if name in WRITE_NAMES:
            raise PermissionError(f"{name} is an order write; use send_order / cancel_order")
        return getattr(self._sdk, name)
