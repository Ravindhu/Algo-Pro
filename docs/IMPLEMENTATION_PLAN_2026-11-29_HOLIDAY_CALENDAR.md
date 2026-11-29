# Implementation plan: holiday calendar, weekly auto-update (2026-11-29)

Branch: feature/holiday-calendar-auto-2026-11-29 (from master 56b4b8a).
Status (2026-11-29): MERGED to master (b2588e5 and earlier calendar commits). One change from this plan: the source is OpenAlgo's market calendar, not NSE (decision later the same day). OpenAlgo has no 2027 rows yet.
Owner decisions (2026-11-29):
1. Coverage window is 7 days, not 30. A week of holiday dates is enough.
2. Run a holiday check at runtime, not only at startup.
3. The NSE fetch runs AUTOMATICALLY every week. No dashboard button.
4. If the list is not updated, show a popup asking the owner to update.
5. (2026-11-29, later) The refresh runs when the owner logs in to the dashboard, not on an hourly timer.

## What is wrong today (found 2026-11-29)
- src/quant/core/calendar.py marks the calendar "verified" when the CSV has any rows.
  It does not check the dates. config/calendar/holidays.csv holds 2026 only, so from
  2027-01-01 every weekday counts as a trading day, including NSE holidays.
- No weekly refresh exists. scripts/research/fetch_nse_holidays.py must be run by hand.
- The fetch script's response format is UNVERIFIED (NSE is blocked from the sandbox).

## Phase 1: calendar safety (core)
- verified = True only when the CSV covers every day from today to today + 7 days.
- A calendar that does not cover that window is "stale", not verified.
- Keep the old rule for empty files (unverified).

## Phase 2: startup and runtime checks
- Startup (run_live.startup_checks): stale calendar = refuse live start + CRITICAL alert.
- Runtime (each bot cycle): if today is not a trading day, block NEW entries, keep exits
  running, and send one notification per day. Stale calendar at runtime = same block + alert.

## Phase 3: refresh at dashboard login (no button, no scheduled task)
- Trigger: a successful owner sign-in to the dashboard.
- At login, if the last successful fetch is 7 days old or more (or never happened),
  the dashboard runs scripts/research/fetch_nse_holidays.py itself, in a background thread.
  The login page is not held up by the fetch.
- On success: write the CSV only after validation (dates parse, count > 0, year covered).
  Record date and row count in data/calendar/fetch_state.json.
- On failure: keep the old CSV, raise a CRITICAL alert, and set a popup flag so the dashboard
  asks the owner to update. The popup offers "Retry now" and "Remind me later".
- The bot does not place orders because of a fetch. A fetch only updates the calendar.
- If nobody logs in for more than 7 days, the calendar goes stale. The Phase 1 coverage
  check then refuses live start, so the bot stays safe without a timer.

## Limits (say these plainly)
- The refresh runs only when the owner logs in to the dashboard. Nothing runs before the
  first login of the week. The stale-calendar check covers that gap.
- The fetch depends on NSE's public API. If NSE changes it, the fetch fails and the popup
  shows. It must be checked once on the trading PC before relying on it.
- The official 2027 list is not published yet (NSE 2026 circulars came out in December 2025).
  Until it is loaded, the calendar goes stale on 2027-01-01 and live is refused.

## Tests (to write)
- Calendar covers the 7-day window: verified; a gap inside the window: stale.
- Empty file: unverified. Year rollover (2026-12-31 to 2027-01-01): stale without 2027 rows.
- Startup refuses live on a stale calendar; runtime blocks entries on a holiday, keeps exits.
- Weekly fetch: runs when the state is older than 7 days; skips when fresh; keeps the old CSV
  on failure; raises the popup flag.
- Fetch validation rejects an empty or wrong-year response.

## Owner decision 2026-11-29 (source change)
- Holiday source is the OpenAlgo market calendar (POST /api/v1/market/holidays, the platform's own
  holiday data), NOT the NSE public API. scripts/research/fetch_nse_holidays.py is no longer used and is
  moved to Temp/Stag/old_calendar.
- Closures used for our calendar: holiday_type TRADING_HOLIDAY with NSE in closed_exchanges.
  SPECIAL_SESSION (Muhurat) and other types are not closures.
- OpenAlgo has no 2027 rows seeded yet. A missing year leaves the calendar stale, so live stays refused.
  That is the intended fail-closed result.
- src/quant/openalgo_platform/utils/trading_calendar.py stays where it is (it is the platform's universe file).

## Status
- 2026-11-29: owner login refreshes the CSV every time (force=True). The 7-day rule now applies only when run_if_due is called without force.
- 2026-11-29 cleanup: src/quant/core/session_clock.py and its test moved to Temp/Stag/old_calendar (unused; nothing in the live path imported it). Open: src/quant/engines/core/time_utils.py is_trading_day reads a missing Blue holiday file and treats weekdays as open. The supervisor market-hours gate (market_session_state) uses it. Switch it to quant/core/calendar.py before live.
- Phase 1 DONE (2026-11-29): calendar.py covers today..today+7 (IST); a year is covered when the file has rows for it; stale = not verified. Live refusal text updated. tests/unit/test_calendar_window.py (6 tests). Full suite 2890 passed.
- Phase 2 DONE: runtime holiday block in StrategyBot (_holiday_block): non-trading day or stale calendar blocks NEW entries each cycle, exits run, one WARNING per day. Live passes the calendar (run_strategy_bot_live.py). Paper runner has no calendar (unchanged).
- Phase 3 DONE (fetch part): owner dashboard login runs src/quant/data/holiday_refresh.py when the last success is 7+ days old. Validates the response, keeps the old CSV on failure, records popup_required in data/calendar/fetch_state.json, writes a CRITICAL system alert to the audit trail.
- DECIDED (owner, 2026-11-29): no popup. The CRITICAL system alert in the Alert tab is enough. popup_required stays in the state file for reference.
- OPEN (owner decision): block timing. The 7-day window stops entries from 25 Dec 2026. The owner asked for the year-end warning instead; a year-end WARNING alert before 25 Dec is possible if you confirm.
- Tests: tests/unit/test_holiday_refresh.py (13 tests). Full suite 2902 passed.
- Known: tests/unit/test_calendar_holidays.py::test_calendar_is_verified_now uses the real date and will fail from 2026-12-24 until 2027 rows are loaded. That is the intended stop.
- Updated 2026-11-29: refresh trigger changed from an hourly timer to dashboard login.
- Plan written. Code, tests and PR: next step. The sandbox cannot run the full test suite
  against the live OpenAlgo or NSE, so the owner runs pytest on the trading PC before merge.
