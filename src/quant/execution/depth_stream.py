"""Depth wrapper for the live bot (2026-12-03). Wraps; does not edit the vendored broker code.

Flow stage: OpenAlgo / depth
Status: PHASE 3 IMPLEMENTED (cache, provider and checked quote); the feed that fills the cache is NOT started.

WHY
---
The bot asks OpenAlgo for market depth one symbol at a time. OpenAlgo's mStock path opens a new
WebSocket for every call (LOGIN, subscribe, read), so each call waits for a full handshake and
often times out. The fix is one persistent mode-3 subscription whose latest depth is cached here.
The bot reads the cache first and falls back to the old REST call when no fresh entry exists,
so behaviour is unchanged until a feed is connected.

WHAT IT GIVES
-------------
* DepthCache       - keeps the latest depth per symbol, keyed by the exact broker token.
                     Frames for unknown tokens are dropped and counted, never stored.
                     Entries older than max_age_s are not returned.
* DepthProvider    - reply in the OpenAlgo depth shape: cache first, fallback second.
* checked_quote    - one-off quote fetch that accepts only a packet whose token is the one asked for,
                     retries inside a deadline, and returns a reason for every miss (for logs).
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_MAX_AGE_S = 5.0
MODE_SNAP_QUOTE = 3


def _levels(raw: Any) -> List[Dict[str, float]]:
    """Keep only levels with a positive price, in the shape the peg verifier reads."""
    out: List[Dict[str, float]] = []
    if not isinstance(raw, list):
        return out
    for lvl in raw:
        if not isinstance(lvl, dict):
            continue
        try:
            price = float(lvl.get("price", 0))
            qty = float(lvl.get("quantity", 0))
        except (TypeError, ValueError):
            continue
        if price > 0 and qty >= 0:
            out.append({"price": price, "quantity": qty})
    return out


class DepthCache:
    """Latest depth per symbol, filled from a persistent WebSocket subscription."""

    def __init__(self, *, max_age_s: float = DEFAULT_MAX_AGE_S, clock: Callable[[], float] = time.monotonic):
        self._max_age = float(max_age_s)
        self._clock = clock
        self._lock = threading.Lock()
        self._symbol_by_token: Dict[str, str] = {}
        self._subs: Dict[str, Tuple[str, int]] = {}
        self._latest: Dict[str, Tuple[float, List[Dict[str, float]], List[Dict[str, float]]]] = {}
        self.stats: Dict[str, int] = {"frames": 0, "stored": 0, "unknown_token": 0, "no_depth": 0}

    def register(self, symbol: str, token: str, exchange_type: int) -> None:
        """Add one symbol to the subscription book. Called before the feed subscribes."""
        with self._lock:
            self._subs[symbol] = (str(token), int(exchange_type))
            self._symbol_by_token[str(token)] = symbol

    def subscriptions(self) -> List[Dict[str, Any]]:
        """Entries for MstockWebSocket.subscribe_batch(): correlation_id is the symbol."""
        with self._lock:
            return [
                {"correlation_id": sym, "token": tok, "exchange_type": et}
                for sym, (tok, et) in self._subs.items()
            ]

    def on_quote(self, quote: Any) -> bool:
        """Store one parsed frame. Returns True only when depth was stored for a known token."""
        if not isinstance(quote, dict):
            with self._lock:
                self.stats["frames"] += 1
            return False
        token = str(quote.get("token", ""))
        with self._lock:
            self.stats["frames"] += 1  # counted under the lock: the feed thread and the loop both read stats
            symbol = self._symbol_by_token.get(token)
            if symbol is None:
                self.stats["unknown_token"] += 1
                return False
            bids = _levels(quote.get("bids"))
            asks = _levels(quote.get("asks"))
            if not bids:
                # LTP-only and quote-only frames carry no book; keep the older depth, if any.
                self.stats["no_depth"] += 1
                return False
            self._latest[symbol] = (self._clock(), bids, asks)
            self.stats["stored"] += 1
        return True

    def reply(self, symbol: str) -> Optional[Dict[str, Any]]:
        """Fresh depth in the OpenAlgo shape, or None when missing or older than max_age_s."""
        with self._lock:
            entry = self._latest.get(symbol)
        if entry is None:
            return None
        ts, bids, asks = entry
        if self._clock() - ts > self._max_age:
            return None
        return {
            "status": "success",
            "data": {
                "bids": [{"price": lv["price"], "quantity": lv["quantity"]} for lv in bids],
                "asks": [{"price": lv["price"], "quantity": lv["quantity"]} for lv in asks],
            },
        }


class DepthProvider:
    """Cache first, then the existing REST fallback. Same call signature as readonly.depth()."""

    def __init__(self, cache: Optional[DepthCache], fallback: Callable[[str], Any]):
        self._cache = cache
        self._fallback = fallback

    def __call__(self, symbol: str) -> Any:
        if self._cache is not None:
            hit = self._cache.reply(symbol)
            if hit is not None:
                return hit
        return self._fallback(symbol)


def checked_quote(
    fetch: Callable[..., Optional[Dict[str, Any]]],
    token: str,
    exchange_type: int,
    *,
    mode: int = MODE_SNAP_QUOTE,
    attempts: int = 2,
    deadline_s: float = 5.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    log: Optional[Callable[[str], None]] = None,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Call a one-off quote fetch until one packet for this exact token arrives.

    Returns (quote, reason). reason is "ok", "no_quote", "token_mismatch" or "deadline".
    A packet for another token is never returned, because fetch may pick the first packet of a batch.
    """
    want = str(token)
    end = clock() + float(deadline_s)
    reason = "no_quote"
    for attempt in range(1, max(1, int(attempts)) + 1):
        if clock() >= end:
            return None, "deadline"
        quote = fetch(token, exchange_type, mode=mode)
        if isinstance(quote, dict) and str(quote.get("token", "")) == want:
            return quote, "ok"
        reason = "token_mismatch" if isinstance(quote, dict) else "no_quote"
        if log is not None:
            log(f"depth quote attempt {attempt} for token {want}: {reason}")
        if attempt < attempts and clock() < end:
            sleep(0.2)
    return None, reason
