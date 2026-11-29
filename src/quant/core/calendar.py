"""Trading calendar loader. Holidays come from a CSV you maintain from the exchange's published list.

Flow stage: Trading calendar
Status: PHASE 3 IMPLEMENTED
Existing code to reuse or wrap (do not copy): src/quant/blue_engine/core/time_utils.py
NOTE: config/calendar/holidays.csv holds the 2026 NSE holidays. An empty file means no holidays
are known. Then is_trading_day() returns True for every weekday, so the caller must treat such
dates as unverified (TradingCalendar.verified is False). Do not trade on unverified dates.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import FrozenSet, Optional, Set
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
WINDOW_DAYS = 7  # the calendar must cover today plus this many days to count as verified


class TradingCalendar:
    def __init__(self, holidays: Set[date], verified: bool,
                 covered_years: FrozenSet[int] = frozenset()) -> None:
        self.holidays = holidays
        self.verified = verified
        self.covered_years = covered_years

    @classmethod
    def from_csv(cls, path, as_of: Optional[date] = None) -> "TradingCalendar":
        """Load the holiday file. A year counts as covered when the file has a row for it.

        verified is True only when every day from as_of (IST today) to as_of + WINDOW_DAYS
        is in a covered year. A file that ends before the window is stale, so the caller
        must refuse to trade.
        """
        df = pd.read_csv(Path(path), parse_dates=["date"])
        if df.empty:
            return cls(set(), verified=False)
        holidays = {d.date() for d in df["date"]}
        cal = cls(holidays, verified=False, covered_years=frozenset(d.year for d in holidays))
        today = as_of if as_of is not None else datetime.now(IST).date()
        cal.verified = cal.covers_window(today)
        return cal

    def covers(self, day: date) -> bool:
        return day.year in self.covered_years

    def covers_window(self, start: date, days: int = WINDOW_DAYS) -> bool:
        return all(self.covers(start + timedelta(days=i)) for i in range(days + 1))

    def is_trading_day(self, day: date) -> bool:
        return day.weekday() < 5 and day not in self.holidays

    def next_trading_day(self, day: date) -> date:
        d = day + timedelta(days=1)
        while not self.is_trading_day(d):
            d += timedelta(days=1)
        return d

    def settlement_date(self, trade_day: date) -> date:
        """Delivery (CNC) settles T+1 on trading days. Raises if the calendar is not verified."""
        if not self.verified:
            raise ValueError("calendar not verified: cannot compute settlement date")
        return self.next_trading_day(trade_day)
