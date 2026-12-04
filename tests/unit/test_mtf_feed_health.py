"""Feed health, per-minute reuse and disk fallback for MultiTimeframeBars (items 4-6)."""
from datetime import datetime

import pandas as pd

from quant.data.mtf_bars import FeedHealth, MultiTimeframeBars

NOW = datetime(2026, 12, 1, 10, 0)
TF = {"mtf": "15m", "htf": "1d", "ltf": "5m"}


class RaisingReader:
    def __init__(self):
        self.calls = 0

    def history(self, *args, **kwargs):
        self.calls += 1
        raise TimeoutError("hang")


class ErrorReader:
    def __init__(self):
        self.calls = 0

    def history(self, *args, **kwargs):
        self.calls += 1
        return {"status": "error", "message": "x"}


def test_failure_records_reason_and_returns_none():
    feed = MultiTimeframeBars(RaisingReader(), "key", TF)
    assert feed.closed_frames("RELIANCE", NOW) is None
    summary = feed.finish_cycle()
    assert summary["last_cycle"]["reasons"]["timeout_or_error"] >= 1


def test_same_minute_reuses_fetch():
    reader = ErrorReader()
    feed = MultiTimeframeBars(reader, "key", TF)
    feed.closed_frames("RELIANCE", NOW)
    first = reader.calls
    feed.closed_frames("RELIANCE", NOW)
    assert reader.calls == first


def test_feed_down_after_three_empty_cycles():
    feed = MultiTimeframeBars(RaisingReader(), "key", TF)
    for _ in range(3):
        feed.closed_frames("RELIANCE", NOW)
        feed.finish_cycle()
    assert feed.health.feed_down


def test_closed_frames_names_the_failed_timeframe_and_reason():
    feed = MultiTimeframeBars(ErrorReader(), "key", TF)
    assert feed.closed_frames("TCS", NOW) is None
    assert feed.last_reason == "mtf:bad_status"


def test_idle_cycle_is_not_empty():
    health = FeedHealth()
    health.end_cycle()
    assert health.consecutive_empty_cycles == 0


def test_disk_cache_used_when_history_fails(tmp_path):
    frame = pd.DataFrame(
        {"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0], "volume": [1]},
        index=pd.DatetimeIndex([datetime(2026, 12, 1, 9, 15)]),
    )
    feed = MultiTimeframeBars(RaisingReader(), "key", TF, bar_cache_dir=str(tmp_path))
    feed._save_cache("RELIANCE", "15m", frame)
    got = feed._window("RELIANCE", "15m", NOW)
    assert got is not None
    summary = feed.finish_cycle()
    assert summary["last_cycle"]["reasons"]["served_from_cache"] == 1