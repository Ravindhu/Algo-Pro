# Implementation plan: fail-closed holiday check and 15:15 entry cut-off (2026-11-29)

Branch: fix/calendar-and-entry-cutoff-2026-11-29 (from master b14a3ce). Not merged to master.
Owner decisions (2026-11-29):
1. Fix live blocker 1: the holiday check must fail closed.
2. Fix live blocker 2: the entry cut-off is 15:15 (owner's cut-off time).

## What is wrong today
- `src/quant/engines/core/time_utils.is_trading_day` falls back to "weekday = open" when
  `Blue_engine/input/market_holidays.json` is missing. The supervisor's `market_hours_gate`
  uses it, so a real holiday can pass the start gate.
- The supervisor and `time_utils` use a 14:45 entry cut-off. The owner's cut-off is 15:15.
  The bot itself already stops entries at 15:15 (`BotConfig.square_off_time`), so the
  start gate and the bot disagree.

## Fix 1: fail-closed holiday check
- `is_trading_day` reads the OpenAlgo-fed `config/calendar/holidays.csv` through
  `quant.core.calendar.TradingCalendar`, the same source the live runner uses.
- Missing or unreadable file: closed ("holiday calendar unreadable").
- File present but not verified for today through today + 7 days: closed ("not verified").
- Holiday or weekend: closed. Otherwise open.
- The file path is resolved from the repo root, not the working directory.
- The path is a module constant that tests can replace (no live clock, no real file in tests).

## Fix 2: 15:15 entry cut-off
- `DEFAULT_ENTRY_CUTOFF` = "15:15" in `time_utils`.
- `market_hours_gate` and `build_default_gates` default = "15:15" in `supervisor.py`.
- `supervisor_status.py` default = "15:15".

## Tests (written before the fix; must fail first)
- Missing holiday file on a weekday: closed. (Red today: returns open.)
- Unverified window (2026-12-31 with 2026 rows only): closed.
- Verified weekday, not a holiday: open. Holiday: closed. Weekend: closed.
- Entry cut-off: 15:14 open for entries, 15:15 no new entries, default is 15:15.
- Supervisor start gate refuses on a holiday or missing calendar.

## Limits
- The calendar must cover today + 7 days. From about 24 Dec 2026 the window reaches 2027,
  so new entries stay blocked until 2027 holidays are loaded through OpenAlgo.
- The live switch is not changed by this plan. `config/bot.yaml` stays `mode: paper`.
