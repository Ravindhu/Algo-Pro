"""Login hardening as seen by the dashboard routes (2026-11-30 login audit). Needs FastAPI.

Background sign-in jobs are stubbed so no broker or OpenAlgo call is made.
"""
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "dashboard"))
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("fastapi")
testclient = pytest.importorskip("fastapi.testclient")

PW = "owner-password-1"


def _client(tmp_path, monkeypatch):
    from quant.core import dashboard_accounts as accounts
    import app as dash

    monkeypatch.setenv("DASHBOARD_SESSION_SECRET", "x" * 40)
    monkeypatch.delenv("DASHBOARD_COOKIE_SECURE", raising=False)
    monkeypatch.setattr(dash, "login_after_signin", lambda *a, **k: None)
    import quant.data.screen_refresh as sr
    import quant.data.holiday_refresh as hr
    monkeypatch.setattr(sr, "owner_signin_job", lambda *a, **k: None)
    monkeypatch.setattr(hr, "run_if_due", lambda **k: None)
    users = tmp_path / "users.json"
    accounts.create_user("Owner", PW, users, now=time.time(), role="owner")
    paths = {"ledger": tmp_path / "l.jsonl", "audit": tmp_path / "a.jsonl",
             "kill": tmp_path / "k.json", "limits": tmp_path / "risk_limits.yaml",
             "settings": tmp_path / "none.yaml", "users": users,
             "session_secret": tmp_path / "data" / "session_secret.key",
             "bot_kill": tmp_path / "bk.json", "live_kill": tmp_path / "lk.json",
             "mode_state": tmp_path / "mode.json", "live_approval": tmp_path / "approval.json",
             "holidays": tmp_path / "holidays.csv"}
    return testclient.TestClient(dash.create_app(paths)), users


def test_login_failure_is_generic_and_totp_flag_follows_enrolment(tmp_path, monkeypatch):
    from quant.core import dashboard_accounts as accounts
    client, users = _client(tmp_path, monkeypatch)
    r = client.post("/api/account/login", json={"name": "Nobody", "password": "wrong-password-xx"})
    assert r.status_code == 401 and r.json()["error"] == accounts.GENERIC_FAILURE
    assert r.json()["totp_required"] is False
    r = client.post("/api/account/login", json={"name": "Owner", "password": "wrong-password-xx"})
    assert r.json()["error"] == accounts.GENERIC_FAILURE
    assert "algo_session" not in r.cookies


def test_login_sets_strict_httponly_cookie_and_logout_revokes_it(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    r = client.post("/api/account/login", json={"name": "Owner", "password": PW})
    assert r.status_code == 200
    cookie_header = r.headers.get("set-cookie", "")
    assert "HttpOnly" in cookie_header and "SameSite=strict" in cookie_header
    assert "Secure" not in cookie_header  # plain http on this machine
    assert client.get("/api/account").json()["signed_in"] == "Owner"
    old_cookie = client.cookies.get("algo_session")
    client.post("/api/account/logout")
    # the copied cookie is refused at once, not only after its 8 hours
    client.cookies.set("algo_session", old_cookie)
    assert client.get("/api/account").json()["signed_in"] is None


def test_login_route_limits_attempts_per_address(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    codes = [client.post("/api/account/login", json={"name": "Owner", "password": "bad-password-xx"}).status_code
             for _ in range(11)]
    assert codes[-1] == 429 and 401 in codes


def test_secure_flag_follows_https_or_env(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    r = client.post("https://testserver/api/account/login", json={"name": "Owner", "password": PW})
    assert "Secure" in r.headers.get("set-cookie", "")
    monkeypatch.setenv("DASHBOARD_COOKIE_SECURE", "1")
    r = client.post("/api/account/login", json={"name": "Owner", "password": PW})
    assert "Secure" in r.headers.get("set-cookie", "")


def test_openalgo_handoff_needs_post_and_owner(tmp_path, monkeypatch):
    client, _ = _client(tmp_path, monkeypatch)
    assert client.get("/api/openalgo/open", follow_redirects=False).status_code in (404, 405)
    assert client.post("/api/openalgo/open", follow_redirects=False).status_code == 401
