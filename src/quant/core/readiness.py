"""Ready-to-start-engine check (auto-login plan, Phase E, 2026-12-03).

Status: PHASE 3 IMPLEMENTED (auto-login plan, Phase E).

Plain English: the engine may start in analyze or live mode only when every check here passes.
Each check names WHAT is missing, never its value. Paper mode is not gated.

Checks, in order:
1. OpenAlgo answers on its port.
2. OpenAlgo has its owner user (not on the first-run signup page).
3. Each broker and OpenAlgo login value is set (names only are reported).
4. The broker TOTP secret is a usable seed.
5. OPENALGO_API_KEY is set (saved by the OpenAlgo button after its first login).

Not checked here, by design: the live broker session. That needs a real broker call, which runs at
the OpenAlgo button and the bot's own start checks. A broker session error is still reported there.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

from quant.core.openalgo_apikey import REPO_ENV, RESTORED_ENV, read_env_value
from quant.core.openalgo_setup import openalgo_needs_signup, openalgo_reachable

REQUIRED_VALUES = (
    "BROKER_NAME", "BROKER_USERNAME", "BROKER_PASSWORD", "BROKER_TOTP_SECRET",
    "OPENALGO_USERNAME", "OPENALGO_PASSWORD", "OPENALGO_API_KEY",
)


def _value(name: str) -> str:
    """Process environment first, then the two .env copies. Never returns it to a caller's log."""
    return (os.environ.get(name) or read_env_value(REPO_ENV, name)
            or read_env_value(RESTORED_ENV, name) or "")


def readiness_report(base_url: str, *, reachable: Optional[Callable[[str], bool]] = None,
                     needs_signup: Optional[Callable[[str], bool]] = None,
                     env_reader: Callable[[str], str] = _value,
                     totp_check: Optional[Callable[[str], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """{'ready': bool, 'checks': [{'name','ok','reason'}], 'failing': [names]}. Never raises."""
    if totp_check is None:
        from quant.engines.core.broker_auth import verify_totp_secret
        totp_check = lambda secret: verify_totp_secret(secret)  # noqa: E731
    reach = reachable if reachable is not None else openalgo_reachable
    signup = needs_signup if needs_signup is not None else openalgo_needs_signup

    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, reason: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "reason": reason})

    running = bool(reach(base_url))
    add("openalgo_running", running, "OpenAlgo answers on its port" if running
        else "OpenAlgo is not answering on its port - start it first")
    if running:
        needs = bool(signup(base_url))
        add("openalgo_user", not needs, "OpenAlgo has its owner user" if not needs
            else "OpenAlgo has no user yet - finish its signup page first")

    for name in REQUIRED_VALUES:
        present = bool(env_reader(name))
        add(f"set_{name}", present, f"{name} is set" if present else f"{name} is not set")

    secret = env_reader("BROKER_TOTP_SECRET")
    if secret:
        seed = totp_check(secret)
        add("broker_totp_secret", seed.get("ok"), "TOTP secret is a usable seed" if seed.get("ok")
            else "TOTP secret is unusable: " + str(seed.get("reason", "")))

    failing = [c["name"] for c in checks if not c["ok"]]
    return {"ready": not failing, "checks": checks, "failing": failing}
