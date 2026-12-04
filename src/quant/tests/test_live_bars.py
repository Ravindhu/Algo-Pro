"""Flow stage: Market inputs, Data and features, Stale-feed and missing-bar checks.
Status: TESTS for PHASE 3 IMPLEMENTED live bars and the read-only history call.
"""
from datetime import datetime, timedelta

import pandas as pd
import pytest

from quant.data.live_bars import LiveBars, is_fresh, rows_to_frame
from quant.execution.readonly_client import OpenAlgoReadOnly

NOW = datetime(2026, 11, 10, 10, 15)


def _intraday_rows(n=40, end=NOW - timedelta(minutes=5), key="datetime"):
    rows = []
    for i in range(n):
        t = end - timedelta(minutes=5 * (n - 1 - i))
        rows.append({key: t.strftime("%Y-%m-%d %H:%M:%S"), "open": 100.0, "high": 101.0,
                     "low": 99.0, "close": 100.5, "volume": 1000.0 + i})
    return rows


def _daily_rows(today_volume=999_999.0):
    rows = []
    for d in range(1, 11):
        day = datetime(2026, 11, 10) - timedelta(days=d)
        rows.append({"datetime": day.strftime("%Y-%m-%d 00:00:00"), "open": 99.0, "high": 101.0,
                     "low": 98.0, "close": 100.0 + d, "volume": 1000.0})
    rows.append({"datetime": "2026-11-10 00:00:00", "open": 99.0, "high": 101.0, "low": 98.0,
                 "close": 150.0, "volume": today_volume})
    return rows


class _Reader:
    def __init__(self, intraday=None, daily=None, status="success", raise_on_history=False,
                 search_reply=None):
        self.intraday = intraday
        self.daily = daily
        self.status = status
        self.raise_on_history = raise_on_history
        self.search_reply = search_reply
        self.calls = []

    def history(self, api_key, symbol, exchange, interval, start_date, end_date):
        self.calls.append((symbol, interval, start_date, end_date))
        if self.raise_on_history:
            raise OSError("network")
        data = self.daily if interval == "D" else self.intraday
        return {"status": self.status, "data": data}

    def search_symbol(self, api_key, symbol, exchange="NSE"):
        if isinstance(self.search_reply, Exception):
            raise self.search_reply
        return self.search_reply or {"status": "success", "data": [{"symbol": symbol, "lotsize": 1}]}


# --- read-only history call ---

def test_history_payload_and_path():
    seen = {}

    def transport(url, payload):
        seen["url"], seen["payload"] = url, payload
        return {"status": "success", "data": []}

    reader = OpenAlgoReadOnly("http://host/", transport)
    reader.history("KEY", "INFY", "NSE", "5m", "2026-11-05", "2026-11-10")
    assert seen["url"] == "http://host/api/v1/history"
    assert seen["payload"]["interval"] == "5m"
    assert seen["payload"]["apikey"] == "KEY"


def test_history_refuses_empty_key():
    reader = OpenAlgoReadOnly("http://host", lambda u, p: {})
    with pytest.raises(ValueError):
        reader.history("", "INFY", "NSE", "5m", "a", "b")


def test_read_client_has_no_order_method():
    for name in ("place", "place_child", "cancel", "modify"):
        assert not hasattr(OpenAlgoReadOnly, name)


# --- row parsing ---

def test_rows_to_frame_sorts_and_types_columns():
    rows = list(reversed(_intraday_rows(5)))
    df = rows_to_frame(rows)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.is_monotonic_increasing
    assert df["volume"].dtype.kind == "f"


def test_rows_to_frame_rejects_missing_columns_and_empty():
    assert rows_to_frame([]) is None
    assert rows_to_frame([{"datetime": "2026-11-10 10:00:00", "open": 1}]) is None
    assert rows_to_frame("not a list") is None


def test_rows_to_frame_accepts_timestamp_key():
    df = rows_to_frame(_intraday_rows(3, key="timestamp"))
    assert df is not None and len(df) == 3


def test_rows_to_frame_converts_tz_aware_to_ist_naive():
    rows = [{"datetime": "2026-11-10T04:45:00+00:00", "open": 1, "high": 1, "low": 1,
             "close": 1, "volume": 1}]
    df = rows_to_frame(rows)
    assert df.index[0] == pd.Timestamp("2026-11-10 10:15:00")


# --- freshness ---

def test_is_fresh_within_limit_and_stale_beyond():
    df = rows_to_frame(_intraday_rows(3))
    assert is_fresh(df, NOW, 15) is True
    assert is_fresh(df, NOW + timedelta(minutes=30), 15) is False


def test_future_bar_is_not_fresh():
    df = rows_to_frame(_intraday_rows(3, end=NOW + timedelta(minutes=5)))
    assert is_fresh(df, NOW, 15) is False


# --- LiveBars ---

def test_bars_returns_frame_for_fresh_feed():
    lb = LiveBars(_Reader(intraday=_intraday_rows(40)), "KEY")
    df = lb.bars("INFY", NOW)
    assert df is not None and len(df) == 40


def test_bars_none_on_error_status_or_exception():
    assert LiveBars(_Reader(intraday=_intraday_rows(40), status="error"), "KEY").bars("INFY", NOW) is None
    assert LiveBars(_Reader(raise_on_history=True), "KEY").bars("INFY", NOW) is None


def test_bars_none_when_too_few_or_stale():
    assert LiveBars(_Reader(intraday=_intraday_rows(10)), "KEY").bars("INFY", NOW) is None
    stale = _intraday_rows(40, end=NOW - timedelta(hours=2))
    assert LiveBars(_Reader(intraday=stale), "KEY").bars("INFY", NOW) is None


def test_bars_requests_intraday_interval():
    reader = _Reader(intraday=_intraday_rows(40))
    LiveBars(reader, "KEY", interval="5m").bars("INFY", NOW)
    assert reader.calls[0][1] == "5m"


def test_daily_stats_exclude_today():
    lb = LiveBars(_Reader(daily=_daily_rows()), "KEY")
    stats = lb.daily_stats("INFY", NOW)
    assert stats["adv_shares"] == pytest.approx(1000.0)  # today's 999,999 is not used
    assert stats["prev_close"] == pytest.approx(101.0)   # yesterday's close


def test_daily_stats_none_when_too_little_history():
    short = _daily_rows()[-3:]
    assert LiveBars(_Reader(daily=short), "KEY").daily_stats("INFY", NOW) is None


def test_daily_stats_none_on_error():
    assert LiveBars(_Reader(daily=_daily_rows(), status="error"), "KEY").daily_stats("INFY", NOW) is None


def _daily_calls(reader):
    return [c for c in reader.calls if c[1] == "D"]


def test_daily_stats_cached_for_the_same_day():
    reader = _Reader(daily=_daily_rows())
    lb = LiveBars(reader, "KEY")
    first = lb.daily_stats("INFY", NOW)
    second = lb.daily_stats("INFY", NOW + timedelta(minutes=5))
    assert second == first
    assert len(_daily_calls(reader)) == 1          # one daily history call for the whole day


def test_daily_stats_cache_returns_a_copy():
    lb = LiveBars(_Reader(daily=_daily_rows()), "KEY")
    lb.daily_stats("INFY", NOW)["adv_shares"] = -1.0
    assert lb.daily_stats("INFY", NOW)["adv_shares"] == pytest.approx(1000.0)


def test_daily_stats_cache_refreshes_next_day():
    reader = _Reader(daily=_daily_rows())
    lb = LiveBars(reader, "KEY")
    lb.daily_stats("INFY", NOW)
    lb.daily_stats("INFY", NOW + timedelta(days=1))
    assert len(_daily_calls(reader)) == 2


def test_daily_stats_failure_is_not_cached():
    reader = _Reader(daily=_daily_rows(), status="error")
    lb = LiveBars(reader, "KEY")
    assert lb.daily_stats("INFY", NOW) is None
    reader.status = "success"
    assert lb.daily_stats("INFY", NOW) is not None  # retried on the next call, not kept as None


def test_unknown_lot_size_is_not_cached():
    reader = _Reader(daily=_daily_rows(), search_reply={"status": "error"})
    lb = LiveBars(reader, "KEY")
    assert lb.daily_stats("INFY", NOW)["lot_size"] == 0
    reader.search_reply = {"status": "success", "data": [{"symbol": "INFY", "lotsize": 1}]}
    assert lb.daily_stats("INFY", NOW)["lot_size"] == 1  # the 0 was not kept for the day


def test_cache_is_per_symbol():
    reader = _Reader(daily=_daily_rows())
    lb = LiveBars(reader, "KEY")
    lb.daily_stats("INFY", NOW)
    lb.daily_stats("TCS", NOW)
    assert len(_daily_calls(reader)) == 2


def test_livebars_needs_key():
    with pytest.raises(ValueError):
        LiveBars(_Reader(), "")


# --- lot size (SME lots differ from cash equity; owner 2026-11-11) -------------------------

def test_daily_stats_carries_lot_size_default_one():
    stats = LiveBars(_Reader(daily=_daily_rows()), "KEY").daily_stats("INFY", NOW)
    assert stats["lot_size"] == 1


def test_daily_stats_lot_size_from_search():
    reader = _Reader(daily=_daily_rows(), search_reply={"status": "success", "data": [
        {"symbol": "OTHER", "lotsize": 100}, {"symbol": "SME-LTD", "lotsize": 3200}]})
    assert LiveBars(reader, "KEY").daily_stats("SME-LTD", NOW)["lot_size"] == 3200


def test_lot_size_is_unknown_zero_on_error_or_junk():
    """Fail closed (review 2026-11-26): an unusable lot size is 0, never a guessed 1."""
    empty = _Reader(daily=_daily_rows(), search_reply={"status": "success", "data": []})
    assert LiveBars(empty, "KEY").daily_stats("INFY", NOW)["lot_size"] == 0
    bad = _Reader(daily=_daily_rows(), search_reply={"status": "error"})
    assert LiveBars(bad, "KEY").daily_stats("INFY", NOW)["lot_size"] == 0
    junk = _Reader(daily=_daily_rows(), search_reply={"status": "success", "data": "junk"})
    assert LiveBars(junk, "KEY").daily_stats("INFY", NOW)["lot_size"] == 0
    nolot = _Reader(daily=_daily_rows(), search_reply={"status": "success",
                                                       "data": [{"symbol": "INFY", "lotsize": "x"}]})
    assert LiveBars(nolot, "KEY").daily_stats("INFY", NOW)["lot_size"] == 0


class _SymbolReader(_Reader):
    def __init__(self, symbol_reply, **kw):
        super().__init__(**kw)
        self.symbol_reply = symbol_reply

    def symbol_info(self, api_key, symbol, exchange="NSE"):
        return self.symbol_reply


def test_lot_size_prefers_exact_symbol_endpoint():
    reader = _SymbolReader({"status": "success", "data": {"symbol": "SME-LTD", "lotsize": 500}},
                           daily=_daily_rows(), search_reply={"status": "success", "data": [{"symbol": "SME-LTD", "lotsize": 3200}]})
    assert LiveBars(reader, "KEY").daily_stats("SME-LTD", NOW)["lot_size"] == 500


def test_lot_size_falls_back_to_search_when_symbol_endpoint_fails():
    reader = _SymbolReader({"status": "error"}, daily=_daily_rows(),
                           search_reply={"status": "success", "data": [{"symbol": "SME-LTD", "lotsize": 3200}]})
    assert LiveBars(reader, "KEY").daily_stats("SME-LTD", NOW)["lot_size"] == 3200

def test_epoch_seconds_utc_become_naive_ist():
    # OpenAlgo /history sends epoch seconds (UTC). 1796289300 = 2026-12-03 14:45 IST.
    # Before the fix these parsed as nanoseconds (1970), so every bar was stale.
    from quant.data.live_bars import rows_to_frame
    rows = [{"open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 5, "timestamp": 1796289300},
            {"open": 1, "high": 2, "low": 1, "close": 1.6, "volume": 6, "timestamp": 1796289360}]
    df = rows_to_frame(rows)
    assert df is not None
    assert [str(t) for t in df.index] == ["2026-12-03 14:45:00", "2026-12-03 14:46:00"]
