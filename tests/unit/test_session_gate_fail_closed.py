"""Start-gate safety: holiday check fails closed; entry cut-off is 15:15 (plan 2026-11-29).

Clocks are injected (no datetime.now). The holiday file is replaced per test.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from quant.engines.core import time_utils
from quant.engines.core.supervisor import market_hours_gate

IST = ZoneInfo("Asia/Kolkata")
CSV_2026 = "date,exchange,name\n2026-01-26,NSE,Republic Day\n2026-12-25,NSE,Christmas\n"


def _ist(y, mo, d, h=10, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=IST)


@pytest.fixture
def cal_file(tmp_path, monkeypatch):
    """Point the module at a temp holiday CSV. Returns a writer function."""
    path = tmp_path / "holidays.csv"

    def write(text):
        path.write_text(text, encoding="utf-8")
        return path

    monkeypatch.setattr(time_utils, "HOLIDAY_CSV", path)
    return write


# --- Fix 1: fail-closed holiday check -------------------------------------------

def test_missing_holiday_file_on_weekday_is_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(time_utils, "HOLIDAY_CSV", tmp_path / "no_such.csv")
    ok, reason = time_utils.is_trading_day(_ist(2026, 11, 30))  # Monday
    assert ok is False, "a missing calendar must not count a weekday as open"
    assert "calendar" in reason


def test_unverified_window_is_closed(cal_file):
    cal_file(CSV_2026)
    # 2026-12-31 + 7 days reaches 2027, which has no rows.
    ok, reason = time_utils.is_trading_day(_ist(2026, 12, 31))
    assert ok is False
    assert "not verified" in reason


def test_verified_plain_weekday_is_open(cal_file):
    cal_file(CSV_2026)
    ok, _ = time_utils.is_trading_day(_ist(2026, 11, 30))  # Monday, not a holiday
    assert ok is True


def test_listed_holiday_is_closed(cal_file):
    cal_file(CSV_2026)
    ok, reason = time_utils.is_trading_day(_ist(2026, 12, 25))  # Christmas
    assert ok is False
    assert "holiday" in reason


def test_weekend_is_closed(cal_file):
    cal_file(CSV_2026)
    ok, _ = time_utils.is_trading_day(_ist(2026, 11, 29))  # Sunday
    assert ok is False


def test_empty_calendar_file_is_closed(cal_file):
    cal_file("date,exchange,name\n")
    ok, _ = time_utils.is_trading_day(_ist(2026, 11, 30))
    assert ok is False


def test_session_state_refuses_on_missing_calendar(tmp_path, monkeypatch):
    monkeypatch.setattr(time_utils, "HOLIDAY_CSV", tmp_path / "no_such.csv")
    state = time_utils.market_session_state(now=_ist(2026, 11, 30, 10, 0))
    assert state["open"] is False
    assert state["state"] == "closed_day"


# --- Fix 2: 15:15 entry cut-off --------------------------------------------------

def test_default_entry_cutoff_is_1515():
    assert time_utils.DEFAULT_ENTRY_CUTOFF == "15:15"


def test_entries_open_at_1514(cal_file):
    cal_file(CSV_2026)
    state = time_utils.market_session_state(now=_ist(2026, 11, 30, 15, 14))
    assert state["state"] == "open"


def test_no_new_entries_at_1515(cal_file):
    cal_file(CSV_2026)
    state = time_utils.market_session_state(now=_ist(2026, 11, 30, 15, 15))
    assert state["state"] == "no_new_entries"


def test_supervisor_start_gate_default_cutoff_is_1515(cal_file):
    cal_file(CSV_2026)
    gate = market_hours_gate(now=_ist(2026, 11, 30, 15, 0))
    assert gate.ok is True
    gate_late = market_hours_gate(now=_ist(2026, 11, 30, 14, 50))
    assert gate_late.ok is True  # 14:50 is before the 15:15 cut-off, so not blocked by cut-off


# --- Supervisor start gate refuses on holiday / missing calendar ----------------

def test_supervisor_gate_refuses_on_holiday(cal_file):
    cal_file(CSV_2026)
    gate = market_hours_gate(now=_ist(2026, 12, 25, 10, 0))
    assert gate.ok is False


def test_supervisor_gate_refuses_when_calendar_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(time_utils, "HOLIDAY_CSV", tmp_path / "no_such.csv")
    gate = market_hours_gate(now=_ist(2026, 11, 30, 10, 0))
    assert gate.ok is False
