"""Phases C-E of the auto-login plan (2026-12-03). No network: every probe is injected."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from quant.core.readiness import REQUIRED_VALUES, readiness_report  # noqa: E402

SECRET_VALUES = {name: f"secret-{name.lower()}-value" for name in REQUIRED_VALUES}
GOOD_SEED = "JBSWY3DPEHPK3PXP"


def _env(missing=()):
    values = dict(SECRET_VALUES, BROKER_TOTP_SECRET=GOOD_SEED)
    for name in missing:
        values[name] = ""
    return lambda name: values.get(name, "")


def _run(**kw):
    base = dict(reachable=lambda url: True, needs_signup=lambda url: False,
                env_reader=_env(), totp_check=lambda s: {"ok": True, "reason": "valid"})
    base.update(kw)
    return readiness_report("http://127.0.0.1:5000", **base)


def test_everything_set_is_ready():
    report = _run()
    assert report["ready"] is True and report["failing"] == []


def test_missing_api_key_is_named_and_blocks_ready():
    report = _run(env_reader=_env(missing=["OPENALGO_API_KEY"]))
    assert report["ready"] is False
    assert report["failing"] == ["set_OPENALGO_API_KEY"]


def test_openalgo_not_running_is_the_first_failure():
    report = _run(reachable=lambda url: False)
    assert report["failing"][0] == "openalgo_running"
    assert all(c["name"] != "openalgo_user" for c in report["checks"])


def test_signup_page_still_open_blocks_ready():
    report = _run(needs_signup=lambda url: True)
    assert "openalgo_user" in report["failing"]


def test_bad_totp_seed_is_reported_without_the_value():
    report = _run(totp_check=lambda s: {"ok": False, "reason": "secret is 3 chars"})
    assert "broker_totp_secret" in report["failing"]
    assert GOOD_SEED not in json.dumps(report)


def test_report_never_contains_a_secret_value():
    text = json.dumps(_run())
    for value in SECRET_VALUES.values():
        assert value not in text


def test_button_path_saves_the_api_key_after_login():
    text = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    start = text.index('@app.post("/api/openalgo/open")')
    body = text[start:text.index('@app.post("/api/engine/start")')]
    assert body.index("auth.login_broker(result)") < body.index("auth.sync_api_key(result)")


def test_button_takes_no_typed_credentials():
    # Phase C: the OpenAlgo button uses the saved values only; it never reads a request body.
    text = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    start = text.index('@app.post("/api/openalgo/open")')
    body = text[start:text.index('@app.post("/api/engine/start")')]
    assert "_json_body" not in body and "request.json" not in body
    assert "BrokerAuth(OPENALGO_BASE_URL)" in body


def test_engine_start_gates_analyze_and_live_only():
    text = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    start = text.index('@app.post("/api/engine/start")')
    body = text[start:text.index('@app.post("/api/screener/session")')]
    assert 'if mode in ("analyze", "live"):' in body
    assert "readiness_report(OPENALGO_BASE_URL)" in body
    assert "status_code=409" in body.split("readiness_report(OPENALGO_BASE_URL)")[1][:400]


def test_readiness_route_answers_owner_with_names_only(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("fastapi")
    from test_login_hardening_routes import PW, _client
    import quant.core.readiness as rd
    monkeypatch.setattr(rd, "openalgo_reachable", lambda url, **k: False)
    client, _ = _client(tmp_path, monkeypatch)
    assert client.post("/api/account/login", json={"name": "Owner", "password": PW}).status_code == 200
    r = client.get("/api/readiness")
    assert r.status_code == 200
    body = r.json()
    assert body["ready"] is False and body["failing"][0] == "openalgo_running"
    assert all(set(c) == {"name", "ok", "reason"} for c in body["checks"])


def test_settings_tab_reloads_credentials_and_openalgo_tab_explains_login():
    # 2026-12-03: the OpenAlgo block must show the saved values as they are now, and say which
    # username and password to enter (the ones chosen on OpenAlgo's signup page).
    html = (ROOT / "dashboard" / "main_dashboard.html").read_text(encoding="utf-8")
    start = html.index("function setSettingsTab(name)")
    body = html[start:html.index("setSettingsTab(b.dataset.stab)", start)]
    assert 'if (name !== "account") loadCredentials();' in body
    assert "same OpenAlgo username and password" in html
