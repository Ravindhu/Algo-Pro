"""Calendar coverage window: verified means today plus 7 days are all in covered years (2026-11-29)."""
from datetime import date

import pytest

from quant.core.calendar import TradingCalendar

CSV_2026 = "date,exchange,name\n2026-01-26,NSE,Republic Day\n2026-12-25,NSE,Christmas\n"


def _write(tmp_path, text):
    p = tmp_path / "h.csv"
    p.write_text(text, encoding="utf-8")
    return p


def test_window_inside_covered_year_is_verified(tmp_path):
    cal = TradingCalendar.from_csv(_write(tmp_path, CSV_2026), as_of=date(2026, 11, 29))
    assert cal.verified is True


def test_window_running_into_uncovered_year_is_stale(tmp_path):
    # 2026-12-31 + 7 days reaches 2027-01-07, which has no rows.
    cal = TradingCalendar.from_csv(_write(tmp_path, CSV_2026), as_of=date(2026, 12, 31))
    assert cal.verified is False


def test_adding_next_year_rows_restores_coverage(tmp_path):
    text = CSV_2026 + "2027-01-26,NSE,Republic Day\n"
    cal = TradingCalendar.from_csv(_write(tmp_path, text), as_of=date(2026, 12, 31))
    assert cal.verified is True
    assert cal.is_trading_day(date(2027, 1, 26)) is False


def test_empty_file_is_unverified(tmp_path):
    cal = TradingCalendar.from_csv(_write(tmp_path, "date,exchange,name\n"), as_of=date(2026, 11, 29))
    assert cal.verified is False


def test_window_end_is_inclusive(tmp_path):
    # Window 2026-12-25 .. 2027-01-01: 2027-01-01 is uncovered, so stale.
    cal = TradingCalendar.from_csv(_write(tmp_path, CSV_2026), as_of=date(2026, 12, 25))
    assert cal.verified is False
    # Window ending exactly on 2026-12-31 is still covered.
    cal2 = TradingCalendar.from_csv(_write(tmp_path, CSV_2026), as_of=date(2026, 12, 24))
    assert cal2.verified is True


def test_settlement_date_refuses_stale_calendar(tmp_path):
    cal = TradingCalendar.from_csv(_write(tmp_path, CSV_2026), as_of=date(2026, 12, 31))
    with pytest.raises(ValueError):
        cal.settlement_date(date(2026, 12, 31))
