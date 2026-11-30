"""NSE ASM/GSM surveillance fallback (2026-11-30).

Verifies:
1. nse_asm parses the official ASM ({longterm,shortterm}) and GSM (list) payload shapes.
2. A symbol on either list is flagged; a symbol on neither is clean; a failed fetch is UNKNOWN
   (None), never clean - so enrich_candidates still refuses it (fail closed).
3. enrich_candidates/_surveillance take the NSE fallback only when the quote has no flag, and
   never override a broker-published flag.
Fully offline: every transport is injected. No network, no order path.
"""
import pytest  # noqa: F401

from quant.data import nse_asm
from quant.data.circuit_band import enrich_candidates

ASM_PAYLOAD = {"longterm": {"data": [{"symbol": "AAATECH"}, {"symbol": "LTCO"}]},
               "shortterm": {"data": [{"symbol": "AGIIL"}]}}
GSM_PAYLOAD = [{"symbol": "BLUECHIP"}, {"symbol": "ASIL"}]


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload


def _getter(asm=ASM_PAYLOAD, gsm=GSM_PAYLOAD, asm_status=200, gsm_status=200):
    """A fake (url, timeout=, headers=) -> _Resp. The warm-up page returns 200 with no body use."""
    def get(url, timeout=15.0, headers=None):
        if "reportASM" in url:
            return _Resp(asm, asm_status)
        if "reportGSM" in url:
            return _Resp(gsm, gsm_status)
        return _Resp({}, 200)  # warm-up page
    return get


def test_asm_and_gsm_shapes_are_parsed():
    got = nse_asm.fetch_surveillance_symbols(http_get=_getter())
    assert got["ok"] is True
    assert "AAATECH" in got["asm"] and "AGIIL" in got["asm"] and "LTCO" in got["asm"]
    assert "BLUECHIP" in got["gsm"] and "ASIL" in got["gsm"]
    assert got["flagged"] == got["asm"] | got["gsm"]


def test_lookup_flags_listed_and_clears_unlisted():
    lookup = nse_asm.surveillance_lookup(http_get=_getter())
    assert lookup("AAATECH") is True           # on ASM long term
    assert lookup("BLUECHIP") is True          # on GSM
    assert lookup("INFY") is False             # on neither -> clean
    assert lookup("aaatech") is True           # case-insensitive


def test_failed_fetch_is_unknown_never_clean():
    # GSM endpoint down -> ok False -> every flag unknown (None), so the bot keeps it out.
    lookup = nse_asm.surveillance_lookup(http_get=_getter(gsm_status=503))
    assert lookup("INFY") is None
    got = nse_asm.fetch_surveillance_symbols(http_get=_getter(asm_status=403))
    assert got["ok"] is False and "HTTP 403" in got["detail"]


def _quote(reply_data):
    return {"status": "success", "data": reply_data}


def _reader(reply_data):
    return lambda symbol, exchange: _quote(reply_data)


def test_enrich_uses_nse_fallback_when_quote_has_no_flag():
    # Quote has a valid band but no asm/gsm -> NSE fallback marks INFY clean.
    rows = [{"symbol": "INFY", "selected": True}]
    res = enrich_candidates(rows, _reader({"upper_circuit_limit": 1200, "lower_circuit_limit": 800,
                                           "prev_close": 1000}),
                            surveillance_fn=lambda s: False)
    row = res["candidates"][0]
    assert row["asm_gsm"] is False and row["surveillance_source"] == "nse"
    assert res["enriched"] == 1


def test_enrich_drops_symbol_nse_flags():
    from quant.data.screener_engine import screen_rows
    rows = [{"symbol": "AAATECH", "selected": True}]
    res = enrich_candidates(rows, _reader({"upper_circuit_limit": 1200, "lower_circuit_limit": 800,
                                           "prev_close": 1000}),
                            surveillance_fn=lambda s: True)
    row = res["candidates"][0]
    assert row["asm_gsm"] is True
    # enrich_candidates keeps the row (the flag is KNOWN, just true); screen_rows is what drops it.
    doc = screen_rows({"candidates": res["candidates"], "symbols": ["AAATECH"]}, max_symbols=5)
    assert doc["results"] == []


def test_enrich_keeps_unknown_when_fallback_returns_none():
    rows = [{"symbol": "INFY", "selected": True}]
    res = enrich_candidates(rows, _reader({"upper_circuit_limit": 1200, "lower_circuit_limit": 800,
                                           "prev_close": 1000}),
                            surveillance_fn=lambda s: None)  # source unreachable
    row = res["candidates"][0]
    assert row["asm_gsm"] is None and "surveillance_source" not in row
    assert res["enriched"] == 0   # unknown stays excluded


def test_broker_flag_wins_over_nse_fallback():
    # Quote publishes asm=0 (clean). The fallback would say True, but the broker value is used.
    rows = [{"symbol": "INFY", "selected": True}]
    res = enrich_candidates(rows, _reader({"upper_circuit_limit": 1200, "lower_circuit_limit": 800,
                                           "prev_close": 1000, "asm": False}),
                            surveillance_fn=lambda s: True)
    row = res["candidates"][0]
    assert row["asm_gsm"] is False and "surveillance_source" not in row
