"""The bar read time must include the time spent resolving the listing (2026-12-04).

The bot passes the time it had when the symbol's read began. ExchangeBars may then take ~10 s to
resolve the listing (NSE quote, then BSE, then the depth top of book). If the bar reader still got
the old time, the 12:30 bar looked like the future and the symbol was skipped as "no fresh bars".
"""
from datetime import datetime

from quant.data.exchange_bars import ExchangeBars


class _FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class _RecordingBars:
    last_reason = ""

    def __init__(self) -> None:
        self.seen = []

    def bars(self, symbol, now):
        self.seen.append(now)
        return "df"


def test_slow_listing_moves_the_bar_read_time_forward():
    clock = _FakeClock()
    nse = _RecordingBars()

    def slow_listing(symbol):
        clock.t += 10.0  # the depth fallback takes ~10 s
        return "NSE"

    bars = ExchangeBars({"NSE": nse}, listing=slow_listing, mono=clock)
    assert bars.bars("INFY", datetime(2026, 12, 4, 12, 29, 59)) == "df"
    assert nse.seen == [datetime(2026, 12, 4, 12, 30, 9)]


def test_cached_listing_keeps_the_time_unchanged():
    clock = _FakeClock()
    nse = _RecordingBars()
    bars = ExchangeBars({"NSE": nse}, listing=lambda s: "NSE", mono=clock)
    bars.bars("INFY", datetime(2026, 12, 4, 12, 29, 59))  # first call resolves the listing (no time passes)
    bars.bars("INFY", datetime(2026, 12, 4, 12, 30, 2))
    assert nse.seen == [datetime(2026, 12, 4, 12, 29, 59), datetime(2026, 12, 4, 12, 30, 2)]
