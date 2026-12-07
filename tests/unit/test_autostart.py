"""Autostart (plan: docs/IMPLEMENTATION_PLAN_2026-11-29_AUTOSTART.md). Hermetic: temp files, no real processes."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from quant.core import autostart

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


start_all = _load("start_all_under_test", "scripts/ops/start_all.py")
full_cli = _load("full_auto_switch_under_test", "scripts/ops/full_auto_switch.py")


def _users(tmp_path: Path, users: dict) -> Path:
    path = tmp_path / "dashboard_users.json"
    path.write_text(json.dumps({"users": users}), encoding="utf-8")
    return path


# ---- D: owner check -------------------------------------------------------------

def test_owner_status_missing_file_fails_closed(tmp_path):
    st = autostart.owner_status(tmp_path / "nope.json")
    assert st == {"has_owner": False, "owners": [], "totp_enrolled": False}


def test_owner_status_viewer_only_is_not_an_owner(tmp_path):
    path = _users(tmp_path, {"guest": {"role": "viewer", "hash": "x"}})
    assert autostart.owner_status(path)["has_owner"] is False


def test_owner_without_totp_is_flagged(tmp_path):
    path = _users(tmp_path, {"ravi": {"role": "owner", "hash": "x"}})
    st = autostart.owner_status(path)
    assert st["has_owner"] and st["owners"] == ["ravi"] and st["totp_enrolled"] is False


def test_owner_with_totp_never_returns_the_secret(tmp_path):
    secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
    path = _users(tmp_path, {"ravi": {"role": "owner", "hash": "x", "totp_secret": secret}})
    st = autostart.owner_status(path)
    assert st["totp_enrolled"] is True
    assert secret not in json.dumps(st)


# ---- C: Full Auto owner CLI -----------------------------------------------------

def test_full_auto_status_is_off_by_default(tmp_path):
    assert autostart.full_auto_status(tmp_path / "state.json")["enabled"] is False


def test_full_auto_on_then_off_is_audited(tmp_path):
    state, audit, pid = tmp_path / "state.json", tmp_path / "audit.jsonl", tmp_path / "engine.pid"
    args = ["--state-file", str(state), "--audit-file", str(audit), "--pid-file", str(pid)]
    assert full_cli.main(args + ["--on"]) == 0
    assert autostart.full_auto_status(state)["enabled"] is True
    assert full_cli.main(args + ["--off"]) == 0
    assert autostart.full_auto_status(state)["enabled"] is False
    rows = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    switches = [r for r in rows if r["kind"] == "full_auto_switch"]
    assert [r["payload"]["on"] for r in switches] == [True, False]
    assert all(r["payload"]["actor"].startswith("local-shell:") for r in switches)


def test_full_auto_off_reports_engine_result(tmp_path):
    result = autostart.set_full_auto(False, actor="test", audit_path=tmp_path / "a.jsonl",
                                     state_path=tmp_path / "s.json", pid_path=tmp_path / "engine.pid")
    assert result["enabled"] is False
    assert result["engine_stopped"] is not None


# ---- A: autostart port handling -------------------------------------------------

def test_autostart_never_kills_or_prompts(monkeypatch):
    monkeypatch.setattr(start_all, "port_in_use", lambda p: True)
    monkeypatch.setattr(start_all, "port_owners", lambda p: [4242])
    killed = []
    monkeypatch.setattr(start_all, "kill_tree", lambda pid: killed.append(pid) or True)

    def no_prompt(*_a, **_k):
        raise AssertionError("autostart must not prompt")

    monkeypatch.setattr("builtins.input", no_prompt)
    assert start_all.free_ports(force=False, autostart_mode=True) is True
    assert killed == []


def test_dashboard_is_in_the_port_list_and_command_is_built():
    assert start_all.DASHBOARD_PORT == 8050
    assert autostart.DASHBOARD_PORT == 8050
    cmd = autostart.dashboard_command("C:/venv/python.exe", "dashboard/app.py")
    assert cmd == ["C:/venv/python.exe", "dashboard/app.py"]


def test_spawn_reports_success_so_openalgo_is_not_marked_failed(tmp_path, monkeypatch):
    # Regression (2026-12-02): spawn returned None on success, so start_openalgo reported
    # False, step 4 recorded "openalgo" as failed and step 9 verify was skipped.
    import subprocess
    monkeypatch.setattr(start_all, "LOG_DIR", tmp_path)
    monkeypatch.setattr(start_all, "ROOT", tmp_path)
    monkeypatch.setattr(start_all.os, "name", "posix")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: object())
    assert start_all.spawn("svc", ["python", "x.py"], cwd=tmp_path) is True
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    assert start_all.spawn("svc", ["python", "x.py"], cwd=tmp_path) is False


def test_autostart_flag_is_parsed(monkeypatch):
    monkeypatch.setattr("sys.argv", ["start_all.py", "--autostart"])
    assert start_all.parse_args().autostart is True


# ---- B and install wiring (text checks) ----------------------------------------

def test_scheduled_install_run_passes_autostart():
    # install.bat is a thin shim (one launcher): it forwards --scheduled to launch.py, which adds --autostart.
    text = (ROOT / "install.bat").read_text(encoding="utf-8")
    assert "launch.py" in text and "%*" in text
    launch = (ROOT / "scripts/ops/launch.py").read_text(encoding="utf-8")
    assert "--autostart" in launch and "o.scheduled" in launch


def test_scheduled_jobs_have_no_time_limit_and_ignore_duplicates():
    text = (ROOT / "scripts/ops/register_start_jobs.ps1").read_text(encoding="utf-8")
    assert "[TimeSpan]::Zero" in text
    assert "MultipleInstances IgnoreNew" in text
    assert "New-TimeSpan -Minutes 30" not in text


def test_dashboard_has_openalgo_button_opens_handoff_route():
    html = (ROOT / "dashboard" / "main_dashboard.html").read_text(encoding="utf-8")
    assert 'id="oabtn"' in html
    # the button POSTs to the owner-only handoff route, which signs the browser in to OpenAlgo
    assert 'f.action = "/api/openalgo/open"' in html and 'f.method = "POST"' in html
    # main header, next to the brand, not beside SANDBOX
    assert html.index('id="oabtn"') < html.index('id="sbbtn"')


def _jar_cookie(name, value, domain):
    import http.cookiejar as cj
    return cj.Cookie(version=0, name=name, value=value, port=None, port_specified=False,
                     domain=domain, domain_specified=True, domain_initial_dot=False,
                     path="/", path_specified=True, secure=False, expires=None,
                     discard=True, comment=None, comment_url=None, rest={})


def test_handoff_cookie_takes_local_session_only():
    import http.cookiejar as cj
    from quant.core.autostart import openalgo_handoff_cookie
    jar = cj.CookieJar()
    assert openalgo_handoff_cookie(jar) is None  # empty jar
    jar.set_cookie(_jar_cookie("session", "abc123", "127.0.0.1"))
    assert openalgo_handoff_cookie(jar) == "abc123"


def test_handoff_cookie_ignores_other_names_and_remote_hosts():
    import http.cookiejar as cj
    from quant.core.autostart import openalgo_handoff_cookie
    jar = cj.CookieJar()
    jar.set_cookie(_jar_cookie("csrf_token", "zzz", "127.0.0.1"))
    jar.set_cookie(_jar_cookie("session", "remote", "example.com"))
    assert openalgo_handoff_cookie(jar) is None


def test_handoff_route_is_owner_only_and_never_logs_cookie():
    text = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    start = text.index('@app.post("/api/openalgo/open")')
    body = text[start:text.index('@app.post("/api/engine/start")')]
    assert "owner_denied(request)" in body
    assert "set_cookie(" in body and "httponly=True" in body
    # the cookie value must not reach the audit row or a JSON body
    assert "value" not in body.split("AuditLog(")[1].split(")")[0]
    assert '"error": reason' in body  # failure path returns no cookie


def test_handoff_runs_broker_leg_before_handing_over_the_cookie():
    # Owner request 2026-11-30: the OpenAlgo button must open a dashboard already connected to the
    # broker, so the broker TOTP leg runs too, and no cookie is handed over unless both legs passed.
    text = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    start = text.index('@app.post("/api/openalgo/open")')
    body = text[start:text.index('@app.post("/api/engine/start")')]
    assert "auth.login_openalgo(result)" in body
    assert "auth.login_broker(result)" in body
    assert "auth.preflight()" in body
    assert "return result, None" in body  # a failed leg gives no cookie


def test_openalgo_dashboard_url_follows_the_host_the_owner_used():
    from quant.core.autostart import openalgo_dashboard_url
    # Windows / Ubuntu: same host, OpenAlgo on port 5000
    assert openalgo_dashboard_url("localhost:8050") == "http://localhost:5000/dashboard"
    assert openalgo_dashboard_url("127.0.0.1:8050") == "http://127.0.0.1:5000/dashboard"
    assert openalgo_dashboard_url("myhost") == "http://myhost:5000/dashboard"
    # VS Code / proxy may pass a forwarded https scheme for localhost: OpenAlgo is still plain http
    assert openalgo_dashboard_url("localhost") == "http://localhost:5000/dashboard"
    # Codespace: forwarded name-8050 host becomes name-5000, over the forwarded scheme
    assert (openalgo_dashboard_url("fuzzy-abc-8050.app.github.dev")
            == "https://fuzzy-abc-5000.app.github.dev/dashboard")
    # No host header: the old fixed address
    assert openalgo_dashboard_url(None) == "http://127.0.0.1:5000/dashboard"
