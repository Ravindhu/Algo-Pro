"""Per-symbol bar read time (2026-12-04).

A cycle's `now` is taken once. A symbol read a few seconds later can get the bar that starts at the next
boundary, and with the old `now` that bar looked like it was in the future and was skipped.
"""
from datetime import datetime

import pandas as pd

from quant.data.live_bars import is_fresh
from quant.execution.strategy_bot import bar_read_time


def test_no_time_passed_gives_the_cycle_now():
    now = datetime(2026, 12, 4, 11, 59, 58)
    assert bar_read_time(now, 100.0, 100.0) == now


def test_elapsed_seconds_are_added():
    now = datetime(2026, 12, 4, 11, 59, 58)
    assert bar_read_time(now, 100.0, 104.0) == datetime(2026, 12, 4, 12, 0, 2)


def test_a_clock_that_goes_backwards_never_moves_time_back():
    now = datetime(2026, 12, 4, 11, 59, 58)
    assert bar_read_time(now, 100.0, 99.0) == now


def test_boundary_bar_is_fresh_for_a_read_after_the_boundary():
    # The 12:00 bar read at 12:00:02 is current. With the cycle's 11:59:58 it looked like the future.
    bar_start = pd.Timestamp("2026-12-04 12:00:00")
    df = pd.DataFrame({"close": [1.0]}, index=pd.DatetimeIndex([bar_start]))
    assert is_fresh(df, bar_read_time(datetime(2026, 12, 4, 11, 59, 58), 100.0, 104.0), 15.0)
    assert not is_fresh(df, datetime(2026, 12, 4, 11, 59, 58), 15.0)
