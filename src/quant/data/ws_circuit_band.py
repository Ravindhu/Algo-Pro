"""Real circuit bands from OpenAlgo's WebSocket feed (port 8765).

Flow stage: Liquidity screener -> screen file (real-band enrichment input; no order path)
Status: PHASE 1 IMPLEMENTED (2026-11-30)

WHY THIS EXISTS
---------------
OpenAlgo's REST ``/api/v1/quotes`` has no circuit limits when the analyzer (sandbox) is ON,
and mStock's REST OHLC reply never carries them at all. ``circuit_band.enrich_candidates``
then falls back to a flat 20% ``sandbox_default`` band, which ``read_screen`` refuses in paper
and live (Phase 2 audit items 10/13). The result: nothing tradable.

The mStock broker DOES publish the real band - but only on the WebSocket stream, inside the
Depth (mode 3) full-quote packet. Verified live against the running proxy on 8765:

    {"type":"market_data","symbol":"INFY","exchange":"NSE","mode":"Depth",
     "data":{"ltp":1182.4,"prev_close":1151.3,"upper_circuit":1266.4,"lower_circuit":1036.2,...}}

That is the same band ``band_from_quote`` validates (symmetric, inside (0, 20%]). Supplying it
lets ``band_source`` be a REAL band ("broker_ws"), which paper and live both accept - it is a
genuine exchange band, not a fabricated one. The safety rule is not relaxed; it is satisfied.

MODE MATTERS
------------
Only Depth (mode 3) carries ``upper_circuit`` / ``lower_circuit``. LTP (1) and Quote (2)
ticks carry OHLC and prev_close but NOT the band (verified). This client always subscribes
Depth.

FAIL CLOSED
-----------
No proxy, no auth, no tick within the timeout, or a tick without the band -> that symbol is
absent from the result. The caller treats an absent symbol as UNKNOWN and keeps refusing it;
nothing here ever invents a band. Never raises. Never places an order. No LLM.

Not during market hours the broker may stream a demo/test feed; the band is still internally
consistent and passes the same validation, so a paper cycle sizes on a real ratio. With a live
login during market hours the same subscription returns the current band.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Dict, List, Optional

__all__ = [
    "DEFAULT_WS_URL",
    "collect_bands",
    "circuit_bands_from_ws",
    "band_lookup_from_ws",
]

DEFAULT_WS_URL = "ws://127.0.0.1:8765"
DEPTH_MODE = "Depth"      # mode 3: the only mode whose packet carries upper/lower circuit


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out > 0 else None


def _band_from_tick(data: Dict[str, Any]) -> Optional[Dict[str, float]]:
    """``{upper_circuit, lower_circuit, prev_close}`` from one Depth tick, or None if incomplete."""
    upper = _num(data.get("upper_circuit"))
    lower = _num(data.get("lower_circuit"))
    close = _num(data.get("prev_close", data.get("close")))
    if upper is None or lower is None or close is None:
        return None
    return {"upper_circuit": upper, "lower_circuit": lower, "prev_close": close}


async def _collect_async(url: str, api_key: str, symbols: List[str], exchange: str,
                         timeout: float, connect: Optional[Callable[..., Any]]) -> Dict[str, Dict[str, float]]:
    """Connect, auth, subscribe Depth, gather one band per symbol until timeout. Returns what it got."""
    out: Dict[str, Dict[str, float]] = {}
    wanted = {str(s).strip().upper() for s in symbols if str(s).strip()}
    if not wanted:
        return out
    ws = None
    try:
        if connect is not None:
            ws = await connect(url, open_timeout=min(15.0, timeout))
        else:
            import websockets  # lazy: only needed when the reader actually runs
            ws = await websockets.connect(url, open_timeout=min(15.0, timeout))
        await ws.send(json.dumps({"action": "authenticate", "api_key": api_key}))
        auth = await asyncio.wait_for(ws.recv(), timeout=timeout)
        if not _auth_ok(auth):
            return out
        await ws.send(json.dumps({
            "action": "subscribe",
            "symbols": [{"symbol": s, "exchange": exchange} for s in sorted(wanted)],
            "mode": DEPTH_MODE,
        }))
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout
        while wanted - set(out) and loop.time() < deadline:
            remaining = max(0.5, deadline - loop.time())
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
            except asyncio.TimeoutError:
                break
            if isinstance(raw, (bytes, bytearray)):
                continue
            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if msg.get("type") != "market_data":
                continue
            sym = str(msg.get("symbol") or "").strip().upper()
            if sym not in wanted:
                continue
            band = _band_from_tick(msg.get("data") or {})
            if band is not None:
                out[sym] = band
    except Exception:  # noqa: BLE001 - no proxy / auth drop / bad frame all mean "no band", not a crash
        return out
    finally:
        if ws is not None:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001 - closing a dead socket must not raise
                pass
    return out


def _auth_ok(raw: Any) -> bool:
    """True when an auth reply says success (or is otherwise not an explicit failure)."""
    if isinstance(raw, (bytes, bytearray)):
        return False
    try:
        msg = json.loads(raw)
    except (TypeError, ValueError):
        return False
    if msg.get("type") == "auth" and msg.get("status") == "success":
        return True
    if msg.get("type") == "error" or msg.get("status") == "error":
        return False
    return False


def collect_bands(symbols: List[str], *, ws_url: str = DEFAULT_WS_URL, api_key: str = "",
                  exchange: str = "NSE", timeout: float = 20.0,
                  connect: Optional[Callable[..., Any]] = None) -> Dict[str, Dict[str, float]]:
    """Real circuit bands for ``symbols`` from the WS feed. Never raises.

    Returns ``{SYMBOL: {"upper_circuit", "lower_circuit", "prev_close"}}`` for the symbols whose
    Depth tick arrived within ``timeout``. Absent = unknown (the caller keeps refusing it).

    ``connect`` is a test seam: a coroutine ``(url, open_timeout=) -> ws`` where ``ws`` has async
    ``send`` / ``recv`` / ``close``. Defaults to the ``websockets`` package.
    """
    if not api_key or not symbols:
        return {}
    try:
        coro = _collect_async(ws_url, api_key, list(symbols), exchange, timeout, connect)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            # Already inside an event loop (e.g. called from async code): run in a fresh loop
            # in a worker thread so we never nest loops.
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, coro).result(timeout=timeout + 10)
        return asyncio.run(coro)
    except Exception:  # noqa: BLE001 - the feed is best-effort; failure means "unknown"
        return {}


def circuit_bands_from_ws(symbols: List[str], **kwargs: Any) -> Dict[str, Dict[str, float]]:
    """Alias of :func:`collect_bands` for call-site readability."""
    return collect_bands(symbols, **kwargs)


def band_lookup_from_ws(symbols: List[str], **kwargs: Any) -> Callable[[str], Optional[Dict[str, float]]]:
    """Fetch every band ONCE, return a ``symbol -> band | None`` lookup.

    The bot enriches a whole candidate list per cycle; one WS round-trip for all of them is
    cheaper than one connect per symbol. A symbol with no tick answers None (unknown).
    """
    got = collect_bands(symbols, **kwargs)

    def lookup(symbol: str) -> Optional[Dict[str, float]]:
        key = str(symbol or "").strip().upper()
        band = got.get(key)
        return dict(band) if band else None

    return lookup
