"""ASM/GSM surveillance flags from NSE's own report endpoints.

Flow stage: Liquidity screener -> surveillance enrichment (input only; no order path)
Status: PHASE 1 IMPLEMENTED (2026-11-30)

WHY THIS EXISTS
---------------
``circuit_band.enrich_candidates`` refuses a symbol whose ASM/GSM flag the broker does
not publish, and ``screener_engine.screen_rows`` drops it as "ASM/GSM status unknown".
That is correct - an unverifiable surveillance flag is a risk the bot must not take - but
it also means a broker that never publishes the flag (mStock does not) can never trade
anything, even a clean large-cap. This module supplies the flag from the authoritative
source instead of the broker.

SOURCE OF TRUTH
---------------
NSE publishes both lists as JSON behind the report pages:
    ASM  https://www.nseindia.com/api/reportASM?index=equities
         -> {"longterm": {"data": [...]}, "shortterm": {"data": [...]}}; each row has "symbol"
    GSM  https://www.nseindia.com/api/reportGSM?index=equities
         -> a list of rows; each row has "symbol"
A symbol is FLAGGED (True) when it appears in either list, CLEAN (False) when both lists
loaded and it is in neither. If either fetch fails the result is ``ok=False`` and callers
must treat every flag as UNKNOWN - never as clean. That keeps the fail-closed rule.

NSE needs a browser User-Agent and a warm session cookie; a cold request returns 401/403.
We warm the session once per fetch by hitting the report page first (same trick nse_fii uses).
Nothing here places, cancels or modifies an order, and no LLM is involved.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Set

__all__ = [
    "NSE_ASM_URL",
    "NSE_GSM_URL",
    "fetch_surveillance_symbols",
    "flagged_symbols",
]

NSE_ASM_URL = "https://www.nseindia.com/api/reportASM?index=equities"
NSE_GSM_URL = "https://www.nseindia.com/api/reportGSM?index=equities"
NSE_ASM_PAGE = "https://www.nseindia.com/reports/asm"
NSE_HOME = "https://www.nseindia.com/"

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
_HEADERS = {
    "User-Agent": _UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}


def _symbols_from_asm(payload: Any) -> Set[str]:
    """Every symbol in an ASM payload (longterm + shortterm), upper-cased."""
    out: Set[str] = set()
    if not isinstance(payload, dict):
        return out
    for bucket in payload.values():
        rows = bucket.get("data") if isinstance(bucket, dict) else None
        for row in rows or []:
            if isinstance(row, dict):
                sym = str(row.get("symbol") or "").strip().upper()
                if sym:
                    out.add(sym)
    return out


def _symbols_from_gsm(payload: Any) -> Set[str]:
    """Every symbol in a GSM payload. NSE returns a list; tolerate a {data:[...]} shape too."""
    rows = payload
    if isinstance(payload, dict):
        rows = payload.get("data")
    out: Set[str] = set()
    for row in rows or []:
        if isinstance(row, dict):
            sym = str(row.get("symbol") or "").strip().upper()
            if sym:
                out.add(sym)
    return out


def fetch_surveillance_symbols(*, timeout: float = 15.0,
                               http_get: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    """Symbols currently under ASM or GSM, from NSE. Never raises.

    Returns ``{"ok", "asm", "gsm", "flagged", "detail"}``:
      * ``ok``      True only when BOTH lists loaded. False means "unknown", not "clean".
      * ``asm``/``gsm``  the two symbol sets (empty when that fetch failed).
      * ``flagged`` the union (a symbol on either list is flagged).
      * ``detail``  a short human reason when ``ok`` is False.

    ``http_get`` is a test seam: a callable ``(url, timeout=, headers=) -> response`` where
    the response has ``.json()`` and ``.status_code``. Defaults to ``requests``.
    """
    getter = http_get
    if getter is None:
        try:
            import requests
        except ImportError:  # pragma: no cover - requests is a project dependency
            return {"ok": False, "asm": set(), "gsm": set(), "flagged": set(),
                    "detail": "requests is not installed"}
        session = requests.Session()
        session.headers.update(_HEADERS)

        def getter(url, timeout=timeout, headers=None):  # type: ignore[no-redef]
            return session.get(url, timeout=timeout, headers=headers or _HEADERS)

        # Warm the cookie once: NSE answers 401/403 to a cold API request.
        try:
            session.get(NSE_ASM_PAGE, timeout=timeout, headers=_HEADERS)
        except Exception:  # noqa: BLE001 - a warm-up failure is not fatal; the API call reports it
            pass

    def _json(url: str):
        try:
            resp = getter(url, timeout=timeout, headers=_HEADERS)
        except Exception as exc:  # noqa: BLE001 - network failure is data, not a crash
            return None, f"request failed: {exc!r}"
        status = getattr(resp, "status_code", None)
        if status is not None and status != 200:
            return None, f"HTTP {status}; NSE needs a warm session cookie"
        try:
            return resp.json(), ""
        except Exception as exc:  # noqa: BLE001
            return None, f"response is not JSON: {exc!r}"

    asm_payload, asm_err = _json(NSE_ASM_URL)
    gsm_payload, gsm_err = _json(NSE_GSM_URL)
    asm = _symbols_from_asm(asm_payload) if asm_payload is not None else set()
    gsm = _symbols_from_gsm(gsm_payload) if gsm_payload is not None else set()
    ok = asm_payload is not None and gsm_payload is not None
    detail = "" if ok else "; ".join(e for e in (asm_err, gsm_err) if e) or "one list unavailable"
    return {"ok": ok, "asm": asm, "gsm": gsm, "flagged": asm | gsm, "detail": detail}


def flagged_symbols(*, timeout: float = 15.0,
                    http_get: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    """Convenience alias returning ``{"ok", "flagged", "detail"}`` for callers that only need the union."""
    got = fetch_surveillance_symbols(timeout=timeout, http_get=http_get)
    return {"ok": got["ok"], "flagged": got["flagged"], "detail": got["detail"]}


def surveillance_lookup(*, timeout: float = 15.0,
                        http_get: Optional[Callable[..., Any]] = None
                        ) -> Callable[[str], Optional[bool]]:
    """A one-shot ``symbol -> True/False/None`` lookup that fetches the lists ONCE.

    Fetch once, ask many times: the bot enriches every candidate per cycle, but the lists
    change at most daily. ``True`` = on ASM/GSM, ``False`` = on neither (both lists loaded),
    ``None`` = unknown (a fetch failed) so the caller keeps the symbol out.
    """
    got = fetch_surveillance_symbols(timeout=timeout, http_get=http_get)
    flagged: Set[str] = got["flagged"]
    ok: bool = got["ok"]

    def lookup(symbol: str) -> Optional[bool]:
        sym = str(symbol or "").strip().upper()
        if not ok:
            return None
        return sym in flagged

    return lookup
