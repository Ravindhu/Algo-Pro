# Implementation plan: one trading chain at a time (2026-12-01)

Owner request: stop two supervisor chains running at once. Implement items A-F.

## Problem (found in master c17a909)
- `start_all.py --engine` started `supervise_bot.py` directly and wrote no PID file, so the
  dashboard Start button could start a second chain.
- `supervise_bot.py` and the bot runners had no process lock.
- If the supervisor died, the bot child could keep trading. The stale PID file was then
  deleted, so a new Start was allowed.
- The order client trusted the mode only; nothing proved the sender was the single owner.

## Phases
| Phase | Item | What | Where |
|---|---|---|---|
| 1 | A | OS-level lock files (`flock` on Linux, `msvcrt` on Windows). The OS releases them when a process dies, even if killed. | `src/quant/core/single_instance.py` (new) |
| 2 | B | Supervisor takes `supervisor.lock`; bot runners take `bot.lock`. A second copy exits with code 6 (`EXIT_ALREADY_RUNNING`). Supervisor halts (no restart loop) on code 6. | `scripts/ops/supervise_bot.py`, `scripts/run/run_strategy_bot.py`, `scripts/run/run_strategy_bot_live.py`, `engines/core/supervisor.py` |
| 3 | C | `start_all.py --engine` calls `engine_control.start_engine` (the one start path). | `scripts/ops/start_all.py` |
| 4 | D | Start refuses while either lock is held, even if the PID file is missing or stale. Stop waits until `bot.lock` is free before it clears the PID file. | `src/quant/core/engine_control.py` |
| 5 | E | `OpenAlgoClient` (live runner, `require_trading_lock=True`) refuses every order unless this process holds `bot.lock`. | `src/quant/execution/openalgo_client.py`, live runner |
| 6 | F | Tests: cross-process lock, refusal exit code, stale PID with orphan bot, restart policy, stop waits for lock, client guard, start_all delegation. | `tests/unit/test_single_trading_chain.py` |

## Tests run
- Unit + quant suites on this branch: 2980 passed, 2 skipped, 1 xfailed, 1 failed.
- The 1 failure (`test_pre_gate.py::test_screen_rows_and_write_file`) also fails on untouched master (pre-existing, not from this change).
- New tests: `tests/unit/test_single_trading_chain.py` (15 passed).
- Lock tests use real subprocesses (two processes, same lock file).
- Windows `msvcrt` path is NOT exercised on this Linux sandbox; owner must run the tests on the PC.

## Not changed
- Live stays off (`config/bot.yaml`: `mode: paper`, `live_enabled: false`).
- No change to order sizing, strategies or risk limits.
- Lock files live in `data/run/`. `QUANT_RUN_DIR` may override the folder (tests and ops).

## Dashboard button (owner request 2026-12-01, follow-up)
- START ENGINE is LOCKED and RED while the engine runs (disabled, tooltip says press STOP first).
- It turns GREEN and enabled again once the engine has stopped (`loadEngine()` every 10 s and after each click).
- Deviation from UI_RULES (Disabled = 40% opacity): solid red, so the lock is clear to see.
- Tests: `tests/unit/test_engine_button_lock.py` (4 passed). Page JS syntax-checked with node.
