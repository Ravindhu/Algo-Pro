"""Per-interval history-call counter for MultiTimeframeBars and its per-cycle audit entry."""
from datetime import datetime, timedelta

import pandas as pd

from quant.data.mtf_bars import MultiTimeframeBars
from quant.execution.strategy_bot import StrategyBot

NOW = datetime(2026, 12, 1, 10, 0)
TF = {"mtf": "5m", "htf": "1d", "ltf": "1m"}  # MTF is the 5-minute history call


class RaisingReader:
    def __init__(self):
        self.intervals = []

    def history(self, key, symbol, exchange, interval, start, end):
        self.intervals.append(interval)
        raise TimeoutError("hang")


class BadStatusReader:
    def history(self, key, symbol, exchange, interval, start, end):
        return {"status": "error", "message": "x"}


class EmptyReader:
    def history(self, key, symbol, exchange, interval, start, end):
        return {"status": "success", "data": []}


class Recorder:
    def __init__(self):
        self.rows = []

    def append(self, kind, payload):
        self.rows.append((kind, payload))


def _hist(summary, interval):
    return summary["last_cycle"]["history"].get(interval)


def test_timeout_is_counted_under_its_interval():
    reader = RaisingReader()
    feed = MultiTimeframeBars(reader, "key", TF)
    feed.closed_frames("TCS", NOW)
    summary = feed.finish_cycle()
    assert _hist(summary, "5m") == {"calls": 1, "ok": 0,
                                    "failed": {"timeout_or_error": 1}, "from_cache": 0}


def test_bad_status_and_no_bars_are_split_by_reason():
    feed = MultiTimeframeBars(BadStatusReader(), "key", TF)
    feed.closed_frames("TCS", NOW)
    feed.closed_frames("INFY", NOW)
    assert _hist(feed.finish_cycle(), "5m")["failed"] == {"bad_status": 2}

    feed = MultiTimeframeBars(EmptyReader(), "key", TF)
    feed.closed_frames("TCS", NOW)
    assert _hist(feed.finish_cycle(), "5m")["failed"] == {"no_bars": 1}


def test_same_minute_memo_is_not_a_second_call():
    reader = RaisingReader()
    feed = MultiTimeframeBars(reader, "key", TF)
    feed.closed_frames("TCS", NOW)
    feed.closed_frames("TCS", NOW)
    assert _hist(feed.finish_cycle(), "5m")["calls"] == 1
    assert reader.intervals == ["5m"]


def test_failed_call_covered_by_disk_cache_is_counted_as_from_cache(tmp_path):
    feed = MultiTimeframeBars(RaisingReader(), "key", TF, bar_cache_dir=str(tmp_path))
    path = feed._cache_path("TCS", "5m")
    pd.DataFrame({"open": [1.0]}, index=[NOW]).to_pickle(path)
    feed.closed_frames("TCS", NOW)
    hist = _hist(feed.finish_cycle(), "5m")
    assert hist["failed"] == {"timeout_or_error": 1}
    assert hist["from_cache"] == 1


def test_counts_reset_each_cycle():
    feed = MultiTimeframeBars(RaisingReader(), "key", TF)
    feed.closed_frames("TCS", NOW)
    feed.finish_cycle()
    assert _hist(feed.finish_cycle(), "5m") is None


def test_close_history_cycle_logs_one_history_feed_entry():
    feed = MultiTimeframeBars(RaisingReader(), "key", TF)
    feed.closed_frames("TCS", NOW)
    bot = StrategyBot.__new__(StrategyBot)  # no broker wiring needed for this one method
    bot._history_feed = feed
    bot._audit = Recorder()
    bot.close_history_cycle()
    kinds = [k for k, _ in bot._audit.rows]
    assert kinds == ["history_feed"]
    payload = bot._audit.rows[0][1]
    assert payload["last_cycle"]["history"]["5m"]["failed"] == {"timeout_or_error": 1}


def test_close_history_cycle_is_a_no_op_without_a_feed():
    bot = StrategyBot.__new__(StrategyBot)
    bot._history_feed = None
    bot._audit = Recorder()
    bot.close_history_cycle()
    assert bot._audit.rows == []


def _stale_rows(start: datetime, count: int, minutes: int = 5):
    """OpenAlgo-style rows: epoch seconds of naive IST times (IST is UTC+5:30)."""
    rows = []
    for i in range(count):
        t = start + timedelta(minutes=minutes * i)
        epoch = int((t - timedelta(hours=5, minutes=30) - datetime(1970, 1, 1)).total_seconds())
        rows.append({"timestamp": epoch, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1})
    return rows


class OldBarsReader:
    """Vendor returns bars that ended long before the cycle time (the stale case)."""

    def __init__(self, count=60):
        self.rows = _stale_rows(datetime(2026, 12, 1, 0, 0), count)

    def history(self, key, symbol, exchange, interval, start, end):
        return {"status": "success", "data": self.rows}


def test_stale_reject_records_last_bar_and_age():
    feed = MultiTimeframeBars(OldBarsReader(), "key", TF)
    assert feed.closed_frames("TCS", NOW) is None
    sample = _hist_stale(feed.finish_cycle())
    assert sample["label"] == "5m" and sample["symbol"] == "TCS"
    assert sample["now"] == "2026-12-01T10:00:00"
    assert sample["age_min"] > 15


def test_stale_samples_are_capped_per_cycle():
    feed = MultiTimeframeBars(OldBarsReader(), "key", TF)
    for sym in ["A", "B", "C", "D", "E", "F", "G"]:
        feed.closed_frames(sym, NOW)
    assert len(feed.finish_cycle()["last_cycle"]["stale_samples"]) == 5


def _hist_stale(summary):
    samples = summary["last_cycle"]["stale_samples"]
    assert samples, "no stale sample recorded"
    return samples[0]
