"""A switch (owner request 2026-11-30): Screener.in names are hidden on the panel when A is off,
but the saved screen is still received (scraped) and the bot still takes no Screener.in name."""
import json
from pathlib import Path

from quant.data import screen_refresh
from quant.reporting import home_view


def _view(rows):
    return {"state": "ok" if rows else "empty", "as_of": None, "source": None,
            "count": len(rows), "rows": rows, "note": ""}


def test_a_on_leaves_the_panel_unchanged():
    rows = [{"symbol": "AAA", "status": "selected"}, {"symbol": "BBB", "status": "manual"}]
    assert home_view.hide_screener_names(_view(rows), True) == _view(rows)


def test_a_off_keeps_only_manual_rows():
    rows = [{"symbol": "AAA", "status": "selected"}, {"symbol": "BBB", "status": "manual"}]
    out = home_view.hide_screener_names(_view(rows), False)
    assert [r["symbol"] for r in out["rows"]] == ["BBB"]
    assert out["count"] == 1 and out["hidden_count"] == 1
    assert out["state"] == "ok"


def test_a_off_with_only_screener_names_shows_hidden_state():
    rows = [{"symbol": "AAA", "status": "selected"}]
    out = home_view.hide_screener_names(_view(rows), False)
    assert out["rows"] == [] and out["state"] == "hidden" and out["hidden_count"] == 1


def test_a_off_still_scrapes_but_bot_takes_no_screener_names(tmp_path: Path):
    mode = tmp_path / "source_mode.json"
    mode.write_text(json.dumps({"manual": False, "automation": False}), encoding="utf-8")
    calls = []

    def scrape():
        calls.append(1)
        return {"ok": True}

    refresh = screen_refresh.make_screen_refresher(
        reader=None, api_key="k", source=tmp_path / "latest.json", target=tmp_path / "out.csv",
        scrape=scrape, mode_path=mode)
    result = refresh(0)
    assert calls == [1], "the saved screen must still be refreshed while A is off"
    assert result["exit_code"] == 2  # no candidates reach the bot
