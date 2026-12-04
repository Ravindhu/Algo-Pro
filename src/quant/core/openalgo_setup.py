"""First-run detection for OpenAlgo (auto-login plan, Phase B, 2026-12-03).

Status: PHASE 3 IMPLEMENTED (auto-login plan, Phase B).

Plain English: OpenAlgo sends the browser to ``/setup`` when it has no user yet. The OpenAlgo
button uses that to send a brand-new install to OpenAlgo's signup page once. After the owner
has signed up, OpenAlgo answers ``/login`` normally and the button does the automatic login.

Rules:
* Read only. One GET to ``/login`` with redirects turned off. Nothing is written.
* Only a redirect to ``/setup`` counts as "needs signup". Anything else (a page, another
  redirect, an error, OpenAlgo not running) returns False, so the normal login path runs and
  reports its own reason. The code never guesses.
* The owner must use the SAME username and password in the dashboard's OpenAlgo tab as the
  ones chosen on the signup page. Otherwise the automatic login fails with OpenAlgo's reason.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from typing import Any, Optional

SETUP_PATH = "/setup"
_REDIRECT_CODES = (301, 302, 303, 307, 308)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Stop at the first redirect, so its Location header can be read."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        return None


def openalgo_needs_signup(base_url: str, *, timeout: float = 3.0, opener: Optional[Any] = None) -> bool:
    """True only when OpenAlgo's /login redirects to /setup (no OpenAlgo user exists yet)."""
    op = opener if opener is not None else urllib.request.build_opener(_NoRedirect)
    try:
        op.open(base_url.rstrip("/") + "/login", timeout=timeout)
        return False  # answered without a redirect: a user already exists
    except urllib.error.HTTPError as exc:
        location = ""
        if exc.headers is not None:
            location = str(exc.headers.get("Location", "") or "")
        return exc.code in _REDIRECT_CODES and location.rstrip("/").endswith(SETUP_PATH)
    except Exception:  # noqa: BLE001 - not running / network: never claim "needs signup"
        return False


def openalgo_reachable(base_url: str, *, timeout: float = 3.0, opener: Optional[Any] = None) -> bool:
    """True when OpenAlgo answers on its port at all (any HTTP status, redirect or not).

    Phase E (2026-12-03). A refused or timed-out connection is False. Read only.
    """
    op = opener if opener is not None else urllib.request.build_opener(_NoRedirect)
    try:
        op.open(base_url.rstrip("/") + "/login", timeout=timeout)
        return True
    except urllib.error.HTTPError:
        return True  # it answered (for example a redirect); that is enough for "running"
    except Exception:  # noqa: BLE001 - not running / network
        return False
