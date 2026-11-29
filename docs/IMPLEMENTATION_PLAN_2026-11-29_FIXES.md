# Implementation plan: audit fixes 5-11 and owner decisions (2026-11-29)

Branch: `fix/audit-items-5-11-2026-11-29` (from master `b2588e5`-plus-doc-merges).
Live stays OFF. `config/bot.yaml` stays `mode: paper`, `live_enabled: false`.

Source: the 2026-11-29 codebase sweep (test run, pyflakes, risky-pattern sweep).

## Scope

| # | Item | What changes |
|---|------|--------------|
| 5 | `live_bars.py` stray code | Delete the unreachable copy of the `_lot_from_reply` body inside `LiveBars._search_reply` (it used an undefined `reply`). |
| 6 | Flaky audit test | `test_limits_write_saves_and_audits` looks for the `limits_changed` record anywhere in the audit file, not only as the last line. A background login thread can write an `alert` line too. |
| 7 | Bad `__all__` exports | Remove `LeakageReport` from `research/leakage_gate.py` and `STATION_ORDER` from `models/events/agent_team.py`. Neither name exists in those modules. Nothing imports them. |
| 8 | Unused locals (engines, scripts) | Remove dead assignments. Where the right-hand side is a call with side effects, keep the call and drop only the name. |
| 9 | Requirements conflict | `camelot` is not in `requirements.txt`. The pypdf warning came from packages in the sandbox. Verify with a clean install and `pip check`. |
| 10 | CI workflow name | `tests.yml` runs unit and quant tests only. Rename the job from `unit-and-parity` to match what it runs. |
| 11 | Unused locals (tests) | Remove dead assignments in test files. Keep calls that have side effects. |
| D1 | Main dashboard metrics | Add Win rate, Profit factor and EV per trade to the main PAPER TRADING panel. They use the same stats as the SANDBOX popup. |
| D2 | Product | Keep `product: auto`. No code change. |
| D3 | Dashboard API token | Rotate `DASHBOARD_API_TOKEN` automatically on the same schedule as the login key. See the risk note below. |

## Risk note for D3 (must read)

No route reads `X-Dashboard-Token` today. The token route was removed on
2026-11-12 so every write needs the owner sign-in. A rotated token therefore
changes nothing until a route checks it. Re-adding token write access would
reopen a closed write path. That is a separate decision, and it is NOT part
of this change.

What this change does: the token value is kept in `data/dashboard_api_token.key`
(owner-only, 0600), created on first start, and rotated by the same
`key_rotation` module and hourly check as the login key. If the env var
`DASHBOARD_API_TOKEN` is set, rotation is off (same pin rule as the login key).

## Phases

1. Plan doc (this file). Done before code.
2. Code fixes 5-8, 11 (no behavior change except removing dead lines).
3. Tests: fix flaky test (6), add token rotation tests.
4. Dashboard D1 (markup and render lines only).
5. D3 token rotation in `dashboard/app.py` next to the login-key check.
6. CI name (10) and requirements check (9).
7. Full unit suite, pyflakes on touched files, commit, push, PR.

## Done criteria

* Full unit suite passes (was 2908 passed, 1 failed).
* pyflakes: no `undefined name`, no `__all__` errors, no unused locals in touched files.
* No change to live settings.
* PR opened (or the URL given if the connector refuses).

## Status (2026-11-29, before commit)

| # | Result |
|---|--------|
| 5 | Done: unreachable stray body (lines 131-148) removed from `live_bars.py`. |
| 6 | Done: flaky test finds its `limits_changed` record by kind, not last line. |
| 7 | Done: `LeakageReport` removed from `leakage_gate.__all__`; `STATION_ORDER` removed from `models/events/agent_team.__all__`. |
| 8 | Done: all unused-local assignments removed in engines and scripts. Calls with side effects kept (`ensure_dirs()`). |
| 9 | Checked: `camelot` is not in `requirements.txt`. Dry-run resolve of `requirements.txt` is clean. No change needed to the file. |
| 10 | Done: CI job renamed to `unit-and-quant` (it runs unit and quant tests, not parity). |
| 11 | Done: test-file unused locals removed; one call kept (`_open_position`). |
| D1 | Done: Win rate, Profit factor, EV per trade added to the main PAPER TRADING panel. Same stats as the SANDBOX popup. |
| D2 | Kept: `product: auto` (no change). |
| D3 | Done (see risk note): token file rotates on the same hourly check as the login key; env pin = no rotation. No route reads it, so no access changes. Re-adding token write access is NOT done and needs a separate owner yes. |

Tests: unit and quant suites pass (new file `tests/unit/test_api_token_rotation.py`, 5 tests). Live still off.
