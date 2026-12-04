"""Listing grace (owner choice A, 2026-12-04): a failed lookup keeps today's last real listing for 30 minutes."""
from datetime import datetime, timedelta

from quant.data.exchange_bars import ExchangeBars


class _Reader:
    last_reason = ""

    def __init__(self, tag):
        self.tag = tag

    def bars(self, sym, now):
        return f"{self.tag}-bars"


class _Script:
    """Listing answers in order: a string is an exchange, None is 'no usable quote', an exception is raised."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def __call__(self, symbol):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


T0 = datetime(2026, 12, 4, 10, 0)


def _bars(listing):
    return ExchangeBars({"NSE": _Reader("NSE"), "BSE": _Reader("BSE")}, listing=listing, mono=lambda: 0.0)


def test_failed_lookup_within_grace_uses_todays_last_listing():
    bars = _bars(_Script("NSE", None))
    assert bars.bars("INFY", T0) == "NSE-bars"
    # 5 minutes later the TTL has expired and the lookup fails: the grace window still holds NSE.
    assert bars.bars("INFY", T0 + timedelta(minutes=5)) == "NSE-bars"


def test_exception_in_lookup_also_uses_grace():
    bars = _bars(_Script("BSE", ConnectionError("depth timed out")))
    assert bars.bars("TCS", T0) == "BSE-bars"
    assert bars.bars("TCS", T0 + timedelta(minutes=6)) == "BSE-bars"


def test_failed_lookup_after_grace_gives_no_bars():
    bars = _bars(_Script("NSE", None))
    bars.bars("INFY", T0)
    assert bars.bars("INFY", T0 + timedelta(minutes=31)) is None
    assert bars.last_reason == "no listing: NSE and BSE quotes both unusable"


def test_grace_never_carries_into_the_next_day():
    bars = _bars(_Script("NSE", None))
    bars.bars("INFY", T0)
    assert bars.bars("INFY", datetime(2026, 12, 5, 10, 0)) is None


def test_a_real_answer_always_wins_over_grace():
    bars = _bars(_Script("NSE", "BSE"))
    bars.bars("ITC", T0)
    assert bars.bars("ITC", T0 + timedelta(minutes=6)) == "BSE-bars"


def test_no_earlier_listing_means_no_grace():
    bars = _bars(_Script(None))
    assert bars.bars("HCLTECH", T0) is None


def test_grace_is_retried_lookup_each_read_not_cached():
    script = _Script("NSE", None, None)
    bars = _bars(script)
    bars.bars("INFY", T0)                              # real answer, cached for the 5-minute TTL
    bars.bars("INFY", T0 + timedelta(minutes=1))       # cache hit: no lookup
    bars.bars("INFY", T0 + timedelta(minutes=6))       # TTL over, lookup fails: grace answers
    bars.bars("INFY", T0 + timedelta(minutes=7))       # failed again: looked up again, not cached
    assert script.calls == 3
