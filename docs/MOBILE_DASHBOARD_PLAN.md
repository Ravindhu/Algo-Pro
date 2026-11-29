# Mobile Dashboard Plan

Status: PARTIAL (updated 2026-11-29). M1, M2, M4 (reset hidden on phone), M5 tests and an M3 proxy example are in. M3 needs your domain. M6 docs are partial (no work-log entry: `Temp/` is git-ignored).
Later changes not in the decisions below: the dashboard uses owner sign-in (2FA) instead of the server token (2026-11-12); the dashboard key rotates automatically (`src/quant/core/key_rotation.py`); the Settings popup is split into tabs (2026-11-29).
Flow stage: Dashboard, alerts (`src/quant/reporting/`, `dashboard/`)

## Decisions (owner, 2026-11-12)

1. Mobile is the existing main page `dashboard/main_dashboard.html` (`/ui`), made phone-ready and installable. No second dashboard page (decision 0027).
2. The engine runs on a separate server. The phone reaches it over HTTPS through a reverse proxy (Caddy or Nginx), with login.
3. v1 controls: monitoring, plus the kill-switch TRIP button only. Kill-switch RESET and engine START stay on the desktop.

## Facts from the repo

- `dashboard/app.py` already serves `/ui` and read APIs (`/api/overview`, `/api/positions`, `/api/events`, `/api/health`, `/api/kill`, `/api/portfolio`).
- Write routes already exist: `POST /api/kill/trip` and `POST /api/kill/reset`. Both need a reason and the write token or a signed-in account.
- The app binds to `127.0.0.1:8050`. Remote access needs a proxy.
- Live feed is not connected. Current data is paper only and must be labelled as paper.

## Phases

| Phase | Work | Exit check |
|---|---|---|
| M1 Responsive layout | Single-column phone layout. Top bar: mode, kill-switch state, P&L. Bottom tabs: Overview, Positions, Events, Health. | Page usable at 390 px width, no horizontal scroll. |
| M2 Install to home screen | Web app manifest, icons, minimal service worker that caches the page shell only. | Install works. No `/api/*` response is ever cached. |
| M3 Remote access | Proxy config in `Servers/` (Caddy/Nginx). App reads `DASHBOARD_HOST` (default `127.0.0.1`). Secure cookie flag when served over HTTPS. Update `Servers/DEPLOY_UBUNTU.md`. | Login works over HTTPS. Plain HTTP refused for writes. |
| M4 Kill-switch trip button | Big button, confirm dialog, reason field, calls existing `POST /api/kill/trip`. No reset button on mobile. | Trip writes one audit row. Reset is not reachable from the mobile view. |
| M5 Tests and audit | Tests: `/ui` serves, mobile view has no reset/start/order controls, kill trip needs auth, service worker never caches `/api`. Security review of token handling (no token in localStorage). | `pytest` full run passes. `test_layout.py` guards unchanged. |
| M6 Docs | Update `docs/SOP.md`, `Temp/Daily work log/`, `docs/quant_system_flow_v5.md` if stage text changes, `docs/decisions/` note for the mobile approach. | Docs match the code. |

## Safety rules for this work

- The mobile page never sends an order and never adds a new order path. Only `execution/openalgo_client.py` may place orders.
- Kill-switch RESET and engine START/STOP are not on the mobile view.
- Live mode status is shown as read-only.
- Data shown is labelled PAPER or LIVE, and delayed or stale data is marked stale.
- Errors and CRITICAL events show at the top of the mobile view.

## Open items

- Live market-data feed: not connected (AGENTS.md: owner approval needed).
- Alerts to phone (push notifications): PENDING. Not in v1.
- Owner must choose the domain name and TLS method for the proxy.

## Build log (2026-11-12)

- M1: viewport meta, phone CSS breakpoint (max-width 600 px) in `main_dashboard.html`.
- M2: `assets/manifest.webmanifest`, `assets/icon.svg`, `assets/pwa.js`, `assets/sw.js` (shell only; `/api/*` and non-GET never cached). Routes in `dashboard/app.py`.
- M3: `Servers/Caddyfile.example` (replace the domain on the engine server).
- M4: kill-switch trip button already exists. Kill reset hidden on phone widths (server still needs token).
- M5: `tests/unit/test_mobile_dashboard.py`.
- Pre-existing failures (also fail on the old code, not changed here): `test_dashboard_data::test_load_state_reads_files_and_missing_files_are_safe`, `test_pnl_visible::test_page_reads_overview_and_writes_only_known_routes`, `test_upgrade_pin::test_repo_pin_matches_vendored_copy`, `src/quant/tests/test_layout::test_stage_modules_are_marked_scaffold`.
