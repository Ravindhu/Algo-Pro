"""Holiday refresh from OpenAlgo at owner login, and the runtime holiday block (plan 2026-11-29). No network."""
import datetime as dt
import json
import pathlib
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from quant.core.calendar import TradingCalendar
from quant.data import holiday_refresh as hr
from quant.execution.strategy_bot import StrategyBot

ROOT = pathlib.Path(__file__).resolve().parents[2]
IST = ZoneInfo("Asia/Kolkata")
NOW = dt.datetime(2026, 12, 28, 9, 0, tzinfo=IST)
KEY = "test-key-not-real"


def _answer(*entries, year=2026):
    return {"status": "success", "year": year, "timezone": "Asia/Kolkata", "data": list(entries)}


def _hol(day, name, exch=("NSE", "BSE"), kind="TRADING_HOLIDAY"):
    return {"date": day, "description": name, "holiday_type": kind, "closed_exchanges": list(exch)}


def _payload_fn(by_year):
    return lambda year: by_year.get(year, _answer(year=year))


@pytest.fixture
def paths(tmp_path):
    csv_path = tmp_path / "holidays.csv"
    csv_path.write_text("date,exchange,name\n2026-01-26,NSE,Republic Day\n2026-12-25,NSE,Christmas\n",
                        encoding="utf-8")
    return {"csv": csv_path, "state": tmp_path / "state.json"}


def _refresh(paths, payload, audit=None):
    return hr.refresh(NOW, base_url="http://x", api_key_provider=lambda: KEY,
                      csv_path=paths["csv"], state_path=paths["state"],
                      audit_append=(lambda k, d: audit.append((k, d))) if audit is not None else (lambda k, d: None),
                      payload_fn=payload)


def test_no_state_is_due():
    assert hr.is_due({}, NOW) is True


def test_recent_success_is_not_due():
    assert hr.is_due({"last_success": (NOW - dt.timedelta(days=3)).isoformat()}, NOW) is False


def test_week_old_success_is_due():
    assert hr.is_due({"last_success": (NOW - dt.timedelta(days=7)).isoformat()}, NOW) is True


def test_broken_state_is_due():
    assert hr.is_due({"last_success": "not a date"}, NOW) is True


def test_refresh_keeps_other_years_and_adds_next_year(paths):
    audit = []
    payload = _payload_fn({
        2026: _answer(_hol("2026-01-26", "Republic Day"), _hol("2026-12-25", "Christmas"), year=2026),
        2027: _answer(_hol("2027-01-26", "Republic Day"), year=2027),
    })
    res = _refresh(paths, payload, audit)
    assert res["status"] == "updated"
    text = paths["csv"].read_text(encoding="utf-8")
    assert "2026-01-26" in text and "2027-01-26" in text
    state = json.loads(paths["state"].read_text(encoding="utf-8"))
    assert state["popup_required"] is False and state["last_success"] == NOW.isoformat()
    assert audit == [("holiday_fetch", {"ok": True, "rows": 3, "source": "openalgo"})]


def test_muhurat_and_bse_only_are_not_closures(paths):
    payload = _payload_fn({2026: _answer(
        _hol("2026-11-08", "Diwali Muhurat", kind="SPECIAL_SESSION"),
        _hol("2026-03-03", "BSE only", exch=("BSE",)),
        _hol("2026-12-25", "Christmas"), year=2026)})
    assert _refresh(paths, payload)["status"] == "updated"
    dates = {r["date"] for r in hr.read_rows(paths["csv"])}
    assert "2026-11-08" not in dates and "2026-03-03" not in dates and "2026-12-25" in dates


def test_failed_answer_keeps_old_csv_and_raises_popup(paths):
    before = paths["csv"].read_text(encoding="utf-8")
    audit = []

    def boom(year):
        raise OSError("OpenAlgo unreachable")

    res = _refresh(paths, boom, audit)
    assert res["status"] == "failed"
    assert paths["csv"].read_text(encoding="utf-8") == before
    state = json.loads(paths["state"].read_text(encoding="utf-8"))
    assert state["popup_required"] is True and "last_success" not in state
    assert [k for k, _ in audit] == ["holiday_fetch", "alert"] and audit[1][1]["level"] == "CRITICAL"


def test_error_status_from_openalgo_is_rejected(paths):
    before = paths["csv"].read_text(encoding="utf-8")
    res = _refresh(paths, lambda y: {"status": "error", "message": "bad apikey"})
    assert res["status"] == "failed"
    assert paths["csv"].read_text(encoding="utf-8") == before


def test_answer_without_current_year_closures_is_rejected(paths):
    before = paths["csv"].read_text(encoding="utf-8")
    payload = _payload_fn({2026: _answer(year=2026), 2027: _answer(_hol("2027-01-26", "RD"), year=2027)})
    res = _refresh(paths, payload)
    assert res["status"] == "failed"
    assert paths["csv"].read_text(encoding="utf-8") == before


def test_api_key_is_not_written_to_state_or_audit(paths):
    audit = []
    payload = _payload_fn({2026: _answer(_hol("2026-12-25", "Christmas"), year=2026)})
    _refresh(paths, payload, audit)
    assert KEY not in paths["state"].read_text(encoding="utf-8") if paths["state"].exists() else True
    assert KEY not in json.dumps(audit)


def test_run_if_due_skips_when_fresh(paths):
    paths["state"].write_text(json.dumps({"last_success": (NOW - dt.timedelta(days=1)).isoformat()}))

    def must_not_fetch(year):
        raise AssertionError("must not fetch when the list is fresh")

    res = hr.run_if_due(base_url="http://x", api_key_provider=lambda: KEY, csv_path=paths["csv"],
                        state_path=paths["state"], audit_append=lambda k, d: None, now=NOW,
                        payload_fn=must_not_fetch)
    assert res == {"status": "fresh"}


def test_run_if_due_refreshes_when_stale(paths):
    payload = _payload_fn({2026: _answer(_hol("2026-12-25", "Christmas"), year=2026)})
    res = hr.run_if_due(base_url="http://x", api_key_provider=lambda: KEY, csv_path=paths["csv"],
                        state_path=paths["state"], audit_append=lambda k, d: None, now=NOW,
                        payload_fn=payload)
    assert res["status"] == "updated"


def _bot_stub(calendar):
    return SimpleNamespace(_calendar=calendar)


def test_runtime_block_on_non_trading_day(tmp_path):
    csv_path = tmp_path / "h.csv"
    csv_path.write_text("date,exchange,name\n2026-12-25,NSE,Christmas\n2027-01-26,NSE,Republic Day\n", encoding="utf-8")
    cal = TradingCalendar.from_csv(csv_path, as_of=dt.date(2026, 12, 25))
    reason = StrategyBot._holiday_block(_bot_stub(cal), dt.datetime(2026, 12, 25, 10, 0))
    assert reason is not None and "not an NSE trading day" in reason


def test_runtime_block_on_stale_calendar(tmp_path):
    csv_path = tmp_path / "h.csv"
    csv_path.write_text("date,exchange,name\n2026-12-25,NSE,Christmas\n", encoding="utf-8")
    cal = TradingCalendar.from_csv(csv_path, as_of=dt.date(2026, 12, 1))
    reason = StrategyBot._holiday_block(_bot_stub(cal), dt.datetime(2026, 12, 30, 10, 0))
    assert reason is not None and "does not cover" in reason


def test_runtime_no_block_on_open_day_and_no_calendar():
    cal = TradingCalendar.from_csv(ROOT / "config" / "calendar" / "holidays.csv", as_of=dt.date(2026, 11, 30))
    assert StrategyBot._holiday_block(_bot_stub(cal), dt.datetime(2026, 11, 30, 10, 0)) is None
    assert StrategyBot._holiday_block(_bot_stub(None), dt.datetime(2026, 12, 25, 10, 0)) is None


def test_owner_login_refreshes_even_when_fresh(paths):
    paths["state"].write_text(json.dumps({"last_success": (NOW - dt.timedelta(hours=1)).isoformat()}))
    payload = _payload_fn({2026: _answer(_hol("2026-12-25", "Christmas"), year=2026)})
    res = hr.run_if_due(base_url="http://x", api_key_provider=lambda: KEY, csv_path=paths["csv"],
                        state_path=paths["state"], audit_append=lambda k, d: None, now=NOW,
                        payload_fn=payload, force=True)
    assert res["status"] == "updated"
