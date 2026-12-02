#!/usr/bin/env bash
# Install and start the FastAPI dashboard on a Linux machine or GitHub Codespace.
#
#   bash scripts/ops/install_codespace.sh              # install + setup + start dashboard
#   bash scripts/ops/install_codespace.sh --no-start   # install + setup only
#   bash scripts/ops/install_codespace.sh --stop       # stop the dashboard
#
# What it does (safe to re-run):
#   1. Creates the project .venv and installs requirements.txt (+ plotly/pandas/numpy).
#   2. Creates the OpenAlgo tree venv (src/quant/openalgo_platform/.venv) and installs its requirements.
#   3. Runs scripts/ops/backup_state.py --setup (folders and templates; never creates .env).
#   4. Starts dashboard/app.py on http://127.0.0.1:8050 (log: Temp/run/dashboard.log).
#
# It does NOT start OpenAlgo, the WebSocket proxy or the trading engine.
# It does NOT create _restored/.env, broker keys or the owner password.
# Enter broker/OpenAlgo keys in the dashboard (owner login) or copy the original
# .env into _restored/.env yourself.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

DASH_PORT=8050
RUN_DIR="$ROOT/Temp/run"
DASH_PID="$RUN_DIR/dashboard.pid"
DASH_LOG="$RUN_DIR/dashboard.log"
OA_TREE="$ROOT/src/quant/openalgo_platform"

info() { printf '\n== %s\n' "$*"; }
warn() { printf '   [warn] %s\n' "$*"; }
die()  { printf '   [FAIL] %s\n' "$*" >&2; exit 1; }

stop_dashboard() {
  if [[ -f "$DASH_PID" ]] && kill -0 "$(cat "$DASH_PID")" 2>/dev/null; then
    kill "$(cat "$DASH_PID")" && rm -f "$DASH_PID"
    echo "Dashboard stopped."
  else
    rm -f "$DASH_PID"
    echo "Dashboard was not running (from this script)."
  fi
}

if [[ "${1:-}" == "--stop" ]]; then
  stop_dashboard
  exit 0
fi

START=1
[[ "${1:-}" == "--no-start" ]] && START=0

# ---- 0. Python ----------------------------------------------------------------
info "Checking Python 3.11+"
PY="$(command -v python3 || true)"
[[ -n "$PY" ]] || die "python3 not found"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || die "Python 3.11+ required (found $("$PY" --version 2>&1))"
echo "   python3: $("$PY" --version 2>&1) at $PY"

# ---- 1. Project venv ----------------------------------------------------------
info "Project venv (.venv)"
if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  "$PY" -m venv "$ROOT/.venv"
  echo "   created .venv"
fi
VPY="$ROOT/.venv/bin/python"
"$VPY" -m pip install -q -U pip
"$VPY" -m pip install -q -r "$ROOT/requirements.txt"
"$VPY" -m pip install -q "plotly>=5.18" "pandas>=2.0" "numpy>=1.26"
"$VPY" -c "import openalgo, fastapi, uvicorn; print('   project venv ok')" \
  || die "project venv import check failed (openalgo/fastapi/uvicorn)"

# ---- 2. OpenAlgo tree venv ----------------------------------------------------
info "OpenAlgo tree venv (src/quant/openalgo_platform/.venv)"
if [[ ! -f "$OA_TREE/requirements.txt" ]]; then
  die "OpenAlgo tree missing at $OA_TREE (run: git pull)"
fi
if [[ ! -x "$OA_TREE/.venv/bin/python" ]]; then
  "$PY" -m venv "$OA_TREE/.venv"
  echo "   created OpenAlgo venv"
fi
OAPY="$OA_TREE/.venv/bin/python"
"$OAPY" -m pip install -q -U pip
"$OAPY" -m pip install -q -r "$OA_TREE/requirements.txt"
"$OAPY" -m pip install -q "plotly>=5.18" "pandas>=2.0" "numpy>=1.26"
"$OAPY" -c "import flask; print('   OpenAlgo venv ok')" || die "OpenAlgo venv import check failed"

# ---- 3. Setup (folders and templates; never creates .env) ---------------------
info "Setup (backup_state.py --setup)"
"$VPY" "$ROOT/scripts/ops/backup_state.py" --setup || die "backup_state --setup failed"
info "OpenAlgo and Broker logins (repo .env -> _restored/.env)"
"$VPY" "$ROOT/scripts/ops/sync_openalgo_credentials.py" || warn "credential sync did not run"
if [[ ! -f "$ROOT/_restored/.env" ]]; then
  warn "_restored/.env is missing. OpenAlgo will not boot until it is in place."
  warn "Enter the keys in the dashboard's env panel (owner login), or copy your original .env to _restored/.env."
fi
if [[ ! -f "$ROOT/data/dashboard_users.json" ]]; then
  warn "No dashboard owner account yet. Create one (you will be asked for a password):"
  warn "  $VPY scripts/ops/create_dashboard_user.py --name <your-name> --role owner"
fi

# ---- 4. Dashboard -------------------------------------------------------------
if [[ "$START" -eq 0 ]]; then
  info "Done (--no-start). Start the dashboard with: bash scripts/ops/install_codespace.sh"
  exit 0
fi

info "Dashboard (FastAPI, port $DASH_PORT)"
mkdir -p "$RUN_DIR"
if (exec 3<>"/dev/tcp/127.0.0.1/$DASH_PORT") 2>/dev/null; then
  echo "   port $DASH_PORT already answers; not starting a second copy."
else
  nohup "$VPY" "$ROOT/dashboard/app.py" >"$DASH_LOG" 2>&1 &
  echo $! >"$DASH_PID"
  for _ in $(seq 1 30); do
    if (exec 3<>"/dev/tcp/127.0.0.1/$DASH_PORT") 2>/dev/null; then break; fi
    sleep 1
  done
  if (exec 3<>"/dev/tcp/127.0.0.1/$DASH_PORT") 2>/dev/null; then
    echo "   dashboard is up (pid $(cat "$DASH_PID"))."
  else
    tail -n 30 "$DASH_LOG" || true
    die "dashboard did not start; see $DASH_LOG"
  fi
fi

cat <<EOF

   Open the dashboard:
     - In a Codespace: Ports tab, port $DASH_PORT, then Open in Browser.
     - Locally: http://127.0.0.1:$DASH_PORT
   Log:  $DASH_LOG
   Stop: bash scripts/ops/install_codespace.sh --stop
   The trading engine is NOT started.
EOF
