# Depth wrapper plan (2026-12-03)

Goal: make market depth reliable for the live bot's peg check, without editing the vendored
OpenAlgo / mStock code (src/quant/openalgo_platform).

| # | Open item | Status on this branch | Notes |
|---|-----------|-----------------------|-------|
| 1 | One-off depth opens a socket per call | WRAPPER DONE | `execution/depth_stream.py`: `DepthCache` + `DepthProvider` (cache first, REST fallback). The persistent mode-3 feed is NOT started yet. Until it is, behaviour is unchanged. |
| 2 | Wrong-token packet returned; 3-read limit | WRAPPER DONE | `checked_quote()` accepts only the asked token, retries inside a deadline, returns a reason. The vendored fetch itself is unchanged. |
| 3 | Certificate checks off; token in URL | NOT DONE | Lives inside vendored `mstockwebsocket.py`. Needs owner decision (see below). |
| 4 | Are the token and exchange codes right? | PROBE ADDED | `scripts/ops/depth_probe.py`. Run during market hours on the PC. |
| 5 | Price-history calls hang | NOT INVESTIGATED | Not in this branch. Next step after depth. |
| 6 | Screener session 401 / feed key | OWNER ACTION | Renew the mStock session from the Settings screener tab. No code change. |

Wiring: `scripts/run/run_strategy_bot_live.py` builds `depth_source` once and uses it for the
peg sampler and for `StrategyBot(depth_provider=...)`. Nothing else changes.

Owner decisions needed:
- Edit the vendored mStock WebSocket file (for items 3) or keep it untouched.
- Who starts the persistent feed (a runner that calls `MstockWebSocket.connect_stream` with
  `DepthCache.subscriptions()` and sends each frame to `DepthCache.on_quote`). Needs the mStock token path confirmed on the PC.

Tests: `src/quant/tests/test_depth_stream_2026_12_03.py` (12 tests). Quant suite: 1743 passed,
3 failed. The same 3 fail on master (test_layout x2, test_pre_gate x1), so nothing new breaks.
