#!/usr/bin/env python3
"""launch.py - THE ONE LAUNCHER (Windows and Linux / Codespace).

Plain English: one command does the whole install and start. Keys are not copied by hand:
enter them in the dashboard (owner login, 2FA code), and the launcher syncs them into _restored/.env.

    python scripts/ops/launch.py                    # update, install, setup, sync, start the stack
    python scripts/ops/launch.py --scheduled        # start only (scheduled jobs): no pull, no upgrade
    python scripts/ops/launch.py --dashboard-only   # Codespace / Linux: dashboard on port 8050 only
    python scripts/ops/launch.py --no-start         # install and setup only
    python scripts/ops/launch.py --no-update        # do not git pull
    python scripts/ops/launch.py --dry-run          # print the steps, change nothing
    python scripts/ops/launch.py --stop             # stop the stack and the dashboard

Rules:
* Idempotent. Re-running installs what is missing and changes nothing else.
* Never places orders and never starts the trading engine (`start_all.py --engine` is an owner decision).
* Never reads, prints or logs a secret value. Child scripts print key NAMES only.
* Does not write the owner's broker or OpenAlgo keys by hand. Those come from the dashboard or the original .env.
  On the first install only (no OpenAlgo database yet), the credential sync adds OpenAlgo's required
  keys to `_restored/.env`, with random values for the secret keys. Existing values are never changed.
* Windows keeps the safety gates in `upgrade_openalgo.ps1` (market hours, open positions).

Plan: docs/IMPLEMENTATION_PLAN_2026-12-02_ONE_LAUNCHER.md
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
IS_WIN = os.name == "nt"
DASH_PORT = 8050
RUN_DIR = ROOT / "Temp" / "run"
DASH_PID = RUN_DIR / "dashboard.pid"
DASH_LOG = RUN_DIR / "dashboard.log"
OA_TREE = ROOT / "src" / "quant" / "openalgo_platform"
REQUIREMENTS = ROOT / "requirements.txt"
EXTRA_PKGS = ["plotly>=5.18", "pandas>=2.0", "numpy>=1.26"]


@dataclass(frozen=True)
class Options:
    scheduled: bool = False
    dashboard_only: bool = False
    no_start: bool = False
    no_update: bool = False


def venv_python(base: Path) -> Path:
    """The interpreter inside a venv folder (Scripts\\python.exe on Windows, bin/python elsewhere)."""
    return base / "Scripts" / "python.exe" if IS_WIN else base / "bin" / "python"


def build_plan(o: Options) -> List[str]:
    """The ordered step names for these options. Pure: no side effects."""
    steps = ["preflight"]
    if not o.scheduled and not o.no_update:
        steps.append("update")
    steps += ["deps", "openalgo", "env", "setup", "sync", "owner"]
    if not o.no_start:
        steps.append("start")
    return steps


def start_command(o: Options) -> Optional[List[str]]:
    """The child command for the start step, or None when the dashboard is started directly.

    Never contains --engine: the engine is started only by the owner, with `start_all.py --engine`.
    """
    if o.dashboard_only:
        return None
    return ["scripts/ops/start_all.py"] + (["--autostart"] if o.scheduled else [])


class Report:
    """Prints one line per step. Counts failures so the exit code is honest."""

    def __init__(self) -> None:
        self.failures = 0
        self.warnings = 0

    def ok(self, msg: str) -> None:
        print(f"   [ok]   {msg}")

    def skip(self, msg: str) -> None:
        print(f"   [skip] {msg}")

    def warn(self, msg: str) -> None:
        self.warnings += 1
        print(f"   [warn] {msg}")

    def fail(self, msg: str) -> None:
        self.failures += 1
        print(f"   [FAIL] {msg}")


def run(cmd: List[object]) -> int:
    """Run a command in the repo root, output visible. Returns the exit code."""
    return subprocess.call([str(c) for c in cmd], cwd=str(ROOT))


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


# ---- steps ------------------------------------------------------------------------

def step_preflight(o: Options, r: Report) -> bool:
    if sys.version_info < (3, 11):
        r.fail(f"Python 3.11+ required (found {sys.version.split()[0]})")
        return False
    if not (OA_TREE / "app.py").is_file():
        r.fail("OpenAlgo tree missing (src/quant/openalgo_platform/app.py). Run: git pull")
        return False
    r.ok(f"Python {sys.version.split()[0]}; OpenAlgo tree present")
    return True


def step_update(o: Options, r: Report) -> bool:
    if not (ROOT / ".git").exists() or not shutil.which("git"):
        r.skip("not a git clone, or git not found")
        return True
    if run(["git", "pull", "--ff-only"]) != 0:
        r.warn("repo not updated (local changes or diverged). Using the current code.")
    else:
        r.ok("repo up to date")
    return True


def step_deps(o: Options, r: Report) -> bool:
    py = venv_python(ROOT / ".venv")
    if not py.is_file():
        if o.scheduled:
            r.fail("project venv missing. Run once without --scheduled.")
            return False
        if run([sys.executable, "-m", "venv", ROOT / ".venv"]) != 0:
            r.fail("could not create .venv")
            return False
        r.ok("created .venv")
    if o.scheduled:
        if run([py, "-m", "pip", "install", "-q", "-r", REQUIREMENTS]) != 0:
            r.warn("dependency check failed. Using the packages already installed.")
        else:
            r.ok("dependencies checked")
        return True
    steps = [[py, "-m", "pip", "install", "-q", "-U", "pip"],
             [py, "-m", "pip", "install", "-q", "-r", REQUIREMENTS],
             [py, "-m", "pip", "install", "-q", *EXTRA_PKGS]]
    for cmd in steps:
        if run(cmd) != 0:
            r.fail("pip install failed. Read the message above, then run again.")
            return False
    if run([py, "-c", "import openalgo, fastapi, uvicorn"]) != 0:
        r.fail("import check failed (openalgo, fastapi, uvicorn)")
        return False
    r.ok("dependencies installed")
    return True


def step_openalgo(o: Options, r: Report) -> bool:
    if IS_WIN:
        if o.scheduled:
            r.ok("scheduled run keeps the current OpenAlgo version")
            return True
        ps1 = ROOT / "scripts" / "ops" / "upgrade_openalgo.ps1"
        if run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1]) != 0:
            r.warn("OpenAlgo not upgraded: a safety gate stopped it. The current version is kept.")
        else:
            r.ok("OpenAlgo checked")
        return True
    # Linux / Codespace: OpenAlgo runs from its own venv inside the tree.
    if not (OA_TREE / "requirements.txt").is_file():
        r.fail("OpenAlgo requirements missing. Run: git pull")
        return False
    tree_py = venv_python(OA_TREE / ".venv")
    if not tree_py.is_file():
        if run([sys.executable, "-m", "venv", OA_TREE / ".venv"]) != 0:
            r.fail("could not create the OpenAlgo venv")
            return False
    if o.scheduled:
        r.ok("OpenAlgo venv present")
        return True
    for cmd in ([tree_py, "-m", "pip", "install", "-q", "-U", "pip"],
                [tree_py, "-m", "pip", "install", "-q", "-r", OA_TREE / "requirements.txt"],
                [tree_py, "-m", "pip", "install", "-q", *EXTRA_PKGS]):
        if run(cmd) != 0:
            r.fail("OpenAlgo venv install failed. Read the message above.")
            return False
    r.ok("OpenAlgo venv installed")
    return True


def step_env(o: Options, r: Report) -> bool:
    env, example = ROOT / ".env", ROOT / ".env.example"
    if env.exists():
        r.ok(".env present (values are never printed)")
        return True
    if not example.is_file():
        r.warn(".env.example missing; .env not created")
        return True
    shutil.copyfile(example, env)
    if not IS_WIN:
        os.chmod(env, 0o600)
    r.ok(".env created from .env.example. Enter the keys in the dashboard, not by hand.")
    return True


def step_setup(o: Options, r: Report) -> bool:
    if run([venv_python(ROOT / ".venv"), "scripts/ops/backup_state.py", "--setup"]) != 0:
        r.warn("state folders not set up. See the message above.")
    else:
        r.ok("state folders and templates in place")
    return True


def step_sync(o: Options, r: Report) -> bool:
    if run([venv_python(ROOT / ".venv"), "scripts/ops/sync_openalgo_credentials.py"]) != 0:
        r.warn("credential sync did not run. See the message above.")
    else:
        r.ok("credentials synced into _restored/.env (names only)")
    if not (ROOT / "_restored" / ".env").is_file():
        r.warn("_restored/.env is missing. OpenAlgo will not boot until the keys are entered "
               "in the dashboard (Infrastructure tabs) or the original .env is placed there.")
    return True


def step_owner(o: Options, r: Report) -> bool:
    check = ("import sys; sys.path.insert(0, 'src'); from quant.core import dashboard_accounts as a; "
             "print(a.has_owner(a.DEFAULT_USERS))")
    proc = subprocess.run([str(venv_python(ROOT / ".venv")), "-c", check], cwd=str(ROOT),
                          capture_output=True, text=True)
    if proc.returncode != 0 or proc.stdout.strip() not in ("True", "False"):
        r.warn("could not check the owner account")
        return True
    if proc.stdout.strip() == "True":
        r.ok("owner account exists")
    else:
        r.warn(f"no owner account yet. Next: open http://127.0.0.1:{DASH_PORT} and create the owner "
               "on the setup page, enroll 2FA, then enter the keys in the Infrastructure tabs.")
    return True


def start_dashboard(r: Report) -> bool:
    if port_open(DASH_PORT):
        r.ok(f"dashboard already answers on port {DASH_PORT}; not starting a second copy")
        return True
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    kwargs: Dict[str, object] = {}
    if IS_WIN:
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True  # survives the launcher exiting
    with open(DASH_LOG, "ab") as log:
        proc = subprocess.Popen([str(venv_python(ROOT / ".venv")), "dashboard/app.py"], cwd=str(ROOT),
                                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
    DASH_PID.write_text(str(proc.pid), encoding="utf-8")
    for _ in range(30):
        if port_open(DASH_PORT):
            r.ok(f"dashboard up on port {DASH_PORT} (pid {proc.pid}). Log: {DASH_LOG.relative_to(ROOT)}")
            return True
        time.sleep(1)
    r.fail(f"dashboard did not start. See {DASH_LOG.relative_to(ROOT)} (contents not printed).")
    return False


def step_start(o: Options, r: Report) -> bool:
    if o.dashboard_only:
        return start_dashboard(r)
    cmd = start_command(o)
    if run([venv_python(ROOT / ".venv"), *cmd]) != 0:
        r.fail("stack did not start. See the message above.")
        return False
    r.ok("stack started (trading engine NOT started)")
    return True


STEPS: Dict[str, Callable[[Options, Report], bool]] = {
    "preflight": step_preflight, "update": step_update, "deps": step_deps,
    "openalgo": step_openalgo, "env": step_env, "setup": step_setup,
    "sync": step_sync, "owner": step_owner, "start": step_start,
}


def stop_all() -> int:
    """Stop the stack (start_all.py --stop) and the dashboard this launcher started."""
    rc = run([venv_python(ROOT / ".venv"), "scripts/ops/start_all.py", "--stop"])
    if DASH_PID.is_file():
        pid = int(DASH_PID.read_text(encoding="utf-8").strip() or 0)
        try:
            if IS_WIN:
                subprocess.call(["taskkill", "/PID", str(pid), "/T", "/F"])
            else:
                os.kill(pid, signal.SIGTERM)
            print(f"   dashboard stopped (pid {pid})")
        except (OSError, ValueError):
            print("   dashboard was not running")
        DASH_PID.unlink(missing_ok=True)
    return rc


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scheduled", action="store_true", help="start only: no pull, no upgrade, no engine")
    parser.add_argument("--dashboard-only", action="store_true", help="Codespace / Linux: dashboard only")
    parser.add_argument("--no-start", action="store_true", help="install and setup only")
    parser.add_argument("--no-update", action="store_true", help="do not git pull")
    parser.add_argument("--dry-run", action="store_true", help="print the steps, change nothing")
    parser.add_argument("--stop", action="store_true", help="stop the stack and the dashboard")
    args = parser.parse_args(argv)

    if args.stop:
        return stop_all()

    o = Options(scheduled=args.scheduled, dashboard_only=args.dashboard_only,
                no_start=args.no_start, no_update=args.no_update)
    plan = build_plan(o)
    if args.dry_run:
        print("Steps: " + " -> ".join(plan))
        return 0

    print("\n  My Trading System - one launcher" + ("  (scheduled: start only)" if o.scheduled else ""))
    print("  " + "=" * 40)
    r = Report()
    for name in plan:
        print(f"\n[{name}]")
        if not STEPS[name](o, r) and name == "preflight":
            break

    print("\n  Done." if r.failures == 0 else "\n  Stopped with errors. Read the [FAIL] lines above.")
    if r.warnings:
        print(f"  {r.warnings} warning(s) above need your attention.")
    if not o.no_start:
        print(f"  Dashboard  http://127.0.0.1:{DASH_PORT}")
        if not o.dashboard_only:
            print("  OpenAlgo   http://127.0.0.1:5000")
        print("  Engine     NOT started (owner decision)")
    print("  Stop       python scripts/ops/launch.py --stop")
    return 0 if r.failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
