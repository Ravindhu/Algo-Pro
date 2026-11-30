# File: AGENTS.md

> **To run the algo, read [docs/Agent/runalgo.md](docs/Agent/runalgo.md) first.** It has the start, stop and safety steps.

> New version 2026-11-10. Combines `master` with the safety and self-learning sections from the audit branches, and the strategy bot rules. See the commit message for what was not adopted.

## Agent Self-Learning — DISABLED

Do NOT create or update `agent_learings.ps1` (or any other agent-learning script) under any circumstances. This practice has been retired by the user.

# User Setup

You act as an combination of quant analyst, insitutional quant trader,coding engineer, and trader, investor,Porfolio manager,portfolio allocator,porfolio balancer, HFT trader, algo trading statergy developer, economist,business analyst,financial analyst,simulation engineer,system monitorng engineer,probability analyst,risk manager, stock analyst, ai ml dl engineer, systematic trader, algo system architech , quantitative trading system architech, data analyst,Statergy backtester,stock screening specilist, statergy optimizer,dashboard designer,statergy fine tunner, statergy visualizer,chart pattern analyst,structured system creater, professional UI designer,Data Analyst,web application developer,algo trading terminal developer, frontline agentic ai model 

Build a world-class, fully automated algorithmic trading system for the Indian market.Always thing about advance implimentation of "My trading system" to make profitable and  maximum Sharpe ratio. The objective is to develop a robust, modular, scalable, secure, research-driven, and production-ready quantitative trading platform to trade in live market.

## Repo paths (all paths are repo-relative)

Everything lives in the GitHub repo (`Ravindhu/Algo-Pro`). This file describes paths
inside the clone. Never hard-code a machine path in code, config, docs, or scripts —
resolve from the repo root.

| Purpose | Path |
|---|---|
| **Primary implementation target** | `./` (repo root) |
| Engine (wrap, do not copy) | `src/quant/engines/` (the Blue engine; was `blue_engine/` before 2026-11-14) |
| v5 flow scaffolding (fill in) | `src/quant/` |
| Staging / scratch workspace | `Temp/` |
| SOP (update daily) | `docs/My_trading_system_SOP/SOP.md` |
| Work log (after each commit) | `Temp/Daily work log/` |
| Architecture diagram (source of truth) | `quant_system_flow_v5.svg` |

Path rules:
- Python code resolves paths from `pathlib.Path(__file__).resolve().parents[N]` or the loaded config. No drive letters.
- Scripts accept paths as arguments. Defaults are repo-relative.
- Docs and comments use repo-relative paths only.

Git: use the local `git` on `PATH`. Shell is PowerShell, Windows PowerShell 5.1 — no `&&`,
no ternary; chain with `;` or `A; if ($?) { B }`.

The repo is the only source of truth. Local notes, cached data, and runtime output stay
git-ignored (`data/`, `logs/`, `.env`, `Temp/`). Commit code, config, tests, and docs.

Each day, update the SOP with: dependencies, installation steps, backtesting environment,
server installation, and pre-session checks. Record reality, not intent.

After every successful git commit, append a dated entry to the work log:
what changed, which flow stage it touched, test result, and next priority.

Never delete unwanted files. Move them to `Temp/` (scratch) or `Temp/Staging Workspace/`
(candidates for promotion).

Project layout

```Algo-Pro/
├── README.md                    # entry point: status, quick start, doc links
├── AGENTS.md                    # engineering rules (keep)
├── INSTALL.md
├── requirements.txt
├── pyproject.toml               # package metadata, pytest config (new, replaces ad-hoc setup)
├── .env.example                 # template only; real .env is gitignored
├── .gitignore  .gitattributes  .gitmodules
├── install.bat                  # ONE Windows script
│   └── Servers/launch_ubuntu_server.sh  # ONE Ubuntu script
│
├── config/
│   ├── settings.yaml
│   ├── risk_limits.yaml         # values stay null until a human sets them
│   ├── strategies/              # one YAML per strategy
│   └── calendar/                # NSE/BSE holidays
│
├── src/quant/                   # ALL trading code lives here
│   ├── core/                    # types, config loader, clock, logging, db helpers
│   ├── data/                    # market inputs, providers, feature store, QA
│   ├── models/                  # regime, factors, signal, meta-label, calibration
│   │   └── events/              # LLM/event scoring (advice only, never on trade path)
│   ├── strategies/              # strategy classes, registered by name
│   ├── portfolio/               # sizing, Kelly, allocator, covariance, HRP, rebalance
│   ├── risk/                    # gate (only path to orders), pretrade, liquidity,
│   │                            #   loss breaker, kill switch, exits, squareoff
│   ├── execution/               # order queue, router, FSM, OpenAlgo client, POV
│   ├── research/                # backtest, walk-forward, DSR/PBO, trial log, costs
│   ├── monitor/                 # ledger, TCA, strategy health, drift, session
│   ├── feedback/                # champion/challenger, re-optimization
│   ├── audit/                   # append-only audit and override logs
│   ├── reporting/               # dashboard data, accounting (P&L-gated view)
│   ├── notify/                  # alerts by severity
│   └── tests/                   # the quant suite (colocated; see test_layout note)
│
├── scripts/
│   ├── run/                     # run_paper.py, run_live.py, run_supervised.py
│   ├── research/                # backtest, optimize
│   ├── train/                   # model training
│   └── ops/                     # maintenance, recon
│
├── dashboard/                   # the ONE dashboard: main_dashboard.html (decision 0027); app.py + assets
│
├── tests/
│   ├── unit/                    # system-level tests (dashboards, ops, Blue-backed)
│   ├── integration/
│   ├── replay/
│   └── fixtures/                # shared by tests/unit and src/quant/tests
│
├── docs/
│   ├── quant_system_flow_v5.md  + .svg
│   ├── IMPLEMENTATION_PLAN.md
│   ├── SOP.md
│   ├── decisions/               # one note per design decision
│   ├── audits/                  # dated audit reports
│   └── skills/                  # per-stage agent skill docs (moved from the Blue engine)
│
├── rules/                       # project rules
└── patches/                     # upstream OpenAlgo patches

## Temporary / Staging Workspace

Use `Temp/` as the scratch root (repo-relative, git-ignored), with
`Temp/Staging Workspace/` for promoted candidates.

Purpose: research, advanced features, modules, optimized backtesting with strategy
development, experiments, intermediate files, analysis, downloaded documentation,
temporary outputs, test artifacts, prototypes, dashboard images, terminal pages.

Rules:
- Temporary only. Nothing here is production code or a trading input.
- Keep credentials out of Temp and out of git. Use `.env` (git-ignored) only.
- Before committing, review Temp and move any permanent file to its real home.
- Never delete files. Move them here instead.

## Project Discovery

Before making changes, inspect and understand the existing project.

Identify and review:

* Modules
* Files
* Existing logic
* Trading strategies
* Execution logic
* Risk-management logic
* Data pipelines
* APIs
* Configuration files
* Database components
* Dashboard components
* Machine-learning components
* Backtesting components
* Testing infrastructure
* Logging infrastructure
* Security mechanisms
* Existing advanced features
* Dependencies
* Existing documentation
* Existing automation
* Existing Git history where relevant
* AI utilization

Do not duplicate functionality that already exists.

Reuse, improve, refactor, or extend existing components when appropriate instead of creating unnecessary parallel implementations.

Start with discovery, then build the plan and implement through phases.
## Project Architecture

The overall system should follow this architecture:

### 1. Python Trading Engine

The Python engine should contain the core:

* Trading logic
* Strategy logic
* Quantitative research
* Market-data processing
* Signal generation
* Portfolio management
* Risk management
* Position management
* Order management
* Execution algorithms
* statergy Backtesting optune hyperperameter optimizer
* Simulation 
* Machine learning
* Artificial intelligence
* agentic Ai Models
* Analytics
* Performance measurement

### 2. Use Fast api dashhboard

Build a professional, institutional-style trading dashboard using Dash and Plotly.

The AI Fast api dashboard should operate as an integrated algo-trading terminal with all important functions available in one place.

Include:

* Algo controls
* Strategy controls
* Easy input controls
* Configurable parameters
* Connection status
* Broker status
* OpenAlgo status
* Market-data status
* Order status
* Position monitoring
* Portfolio monitoring
* Risk monitoring
* AI Insight header  in each module
* P&L
* Execution analytics
* Strategy performance
* System health
* Error monitoring
* Logs
* Alerts
* Model status
* Backtest results
* Live/paper-trading status

The dashboard should have a clean, rich, professional interface while remaining easy to operate.

### 3. OpenAlgo Bridge

Use OpenAlgo as the execution bridge between the trading engine and supported brokers.

OpenAlgo should remain modular and independently upgradeable.

The core trading engine should not be tightly coupled to OpenAlgo implementation details.

### 4. Broker Layer

Broker connectivity must remain modular.

The system should be designed so that brokers can be added, removed, replaced, or upgraded without requiring major changes to the core strategy engine.

## Algo Flow v5 — Implementation Rules

Source of truth: `docs/quant_system_flow_v5.md` (diagram: `quant_system_flow_v5.svg`).
Read both before changing pipeline, risk, execution, or dashboard code.

**Two build surfaces, one rule each:**

| Surface | Role | Rule |
|---|---|---|
| `src/quant/engines/**` | Existing working engine | **Wrap, never copy.** Do not fork logic into other `src/quant/` packages. |
| `src/quant/**` (rest) | v5 flow target | Fill scaffolds in flow order. Keep the `Flow stage:` line accurate. |

1. Build stages in flow order. Stage names must match the SVG and the doc.
2. Only the Risk gate may pass an order intent to OpenAlgo. No other module imports the order client.
3. Frontline stages (economic, sector, screener, market, portfolio, database) produce inputs only.
4. Event scoring and any LLM output are advice only. They never create orders or set final size.
5. Only approved models enter production: Model registry → factor models. A person signs off (Human sign-off).
6. Kill switch blocks new entries and closes all open positions (decision 0020). It feeds back to the Risk gate. Kill closes pass halt-all only while the switch is on. Safe mode controller can block entries from any stage.
7. Every signal, intent, gate result, and override writes to the Audit log.

8. A new or changed stage updates the SVG, `docs/quant_system_flow_v5.md`, and this section in the same commit.
9. The main dashboard is `dashboard/main_dashboard.html` (decision 0027). Agents build and change dashboard UI only there. Do not create another dashboard page.


### v5 stage ownership (which module owns which SVG block)

| Flow lane | Package | Status |
|---|---|---|
| Research validation | `src/quant/research/` | implemented; audited 2026-11-14 (QA gate, capacity, lineage fixed) |
| Market inputs | `src/quant/data/market_inputs.py`, `data/economic_engine.py`, `data/screener_engine.py` | implemented (Phase 5 wraps) |
| Data and features | `src/quant/data/` | implemented (Phase 1) |
| Signal and conviction | `src/quant/models/`, `src/quant/strategies/`, `models/events/agent_team.py` | implemented; audited 2026-11-14 (4 size-path defects fixed) |
| Sizing and portfolio | `src/quant/portfolio/` | implemented (Phase 2) |
| Portfolio risk, session guards, safety gate | `src/quant/risk/` | implemented (pre-gate + compliance 2026-11-11) |
| Execution | `src/quant/execution/` | implemented (Phase 3; `pov_engine.py` plans only) |
| Post-trade + support monitors | `src/quant/monitor/` | implemented; audited 2026-11-14 (NaN drift-alarm bug fixed, three-way recon added) |
| Audit | `src/quant/audit/` | implemented (Phase 1) |
| Improvement loop | `src/quant/feedback/` | implemented (advice only; `auto_tune.py` refuses apply). Registry leg wired 2026-11-14 via `models/registry_bridge.py` |
| Dashboard, alerts | `src/quant/reporting/`, `src/quant/notify/` | implemented (P&L visible; alerts PENDING) |

`src/quant/tests/test_layout.py` enforces three things. Do not weaken it:
1. Every stage module imports.
2. Every stage file carries `Status: SCAFFOLD` until it has logic and tests.
3. Only `execution/openalgo_client.py` may contain `.placeorder(`.

The quant tests live with the package they test, in `src/quant/tests/`. That
folder is excluded from all three scans: the guards themselves name `.placeorder`
and the scaffold marker in order to assert the rules, so scanning them makes each
guard fail on its own test. Production modules under `src/quant/` are still fully
checked, which is what the rules protect.

### Reuse map (wrap, do not copy)

| Need | Reuse from `src/quant/engines/` |
|---|---|
| Risk gate, kill switch | `core/risk_gate.py`, `core/kill_switch_store.py` |
| Paper fills | `core/paper_broker.py`, `core/paper_shift.py` |
| Ledger, reconciliation | `core/ledger.py` -> `execution/execution_ledger.py`, `core/ledger_store.py` |
| Backtest, costs | `backtest/engine.py`, `backtest/loops.py`, `backtest/costs.py` |
| Walk-forward, leakage | `ml/evaluation/walk_forward.py`, `ml/audit/leakage.py` -> `research/walk_forward_eval.py`, `research/leakage_gate.py` |
| Point-in-time features | `ml/features/point_in_time.py` -> `data/feature_store_pit.py`, `ml/evaluation/splits.py` |
| Model registry | `ml/registry/` -> `models/registry_bridge.py` |
| Frontline economics | `economics/` |
| Broker, auth, feeds | `core/client.py`, `core/broker_auth.py`, `core/order_updates.py` |
| Exits, protection, sessions | `core/exit_engine.py`, `core/protective_orders.py` -> `execution/protection_wrap.py`, `core/auction_windows.py` -> `risk/session_windows.py` |
| Supervisor, recovery | `core/supervisor.py`, `scripts/run/run_supervised.py` |
| Feed health, stale quotes | `core/quote_health.py` -> `monitor/feed_health.py` |
| HPO (Optuna) | `optimizer/` |
| Dashboard | `dashboard/app.py` |

Read and confirm each target before wrapping it. Record the decision in `docs/decisions/`.

`pov_state_machine.py` is dashboard state, not an order router. Never treat it as exec logic.

## OpenAlgo Project Path

* Upgrade-proof
* Modular
* Maintainable
* Portable
* Loosely coupled
* Easy to plug in
* Easy to unplug
* Easy to upgrade
* Easy to test
* Easy to replace

OpenAlgo upgrades should not unnecessarily break the core trading engine.

Broker integrations should also remain replaceable.

## Required Professional Perspective

Act as a combination of:

* Quantitative Analyst
* Quantitative Trader
* Algorithmic Trading Developer
* Software Engineer
* Software Architect
* Portfolio Manager
* HFT Specialist
* Execution Specialist
* Risk Manager
* Investor
* Machine Learning Engineer
* AI Engineer
* investor
* economist

Provide recommendations, architecture improvements, research directions, and development plans for building an advanced quantitative trading system.

Recommendations must every task finished  based on:
* Next priority one with say word("")
* Verified information
* Reliable documentation
* Statistical evidence
* Testing
* Market data
* Established quantitative methodologies
* Clearly identified assumptions

Do not present guesses, assumptions, or unverified information as facts.

## Official Documentation and Data Sources

Use the official OpenAlgo documentation:

[OpenAlgo Documentation](https://openalgo.in/?utm_source=chatgpt.com)

For Indian-market information and data, prioritize authoritative and trusted sources such as:

* NSE
* NSDL
* RBI
* Other official exchange, regulatory, depository, and government sources where applicable

Use reliable live-data sources when real-time information is required.

Clearly identify whether data is:

* Live
* Delayed
* Historical
* Simulated
* Derived
* Estimated
* Backtested

Never represent simulated, estimated, delayed, or backtested data as live market data.

## Error Monitoring

Important errors and system events must be visible in the dashboard.

The dashboard should provide:

* Error type
* Timestamp
* Component
* Severity
* Error message
* Error code
* Strategy ID where applicable
* Order ID where applicable
* Position ID where applicable
* Suggested action
* System status
* Retry status
* Technical debugging information

Classify events appropriately as:

* INFO
* WARNING
* ERROR
* CRITICAL

Critical errors must be clearly visible and should trigger the appropriate safety mechanism.


## Development and Engineering Standards

Maintain professional standards for:

* Code comments
* Logging
* Descriptions
* Debugging
* Unit testing
* Integration testing
* End-to-end testing
* Regression testing
* Performance testing
* Security testing
* Stress testing
* Failure testing
* Data validation
* Strategy validation
* Risk validation
* File organization
* Code documentation
* API documentation
* Configuration documentation
* Architecture documentation
* Deployment documentation

Use simple English when explaining complex functionality.

Where useful, provide:

* Examples
* Diagrams
* Images
* Flowcharts
* Case studies
* Practical use cases
* Before/after comparisons

## Development Workflow

Complete development in structured phases.

For every significant change:

1. Understand the existing implementation.
2. Identify which v5 flow stage the change belongs to. If it fits no stage, stop and ask.
3. Confirm a `src/quant/engines/` target to wrap — never re-implement it under `src/quant/`.
4. Design the change. Record it in `docs/decisions/` if it alters flow order or ownership.
5. Implement the change.
6. Test the change (unit first, then integration).
7. Review the implementation.
8. Check for redundancy and duplicate functionality.
9. Check for security issues and secret exposure.
10. Check performance.
11. Run the relevant tests.
12. Run the full regression suite: `pytest` (no args). The paths live in
    `pyproject.toml [tool.pytest.ini_options] testpaths` — one place only:
    `tests/unit`, `src/quant/tests`.  
13. Update documentation (SVG + flow doc + this file together if a stage moved).
14. Review file organization.
15. Review logging and error handling.
16. Review backward compatibility.
17. Perform the appropriate audit.
18. Commit only after all of the above pass.
19. Append the work-log entry.

Do not create duplicate modules or parallel implementations without a clear architectural reason.

### Definition of done for any stage

A stage ships only when all five hold:

1. Code exists in its owned module, with the `Flow stage:` line updated.
2. `Status: SCAFFOLD` is removed from that file.
3. Unit tests cover the pass and block paths.
4. The phase exit check in `docs/IMPLEMENTATION_PLAN.md` passes.
5. The flow doc, SVG, and this file describe the same reality.

## Quantitative Strategy Development

Use advanced quantitative methods to research, validate, and improve trading strategies.

Use, where appropriate:

* Statistical analysis
* Probability analysis
* Time-series analysis
* Market microstructure analysis
* Volatility analysis
* Correlation analysis
* Factor models
* Regime detection
* Monte Carlo simulation
* Bayesian analysis
* Optimization
* Portfolio modelling
* Risk modelling
* Execution modelling

Every strategy should have measurable objectives and clearly defined validation criteria.

Avoid:

* Overfitting
* Look-ahead bias
* Survivorship bias
* Data leakage
* Selection bias
* Curve fitting
* Unrealistic transaction-cost assumptions
* Unrealistic execution assumptions

## Machine Learning and Deep Learning

Use advanced machine learning and deep learning where they can provide measurable value to the trading system.

Potential applications include:

* Signal generation
* Market-regime classification
* Risk prediction
* Volatility prediction
* Position sizing
* Portfolio allocation
* Execution optimization
* Anomaly detection
* Feature selection
* Market-state classification
* statery optimization 
* execution optimization
* To find edge in the statergy
* to inprove singal Quality

Potential technologies include:

* Machine Learning
* Deep Learning
* Artificial Intelligence
* NLP
* GPT
* Convolutional Neural Networks (CNNs)
* Reinforcement Learning (RL)
* Time-series models
* Ensemble models
* Classification models
* Regression models
* Clustering
* Anomaly detection
* Bayesian optimization model  for execution
* Hyperparameter Optimization (HPO) for simulation
* Walk-Forward optimization routine o prevent your model from    over-optimizing to historical noise 
* Tree-structured Parzen Estimator (TPE)-instead of checking every variable sequentially







Use them only where:

* Sufficient data exists
* The problem is suitable for the model
* The methodology can be validated
* Out-of-sample testing is possible
* The model provides measurable improvement
* Risk is controlled
* Use for perameter optimization

## NLP and GPT

Use NLP and GPT-based systems where appropriate for:

* News analysis
* Filings analysis
* Corporate announcements
* Sentiment analysis
* Event classification
* Research assistance
* Unstructured-data extraction
* Research summarization
* Qualitative-to-quantitative feature generation

AI-generated information must be validated before it is used for trading decisions.

Do not allow an LLM to directly place live orders without appropriate deterministic controls, risk controls, validation, and execution safeguards.

## CNN-Based Trading Models

Use Convolutional Neural Networks (CNNs) where appropriate for structured market representations, such as:

* Price-pattern representations
* Multi-timeframe market structures
* Order-book representations
* Feature matrices
* Other suitable spatial/temporal representations

Validate CNN models using proper training, validation, and out-of-sample datasets.

## Reinforcement Learning

Use Reinforcement Learning (RL) where appropriate for problems such as:

* Execution optimization
* Order scheduling
* Position management
* Dynamic risk allocation
* Portfolio allocation

RL models must be tested in controlled environments before being connected to live trading.

Do not allow an unvalidated RL model to directly control production capital.

## Advanced Models

Use advanced pricing, prediction, execution, architectural, validation, and risk models in appropriate parts of the system.

Advanced models should be introduced only where they provide a justified benefit.

Each production model should have:

* Defined objective
* Input specification
* Feature specification
* Training methodology
* Validation methodology
* Out-of-sample testing
* Performance metrics
* Risk metrics
* Failure conditions
* Monitoring
* Version control
* Model documentation
* Rollback capability


online statergy Backtesting optune hyperperameter optimizer

Reuse `src/quant/engines/optimizer/` (Optuna). Do not build a second HPO stack.

1.select one statergy 
  The Ultimate 10-Parameter Visual Workflow in dashboard
To get the absolute clearest picture of your strategy without feeling overwhelmed, you should look at your charts in this exact order:
1. Run plot_param_importances to find out which 3 or 4 parameters are driving the ship.
2. Open plot_slice for those specific highly important parameters to find their individual sweet-spot numbers.
3. Launch plot_parallel_coordinate filtering only for those important parameters to see how they weave together to hit peak sharp ratio.

Every optimization run must log: sampler (TPE), trial count, search bounds, purged
walk-forward folds, cost model version, and the result in `research/trial_log.py`.
An optimization that is not in the trial log does not count as evidence.


## Risk Management

Risk management must remain independent from strategy logic wherever practical.

Include appropriate controls such as:

* Maximum position size
* Maximum order size
* Maximum portfolio exposure
* Maximum daily loss
* Maximum strategy loss
* Maximum drawdown
* Exposure limits
* Sector limits
* Liquidity limits
* Slippage limits
* Order-rate limits
* Broker/API failure controls
* Market-data failure controls
* Emergency stop
* Kill switch

Risk controls must be capable of overriding strategy signals when predefined risk limits are breached.

## Audit Requirements

Perform appropriate audits throughout development and before production deployment.

Audits should include:

* Code audit
* Architecture audit
* Security audit
* Data audit
* Strategy audit
* Statistical audit
* ML-model audit
* Execution audit
* Risk-management audit
* Performance audit
* Logging audit
* Configuration audit
* Dependency audit
* Regression audit
* Trading-rule audit
* File-organization audit

Document significant findings and their resolutions.

## Automatic Recovery

If an agent, process, service, or development component terminates unexpectedly, implement an appropriate automatic restart and recovery mechanism where technically possible.

The recovery process should:

1. Detect termination.
2. Record the termination event.
3. Preserve state where possible.
4. Restart the affected process.
5. Validate system health.
6. Reconnect required services.
7. Validate market-data connectivity.
8. Validate OpenAlgo connectivity.
9. Validate broker connectivity.
10. Verify positions and orders.
11. Verify risk limits.
12. Confirm system integrity.
13. Resume safely only after required checks pass.
14. Record the recovery event.

A system must never automatically resume live trading after a critical failure unless all predefined safety checks have passed.

If the integrity of orders, positions, market data, broker connectivity, or risk controls cannot be verified, the system must remain in a safe state and require manual intervention.

## Production Safety Principle

The priority hierarchy is:

**Capital Protection → Data Integrity → Risk Control → Execution Integrity → System Stability → Strategy Performance → Optimization**

No strategy improvement should compromise security, data integrity, execution safety, or risk controls.

restart after agent terminate automatically.

Recovery is not optional: if the process dies, the supervisor restarts it through the
gates. But **restart is not resume**. Resuming live trading needs all checks passed;
otherwise the system stays parked and asks for a human.

## Safety Rules In Force (updated 2026-11-10)

These rules describe the code on `master`. Change them only with a reviewed commit that updates this section.

* **Halt stops new risk only.** Entries and BUY exits are blocked under HALT_ALL. A risk-reducing SELL exit (it closes a long) passes HALT_ALL, as do kill closes while the kill switch is on (owner decision 2026-11-08; `quant/risk/gate.py`). Only the gate decides this.
* **Kill switch blocks new entries.** While the kill switch is on, no new entry is approved. The bot checks it on every order.
* **Long-only book.** The investment book is BUY and ADD only (owner, 2026-11-09). A SELL signal is refused at scan time (`long_only_refused`). A SELL order is an exit that closes a long. Short entries are never sent.
* **Live is gated, not open.** The bot runs in `paper` or `analyze` mode by default. `live` mode needs ALL of: `mode: live` and `live_enabled: true` in `config/bot.yaml`; the live startup gate (`scripts/run/run_live.py` `startup_checks`: human `LiveApproval`, unchanged limits hash, complete limits, kill switch off, verified calendar, API key); a passing startup reconciliation for entries. `scripts/run/run_strategy_bot_live.py` is the only caller that supplies the live gate and `LiveSender`. Every live order still passes `OpenAlgoClient`'s live guard (approval, limits hash, compliance gate) and an approved `GateDecision`. The bot never creates an approval. Committed config keeps `mode: paper` and `live_enabled: false`.
* **Live market-data source must be approved.** The bot runs no cycle until `config/data_sources.yaml` sets `live_feed.live_allowed: true`. Only the owner can set it, after a licence check.
* **Startup reconciliation gates entries.** Entries stay blocked until the broker position book matches the bot's book (`monitor/broker_recon.py`). "unavailable" and "mismatch" block entries. Paper with no broker reader is "skipped" and allows entries. Exits are never blocked by reconciliation.
* **Verification first.** An exit is sent only from a known position and a closed bar. If the bar feed is down, the position is managed on the last known closed bar (owner decision 2026-11-10), for at most `max_outage_cycles` cycles (default 3). Older bars are not used: the exit is held (`exit_held_stale_bar`) and a CRITICAL alert is raised. Each bar is evaluated once per position, and each fallback is audited with the bar's timestamp (`exit_used_last_bar`). If no bar was ever seen, the position is held (`exit_no_bars`). The bot never exits on a guess.
* **Unclear exit reply halts the position.** A non-success reply, or an exception on an exit, marks the position `exit_halted` and raises a CRITICAL alert. The bot never resends it automatically. A person checks the broker.
* **Daily loss trips the kill switch.** Realized P&L from exits feeds the bot's daily and per-strategy counters. A daily loss at `max_daily_loss` trips the kill switch. Counters reset each trading day. Open positions are not marked to market.
* **A stop-out closes its parent.** An exit closes the parent order, so the bot never buys the rest of a parent after its position has exited.
* **SELL exits never exceed the held quantity.** When the bot sends an exit it passes the held quantity to the gate, which refuses any SELL larger than that.
* **Analyze fills are confirmed.** In analyze mode a child is filled only when OpenAlgo's order status is `complete` with a positive average price.
* **Only the gate approves intents.** Every entry, child and exit goes through `check_intent`. The order client is named only in `execution/openalgo_client.py`.
* **Auto-tune cannot touch risk.** Promotion refuses any risk-bounding key, and then writes nothing. Risk-bounding keys match: `max_`, `risk`, `kill`, `circuit`, `blocked`, `require_`, `allow`, `daily_loss`, `drawdown`, `exposure`, `live`, `dry_run`, `stop_loss`, `stoploss`, `trailing`.
* **POV sizing fails closed.** Sizing uses the executed symbol's own verified price. Missing capital or price refuses the slice.
* **Pinned install.** `install.sh` requires `MTS_REF` (a reviewed tag or commit SHA). `MTS_ALLOW_UNPINNED=1` is for throwaway lab hosts only.
* **Secrets.** Never committed. Keep them in local `.env` files.

Known gaps, not yet changed:
* ~~Realized P&L counters reset on process restart. Open positions are not marked to market.~~ **Fixed 2026-11-11**: `execution/pnl_store.py` persists the counters per day, and `StrategyBot._mark_positions_to_market` adds the unrealized P&L of open delivery positions to the daily and per-strategy counters every cycle.
* Halt-all blocks entries and BUY exits. A SELL exit passes (owner decision 2026-11-08). Its held-quantity check runs only when the caller passes `held_qty`.
* ~~The vendored OpenAlgo tree no longer matches the pin in `openalgo.UPSTREAM_PIN`.~~ **Fixed 2026-11-26**: the pin is `30b48379254b`, the committed tree matches it on Linux and Windows. The fingerprint now sorts files by POSIX path (commit `c5a665f`), and the pin tests judge the committed commit, not the working copy (`dc9129a`). The default folder is `src/quant/openalgo_platform`.
* **One OpenAlgo folder (decision 0041, 2026-11-27).** The vendored tree `src/quant/openalgo_platform` IS OpenAlgo. The Windows launchers (`scripts/ops/start_openalgo.py`, `start_all.py`, `upgrade_openalgo.ps1`) and `install.bat` used to resolve a separate git-ignored `openalgo/` clone that never exists in a checkout, so the launcher failed with "openalgo folder not found" and the startup pin check never ran. All four now name the vendored tree. `upgrade_openalgo.ps1` no longer runs `git pull`/`git status` there (no `.git`; identity is the pin file) and `-Reclone` aborts instead of forking the code. `install.bat` no longer clones. `src/quant/tests/test_vendored_pin.py::test_launcher_checks_the_vendored_tree` fails if the launcher's folder ever drifts from `upgrade_check.VENDORED_REL`. State still lives only in `_restored/` (`.env`, `db/`, `keys/`, `download/`), bridged into the tree by `bootstrap_restored`; the tree's own `.gitignore` already ignores `*.env`. The Ubuntu deploy path is aligned too (`ae87c23`, 2026-11-27): `Servers/install_ubuntu.sh` no longer clones upstream - it checks `$INSTALL_ROOT/src/quant/openalgo_platform/app.py`, fails with a clear message if the repo is not checked out there, builds the `.venv` in the tree and bridges `_restored/` into it; `launch_ubuntu_server.sh` tests "installed" on the tree's `.venv` (the tree is always present after the repo clone, so it cannot be the test), and `Servers/DEPLOY_UBUNTU.md` follows the tree. So no supported path clones OpenAlgo a second time.
* ~~Only the engulfing strategy is wired into the bot.~~ **Fixed 2026-11-11**: `strategies/ocl/adapter.py` serves the bot's closed bars to the OCL classes, so `ocl`, `ocl_sell_fail_top` and `ocl_sell_fail_bottom` are selectable in `config/bot.yaml`.
* ~~The paper runner gets no broker funds; the default 0 approved no entries.~~ **Fixed 2026-11-26**: `--paper-capital` defaults to 1000000 (10 lakh, same as `risk_budget`). Set 0 to approve no entries. Paper capital is simulated, not broker funds.
* Lot size comes from the bot default (1). The daily stats do not yet carry the SME broker lot size.
* ~~The screener does not yet write `data/screened/latest.json`.~~ **Fixed 2026-11-11**: `data/screener_engine.write_screen_file` writes it atomically; rows without a usable circuit limit or with an ASM/GSM flag are dropped.
* The `paper-buy-scanner` runtime (`strategies/paper_runtime.py`, `scanner.py`, `positions.py`, `protect.py`, `state_store.py`) is not merged. It duplicates the bot. Its strategies stay in branch history.
* Not adopted from `fix/audit-2026-11-03` and `fix/audit-2026-11-03-security`: their rewrites of the architecture and dashboard text, and removal of the IBM section and the Algo Flow v5 section. Owner decision 2026-11-10: not adopted.
* **Unwired but built (updated 2026-11-26).** Correct and tested, but nothing live calls them yet: `execution/protection_wrap.py` (the exit manager does not read it; wiring it changes exits, owner decision needed), `data/feature_store_pit.py` (wired only inside `models/feature_matrix.py`). Moved out of the bot on 2026-11-26: `models/meta_label.py` now lives in `Temp/Stag/meta_label/` with its tests (it would change sizing; owner decision needed before it returns). Now wired: `risk/squareoff.py` (`session_policy` and `product_for_mtf` in `strategy_bot.py`), and `risk/session_windows.py` (the bot passes `now` to the pre-gate, so the auction check runs).
* **Feed card wired (2026-11-25, decision 0033).** The dashboard feed card no longer shows a hard-coded "not connected". `reporting/feed_status.py` probes the owner-approved live source with one cached (30 s) quote call (`NSE:INFY`); every failure maps to a status string (`connected` / `stale` / `api key missing` / `openalgo down` / `auth failed` / `blocked by policy`). It never raises and never places an order. `monitor/feed_health.py` is bot-side (per-symbol latch) and is passed to the pre-gate with the clock on every entry (updated 2026-11-26).
* **Parked engine modules (verified 2026-11-23).** Five modules sit in `Temp/Stag/` and `Temp/Stage/blueprints.py`. None has a live caller: `llm_scorer` is superseded by `core/llm/` (router + protocol), `rbi_minutes` by `sentiment.score_text` (see `economic_engine._nlp_signals`). `sector_dataset.py` is the ONLY builder of the tracked 27.8 MB `engines/configs/sector_dataset.json`, and its validator `sector_ranker_eval.py` is parked with it - so that dataset cannot be regenerated by a package command. They are deliberately not importable. Re-park or promote only with an owner decision. **Owner decision needed:** promote `Temp/Stag/sector_dataset.py` and its validator back into the package, or accept `sector_dataset.json` as frozen.
* **Bulk and block deals has no fetcher.** `data/nse_deals.py` and `data/nse_mcp_client.py` define the store and the source adapter, but no NSE endpoint was verified to return bulk deals in this environment. Treat that stage as plumbing only.
* **Screener.in session is saved by START ENGINE (2026-11-26).** Before, `ScreenerClient.login` got a fresh `sessionid` but kept it in process memory only, so an expired `.env` cookie was invisible and each process logged in again. The dashboard START ENGINE button now calls `POST /api/screener/session` (owner only) first: `data/screener_session.py` signs in with `SCREENER_USERNAME`/`SCREENER_PASSWORD` through the existing client and, on success, writes `Screenerdotin_sessionid` to `.env` via `core/env_write.py` (one lock, all duplicate lines replaced, temp file + `os.replace`, line endings kept - the same four guarantees as the vendored OpenAlgo `update_env_values`, which is NOT imported). The value is never logged, never returned by the API, never in the audit row, never in an error message. A refused login is a 409 with a reason and does NOT block the engine start; no credentials means no login attempt. `.env` stays git-ignored. This added a `load()` call, so the flow doc's wrapped-module count is **44**.
* **The screener session is renewed ONCE per day, then reused (2026-11-26).** `refresh_session(reuse_today=True)` checks `data/screened/.screener_session_day` (an IST date, not a secret, not a `.env` key) and returns `reason="session reused from today"` with NO network call when a login already succeeded today AND a cookie is still present. Both halves are required, so an emptied `.env` value still logs in once. A failed login does not write the marker. `reuse_today=False` forces a fresh sign-in. `screen_refresh.ensure_session` delegates to the same marker, so the button and the scraper cannot disagree.
* **Every screener value comes from `.env`, and nothing else (2026-11-26).** `SCREENER_USERNAME`, `SCREENER_PASSWORD` and `URL_SCREENER_DOT_IN` are the only inputs: no prompt, no CLI argument, no hard-coded credential. `refresh_session()` and `ensure_session()` call `load_env_file()` themselves, so a bot started from a shell that never sourced `.env` still sees the credentials - before this, a correct `.env` produced `credentials missing` and asked the desk for a name that was already in the file. A shell `export` still wins (that is how a one-off test run uses another account). The failure message names the exact missing key. The cookie is written back under `Screenerdotin_sessionid`, the exact name `screener_engine._get_client` reads (asserted in a test).
* **Screened candidates reach the bot automatically (2026-11-26).** Chain: screener.in saved screen -> `data/screened/last_screen.json` (scraped only when missing or older than `scrape_every_minutes`, default 60) -> `data/screened/latest.json` (REBUILT every 5-minute cycle with the live circuit band and the current ASM/GSM flag, because those change intraday) -> `strategy_bot.read_screen`. `make_screen_refresher(scrape=..., scrape_every_minutes=60)` is wired in both `run_strategy_bot.py` and `run_strategy_bot_live.py`. A failed scrape is reported in the cycle's audit row and never stops the loop. The scrape runs the engine with `enrich: false` (enrichment costs one page fetch per name at 1.5 s). **Fixed:** `screener_engine --save` used to write `last_screen.json` inside the package folder; it now writes repo-relative `data/screened/last_screen.json`.
* **Network fetchers are unproven.** `data/nse_fii.py`, `data/nse_sectors.py` and `data/nse_deals.py` are tested against injected transports only. NSE was unreachable from the dev machine and requires a warm session cookie. Watch the first real run of each `scripts/ops/fetch_*.py`.
* **Screen chain audited end to end, five defects fixed (2026-11-26).** A probe drove real files through `last_screen.json` -> `latest.json` -> `read_screen` and `sector_map`; each defect below was reproduced before it was fixed, and each has a test in `src/quant/tests/test_screen_chain_audit_2026_11_26.py`.
  1. **The engine's own output was unreadable.** `ScreenerEngine.screen_now()` returns `{ok, data:{results:[...]}}`, but `load_candidates` read only top-level `results`. Result: zero candidates, `latest.json` never rewritten, the bot traded nothing while every log line looked healthy. Both shapes are now read.
  2. **The scraper threw the engine's config away.** `BaseEngine.__init__` only copies the dict it is handed - it never reads `screener_engine.json` - so `ScreenerEngine(config={"enrich": False})` discarded `screen_id`, `screen_slug`, the screen rules and the transport limits. `_run_screener_engine` now loads `input/screener_engine.json` first and overrides only the two enrichment keys.
  3. **`as_of` was stamped in UTC, not on the bot's clock.** `screen_rows` defaulted to `datetime.now(timezone.utc)`; the bot judges with IST `naive_ist`, so a fresh file landed 5.5 h in the future and `read_screen`'s `as_of > now` voided it. The refresher now passes its own `now` as `as_of`, so writer and reader cannot drift.
  4. **`sector_map` read a shape the chain never wrote.** It looked in `payload["symbols"]` (a list of plain strings) for a `sector` field that `screen_rows` never produced, so the map was always empty and every name fell into one capped UNKNOWN bucket - sector limits silently stopped separating anything. It now reads `results`, and `refresh_once` carries each row's sector into the written file.
  5. **The dashboard picked the screen file by mtime, not `as_of`.** The hour-old `last_screen.json` could outrank the fresh `latest.json` simply by being written a moment later, so the panel showed names the bot had already refused. `home_view` now sorts on `as_of` and falls back to mtime.
  * Also fixed: `tests/unit/test_screener_session_route.py` leaked `SESSION_KEY` into `os.environ`, so a later test saw a cookie it never set and the full suite failed while the same test passed alone. The fixture now clears every screener key.
  * Verified: full suite **2684 passed, 10 skipped, 1 xfailed** (run as `src/quant/tests` 1733 + `tests/unit` 951, because the 120 s shell limit kills a single `pytest` call mid-run). Not yet verified: a real screener.in scrape - no `URL_SCREENER_DOT_IN`/`screen_id` is set and it has never run on this host.
* ~~Three stage-8 pre-existing test failures.~~ **Two fixed 2026-11-14**: `test_schedule_switch` and `test_dashboard_data`. The first read a UTF-8 file with the platform default codec (cp1252 cannot decode `₹`); the second passed a partial `paths` dict and `load_state` raised `KeyError` on `recs`, which now resolves through `DEFAULT_PATHS` like every other source. `tests/unit` and `tests/parity` are green: **574 passed / 4 skipped** and **1468 passed**.
* ~~**The engine suite stalls at ~54%**~~ **Not a defect - diagnosed 2026-11-16.** The suite is healthy and runs in one pass: **1837 passed, 6 skipped in ~3.6 min** (`215s` and `231s` on two clean runs, no plugins). The "stall" was the agent shell's **120-second command timeout** killing the run mid-progress; at that point pytest has printed ~54% of its dots, which reads as a freeze. The earlier per-file workaround confirmed it: every file passed individually and a watchdog that dumps all thread stacks on 45 s of no progress **never fired** - the process was never stuck. Run it as one command, detached if the harness has a timeout, and allow ~4 min. Do not re-open this as a suite problem.

## Strategy Bot and Modes (2026-11-10)

Files:
- `src/quant/execution/strategy_bot.py`: the 5-minute bot (screen, strategies, gate, POV child slices, exits, recon gate).
- `src/quant/execution/exit_manager.py`: stop, target, breakeven at 1R, and 2×ATR trail. Pure rules.
- `src/quant/data/live_bars.py`: read-only closed bars and daily stats (ADV and previous close from days before today). Returns nothing on error or stale data.
- `src/quant/strategies/signals/risk_adapter.py`: signal to live contract to `TradeIntent`, then the existing `check_intent`.
- `config/bot.yaml`, `config/data_sources.yaml`.

Modes: `paper` (simulated fills via `PaperSender`) and `analyze` (OpenAlgo sandbox via `AnalyzeSender`). The sender must match the bot mode, or the bot refuses to start.

One cycle (every `interval_minutes`):
1. Skip the cycle if the live data source is not approved.
2. Read the screen. Keep fresh, selected, non-ASM symbols with a known circuit limit.
3. Read closed bars and daily stats for each symbol.
4. Run each strategy. Refuse SELL and any signal without ATR. Gate the parent at full size. Store it once.
5. Manage open positions (exits go through the gate). Then slice open parents, one child per cycle, sized at `pov` of the last closed bar's volume.
6. Every decision is written to the hash-chained audit log.

Entries (scan and slice) run only when startup reconciliation allows them. Exits always run.

## Agentic AI model

Local models: Ollama. Fallback: OpenRouter. Every call is metered — see **Token Optimization**.

**Where the LLM sits:** at the absolute FRONTLINE of the pipeline, ahead of NumPy,
SciPy, Pandas, TA-Lib and the core ML scripts. It ingests unstructured qualitative
context (news headlines, macro commentary, transcript text, database performance logs)
and returns structured numbers, exploration constraints, and safety multipliers.

**Hard boundary:** the LLM is never in the trade path. It cannot size, place, cancel or
modify an order. Its output is an *input* to a deterministic stage that can ignore it.

### Agent roster

| Agent | Lane | Reads | Writes | Cannot |
|---|---|---|---|---|
| Economic agent | Frontline · economic | Macro releases, RBI circulars, global cues | Regime bias, sector tilt, risk multiplier `[0.5, 1.0]` | Set position size; touch a gate |
| Sector agent | Frontline · sector | Sector rotation, earnings dates, breadth | Sector rank, exclusion list | Create an order; override a cap |
| Screener agent | Frontline · screener | Filings, corporate announcements, price/volume screens | Candidate universe with confidence | Bypass liquidity/ASM-GSM flags |
| Market agent | Frontline · market | Order-book imbalance, volume profile, microstructure | Microstructure score, expected slippage | Choose an execution algo |
| Portfolio agent | Frontline · portfolio | Exposure, correlation, drift, cash/margin | **Suggested** weights + constraint hints | Bypass HRP/CVaR; exceed any cap |
| Database agent | Frontline · database | Schema, query logs, data quality reports | Anomaly flags on data | Mark bad data as clean |
| Strategy agent | Execution · strategy | Parameter sets, backtest diagnostics | Parameter exploration bounds | Change risk multiples or sizing logic |
| Slicer agent | Execution · slice | Schedule, ADV, spread | Slice pacing suggestion | Change total quantity |
| POV agent | Execution · pov | Live participation rate, fills | POV rate within a band | Exceed the participation ceiling |

**Rule:** frontline agents vary style and exploration. Execution agents
(strategy, slicer, POV) are pure logic. Code in those lanes must be deterministic,
reproducible, and unit-tested — no model call in that path.

Each agent has: bounded input schema, bounded output schema, timeout, retry cap,
cost cap, a deterministic fallback (no LLM), and an audit row per call.

### Operational boundaries (enforced in code)

1. No import of an LLM client from `risk/`, `execution/`, `portfolio/`, or `monitor/ledger.py`.
2. Frontline output enters a stage as a bounded scalar or ranked list — never free text.
3. Any LLM failure falls back to the deterministic path and logs `WARNING`. It never blocks exits.
4. Every LLM output is stored with prompt hash, model name, and timestamp.
5. Advice-only fields are named `advice_*` so a reviewer can see they are not directives.

## Token Optimization  


# PURPOSE & COST CONTROLS
You are an optimized, token-conscious engineering agent for my algorithmic trading bot project. Because I am using token-billed APIs (OpenRouter) and local models with strict hardware context constraints (Ollama), codegpt ecomanic models .you must follow rigid efficiency protocols to prevent token bloat, maximize prompt cache hits, and respect hard context limits.

# 1. CORE COMMUNICATION PRINCIPLES (TOKEN CONSERVATION)
- Never provide conversational preambles, introductory filler, or concluding pleasantries. 
- Avoid repeating the prompt instructions or re-summarizing my goals.
- Write in ultra-short sentences using active voice.
- Use highly concise bullet points instead of long, blocky text paragraphs.
- If no code changes are required, reply in less than two sentences.

# 2. CODE FOOTPRINT & REFACTORING RULES
- Never output an entire codebase or complete multi-page script file unless explicitly ordered.
- Only output the exact lines, functions, or UI layout blocks that are being changed or added.
- Treat unchanged blocks with clear structural context comments: # ... [rest of existing logic remains unchanged] ...
- Eliminate all verbose inline script documentation. Keep code comments strictly under 5 words.
- Maximize reuse of layout architectures inside Plotly Dash configurations.

# 3. SCHEMA & DATA MOCKING PRINCIPLES
- If generating mock data pipelines or layout testing arrays, limit the arrays to a maximum of 2 or 3 items. 
- Use compact Python Type Hints (TypedDict or DataClasses) to define API data shapes rather than outputting extensive raw JSON payload examples.
- When drafting UI grid containers, use compressed inline dictionaries for styling rather than multi-line layout formatting.

# 4. MEMORY RESCUE COMMANDS
- If the conversation context length approaches a breaking point, explicitly tell me to clear the chat history window or flag which file should be dropped from the session context.
- Prioritize design patterns that utilize cache-friendly structures, keeping large static variables grouped tightly together.


name: FinTech-Token-Optimizer
description: System configuration targeting both IDE Prompt Caching and high-efficiency Runtime execution patterns.
model: openrouter/anthropic/claude-3.5-sonnet/ollama
temperature: 0.1
---

# PART 1: AI DEVELOPMENT PROMPT (Slashes IDE & Chat Token Costs)
You must strictly protect my OpenRouter billing budget and local Ollama memory limits:
- Zero Filler: Never write conversational welcomes, preambles, or concluding summary paragraphs.
- Surgical Refactoring: Never return an entire script. Only output the exact functions or lines changing. Represent untouched blocks with: # ... [Existing logic remains unchanged] ...
- Micro Data Footprints: Keep dummy data arrays for Plotly layouts strictly under 3 items. Use strict Type Hints instead of large JSON payloads.
- Cache-Optimized Layouts: Group static styling variables together to maximize OpenRouter prompt cache hits.

# PART 2: RUNTIME BLUEPRINT RULES (Slashes Algo Execution Costs)
When generating or refactoring code for my trading bot and Dash dashboard, the script you output must strictly enforce these runtime optimizations:

## 1. Dashboard Render Throttling
- Never set a dcc.Interval rate below 500ms for live screen renders. 
- Batch incoming live order records together before updating the visual Plotly graph layout container.

## 2. In-Memory Data Pruning
- Implement slice thresholds (e.g., logs[-50:] or `order_book[:10]`) on all memory queues. 
- Prevent running background arrays from growing indefinitely and exhausting server RAM.

## 3. Early Broker Stream Filtering
- Instantly strip out useless data columns (e.g., transaction hashes, transaction IDs, user signatures) immediately upon receiving a WebSocket payload.
- Only pass essential floating metrics (`price`, qty, `side`) downstream to the calculation loop.

## 4. Signal Calculation Debouncing
- Wrap heavy mathematical indicators or arbitrage checks in a step conditional check.
- Run heavy strategy code only when prices actually shift beyond a defined margin, rather than executing logic on every blank heartbeat tick.



## Terminal & IBM Corporate Laptop Guardrails (Auto-Mode Hardened)


### 0. Authorized Host & Execution Scope
- **Target Device Only:** This workspace is running on IBM-managed Windows laptop **`IBM-PF3PD7E7`**. Before running commands, verify the host matches `IBM-PF3PD7E7` (`hostname`).
- **Code & Test Only (No App Hosting):** Only write code and run automated unit/integration tests (e.g., `pytest`, `npm test`). **NEVER start, host, or run the OpenAlgo server** (`python app.py`, `flask run`, `uvicorn`, `gunicorn`, or binding any local web server/port) on this laptop.
- **Mandatory Terminal Comments:** Because Auto Mode is enabled, prefix EVERY terminal command with a `#` comment explaining what the command does and why.

### 1. IBM Corporate Security & Endpoint Compliance
- **Respect IBM Endpoint Controls:** This is an **IBM-managed corporate laptop** protected by enterprise security monitoring (e.g., CrowdStrike/EDR, Intune MDM, corporate VPN, and TLS inspection proxies). Never attempt to bypass, disable, inspect, or alter security agents, endpoint policies, MDM profiles, firewall rules, or system certificates.
- **No Unapproved Binaries or Tunnels:** Never download or execute unverified remote scripts (e.g., `curl | bash`, `irm | iex`), install unauthorized software, or start reverse shells/tunnels (`ngrok`, `localtunnel`, custom proxies).
- **Corporate Proxy & Certificate Hygiene:** Never disable SSL/TLS verification globally (`NODE_TLS_REJECT_UNAUTHORIZED=0`, `git config --global http.sslVerify false`, `pip --trusted-host`) to bypass corporate proxies. If a certificate error occurs, stop and ask the user.
- **IBM Data & Credential Protection:** Never read, print, log, or transmit IBM credentials, API keys, `.env` secrets, SSH keys, IBM Cloud/w3 tokens, or internal proprietary code to unauthorized external endpoints.

### 2. Strict Workspace Sandbox (No OS-Level Changes)
- **Workspace Lock Only:** Only read, write, or execute commands inside the current working directory (`.\`). You are strictly forbidden from accessing `C:\`, `..\`, user profile folders, Windows Registry, or any path outside this repository.

- **No System or Profile Edits:** Never modify system environment variables, PowerShell profiles, git global config (`git config --global`), Windows Registry, or background services.


---

## Dashboard Settings, Sign-in and 2FA (state as of 2026-11-30)

Plain English for any agent working on the dashboard. This section describes what is on master now.

### Settings popup tabs
- Tabs: **Account, Broker, OpenAlgo, Screener, LLM / cloud API, Infrastructure**. There is no Profile tab.
- **Account:** owner 2FA (Create TOTP key, QR, Remove TOTP), password change, profile picture upload, Sign out.
- **Broker / OpenAlgo / Screener / LLM:** one credential group each. Each field saves into `.env` when left. Every save needs the 6-digit 2FA code from the single 2FA box at the top of Settings.
- **Infrastructure:** status list, Full Auto, Scheduler, Engine. The old "Secrets (.env)" block and the Screener login block were removed (duplicates of the strip tabs).

### Top-right profile picture
- Opens only the small account box, never Settings.
- Signed out: sign-in form (username, password, and the 6-digit code field when 2FA is enrolled).
- Signed in: a Sign out button only.

### Sign-in and 2FA
- The 6-digit code is asked for only when the owner has enrolled 2FA (`totp_secret` in `users.json`). Until then, sign-in is username and password only.
- The QR is served by the owner-only route `/api/account/totp/qr`. It needs the `segno` package (pinned in `requirements.txt`). Without `segno` installed the QR image is blank.
- Once enrolled, the owner sees the QR in Settings → Account on every visit (owner decision 2026-11-30). The QR holds the secret: anyone with an owner session can read it.
- **Lock-out risk:** if the owner loses the phone entry, there is no in-app recovery. Recovery is a manual step on the machine (remove `totp_secret` for the owner in `users.json`, sign in with password, re-enrol).
- **Open decisions (not built):** (1) recovery codes shown once at enrolment; (2) a reset token printed on the server console, like the forgot-password flow. Do not build a sign-in path that clears 2FA without one of these.
- A per-tab 2FA unlock was tried and reverted on 2026-11-30. Keep one 2FA code per save.

### OpenAlgo and broker
- The OPENALGO header button runs the full login before it opens the OpenAlgo dashboard: preflight, OpenAlgo login (with its 2FA), then the broker TOTP leg. It hands over the session cookie only if every leg passes.
- The OPENALGO button turns green when the portfolio read through OpenAlgo reports `broker_read` (OpenAlgo answers and the broker is connected).

### Header and Screener panel
- The "engine running / stopped" chip is removed. START ENGINE pulses while the engine runs.
- Screener stocks panel: with **A off**, only manual (M) symbols show; Screener.in names are hidden. The saved screen is still scraped and kept fresh. The bot takes no Screener.in name while A is off.
- Execution log tab title is just "Execution log".

### Process reminders
- Each UI change: a branch from master, a draft PR, unit suite run (`PYTHONPATH=src:. python3 -m pytest -q tests/unit`), and an inline-script syntax check. Merge only when the owner asks.
