"""Phase B first-run detection (2026-12-03). No network: a fake opener stands in for OpenAlgo."""
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from quant.core.openalgo_setup import openalgo_needs_signup  # noqa: E402


class _Opener:
    def __init__(self, outcome):
        self.outcome = outcome

    def open(self, url, timeout=None):
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def _redirect(code, location):
    return urllib.error.HTTPError("http://127.0.0.1:5000/login", code, "x", {"Location": location}, None)


def test_redirect_to_setup_means_first_run():
    assert openalgo_needs_signup("http://127.0.0.1:5000", opener=_Opener(_redirect(302, "/setup")))
    assert openalgo_needs_signup("http://127.0.0.1:5000/", opener=_Opener(_redirect(302, "http://127.0.0.1:5000/setup")))


def test_normal_login_page_means_user_exists():
    assert not openalgo_needs_signup("http://127.0.0.1:5000", opener=_Opener(object()))


def test_other_redirect_is_not_first_run():
    assert not openalgo_needs_signup("http://127.0.0.1:5000", opener=_Opener(_redirect(302, "/dashboard")))


def test_openalgo_not_running_is_not_first_run():
    assert not openalgo_needs_signup("http://127.0.0.1:5000", opener=_Opener(ConnectionRefusedError()))


def test_route_checks_first_run_before_any_login_and_sets_no_cookie():
    text = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    start = text.index('@app.post("/api/openalgo/open")')
    body = text[start:text.index('@app.post("/api/engine/start")')]
    first_run = body.index("openalgo_needs_signup(")
    assert first_run < body.index("BrokerAuth(") < body.index("set_cookie(")
    branch = body[first_run:body.index("def _login")]
    assert "RedirectResponse(OPENALGO_BASE_URL + \"/setup\"" in branch
    assert "set_cookie" not in branch
    assert "AuditLog(paths[\"audit\"]).append(\"openalgo_first_run\"" in branch
