"""Holiday refresh at owner login and the runtime holiday block (plan 2026-11-29). No network."""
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
FETCH = ROOT / "scripts" / "research" / "fetch_nse_holidays.py"
IST = ZoneInfo("Asia/Kolkata")
NOW = dt.datetime(2026, 12, 28, 9, 0, tzinfo=IST)


def _payload(*pairs):
    return {"CM": [{"tradingDate": d, "description": n} for d, n in pairs]}


@pytest.fixture
def paths(tmp_path):
    csv_path = tmp_path / "holidays.csv"
    csv_path.write_text("date,exchange,name\n2026-01-26,NSE,Republic Day\n2026-12-25,NSE,Christmas\n",
                        encoding="utf-8")
    return {"csv": csv_path, "state": tmp_path / "state.json"}


def test_no_state_is_due():
    assert hr.is_due({}, NOW) is True


def test_recent_success_is_not_due():
    state = {"last_success": (NOW - dt.timedelta(days=3)).isoformat()}
    assert hr.is_due(state, NOW) is False


def test_week_old_success_is_due():
    state = {"last_success": (NOW - dt.timedelta(days=7)).isoformat()}
    assert hr.is_due(state, NOW) is True


def test_broken_state_is_due():
    assert hr.is_due({"last_success": "not a date"}, NOW) is True


def test_refresh_adds_next_year_and_keeps_old_rows(paths):
    audit = []
    payload = _payload(("26-Jan-2026", "Republic Day"), ("25-Dec-2026", "Christmas"), ("26-Jan-2027", "Republic Day"))
    res = hr.refresh(NOW, fetch_script=FETCH, csv_path=paths["csv"], state_path=paths["state"],
                     audit_append=lambda k, d: audit.append((k, d)), payload_fn=lambda: payload)
    assert res["status"] == "updated"
    text = paths["csv"].read_text(encoding="utf-8")
    assert "2026-01-26" in text and "2027-01-26" in text
    state = json.loads(paths["state"].read_text(encoding="utf-8"))
    assert state["popup_required"] is False and state["last_success"] == NOW.isoformat()
    assert audit == [("holiday_fetch", {"ok": True, "rows": 3})]


def test_failed_fetch_keeps_old_csv_and_raises_popup(paths):
    before = paths["csv"].read_text(encoding="utf-8")
    audit = []

    def boom():
        raise OSError("NSE unreachable")

    res = hr.refresh(NOW, fetch_script=FETCH, csv_path=paths["csv"], state_path=paths["state"],
                     audit_append=lambda k, d: audit.append((k, d)), payload_fn=boom)
    assert res["status"] == "failed"
    assert paths["csv"].read_text(encoding="utf-8") == before
    state = json.loads(paths["state"].read_text(encoding="utf-8"))
    assert state["popup_required"] is True and "last_success" not in state
    kinds = [k for k, _ in audit]
    assert kinds == ["holiday_fetch", "alert"] and audit[1][1]["level"] == "CRITICAL"


def test_response_without_current_year_is_rejected(paths):
    before = paths["csv"].read_text(encoding="utf-8")
    res = hr.refresh(NOW, fetch_script=FETCH, csv_path=paths["csv"], state_path=paths["state"],
                     audit_append=lambda k, d: None,
                     payload_fn=lambda: _payload(("26-Jan-2027", "Republic Day")))
    assert res["status"] == "failed"
    assert paths["csv"].read_text(encoding="utf-8") == before


def test_run_if_due_skips_when_fresh(paths):
    paths["state"].write_text(json.dumps({"last_success": (NOW - dt.timedelta(days=1)).isoformat()}))

    def must_not_fetch():
        raise AssertionError("fetch must not run when the list is fresh")

    res = hr.run_if_due(fetch_script=FETCH, csv_path=paths["csv"], state_path=paths["state"],
                        audit_append=lambda k, d: None, now=NOW, payload_fn=must_not_fetch)
    assert res == {"status": "fresh"}


def test_run_if_due_fetches_when_stale(paths):
    res = hr.run_if_due(fetch_script=FETCH, csv_path=paths["csv"], state_path=paths["state"],
                        audit_append=lambda k, d: None, now=NOW,
                        payload_fn=lambda: _payload(("25-Dec-2026", "Christmas")))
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
    csv_path = pathlib.Path(ROOT / "config" / "calendar" / "holidays.csv")
    cal = TradingCalendar.from_csv(csv_path, as_of=dt.date(2026, 11, 30))
    assert StrategyBot._holiday_block(_bot_stub(cal), dt.datetime(2026, 11, 30, 10, 0)) is None
    assert StrategyBot._holiday_block(_bot_stub(None), dt.datetime(2026, 12, 25, 10, 0)) is None
