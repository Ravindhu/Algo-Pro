"""
time_utils.py — IST time helpers used by POV cutoff/squareoff.

No SDK calls here. Pure utility functions.
"""
from datetime import datetime, time as dtime
from pathlib import Path
try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:
    IST = None  # type: ignore


def ist_now() -> datetime:
    """Current time in IST (Asia/Kolkata). Naive if zoneinfo is unavailable."""
    if IST is not None:
        return datetime.now(IST)
    return datetime.now()


def parse_hhmm(value: str) -> dtime:
    """Parse an 'HH:MM' 24-hour string into a datetime.time.

    Used to convert the cutoff_time and squareoff_time config fields into
    comparable time values.
    """
    h, m = value.strip().split(":")
    return dtime(int(h), int(m))


def is_past_cutoff(value: str, now: datetime | None = None) -> bool:
    """Return True if the current IST time is at or past the given 'HH:MM'.

    Args:
        value: 'HH:MM' string (e.g., '15:15')
        now:   Optional reference time; defaults to ist_now().

    Used by the POV slicer to stop accumulation at cutoff_time and start
    aggressive exit at squareoff_time.
    """
    if now is None:
        now = ist_now()
    cutoff = parse_hhmm(value)
    return now.time() >= cutoff


# ---------------------------------------------------------------------------
# Market session (audit 2026-10-29, LIVE-11)
# ---------------------------------------------------------------------------
#: NSE/BSE continuous trading session, IST.
SESSION_OPEN = dtime(9, 15)
SESSION_CLOSE = dtime(15, 30)
#: Operators should be able to stop NEW entries well before the close.
DEFAULT_ENTRY_CUTOFF = "15:15"

#: Holiday calendar the live path reads (OpenAlgo-fed, config/calendar/holidays.csv).
#: Tests replace this path. Resolved from the repo root, not the working directory.
HOLIDAY_CSV = Path(__file__).resolve().parents[4] / "config" / "calendar" / "holidays.csv"


def is_trading_day(now: datetime | None = None) -> tuple[bool, str]:
    """Is today an open trading day? FAILS CLOSED (plan 2026-11-29).

    Closed on a weekend, on a listed holiday, and whenever the holiday calendar cannot
    be read or does not cover today through today + 7 days. A day opens only when the
    calendar is verified. Returns ``(ok, reason)``.
    """
    from quant.core.calendar import TradingCalendar

    now = now or ist_now()
    if now.weekday() >= 5:                       # Sat=5, Sun=6
        return False, f"{now.strftime('%A')} - market closed"
    try:
        cal = TradingCalendar.from_csv(HOLIDAY_CSV, as_of=now.date())
    except Exception as exc:
        return False, f"holiday calendar unreadable ({type(exc).__name__}) - no new trading"
    if not cal.verified:
        return False, (f"holiday calendar not verified from {now.date()} "
                       "(needs 7 days ahead) - no new trading")
    if not cal.is_trading_day(now.date()):
        return False, f"{now.strftime('%Y-%m-%d')} is an exchange holiday"
    return True, "trading day (holiday calendar verified)"


def market_session_state(now: datetime | None = None,
                         entry_cutoff: str = DEFAULT_ENTRY_CUTOFF
                         ) -> dict:
    """Classify the current IST time against the continuous session.

    Returns ``{"open": bool, "state": str, "reason": str, "now": iso}`` where
    ``state`` is one of ``closed_day`` (weekend/holiday), ``before_open``,
    ``open``, ``no_new_entries`` (past the entry cutoff but before the close)
    and ``after_close``.

    This is a *deterministic clock* check, not a market-data check: it cannot
    know about an unscheduled closure or a special session. Pair it with a
    live quote (the caller already does) before trading.
    """
    now = now or ist_now()
    stamp = now.strftime("%Y-%m-%dT%H:%M:%S%z")
    ok, why = is_trading_day(now)
    if not ok:
        return {"open": False, "state": "closed_day", "reason": why, "now": stamp}
    t = now.time()
    if t < SESSION_OPEN:
        return {"open": False, "state": "before_open",
                "reason": f"{t.strftime('%H:%M')} < 09:15", "now": stamp}
    if t >= SESSION_CLOSE:
        return {"open": False, "state": "after_close",
                "reason": f"{t.strftime('%H:%M')} >= 15:30", "now": stamp}
    try:
        cutoff = parse_hhmm(entry_cutoff)
    except Exception:
        cutoff = None
    if cutoff is not None and t >= cutoff:
        return {"open": True, "state": "no_new_entries",
                "reason": f"{t.strftime('%H:%M')} >= entry cutoff {entry_cutoff}; "
                          "exits only", "now": stamp}
    return {"open": True, "state": "open",
            "reason": "inside continuous session", "now": stamp}
