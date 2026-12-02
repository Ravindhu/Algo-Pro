# Implementation plan: one launcher, `.env` filled from the dashboard

Status: IMPLEMENTED on branch `feature/one-launcher-env-from-dashboard`. Verified on the Codespace (install, stop, start, HTTP 200). Windows `install.bat` not yet run on a Windows PC.
Date: 2026-12-02
Written for: the owner, and agents who will run or review the install.

## 1. Goal

A new PC or server should go from "repo cloned" to "dashboard running, keys entered, stack started"
with one command, and without copying a `.env` file by hand.

The manual steps being removed (numbering from the install walkthrough):

| # | Manual step today | After this plan |
|---|---|---|
| 1 | Install Python 3.11+ and Git | Still manual (the launcher cannot install its own interpreter). The launcher checks both and prints the exact fix. |
| 2 | Clone the repo | Still manual (chicken-and-egg). One line in the docs. |
| 3 | Copy the original `.env` into `_restored\.env` | Replaced: keys are typed in the dashboard, behind the owner's 2FA. The launcher syncs them into `_restored\.env`. |
| 4 | Run `install.bat`, then other scripts by hand | One launcher: `scripts/ops/launch.py`. `install.bat` and `install_codespace.sh` become thin shims that call it. |
| 5 | Fill `.env` (API keys) by hand | Dashboard **Infrastructure** tabs (Broker, OpenAlgo, Screener, LLM). Values are saved to the right `.env` after 2FA. |
| 6 | Run `backup_state.py --setup` by hand | The launcher runs it. |

## 2. Current state (checked 2026-12-02)

Most of the dashboard path already exists, but it was never committed. Committed on master:
nothing of this feature. Uncommitted on the branch (carried over from the working tree):

- `src/quant/core/credential_update.py`: the four tabs, the field allow-list, 2FA-gated writes,
  and `clear()` that now clears both `.env` copies. Writes only the named line; never prints values.
- `src/quant/core/dashboard_accounts.py`: `has_owner()` and `bootstrap_owner()` (first owner, locked).
- `dashboard/app.py`: `/api/account/bootstrap-owner` (503 without a session secret, closed once an
  owner exists) and `needs_owner` in the account status.
- `dashboard/main_dashboard.html`: first-owner setup form and the credential tabs.
- `scripts/ops/sync_openalgo_credentials.py` (new): copies the OpenAlgo and Broker lines from the repo
  `.env` into `_restored/.env`. Fills missing required OpenAlgo keys only when no database exists.
  Prints key names only.
- `scripts/ops/start_all.py`, `scripts/ops/start_openalgo.py`: Linux and Codespace support (`ss`/`lsof`
  port owners, `bin/python` venvs, new-session spawn, credential sync before boot).
- `scripts/ops/install_codespace.sh` (new): Linux / Codespace install, dashboard only.
- `install.bat`: calls the credential sync after the state folders.
- Tests (untracked or modified): `test_sync_openalgo_credentials.py`,
  `test_credential_clear_both_copies.py`, `test_pnl_visible.py` (route allow-list).

Safety check done before this plan (2026-12-02):
- `.gitignore` excludes `.env`, `.env.*` (except `.env.example`), `_restored/`, `/data/`, and `*.db`.
- No tracked file matches a secret name. A scan of the changed files found only test fixtures
  (fake TOTP `000000`).
- `graphify-out/` and `.claude/` are untracked and are not part of this change.

## 3. Gaps this plan closes

1. There is no single entry point. Windows runs `install.bat`; Codespace runs `install_codespace.sh`;
   the owner account, 2FA, and the sync are separate manual steps.
2. The dashboard path is not documented as the replacement for copying `_restored\.env`.
3. The first-run order is implicit: the owner must exist and enroll 2FA before any key can be saved.
   The launcher must say so, and show the URL.

## 4. Design

### 4.1 `scripts/ops/launch.py` (the one launcher)

Runs the same steps on Windows and Linux. Each step is idempotent and reports OK, WARN or FAIL.
One failing step does not hide the others.

| Step | What | Skipped when |
|---|---|---|
| preflight | Python 3.11+, OpenAlgo tree present (`src/quant/openalgo_platform/app.py`) | never |
| update | `git pull --ff-only` | `--scheduled`, `--no-update`, not a git clone |
| deps | `.venv` + `requirements.txt` + tree venv (Linux) | `--scheduled` (dependency check only) |
| openalgo | Windows: `upgrade_openalgo.ps1` (safety gates). Linux: tree venv | `--scheduled` |
| env | Create repo `.env` from `.env.example` if missing. Never generates secrets. | never |
| setup | `backup_state.py --setup` (folders and templates) | never |
| sync | `sync_openalgo_credentials.py` (repo `.env` to `_restored/.env`, names only) | never |
| owner | If no owner account: print the URL and the steps (create owner, enroll 2FA, enter keys) | never |
| start | Full stack via `start_all.py`, or `--dashboard-only` (dashboard, port 8050) | `--no-start` |

Flags:
- `--scheduled`: start only. No pull, no upgrade, no engine. Matches today's `install.bat --scheduled`.
- `--dashboard-only`: Codespace mode. Starts only the dashboard. Never starts OpenAlgo or the engine.
- `--no-start`, `--no-update`, `--stop`.

The engine is never started by the launcher. `start_all.py --engine` stays an owner decision.

### 4.2 Shims

- `install.bat`: keeps only the Python check and the venv bootstrap, then runs
  `.venv\Scripts\python.exe scripts\ops\launch.py %*`. Keeps `pause` for a double-click.
- `scripts/ops/install_codespace.sh`: finds python3, creates `.venv`, then runs
  `launch.py --dashboard-only`.

### 4.3 Secret handling

- The launcher never reads, prints or logs a secret value. It calls existing scripts, which print key
  names only.
- Dashboard saves keep the existing rules: owner only, 2FA must be enrolled and must match, the audit
  log records names only.
- `_restored/.env` and the repo `.env` stay gitignored. Nothing new is committed from them.

## 5. Order of work

1. Commit this plan on the branch and push. (done first, separate commit)
2. Commit the existing uncommitted fixes, in logical commits, after running their tests.
3. Add `launch.py` and its unit tests.
4. Shrink `install.bat` and `install_codespace.sh` to shims.
5. Update `INSTALL.md` for the one-launcher flow.
6. Run the affected tests. Push.

## 6. Tests

- `tests/unit/test_sync_openalgo_credentials.py`, `tests/unit/test_credential_clear_both_copies.py`:
  existing sync and clear behaviour.
- `tests/unit/test_pnl_visible.py`: dashboard route allow-list (includes the bootstrap route).
- New `tests/unit/test_launch_one_script.py`:
  - scheduled mode never runs pull, upgrade, or the engine;
  - `--dashboard-only` never runs OpenAlgo or the engine;
  - step order is preflight, update, deps, openalgo, env, setup, sync, owner, start;
  - no output contains a value from a fake `.env` (names only).
- Manual check on the Codespace: `bash scripts/ops/install_codespace.sh --no-start`, then the
  dashboard owner page.
- Not testable here: `install.bat` on Windows. Flagged as unverified until run on a Windows PC.

## 7. Risks and rollback

- Risk: a launcher that restarts services by mistake during market hours. Mitigation: `--scheduled`
  path is start-only; upgrade still refuses in market hours (existing gate).
- Risk: 2FA not enrolled, so no key can be saved from the dashboard. Mitigation: the owner step prints
  this, and the dashboard shows the enrolment prompt.
- Rollback: the shims can be reverted to the previous `install.bat` and `install_codespace.sh` in one
  commit each.

## 8. Decisions taken (owner can change)

- `install.bat` stays the double-click entry on Windows; it is now a shim.
- The dashboard is the place to enter keys; no copy of `_restored\.env` is required.
- The first owner is created on the web page (`/api/account/bootstrap-owner`), not by a command.
- The launcher does not install Python or Git.
