"""WS circuit-band reader + enrichment precedence (2026-11-30).

Verifies:
1. ws_circuit_band parses a Depth tick into {upper, lower, prev_close}; ignores LTP/Quote ticks
   that lack the band; auth failure and timeouts yield no band (fail closed).
2. enrich_candidates prefers a real WS band (band_source "broker_ws") over the sandbox fallback,
   and a WS band that fails validation falls through to the REST/sandbox path.
Fully offline: the websocket is faked. No network, no order path.
"""
import asyncio
import json

from quant.data import ws_circuit_band as ws
from quant.data.circuit_band import enrich_candidates


class _FakeWS:
    """Minimal stand-in for a websockets client. ``script`` is the list of inbound frames."""
    def __init__(self, script, auth_ok=True):
        self._in = list(script)
        self._auth_ok = auth_ok
        self.sent = []
        self.closed = False

    async def send(self, data):
        self.sent.append(json.loads(data))

    async def recv(self):
        if not self._in:
            await asyncio.sleep(5)          # force a timeout once the script is drained
            return "{}"
        return self._in.pop(0)

    async def close(self):
        self.closed = True


def _auth_ok_frame():
    return json.dumps({"type": "auth", "status": "success", "broker": "mstock"})


def _tick(symbol, **data):
    return json.dumps({"type": "market_data", "symbol": symbol, "exchange": "NSE",
                       "mode": "Depth", "data": data})


def _connect_with(frames, auth_ok=True):
    holder = {}
    async def connect(url, open_timeout=None):
        holder["ws"] = _FakeWS(frames, auth_ok)
        return holder["ws"]
    return connect, holder


def _collect(frames, symbols, auth_ok=True, timeout=2.0):
    connect, _ = _connect_with(frames, auth_ok)
    return ws.collect_bands(symbols, api_key="k", timeout=timeout, connect=connect)


def test_depth_tick_yields_band():
    frames = [_auth_ok_frame(),
              _tick("INFY", ltp=1182.4, prev_close=1151.3, upper_circuit=1266.4, lower_circuit=1036.2)]
    got = _collect(frames, ["INFY"])
    assert got["INFY"] == {"upper_circuit": 1266.4, "lower_circuit": 1036.2, "prev_close": 1151.3}


def test_quote_tick_without_band_is_ignored():
    # A Quote-mode tick has OHLC but no circuit fields -> no band.
    frames = [_auth_ok_frame(), _tick("INFY", ltp=1182.4, prev_close=1151.3)]
    assert _collect(frames, ["INFY"], timeout=1.0) == {}


def test_auth_failure_yields_nothing():
    frames = [json.dumps({"type": "error", "status": "error", "message": "bad key"})]
    assert _collect(frames, ["INFY"]) == {}


def test_missing_symbol_stays_absent():
    frames = [_auth_ok_frame(),
              _tick("INFY", prev_close=100, upper_circuit=120, lower_circuit=80)]
    got = _collect(frames, ["INFY", "TCS"], timeout=1.0)
    assert "INFY" in got and "TCS" not in got


def test_no_api_key_returns_empty():
    assert ws.collect_bands(["INFY"], api_key="") == {}


def test_sends_depth_subscription():
    connect, holder = _connect_with([_auth_ok_frame(),
                                     _tick("INFY", prev_close=100, upper_circuit=120, lower_circuit=80)])
    ws.collect_bands(["INFY"], api_key="k", timeout=2.0, connect=connect)
    sent = holder["ws"].sent
    assert sent[0]["action"] == "authenticate"
    assert sent[1]["action"] == "subscribe" and sent[1]["mode"] == "Depth"


def _quote_no_limits():
    return {"status": "success", "data": {"ltp": 100, "prev_close": 95}}   # sandbox: no limits


def test_enrich_prefers_ws_band_over_sandbox():
    rows = [{"symbol": "INFY", "selected": True}]
    res = enrich_candidates(rows, lambda s, e: _quote_no_limits(),
                            sandbox_circuit_pct=0.20,
                            surveillance_fn=lambda s: False,
                            ws_band_fn=lambda s: {"upper_circuit": 110, "lower_circuit": 90, "prev_close": 100})
    row = res["candidates"][0]
    assert row["band_source"] == "broker_ws"
    assert abs(row["circuit_pct"] - 0.10) < 1e-9   # real 10% band, not sandbox 20%
    assert row["asm_gsm"] is False


def test_enrich_bad_ws_band_falls_back_to_sandbox():
    rows = [{"symbol": "INFY", "selected": True}]
    # Asymmetric WS band -> fails validation -> sandbox fallback used.
    res = enrich_candidates(rows, lambda s, e: _quote_no_limits(),
                            sandbox_circuit_pct=0.20,
                            surveillance_fn=lambda s: False,
                            ws_band_fn=lambda s: {"upper_circuit": 130, "lower_circuit": 90, "prev_close": 100})
    row = res["candidates"][0]
    assert row["band_source"] == "sandbox_default"


def test_enrich_without_ws_band_unchanged():
    rows = [{"symbol": "INFY", "selected": True}]
    res = enrich_candidates(rows, lambda s, e: _quote_no_limits(),
                            sandbox_circuit_pct=0.20, surveillance_fn=lambda s: False,
                            ws_band_fn=lambda s: None)
    row = res["candidates"][0]
    assert row["band_source"] == "sandbox_default"
