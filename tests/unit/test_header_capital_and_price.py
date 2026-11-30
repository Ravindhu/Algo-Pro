"""Header capital (OpenAlgo funds total) and the screener candidate price (owner 2026-11-30)."""
from quant.data.circuit_band import enrich_candidates
from quant.reporting import home_view
from quant.reporting.portfolio_view import capital_block


def test_capital_is_available_cash_plus_collateral():
    reply = {"status": "success", "data": {"availablecash": "1,000.50", "collateral": "250.25"}}
    out = capital_block(reply)
    assert out["state"] == "ok"
    assert out["capital_inr"] == 1250.75
    assert out["available_cash_inr"] == 1000.50
    assert out["collateral_inr"] == 250.25


def test_capital_without_collateral_counts_zero():
    out = capital_block({"status": "success", "data": {"availablecash": "500"}})
    assert out["capital_inr"] == 500.0 and out["collateral_inr"] == 0.0


def test_capital_unavailable_when_broker_errors_or_cash_missing():
    assert capital_block({"status": "error", "message": "bad key"})["state"] == "unavailable"
    out = capital_block({"status": "success", "data": {"collateral": "10"}})
    assert out["state"] == "unavailable" and out["capital_inr"] is None


def test_candidate_gets_broker_last_price_even_without_band():
    # No circuit limits in the quote: the row is still dropped by the band check, but its price is kept.
    reader = lambda s, e: {"status": "success", "data": {"ltp": 123.456}}
    out = enrich_candidates([{"symbol": "INFY"}], reader, "NSE")
    row = out["candidates"][0]
    assert row["price"] == 123.46 and row["price_source"] == "ltp"


def test_candidate_falls_back_to_previous_close_and_never_guesses():
    reader = lambda s, e: {"status": "success", "data": {"ltp": 0, "prev_close": 99.5}}
    row = enrich_candidates([{"symbol": "TCS"}], reader, "NSE")["candidates"][0]
    assert row["price"] == 99.5 and row["price_source"] == "prev_close"
    empty = enrich_candidates([{"symbol": "ZZZ"}], lambda s, e: {"status": "error"}, "NSE")["candidates"][0]
    assert empty.get("price") is None


def test_panel_price_prefers_saved_broker_price_then_screener_cmp():
    assert home_view._price({"price": 10.0, "metrics": {"current_price": 9.0}}) == 10.0
    assert home_view._price({"metrics": {"current_price": 9.0}}) == 9.0
    assert home_view._price({}) is None
