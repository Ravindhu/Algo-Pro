"""Broker TOTP leg must start a pending login first (regression, 2026-12-03).

OpenAlgo accepts a broker callback only when the SAME browser session has a pending login,
recorded by POST /auth/broker/login (Select Broker). The automatic leg posted the callback
without that step and got "This broker login was not started from OpenAlgo". Hermetic: a fake
OpenAlgo session that enforces the same rule. No network, no real TOTP clock.
"""
from __future__ import annotations

from quant.engines.core import broker_auth as ba


class FakeOpenAlgo:
    """Enforces OpenAlgo's rule: a broker callback needs a pending login from Select Broker."""

    def __init__(self, *, start_ok: bool = True) -> None:
        self.start_ok = start_ok
        self.pending = False
        self.calls: list = []

    def get(self, path):
        self.calls.append(("get", path))
        return {"ok": True, "body": {"csrf_token": "tok"}}

    def post_json(self, path, body, headers=None):
        self.calls.append(("json", path, dict(body)))
        if path == "/auth/broker/login":
            if self.start_ok:
                self.pending = True
                return {"ok": True, "status": 200, "body": {"status": "success", "url": "https://x"}}
            return {"ok": False, "status": 409, "body": {"status": "error", "message": "refused"}}
        return {"ok": False, "status": 404, "body": {}}

    def post_form(self, path, form, headers=None):
        self.calls.append(("form", path))
        if not self.pending:
            return {"ok": False, "status": 409, "body": {
                "status": "error",
                "message": "This broker login was not started from OpenAlgo, or it took longer than 10 minutes."}}
        self.pending = False  # a login is used up when it completes
        return {"ok": True, "status": 200, "body": {"status": "success", "message": "established"}}


def _auth(session):
    creds = ba.CredentialSet(
        broker_name="mstock", broker_username="user", broker_password="pw",
        broker_totp_secret="JBSWY3DPEHPK3PXP", openalgo_username="owner",
        openalgo_password="pw2", openalgo_totp_secret=None)
    return ba.BrokerAuth(credentials=creds, session=session)


def _steady_clock(monkeypatch):
    monkeypatch.setattr(ba, "totp_now", lambda secret, at=None: "123456")
    monkeypatch.setattr(ba, "_seconds_left_in_window", lambda at=None: 20)


def test_broker_leg_starts_pending_login_before_callback(monkeypatch):
    _steady_clock(monkeypatch)
    session = FakeOpenAlgo()
    result = _auth(session).login_broker(ba.AuthResult(ok=True))
    assert result.ok, result.reason
    paths = [c[1] for c in session.calls]
    assert paths.index("/auth/broker/login") < paths.index("/mstock/callback")
    start = [c for c in session.calls if c[0] == "json"][0]
    assert start[2] == {"broker": "mstock"}


def test_failed_start_stops_leg_without_posting_callback(monkeypatch):
    _steady_clock(monkeypatch)
    session = FakeOpenAlgo(start_ok=False)
    result = _auth(session).login_broker(ba.AuthResult(ok=True))
    assert not result.ok
    assert result.leg == "broker"
    assert "/mstock/callback" not in [c[1] for c in session.calls]
    assert "not started" not in result.reason  # the real cause is reported, not the old message
