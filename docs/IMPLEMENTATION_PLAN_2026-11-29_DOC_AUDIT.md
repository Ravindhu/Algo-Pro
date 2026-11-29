# Implementation plan: doc audit fixes (2026-11-29)

Branch: docs/audit-fixes-2026-11-29 (from master d2d27fb). Docs only. No code, config or
test changes. Live stays off (`config/bot.yaml`: mode paper, live_enabled false).

## Why
The docs had fallen behind the code. Some said things that are no longer true, for example
that LiveApproval exists, that the holiday source is NSE, that the dashboard uses a token,
and that a plan was "not merged" when it is on master.

## Phases
1. Audit: compare each doc's last commit with master, and read the facts in the code and config. DONE.
2. Fix the main reference, `docs/quant_system_flow_v5.md`: header status, pre-gate calendar,
   strategy-bot live mode and cut-offs (entries 15:15, MIS flatten 15:10), kill-switch and
   dashboard auth, data-source status, holiday source, paper runner, upgrade-pin fix. DONE.
   Section 4.1 table is not changed (`tests/unit/test_doc_consistency.py` checks its paths).
3. Mark superseded plans with a banner, kept as history: `LIVE_TRADING_IMPLEMENTATION_PLAN.md`,
   `LIVE_PLAN_2026-11-20.md`, `IMPLEMENTATION_PLAN_ACCOUNTS_AND_RECOMMENDATIONS.md`. DONE.
4. Fix plan status lines: SAFETY_WIRING (on master), KEY_ROTATION (on master), HOLIDAY_CALENDAR
   (merged; source changed), LIVE_BLOCKERS (blockers 1-2 done, rest open), MOBILE_DASHBOARD_PLAN
   (later changes). DONE.
5. NOT DONE in this branch, needs a line-by-line read first: `STRATEGY_RULES_2026-11-19.md`,
   `PEG_AND_BUYER_VOLUME_DESIGN.md`, `LLM_STAGE_TTL_PLAN.md` (LLM order changed 11-28),
   `FULL_AUTO_SOAK_CHECKLIST.md`, `POV_MODES_IMPLEMENTATION_2026-11-16.md` (paths may still
   say blue_engine), `STRATEGY_EXPLAINER_2026-11-18.md`, and the unchecked 11-18 to 11-27 plans.
6. Verify: check that every path named in the changed docs exists; run doc tests if deps allow.
7. Commit on the branch, push, open a PR to master for owner review. Do not merge without owner approval.

## Open decisions for owner
- Dashboard "P&L first" vs the quant brief (decisions 0007/0008 vs 2026-11-23 request).
- Product for the bot: CNC default (2026-11-25) vs `product: auto` from MTF (`bot.yaml` still `auto`).
- DASHBOARD_API_TOKEN: retire or re-add.
