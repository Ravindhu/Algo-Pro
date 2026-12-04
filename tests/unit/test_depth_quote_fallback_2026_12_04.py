"""Depth top-of-book fallback for listing and entry quotes (2026-12-04).

OpenAlgo's /quotes for mStock returns bid = ask = 0, so no symbol was listed and no bars were read.
The depth reply carries the real best bid and ask. These tests pin the parser and the fail-closed rules.
"""
from quant.execution.exchange_router import (
    Quote, listing_exchange, quote_from_reply, quote_reply_from_depth, usable_quote,
)


def _depth(bids, asks):
    return {"status": "success", "data": {"bids": bids, "asks": asks, "ltp": 1164.0}}


def test_depth_top_of_book_becomes_a_usable_quote():
    reply = quote_reply_from_depth(_depth([{"price": 1163.9, "quantity": 174}],
                                          [{"price": 1164.0, "quantity": 484}]))
    q = quote_from_reply(reply)
    assert (q.bid, q.ask) == (1163.9, 1164.0)
    assert usable_quote(q)


def test_zero_quote_is_not_usable_so_depth_is_needed():
    assert not usable_quote(Quote(0.0, 0.0))
    assert not usable_quote(Quote(None, None))


def test_empty_depth_book_gives_no_quote():
    reply = quote_reply_from_depth(_depth([], []))
    assert not usable_quote(quote_from_reply(reply))


def test_crossed_depth_book_is_not_usable():
    reply = quote_reply_from_depth(_depth([{"price": 1165.0}], [{"price": 1164.0}]))
    assert not usable_quote(quote_from_reply(reply))


def test_failed_depth_reply_gives_an_error_reply():
    assert quote_reply_from_depth({"status": "error", "message": "timed out"}) == {"status": "error"}
    assert quote_reply_from_depth(None) == {"status": "error"}
    assert quote_reply_from_depth({"status": "success", "data": "junk"}) == {"status": "error"}


def test_nse_listing_from_depth_when_quotes_are_zero():
    nse = quote_from_reply(quote_reply_from_depth(_depth([{"price": 1163.9}], [{"price": 1164.0}])))
    assert listing_exchange(nse, Quote(None, None)) == "NSE"


def test_zero_quotes_still_list_nowhere():
    # The owner rule is unchanged: a zero quote is never used. With no depth either, the symbol is unlisted.
    assert listing_exchange(Quote(0.0, 0.0), Quote(0.0, 0.0)) is None
