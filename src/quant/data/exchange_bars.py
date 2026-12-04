"""Route bar and daily-stat reads to the exchange a stock is listed on (slice 4, 2026-11-25).

Status: PHASE 3 IMPLEMENTED (exchange routing, slice 4)

Owner rule: the signal uses NSE bars for an NSE-listed stock, and BSE bars only for a
BSE-only stock. A position's exit checks use the exchange it is held on.

Status: IMPLEMENTED (tests in tests/unit/test_exchange_bars.py). Plan:
docs/IMPLEMENTATION_PLAN_2026-11-25_BOT_EXCHANGE_CARRY.md

Read only. Every method returns None when the exchange is unknown or its feed is unusable.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Callable, Dict, Optional

#: ``listing(symbol) -> "NSE" | "BSE" | None``
Listing = Callable[[str], Optional[str]]


class ExchangeBars:
    """Wraps one bar reader per exchange, e.g. ``{"NSE": LiveBars(..), "BSE": LiveBars(.., exchange="BSE")}``."""

    # audit fix 7 (2026-11-26): listing is held for a SHORT window, not all day.
    # A one-sided book at the open used to lock the symbol to one exchange for the day.
    LISTING_TTL_SECONDS = 300.0

    # 2026-12-04 (owner choice A): when a fresh lookup finds no usable quote, a symbol keeps the exchange it
    # was last seen on TODAY for this long. Only a failed lookup falls back to it; a real answer always wins.
    # Same trading day only, so yesterday's listing is never used.
    LISTING_GRACE_SECONDS = 1800.0

    def __init__(self, bars_by_exchange: Dict[str, object], listing: Listing,
                 mono: Callable[[], float] = time.monotonic) -> None:
        self._by_exchange = dict(bars_by_exchange)
        self._listing = listing
        self._mono = mono  # for the time a listing lookup takes (see bars())
        self._cache: Dict[str, tuple] = {}  # symbol -> (listing, epoch when recorded)
        self._last_good: Dict[str, tuple] = {}  # symbol -> (listing, epoch, date) of the last real answer
        self.last_reason = ""  # why the last bars() call gave None (for the skip log)

    def _grace_listing(self, symbol: str, stamp: float, now: datetime) -> Optional[str]:
        """The last real listing for this symbol if it is from today and within the grace window, else None."""
        hit = self._last_good.get(symbol)
        if hit is None:
            return None
        value, when, day = hit
        if day != now.date() or not 0.0 <= stamp - when <= self.LISTING_GRACE_SECONDS:
            return None
        return value if value in self._by_exchange else None

    def _exchange_for(self, symbol: str, now: datetime, exchange: Optional[str]) -> Optional[str]:
        if exchange is not None:
            return exchange if exchange in self._by_exchange else None
        stamp = now.timestamp()
        hit = self._cache.get(symbol)
        if hit is None or stamp - hit[1] > self.LISTING_TTL_SECONDS:
            try:
                value = self._listing(symbol)
            except Exception:  # noqa: BLE001 - no listing = no signal data (fail closed)
                value = None
            # A failed check is retried on the next read; only a real answer is held for the TTL.
            if value is not None:
                self._cache[symbol] = (value, stamp)
                self._last_good[symbol] = (value, stamp, now.date())
            else:
                self._cache.pop(symbol, None)
                return self._grace_listing(symbol, stamp, now)
        return self._cache[symbol][0] if self._cache[symbol][0] in self._by_exchange else None

    def bars(self, symbol: str, now: datetime, exchange: Optional[str] = None):
        started = self._mono()
        ex = self._exchange_for(symbol, now, exchange)
        if ex is None:
            self.last_reason = ("no listing: NSE and BSE quotes both unusable" if exchange is None
                                else f"exchange {exchange} not routed")
            return None
        # 2026-12-04: `now` is the time the read began. A listing lookup can take ~10 s (depth fallback), and
        # the bar reader must judge freshness at the time it actually reads, or the new bar looks like the future.
        now = now + timedelta(seconds=max(0.0, self._mono() - started))
        df = self._by_exchange[ex].bars(symbol, now)
        self.last_reason = str(getattr(self._by_exchange[ex], "last_reason", "") or "")
        return df

    def daily_stats(self, symbol: str, now: datetime, exchange: Optional[str] = None) -> Optional[Dict[str, float]]:
        ex = self._exchange_for(symbol, now, exchange)
        return None if ex is None else self._by_exchange[ex].daily_stats(symbol, now)
