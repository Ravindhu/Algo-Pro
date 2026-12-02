"""P&L shown by default (decisions 0007 and 0017). The flow popup colours live node status (decisions 0020 and 0030).

PAGE is the main dashboard served at /ui (decision 0027). The old page src/quant/index.html was
removed on 2026-11-07; its checks now run on the main page.
Web tests are text checks plus a Node syntax check, so they run without extra packages.
"""
import pathlib
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
PAGE = ROOT / "dashboard" / "main_dashboard.html"
FLOW_JS = ROOT / "dashboard" / "assets" / "flow_svg.js"


def test_pnl_visible_by_default_in_settings():
    data = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert data["dashboard"]["pnl_visible_default"] is True


def test_page_starts_from_the_settings_default():
    text = PAGE.read_text(encoding="utf-8")
    assert "showMoney = false" not in text


def test_money_is_always_visible_no_toggle():
    # Owner request 2026-11-09: no Hide/Show button; money always shown.
    text = PAGE.read_text(encoding="utf-8")
    assert 'id="toggle"' not in text
    assert "••••" not in text
    assert "const showMoney = true" in text


def test_old_pages_are_gone():
    assert not (ROOT / "dashboard" / "index.html").exists()
    assert not (ROOT / "src" / "quant" / "index.html").exists()


def test_page_has_no_order_code_or_simulated_data():
    text = PAGE.read_text(encoding="utf-8")
    for banned in ("placeorder", "Math.random", "open.push"):
        assert banned not in text, banned


def test_page_reads_overview_and_writes_only_known_routes():
    text = PAGE.read_text(encoding="utf-8")
    assert 'fetch("/api/overview"' in text
    routes = set(re.findall(r'"(/api/[\w/-]+)"', text))
    # Settings popup routes added 2026-11-10: account, schedule, engine, infrastructure.
    # Kill switch STOP/RESET and its read-only state added 2026-11-11 (owner request in the header).
    # /api/screener/session was fetched by START ENGINE (2026-11-26) until decision 0042
    # (2026-11-27): the screener session now runs inside the start path
    # (scripts/ops/start_engine_now.py) and the scrape inside the owner sign-in job, so the
    # page no longer calls this route. It is removed from the allowlist to keep the list honest:
    # the server still exposes it for scripts, the page just does not use it.
    # 2026-11-30: OPENALGO header button opens the owner-only handoff route (window.open, GET).
    # First-owner setup form posts to the bootstrap route (dashboard/app.py, owner-only until an owner exists).
    assert routes == {"/api/openalgo/open", "/api/account","/api/account/avatar", "/api/account/bootstrap-owner", "/api/account/change-password", "/api/account/forgot-password", "/api/account/login", "/api/account/logout", "/api/account/reset-password", "/api/account/totp/enroll", "/api/account/totp/remove", "/api/engine", "/api/engine/start", "/api/credentials", "/api/engine/stop", "/api/flow/apply", "/api/full-auto", "/api/infrastructure", "/api/kill", "/api/kill/reset", "/api/kill/trip", "/api/limits", "/api/live/status", "/api/loop/start", "/api/loop/stop", "/api/overview", "/api/portfolio", "/api/schedule", "/api/screener/manual", "/api/screener/refresh", "/api/screener/source", "/api/setup", "/api/trading-mode"}
    # postMode, postLoop, saveLimits, saveSetup, jpost helper (settings writes), avatar upload (2026-11-10)
    # 2026-11-27: the screener Refresh button reuses the jpost helper, so the count is unchanged.
    assert text.count('method: "POST"') == 6
    # 2026-11-12: the token box is gone; writes use the owner sign-in (top right) or the server token for scripts
    assert '"X-Dashboard-Token"' not in text
    assert 'id="token"' not in text


def test_page_kill_switch_controls_are_stop_and_reset_only():
    # 2026-11-11 owner request: header has STOP (trip) and RESET only. No reason prompt, no on/off chip.
    text = PAGE.read_text(encoding="utf-8")
    for element_id in ("killstop", "killreset", "killmsg"):
        assert f'id="{element_id}"' in text, element_id
    for element_id in ("killtrip", "killreason", "headkill", "killbanner", "r-kill", "killchip", "engstop"):
        assert f'id="{element_id}"' not in text, element_id
    assert "window.prompt" not in text
    assert 'id="token"' not in text  # token box removed 2026-11-12


def test_page_never_stores_the_token():
    text = PAGE.read_text(encoding="utf-8")
    for store in ("localStorage", "sessionStorage", "document.cookie"):
        assert store not in text, store


def test_page_has_an_input_for_every_risk_limit():
    from dataclasses import fields

    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from quant.core.config import RiskLimits

    text = PAGE.read_text(encoding="utf-8")
    covered = set(re.findall(r'data-limit="(\w+)"', text))
    assert covered == {f.name for f in fields(RiskLimits)}


def test_flow_asset_shows_new_kill_switch_wording():
    js = FLOW_JS.read_text(encoding="utf-8")
    assert "Blocks entries, closes all" in js
    assert "Blocks entries at risk gate" not in js


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_flow_page_script_parses(tmp_path):
    scripts = re.findall(r"<script>(.*?)</script>", PAGE.read_text(encoding="utf-8"), re.S)
    assert scripts
    for i, sc in enumerate(scripts):
        f = tmp_path / f"s{i}.js"
        f.write_text(sc, encoding="utf-8")
        result = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
