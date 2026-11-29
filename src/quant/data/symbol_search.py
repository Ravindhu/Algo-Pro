"""NSE symbol suggestions for the Screener manual box (2026-11-29). Read only.

Status: PHASE 3 IMPLEMENTED (2026-11-29). Asks OpenAlgo's symbol search (POST /api/v1/search)
for NSE matches. It only suggests. Adding a symbol still goes through POST /api/screener/manual,
which validates it again.

The API key is passed in by the caller and is never returned or logged.
"""
from __future__ import annotations

from typing import Any, Callable, Dict

from quant.data.manual_symbols import normalise

MAX_MATCHES = 10
MAX_QUERY_CHARS = 40
SEARCH_PATH = "/api/v1/search"


def search_nse(query: Any, *, base_url: str, api_key: str,
               transport: Callable[..., Dict[str, Any]]) -> Dict[str, Any]:
    """Up to MAX_MATCHES NSE symbols for ``query``: {"matches": [{"symbol", "name"}], "error"?}."""
    text = str(query or "").strip()[:MAX_QUERY_CHARS]
    if not text:
        return {"matches": []}
    try:
        body = transport(base_url.rstrip("/") + SEARCH_PATH,
                         {"apikey": api_key, "query": text, "exchange": "NSE"}, timeout=5.0)
    except Exception as exc:  # noqa: BLE001 - the box must keep working when OpenAlgo is down
        return {"matches": [], "error": f"OpenAlgo search unreachable ({type(exc).__name__})"}
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        return {"matches": [], "error": "OpenAlgo search gave no list"}
    out, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or str(row.get("exchange") or "").upper() != "NSE":
            continue
        sym = normalise(row.get("symbol"))
        if sym is None or sym in seen:
            continue
        seen.add(sym)
        out.append({"symbol": sym, "name": str(row.get("name") or "")[:80]})
        if len(out) >= MAX_MATCHES:
            break
    return {"matches": out}
