# Implementation plan: automatic OpenAlgo and broker login (2026-12-03)

Status: PLAN ONLY. No code changed yet. Owner answers (2026-12-03): broker 2FA is TOTP (mStock
provides TOTP); the TOTP secret is saved in `.env` itself, as in the 2026-11-30 decision.

## 1. Goal (owner's words, simplified)

1. Install with one command on Windows, Ubuntu or a Codespace. No hand steps except the ones listed in section 5.
2. First run only: the OpenAlgo button opens OpenAlgo's signup page. The owner signs up,
   then logs in to the broker with 2FA by hand, once.
3. Owner enters all credentials in the dashboard. The dashboard saves them and keeps them up to date.
4. Later clicks on the OpenAlgo button open OpenAlgo signed in, with the broker logged in
   through saved credentials and TOTP. No manual typing.
5. The OpenAlgo API key is read from OpenAlgo and saved automatically.
6. The dashboard shows "ready to start engine" only when every check in section 4 passes.
7. Live trading stays OFF. Automation must not change `mode` or `live_enabled`.

## 2. What the code already does (checked on master 2026-12-03)

| Need | Already in code | Gap |
|---|---|---|
| Owner account on the web | `/api/account/bootstrap-owner` (`dashboard/app.py`) | none for install |
| Owner 2FA (dashboard login) | `/api/account/totp/*`, `accounts.verify_login` | none |
| OpenAlgo button, signed-in handoff | `/api/openalgo/open` runs OpenAlgo login plus broker TOTP, then sets a cookie (owner only, 60 s rate limit) | not live-tested; first-run signup page not opened |
| Headless broker TOTP | `quant/engines/core/broker_auth.py`: `BROKER_TOTP_SECRET`, `pyotp`, mStock form fields | secret comes only from `.env` (plain text) |
| Current API key read | `quant/core/openalgo_apikey.py`: `GET /apikey`, writes `OPENALGO_API_KEY` to `_restored/.env` only if that file already exists | not called on every login; file must exist first |
| Credential save from dashboard | `quant/core/credential_update.py` groups, saved to `.env` and `_restored/.env` | TOTP secret field to be added; secret not yet encrypted |
| Install and start, all three platforms | `scripts/ops/launch.py`, `install.bat`, `install_codespace.sh`, `Servers/launch_ubuntu_server.sh` | Windows and Ubuntu not verified on a real machine |

## 3. Decisions to settle before coding

- **D1. Where the TOTP secret lives. RESOLVED 2026-12-03:** saved in `.env`, same as the other
  broker credentials (2026-11-30 decision kept). No encrypted file. The owner accepts the
  plain-text risk in section 6.
- **D2. Signup page.** OpenAlgo's signup is shown once, on the first OpenAlgo open, when no
  OpenAlgo user exists. After that the button always goes to login.
- **D3. If broker TOTP login fails** (wrong secret, broker refuses automation, mStock 401):
  show the reason and fall back to a manual broker login. Never retry in a loop. Never lock the
  owner out.

## 4. Phases

**Phase A - Secret entry (D1).** Add a `BROKER_TOTP_SECRET` field to the dashboard Broker tab,
written to `.env` through the existing credential save. The field is write-only: the page never
shows the saved value. The log, audit row, API response and error text never contain it.
Tests: value written to `.env` only; API response and audit row contain no secret; log scan finds no secret.

**Phase B - First-run guided signup.** When no OpenAlgo user exists, the OpenAlgo button opens
OpenAlgo's signup page, then the broker login page. After the first success the flag is
saved and the button always goes to login. Tests: flag set and cleared correctly; no signup
after the first success.

**Phase C - Saved-credential login on every click.** The OpenAlgo button already does
both legs. Change it to use the stored TOTP secret and to show a clear reason on each failure.
Tests: mock both legs; a wrong code shows a reason, not a stack trace.

**Phase D - Automatic API key.** After a successful login, call `GET /apikey` and write
`OPENALGO_API_KEY` to `_restored/.env`. Create the file if missing (today it is only updated).
The key is never logged. Tests: key written once; unchanged key writes nothing; missing file is
created with correct permissions.

**Phase E - Ready to start engine.** The dashboard shows READY only when all pass:
1. OpenAlgo answers on its port.
2. The owner has signed in to OpenAlgo at least once.
3. The broker session is valid (funds call succeeds).
4. `OPENALGO_API_KEY` is present.
5. The analyzer state is known (ON or OFF).
6. Screener session present (existing START ENGINE gate).
START ENGINE refuses when any check fails and names the failing check. Live gates stay as they are.

**Phase F - Platform tests.** Run the full flow on: (1) Codespace, (2) Windows PC, (3)
Ubuntu server. Each run is recorded in the plan doc. Windows is not verified yet, so it goes last.

## 5. What stays manual (even after this plan)

- The first OpenAlgo signup, and the first broker login if the broker asks for something
  other than TOTP.
- Creating the owner account and enrolling dashboard 2FA.
- Starting the engine (owner decision; the installer never starts it).
- Broker or OpenAlgo changes that the broker requires (a new TOTP seed after a reset).

## 6. Risks

- Some brokers do not allow automated TOTP logins. The broker's terms must be checked before
  Phase C ships.
- mStock sessions have returned 401 before (see the project notes). Phase E must surface this, not hide it.
- The TOTP seed is stored in plain text in `.env` (owner decision D1). Anyone who can read the
  machine's files can generate broker codes. Mitigation: keep `.env` git-ignored and file-permission
  restricted (already set on Linux by the launcher; Windows ACL to be checked in Phase F).

## 7. Done means

- Every phase has tests that pass in the full suite.
- Live is still off in `config/bot.yaml`.
- Each platform in Phase F has a recorded run.
- No secret appears in logs, audit rows, API responses or error text (verified by scan).
