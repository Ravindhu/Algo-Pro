# Project Engineering & Agent Governance (`CLAUDE.md`)

> **To run the algo, read [docs/Agent/runalgo.md](docs/Agent/runalgo.md) first.** It has the start, stop and safety steps.

All development, refactoring, UI design, and testing in this repository must strictly follow the imported specification files below.

## Core Execution & Context Efficiency
@docs/TOKEN_OPTIMIZATION_RULES.md
@docs/ROADMAP_RULES.md

## System Architecture, Data & Backend
@docs/ARCHITECTURE_RULES.md
@docs/DATA_MODEL_RULES.md
@docs/DATABASE_RULES.md
@docs/API_RULES.md
@docs/SOURCES_RULES.md
@doc/QUANT_RULES.MD

## Observability, Verification & Terminal UI
@docs/LOG_RULES.md
@docs/TESTING_RULES.md
@docs/UI_RULES.md

## Mandatory Session Execution Protocol
1. **Plan First:** Before modifying code, inspect only the relevant files using targeted search/line ranges and verify alignment with `docs/ARCHITECTURE_RULES.md` and `docs/ROADMAP_RULES.md`.
2. **Apply Minimal Diffs:** Edit existing files surgically without rewriting unrelated sections.
3. **Verify Before Finishing:** Run affected tests (`docs/TESTING_RULES.md`) and ensure zero secret leaks (`docs/LOG_RULES.md`) before reporting completion.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- When graphify-out/graph.json exists, run `graphify query "<question>"` before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. Read raw files only for lines the graph or an earlier read already located. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- Never read graphify-out/graph.json directly into context. It is about 60 MB. Query it only through graphify tools (`query`, `path`, `explain`, `section`, `god-nodes`, `affected`).
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.
