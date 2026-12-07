"""Autostart helpers (plan: docs/IMPLEMENTATION_PLAN_2026-11-29_AUTOSTART.md).
Status: PHASE 1 IMPLEMENTED (2026-11-29; tests in tests/unit/test_autostart.py)

Pure helpers used by scripts/ops/start_all.py and scripts/ops/full_auto_switch.py.
Nothing here places an order, logs in to the broker, or stores a secret.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from quant.core import full_auto

DASHBOARD_PORT = 8050  # dashboard/app.py serves http://127.0.0.1:8050


def dashboard_command(python: Union[str, Path], app: Union[str, Path]) -> List[str]:
    """The command that starts the dashboard. Run with the project venv Python, cwd = repo root."""
    return [str(python), str(app)]


OPENALGO_BASE_URL = "http://127.0.0.1:5000"
OPENALGO_DASHBOARD_URL = "http://127.0.0.1:5000/dashboard"
OPENALGO_COOKIE_NAME = "session"  # OpenAlgo's Flask session cookie (SESSION_COOKIE_NAME default)
OPENALGO_PORT = 5000
DASHBOARD_FORWARD_PORT_TAG = f"-{DASHBOARD_PORT}."  # Codespace forwarded host: name-8050.app.github.dev


def openalgo_dashboard_url(host_header: Optional[str]) -> str:
    """The OpenAlgo dashboard address on the same host the owner used for the dashboard.

    Windows and Ubuntu: the owner opened localhost:8050 or 127.0.0.1:8050, so OpenAlgo is at the
    same host on port 5000. Codespace: the dashboard is at name-8050.<domain>, so OpenAlgo is at
    name-5000.<domain> (open that port in the Codespace's Ports tab). No host header falls back
    to OPENALGO_DASHBOARD_URL.
    """
    host = str(host_header or "").strip()
    if not host:
        return OPENALGO_DASHBOARD_URL
    if DASHBOARD_FORWARD_PORT_TAG in host:
        # Forwarded hosts are HTTPS (the forwarder terminates TLS). OpenAlgo itself serves plain HTTP.
        return f"https://{host.replace(DASHBOARD_FORWARD_PORT_TAG, f'-{OPENALGO_PORT}.', 1)}/dashboard"
    hostname = host.rsplit(":", 1)[0] if host.rsplit(":", 1)[-1].isdigit() else host
    return f"http://{hostname}:{OPENALGO_PORT}/dashboard"


def openalgo_handoff_cookie(jar: Any) -> Optional[str]:
    """The OpenAlgo login cookie value from a cookie jar, for handing the owner's browser a live session.

    Only a cookie scoped to this machine (127.0.0.1 or localhost) is taken. Returns None when absent.
    The value goes straight into a Set-Cookie header and is never logged or returned to a page.
    """
    for cookie in jar:
        domain = str(getattr(cookie, "domain", "") or "").lstrip(".")
        if cookie.name == OPENALGO_COOKIE_NAME and cookie.value and (
                domain.startswith("127.0.0.1") or domain.startswith("localhost")):
            return str(cookie.value)
    return None


def owner_status(users_path: Union[str, Path]) -> Dict[str, Any]:
    """Is there an owner account, and does every owner have 2FA? Never returns a secret.

    An unreadable or missing file reads as "no owner" (fail closed).
    """
    empty = {"has_owner": False, "owners": [], "totp_enrolled": False}
    try:
        data = json.loads(Path(users_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return empty
    users = data.get("users") if isinstance(data, dict) else None
    if not isinstance(users, dict):
        return empty
    owners = sorted(n for n, r in users.items() if isinstance(r, dict) and r.get("role") == "owner")
    if not owners:
        return empty
    totp = all(bool(users[n].get("totp_secret")) for n in owners)
    return {"has_owner": True, "owners": owners, "totp_enrolled": totp}


def full_auto_status(state_path: Union[str, Path]) -> Dict[str, Any]:
    """Read-only: whether Full Auto is ON and its last start date."""
    state = full_auto.read_state(state_path)
    return {"enabled": bool(state.get("enabled")), "last_start_date": state.get("last_start_date", "")}


def set_full_auto(on: bool, *, actor: str, audit_path: Union[str, Path], state_path: Union[str, Path],
                  pid_path: Union[str, Path]) -> Dict[str, Any]:
    """Turn Full Auto ON or OFF, audited with ``actor``. OFF also stops the engine (as the dashboard does).

    Sign-ins and the kill switch are left as they are. Returns the new state and the engine result.
    """
    state = full_auto.set_enabled(actor=actor, audit_path=audit_path, state_path=state_path, on=bool(on))
    result: Dict[str, Any] = {"enabled": bool(state.get("enabled")), "engine_stopped": None}
    if not on:
        from quant.core import engine_control

        ok, message, pid = engine_control.stop_engine(pid_path=Path(pid_path))
        result.update({"engine_stopped": bool(ok), "message": message, "pid": pid})
    return result
