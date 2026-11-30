# Dashboard account and 2FA (agent reference)

Plain English: how the owner signs in to the dashboard, how 2FA works, what to do when the
authenticator code is lost, and what is still open. Read this before changing login, 2FA, the
Account tab, or the QR code. Status as of 2026-11-30.

## How sign-in works today
- Sign-in asks for username and password. If the owner has 2FA set up (`totp_secret` in the
  users file), the form then asks for the 6-digit code from the authenticator app
  (`dashboard/app.py` `/api/account/login` returns `totp_required`). Without 2FA set up, the
  code is not asked at all.
- Enrolment: the owner signs in, opens Settings -> Account, clicks **Create TOTP key**, and scans
  the QR with Google Authenticator (or a similar app). From then on the QR stays visible to the
  signed-in owner in Account (see "QR code" below).
- Viewer accounts never see the QR and cannot enrol 2FA for the owner.

## QR code
- Route: `GET /api/account/totp/qr` (owner only). It rebuilds the QR PNG from the saved secret
  using the `segno` library. The secret is never written to disk by this route.
- `segno==1.6.6` is pinned in `requirements.txt` (PR #39). If the QR is blank, the dashboard's
  Python environment is missing `segno`, or the dashboard was not restarted after install.
- Anyone with an owner session can read the QR, which holds the 2FA secret. That session already
  has full write access, so this is accepted; it is a deliberate choice (owner request 2026-11-30).

## Lost authenticator app (the open problem)
- If the phone app entry is lost and the owner cannot produce a code, sign-in is blocked. There
  is currently **no in-app recovery**: no recovery codes, and no reset token for 2FA.
- Current manual recovery (needs shell access to the dashboard machine, repo root):
  `python -c "import sys; sys.path.insert(0,'src'); from quant.core import dashboard_accounts as a; print(a.totp_remove('OWNER_NAME'))"`
  This removes the owner's stored 2FA secret (prints True on success). Then sign in with the
  password only, open Account, click Create TOTP key, and scan again. The old phone entry stops
  working. Do not turn this into a sign-in button: it would bypass 2FA.
- Planned, not built (waiting for owner decision):
  1. Recovery codes: about 8 one-time codes shown at enrolment; any one works at sign-in in place
     of the app code. Each code is used once.
  2. Reset token: forgot-password style. A one-time reset token is printed on the server console;
     entering it turns 2FA off so the owner can enrol again.

## Credentials (Settings tabs)
- Strip tabs: Account, Broker, OpenAlgo, Screener, LLM / cloud API, Infrastructure.
- Each credential save needs the 6-digit 2FA code in the shared box at the top of Settings
  (one code per save). A per-tab unlock was tried and reverted (PR #37 closed, not merged).
- Secrets are written to `.env` only through the credential store. Values are never returned to
  the page, logged, or put in the audit log (only the name and the outcome).

## Rules for changes here
- Owner-only routes must call `owner_denied(request)` first.
- Never log, return, or audit a TOTP code or secret.
- Any change to login or 2FA needs unit tests in `tests/unit/` and a line in the PR text saying
  what the owner must do on the live machine after merge (for example: install a package,
  restart the dashboard).
- Decisions still open for the owner: (a) build recovery codes, (b) build the console reset
  token, (c) force 2FA enrolment before the first sign-in (currently only after enrolment).
