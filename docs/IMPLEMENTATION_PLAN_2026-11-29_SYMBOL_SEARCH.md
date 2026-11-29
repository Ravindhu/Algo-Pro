# Implementation plan: NSE symbol suggestions in the Screener manual box (2026-11-29)

Owner request: type a letter and see matching stock names from master data, then pick one.

- Source: OpenAlgo symbol search, POST /api/v1/search, with exchange NSE. Read only.
- Module: src/quant/data/symbol_search.py (NSE only, valid symbols only, unique, max 10).
- Route: GET /api/screener/symbol-search?q= (dashboard). Key read on the server, never returned.
- UI: the manual box shows suggestions after 250 ms. Adding still goes through POST /api/screener/manual.
- Failure: OpenAlgo down or no list gives no suggestions and a short reason. Typing still works.
- Limits: suggestions depend on OpenAlgo's symbol cache. Only NSE is suggested.
- Also fixed: the switch help text now matches the 2026-11-29 both-off rule.
- Tests: tests/unit/test_symbol_search.py (7 tests). Full suite 2890 passed.
