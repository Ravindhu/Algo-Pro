"""Closed bars for the three trade setup timeframes (MTF, HTF, LTF). Read only, fails closed.

Flow stage: Market inputs, Data and features, Closed bars MTF/HTF/LTF
Status: PHASE 2 IMPLEMENTED (2026-12-01). Health counters, per-minute reuse and disk fallback added.
Not yet wired into the supervisor: the caller must call finish_cycle() once per cycle.

- Labels come from the trade setup: 1m 3m 5m 10m 15m 30m 1h 1d. OpenAlgo calls daily "D".
- Only CLOSED bars are returned. The bar still forming is dropped (intraday: last row; daily: today).
- Intraday: the last closed bar must have ended within max_bar_age_minutes of now.
- Daily: the last closed day must be at most daily_max_stale_days old (weekends and holidays).
- Any error, missing data, too few bars or stale data gives None for the whole set. Nothing is guessed.
- A failed history call may fall back to the last good bars saved on disk. The same age checks
  still apply, so an old copy is refused as "stale".
- Each failure records a reason. FeedHealth.feed_down turns True after 3 empty cycles in a row.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional

import pandas as pd

from quant.data.live_bars import MIN_BARS, rows_to_frame

ROLES = ("mtf", "htf", "ltf")
OPENALGO_INTERVAL = {"1m": "1m", "3m": "3m", "5m": "5m", "10m": "10m", "15m": "15m",
                     "30m": "30m", "75m": "5m", "125m": "5m", "1h": "1h", "1d": "D", "1w": "W", "1M": "M"}
# 75m and 125m are not OpenAlgo intervals: they are built from 5m bars, anchored at 09:15 each day (2026-11-22).
AGGREGATE_MINUTES = {"75m": 75, "125m": 125}
SESSION_OPEN_HOUR, SESSION_OPEN_MINUTE = 9, 15
MINUTES = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "75m": 75, "125m": 125,
           "1h": 60, "1d": 1440, "1w": 10080, "1M": 43200}
LOOKBACK_DAYS = {"1d": 120, "1w": 400, "1M": 1200, "75m": 15, "125m": 20}  # daily ~120 days; weekly ~30 weeks; monthly ~30 months; 75m/125m ~30 bars
DAILY_LIKE = ("1d", "1w", "1M")  # bars with no intraday end time: closed by calendar date, not by minutes
DEFAULT_LOOKBACK_DAYS = 5
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9_-]")


def aggregate_session(df5: pd.DataFrame, minutes: int) -> Optional[pd.DataFrame]:
    """Complete `minutes`-long bars built from 5m bars, anchored at 09:15 each day (the NSE session open).
    A bar is kept only when all of its 5m bars are present, so a partial bar never reaches a strategy.
    The 5m bar still forming must already be removed by the caller."""
    if df5 is None or df5.empty:
        return None
    k = minutes // 5
    pieces = []
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    for day, g in df5.groupby(df5.index.date):
        origin = pd.Timestamp(day) + pd.Timedelta(hours=SESSION_OPEN_HOUR, minutes=SESSION_OPEN_MINUTE)
        rs = g.resample(f"{minutes}min", origin=origin, label="left", closed="left")
        bars = rs.agg(agg)
        counts = rs["close"].count()
        pieces.append(bars[counts == k].dropna())
    out = pd.concat(pieces) if pieces else pd.DataFrame()
    return out if not out.empty else None


class FeedHealth:
    """Counts why bar loads failed, and how many cycles in a row produced no usable bars.

    A cycle is "empty" when it tried to load bars and no symbol got a complete set of frames.
    After EMPTY_CYCLES_ALERT empty cycles in a row, feed_down is True. The caller decides what
    happens next (alert, dashboard). This class never sends orders.
    """

    EMPTY_CYCLES_ALERT = 3

    def __init__(self) -> None:
        self._attempts = 0
        self._ok = 0
        self._reasons: Dict[str, int] = {}
        self._history: Dict[str, Dict[str, object]] = {}
        self._stale_samples: list = []  # first few stale rejects this cycle: which bar was last, and how old
        self.consecutive_empty_cycles = 0
        self.last_cycle: Dict[str, object] = {}

    def attempt(self) -> None:
        self._attempts += 1

    def ok(self) -> None:
        self._ok += 1

    def reason(self, name: str) -> None:
        self._reasons[name] = self._reasons.get(name, 0) + 1

    # ---- per-interval history calls (keyed by the OpenAlgo interval, e.g. "5m") --------------

    def _hist(self, interval: str) -> Dict[str, object]:
        return self._history.setdefault(interval, {"calls": 0, "ok": 0, "failed": {}, "from_cache": 0})

    STALE_SAMPLES_PER_CYCLE = 5

    def stale_sample(self, label: str, symbol: str, now: datetime, last_raw_bar: datetime,
                     last_closed_end: datetime) -> None:
        """Record one stale reject: the time asked for, the last bar the vendor sent, and the closed bar's end."""
        if len(self._stale_samples) >= self.STALE_SAMPLES_PER_CYCLE:
            return
        self._stale_samples.append({
            "label": label, "symbol": symbol, "now": now.isoformat(timespec="seconds"),
            "last_raw_bar_start": last_raw_bar.isoformat(timespec="seconds"),
            "last_closed_bar_end": last_closed_end.isoformat(timespec="seconds"),
            "age_min": round((now - last_closed_end).total_seconds() / 60.0, 1),
        })

    def history_call(self, interval: str) -> None:
        """One history request was sent to OpenAlgo for this interval."""
        self._hist(interval)["calls"] += 1

    def history_ok(self, interval: str) -> None:
        """The history reply for this interval was usable."""
        self._hist(interval)["ok"] += 1

    def history_failed(self, interval: str, reason: str) -> None:
        """The history call for this interval failed (timeout, bad status, no bars, ...)."""
        failed = self._hist(interval)["failed"]
        failed[reason] = failed.get(reason, 0) + 1

    def history_from_cache(self, interval: str) -> None:
        """A failed history call was covered by the last good bars saved on disk."""
        self._hist(interval)["from_cache"] += 1

    def end_cycle(self) -> None:
        empty = self._attempts > 0 and self._ok == 0
        self.consecutive_empty_cycles = self.consecutive_empty_cycles + 1 if empty else 0
        self.last_cycle = {"attempts": self._attempts, "ok": self._ok, "reasons": dict(self._reasons),
                           "history": {k: {"calls": v["calls"], "ok": v["ok"],
                                           "failed": dict(v["failed"]), "from_cache": v["from_cache"]}
                                       for k, v in self._history.items()},
                           "stale_samples": list(self._stale_samples)}
        self._attempts = 0
        self._ok = 0
        self._reasons = {}
        self._history = {}
        self._stale_samples = []

    @property
    def feed_down(self) -> bool:
        return self.consecutive_empty_cycles >= self.EMPTY_CYCLES_ALERT

    def summary(self) -> Dict[str, object]:
        return {"feed_down": self.feed_down,
                "consecutive_empty_cycles": self.consecutive_empty_cycles,
                "last_cycle": self.last_cycle}


class MultiTimeframeBars:
    """Loads closed bars for the MTF, HTF and LTF labels through a read-only history reader."""

    def __init__(self, reader, api_key: str, timeframes: Dict[str, str], exchange: str = "NSE",
                 max_bar_age_minutes: float = 15.0, daily_max_stale_days: int = 4,
                 bar_cache_dir: Optional[str] = None) -> None:
        if not api_key:
            raise ValueError("MultiTimeframeBars needs an API key")
        for role in ROLES:
            if timeframes.get(role) not in OPENALGO_INTERVAL:
                raise ValueError(f"{role} timeframe must be one of: {', '.join(OPENALGO_INTERVAL)}")
        self._reader = reader
        self._key = api_key
        self._exchange = exchange
        self._labels = {role: timeframes[role] for role in ROLES}
        self._max_age = float(max_bar_age_minutes)
        self._daily_stale = int(daily_max_stale_days)
        self.health = FeedHealth()
        # Disk fallback is OFF unless a directory is given (default None keeps current behaviour).
        self._cache_dir = Path(bar_cache_dir) if bar_cache_dir else None
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        # Per-minute memo: the same symbol and label is fetched once per minute, not once per call.
        self._memo: Dict[tuple, Optional[pd.DataFrame]] = {}
        self._memo_reason: Dict[tuple, str] = {}  # why a memoised load gave None (same minute)
        self._memo_minute: Optional[datetime] = None
        # Why the last closed_frames call gave None, e.g. "mtf:bad_status" (for the cycle log).
        # Empty after a call that gave frames. Per call, so each symbol's reason is its own.
        self.last_reason = ""
        self._last_fail = ""

    # ---- memo (item 4) -------------------------------------------------------------------------

    def _roll_memo(self, now: datetime) -> None:
        minute = now.replace(second=0, microsecond=0)
        if minute != self._memo_minute:
            self._memo.clear()
            self._memo_reason.clear()
            self._memo_minute = minute

    # ---- disk fallback (item 6) ----------------------------------------------------------------

    def _cache_path(self, symbol: str, label: str) -> Optional[Path]:
        if self._cache_dir is None:
            return None
        # The label is part of the name: 75m and 125m share the 5m interval but hold different bars.
        return self._cache_dir / f"{_UNSAFE_NAME.sub('_', symbol)}__{label}.pkl"

    def _save_cache(self, symbol: str, label: str, df: pd.DataFrame) -> None:
        path = self._cache_path(symbol, label)
        if path is None:
            return
        tmp = path.with_suffix(".tmp")
        try:
            df.to_pickle(tmp)
            os.replace(tmp, path)
        except Exception:  # noqa: BLE001 - the cache is best effort; a failed save never blocks a cycle
            return

    def _from_cache(self, symbol: str, label: str, reason: str) -> Optional[pd.DataFrame]:
        self.health.reason(reason)
        self.health.history_failed(OPENALGO_INTERVAL[label], reason)
        self._last_fail = reason
        path = self._cache_path(symbol, label)
        if path is None or not path.exists():
            return None
        try:
            df = pd.read_pickle(path)
        except Exception:  # noqa: BLE001 - unreadable cache is treated as no cache
            return None
        if not isinstance(df, pd.DataFrame) or df.empty:
            return None
        self.health.reason("served_from_cache")
        self.health.history_from_cache(OPENALGO_INTERVAL[label])
        return df

    # ---- loading -------------------------------------------------------------------------------

    def _load(self, symbol: str, label: str, now: datetime) -> Optional[pd.DataFrame]:
        days = LOOKBACK_DAYS.get(label, DEFAULT_LOOKBACK_DAYS)
        start = (now - timedelta(days=days)).date().isoformat()
        end = now.date().isoformat()
        interval = OPENALGO_INTERVAL[label]
        self.health.history_call(interval)  # counted per interval: "5m" also covers the 75m/125m builds
        try:
            reply = self._reader.history(self._key, symbol, self._exchange, interval, start, end)
        except Exception:  # noqa: BLE001 - timeout or network error: fall back, never guess
            return self._from_cache(symbol, label, "timeout_or_error")
        if not isinstance(reply, dict) or reply.get("status") != "success":
            return self._from_cache(symbol, label, "bad_status")
        df = rows_to_frame(reply.get("data"))
        if df is None or df.empty:
            return self._from_cache(symbol, label, "no_bars")
        if label in AGGREGATE_MINUTES:
            df = aggregate_session(df.iloc[:-1], AGGREGATE_MINUTES[label])  # drop the 5m bar still forming
            if df is None:
                return self._from_cache(symbol, label, "no_bars")
        self.health.history_ok(interval)
        self._save_cache(symbol, label, df)
        return df

    def _window(self, symbol: str, label: str, now: datetime) -> Optional[pd.DataFrame]:
        self._roll_memo(now)
        key = (symbol, label, now.date())
        if key not in self._memo:
            self._last_fail = ""
            self._memo[key] = self._load(symbol, label, now)
            self._memo_reason[key] = self._last_fail
        else:
            self._last_fail = self._memo_reason.get(key, "")  # the reason of the load this minute
        return self._memo[key]

    def _fail(self, reason: str) -> None:
        self.health.reason(reason)
        self._last_fail = reason
        return None

    def _closed(self, symbol: str, label: str, now: datetime) -> Optional[pd.DataFrame]:
        df = self._window(symbol, label, now)
        if df is None:
            return None
        if label in DAILY_LIKE:
            # A bar is closed when its date is before the start of the current period: today for daily,
            # this week's Monday for weekly, the 1st of this month for monthly. This holds whichever day
            # the vendor dates the bar with.
            if label == "1d":
                period_start = now.date()
                fresh_from = None  # daily: freshness checked below by the stale-days limit
            elif label == "1w":
                period_start = now.date() - timedelta(days=now.date().weekday())
                fresh_from = period_start - timedelta(days=7)  # the last closed bar must be the previous week's
            else:
                period_start = now.date().replace(day=1)
                fresh_from = (period_start - timedelta(days=1)).replace(day=1)  # ... and the previous month's
            closed = df[df.index.date < period_start]
            if len(closed) < MIN_BARS:
                return self._fail("too_few_bars")
            if label == "1d":
                if (now.date() - closed.index[-1].date()).days > self._daily_stale:
                    return self._fail("stale")
            elif closed.index[-1].date() < fresh_from:
                return self._fail("stale")
            return closed
        # 75m/125m frames come back already without the forming bar and with complete buckets only
        closed = df if label in AGGREGATE_MINUTES else df.iloc[:-1]  # the last row is the bar still forming
        # 2026-12-07: the vendor can publish the NEXT bar's row a few seconds before its start. Then the
        # row before the last one still has its end in the future and the whole set was refused as
        # "stale" (age < 0). A bar is closed only when its end is at or before `now`, so keep those only.
        closed = closed[closed.index + pd.Timedelta(minutes=MINUTES[label]) <= pd.Timestamp(now)]
        if len(closed) < MIN_BARS:
            return self._fail("too_few_bars")
        closed_end = closed.index[-1] + timedelta(minutes=MINUTES[label])
        age = now - closed_end
        if not (timedelta(0) <= age <= timedelta(minutes=self._max_age)):
            self.health.stale_sample(label, symbol, now, df.index[-1], closed_end)  # 2026-12-04 diagnostics
            return self._fail("stale")
        return closed

    def closed_frames(self, symbol: str, now: datetime) -> Optional[Dict[str, pd.DataFrame]]:
        """{"mtf": df, "htf": df, "ltf": df} with closed bars only, or None if any feed is unusable."""
        self.health.attempt()
        self.last_reason = ""
        out: Dict[str, pd.DataFrame] = {}
        for role in ROLES:
            self._last_fail = ""
            df = self._closed(symbol, self._labels[role], now)
            if df is None:
                self.last_reason = f"{role}:{self._last_fail or 'no_reason'}"
                return None
            out[role] = df
        self.health.ok()
        return out

    def finish_cycle(self) -> Dict[str, object]:
        """Call once per supervisor cycle. Closes the cycle's counters and returns the health summary."""
        self.health.end_cycle()
        return self.health.summary()