# Plan: ladder rule change and Hilega-Milega MTF-only gate (2026-12-11)

Status: IMPLEMENTED on branch `fix/ladder-hm-mtf-only-2026-12-11` (PR to master). Live stays off.
Owner decisions: 2026-12-11 (Option A for the budget split).

## Owner rules (plain English)
1. Aggressive phase: the first 3 OCLs at a level each take an aggressive slot.
2. Wait: after the 3rd aggressive OCL there is no timer. The level waits for a conservative touch.
3. Touch ends the aggressive phase: a conservative touch at any point ends it. Every later OCL at that level is conservative. A touch before the 3rd aggressive OCL is not lost; it ends the phase early.
4. Unused aggressive budget moves to conservative: pool = 2 + (3 - aggressive used at the touch). The pool is 4 slots if only 1 aggressive OCL was used.
5. Hilega-Milega buy gate: checked on MTF only (not HTF, not LTF).

## Budget rule (Option A, owner chose 2026-12-11)
- Conservative total at a level = parent x (1 - share) + unused aggressive budget (parent x share / 3 each).
- Split equally across the pool.
- With 3 aggressive used (pool 2) this equals the old 2-slot rule, so old numbers are unchanged.
- Example at 4 % allocation, 60 % share: aggressive slot 0.8 %. Full pool (3 used): conservative 0.8 % x 2. Early touch after 1 aggressive: conservative total 3.2 % over 4 slots = 0.8 % each. Sum = 4 %.
- At other shares the per-slot value changes. Example at 80 % share, 1 aggressive used: conservative total 2.93 % over 4 slots = 0.73 % each.

## Scope
- Changed: `src/quant/engines/alpha/strategies/risk_tree.py` (SlotGate, conservative_slot_budget, planner), `src/quant/engines/alpha/strategies/engulf_sequence_strategy.py` (HM gate MTF only), `src/quant/execution/strategy_bot.py` (comment), `dashboard/main_dashboard.html` (help text), `tests/unit/test_risk_tree.py`.
- Not changed: leaf touches inside each LTF OCL (still 60 % aggressive, 40 % conservative of that OCL's budget). This is an interpretation: the owner rules talk about OCL slots, not leaf touches. Confirm if the owner wants leaf touches to use the pool rule too.
- Docs updated: STRATEGY_RULES_2026-11-19.md, STRATEGY_EXPLAINER_2026-11-18.md, EXECUTION_LOG_DETAILS_2026-11-26.md, IMPLEMENTATION_PLAN_2026-11-19_LADDER.md, IMPLEMENTATION_PLAN_2026-11-26_SHARE_FLOOR.md, IMPLEMENTATION_PLAN_2026-11-24_OWNER_REQUEST.md (dated notes), this plan.

## Tests
- tests/unit/test_risk_tree.py: updated for the new rules; new tests for early touch, pool size, budget split sum, and all touch orders.
- src/quant/tests/test_hilega_buy_rule.py: passes (indicator unchanged).
- Full unit + quant suite: 3091 passed, 16 skipped, 1 xfailed. 4 failures are environmental in this sandbox: `openalgo` module not installed (2), NSE host blocked by the network proxy (1), and a test that needs the vendored openalgo (1). They are not in the changed files.

## Open items
- Owner to confirm the leaf-touch interpretation (above).
- `config/settings.yaml` currently has `cycle.aggressive_share: 0.3`, while the docs default is 0.60. Owner should confirm the live value.
