# Parked: old session clock (moved 2026-11-29)

- `session_clock.py`: IST session helper (decision 0023). It takes a calendar object and checks
  weekend, holiday and session hours. Nothing in the live path imported it; the bot and the
  paper loop use `quant/core/calendar.py` and `quant/monitor/paper_loop.py` instead.
- `test_session_clock.py`: its tests, moved with it.

Not moved: `src/quant/engines/core/time_utils.py`. Its `is_trading_day` still reads an old
Blue holiday file (`market_holidays.json`) that does not exist in this repo, so it treats every
weekday as open. The supervisor's market-hours gate uses it (`market_session_state`). This must
be switched to `quant/core/calendar.py` before live. Open item.

## Moved 2026-11-29: NSE holiday fetch
- `fetch_nse_holidays.py`: fetched NSE's public holiday API. Replaced by the OpenAlgo market calendar
  (POST /api/v1/market/holidays) in `src/quant/data/holiday_refresh.py` (owner decision).
