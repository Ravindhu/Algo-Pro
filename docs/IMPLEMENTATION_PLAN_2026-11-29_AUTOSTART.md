# Implementation plan: autostart the dashboard with the PC (2026-11-29)

Status: IMPLEMENTED on branch feature/autostart-dashboard-2026-11-29 (not merged).
Owner request: items A-D. Live stays off (config/bot.yaml mode paper).

## Why
Reading the code (not the docs) showed:
- `start_all.py` starts OpenAlgo and WebSocket, but never the dashboard (`dashboard/app.py`, port 8050).
- The Windows jobs run `install.bat --scheduled` -> `start_all.py`, with a 30-minute task time limit and an at-logon trigger.
- A scheduled run that finds a port already in use calls `input()` for a kill prompt. With no console that fails.
- Full Auto (daily sandbox start) runs only inside the dashboard process, and only when its switch is ON.
- Owner account and TOTP are required for sign-in, but nothing checks them at start.

## Items
| # | Change | Files |
|---|---|---|
| A | Start the dashboard with the stack. `--autostart` mode: never kill, never prompt; skip a service that already answers. | scripts/ops/start_all.py, install.bat |
| B | Scheduled jobs: no time limit, one instance at a time, warn when Windows auto sign-in is off (read-only check, no password stored). | scripts/ops/register_start_jobs.ps1 |
| C | Owner CLI for Full Auto: status / on / off, audited with the local user as actor. Off also stops the engine, as the dashboard does. | src/quant/core/autostart.py, scripts/ops/full_auto_switch.py |
| D | Owner account check at start: warn when no owner account or no TOTP exists. Does not block start. | src/quant/core/autostart.py, start_all.py |

| E | OPENALGO button in the dashboard header. Opens http://127.0.0.1:5000/ in a new tab. It does not wait for the broker login or pass a session: OpenAlgo may still ask for its own sign-in. | dashboard/main_dashboard.html |

## Not changed (owner decisions)
- Full Auto is NOT switched on by the code; the owner runs `full_auto_switch.py --on` on the owner PC.
- Scheduled jobs are NOT registered in this sandbox (docs/Agent/runalgo.md section 6).
- Owner decision E (2026-11-30): broker credentials stay in .env; not moved to data/secrets.enc.
- Live trading is not touched.

## Tests
tests/unit/test_autostart.py: owner check (none, owner without TOTP, owner with TOTP), Full Auto CLI on/off/status
with temp files, autostart mode skips busy ports without prompting, dashboard command and port list.

## Known limits
- The Windows auto sign-in setting is checked, not changed. Without it the at-logon job runs only after a sign-in.
- CLAUDE.md imports docs/TESTING_RULES.md, docs/LOG_RULES.md and others, which are not in this checkout.

## Item F – OPENALGO button opens OpenAlgo signed in (2026-11-30)
- Owner clicks OPENALGO in the main header. The browser calls `GET /api/openalgo/open` (owner only).
- The dashboard runs OpenAlgo's login leg once (password, plus its own 2FA if enabled) and reads the `session` cookie from the login jar (`autostart.openalgo_handoff_cookie`, local hosts only).
- On success it sets that cookie on this browser (HttpOnly, SameSite=Lax, Path=/) and redirects to `http://127.0.0.1:5000/dashboard`. On failure it returns a JSON error and sets no cookie.
- Audit row `openalgo_handoff` holds only `ok`, a short reason and the actor. The cookie value is never logged.
- Known limit: each click is one OpenAlgo login, so OpenAlgo's rate limit (5/min per IP) applies. The route is not live-tested here; it needs a check on the owner PC with OpenAlgo running.
