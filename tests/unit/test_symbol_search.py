"""NSE symbol suggestions for the Screener manual box (2026-11-29). No network."""
import pytest

from quant.data.symbol_search import MAX_MATCHES, search_nse


def _fake(reply=None, raise_exc=None, calls=None):
    def transport(url, payload, timeout=10.0):
        if calls is not None:
            calls.append((url, payload))
        if raise_exc is not None:
            raise raise_exc
        return reply
    return transport


def _search(query, transport):
    return search_nse(query, base_url="http://127.0.0.1:5000/", api_key="k", transport=transport)


def test_keeps_only_nse_and_valid_unique_symbols():
    reply = {"status": "success", "data": [
        {"symbol": "RELIANCE", "name": "RELIANCE INDUSTRIES", "exchange": "NSE"},
        {"symbol": "RELIANCE", "name": "dup", "exchange": "NSE"},
        {"symbol": "RELIANCE", "name": "bse copy", "exchange": "BSE"},
        {"symbol": "500325", "name": "BSE code", "exchange": "BSE"},
        {"symbol": "TATA MOTORS", "name": "bad", "exchange": "NSE"},
        {"symbol": "INFY", "name": "INFOSYS", "exchange": "NSE"},
    ]}
    res = _search("rel", _fake(reply))
    assert [m["symbol"] for m in res["matches"]] == ["RELIANCE", "INFY"]
    assert res["matches"][0]["name"] == "RELIANCE INDUSTRIES"


def test_result_is_capped():
    rows = [{"symbol": f"SYM{i}A", "name": "x", "exchange": "NSE"} for i in range(30)]
    res = _search("sym", _fake({"status": "success", "data": rows}))
    assert len(res["matches"]) == MAX_MATCHES


def test_empty_query_makes_no_call():
    calls = []
    assert _search("   ", _fake({}, calls=calls)) == {"matches": []}
    assert calls == []


def test_sends_nse_filter_and_strips_slash_from_base():
    calls = []
    _search("inf", _fake({"status": "success", "data": []}, calls=calls))
    url, payload = calls[0]
    assert url == "http://127.0.0.1:5000/api/v1/search"
    assert payload == {"apikey": "k", "query": "inf", "exchange": "NSE"}


def test_openalgo_error_gives_empty_list_with_reason():
    res = _search("inf", _fake({"status": "error", "message": "bad key"}))
    assert res["matches"] == [] and "no list" in res["error"]


def test_unreachable_openalgo_gives_empty_list_not_an_exception():
    res = _search("inf", _fake(raise_exc=OSError("refused")))
    assert res["matches"] == [] and "unreachable" in res["error"]


def test_key_is_not_in_the_result():
    res = search_nse("inf", base_url="http://x", api_key="SECRETKEY123", transport=_fake(raise_exc=OSError("refused")))
    assert "SECRETKEY123" not in str(res)
