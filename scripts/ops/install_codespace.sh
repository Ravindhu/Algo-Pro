#!/usr/bin/env bash
# Linux / GitHub Codespace entry point. A thin shim: the work is in scripts/ops/launch.py
# (THE ONE LAUNCHER; plan: docs/IMPLEMENTATION_PLAN_2026-12-02_ONE_LAUNCHER.md).
#
#   bash scripts/ops/install_codespace.sh              # install + setup + start dashboard
#   bash scripts/ops/install_codespace.sh --no-start   # install + setup only
#   bash scripts/ops/install_codespace.sh --stop       # stop the dashboard
#
# Dashboard only: it never starts OpenAlgo or the trading engine. Enter keys in the dashboard
# (owner login, 2FA). It does not pull code (use launch.py without --no-update for that).

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

if [[ "${1:-}" == "--stop" ]]; then
  if [[ -x .venv/bin/python ]]; then
    exec .venv/bin/python scripts/ops/launch.py --stop
  fi
  echo "Nothing to stop: .venv is missing."
  exit 0
fi

PY="$(command -v python3 || true)"
[[ -n "$PY" ]] || { echo "[FAIL] python3 not found"; exit 1; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "[FAIL] Python 3.11+ required (found $("$PY" --version 2>&1))"; exit 1; }

if [[ ! -x .venv/bin/python ]]; then
  echo "creating .venv (first run only)"
  "$PY" -m venv .venv
fi

ARGS=(--dashboard-only --no-update)
[[ "${1:-}" == "--no-start" ]] && ARGS+=(--no-start)
exec .venv/bin/python scripts/ops/launch.py "${ARGS[@]}"
