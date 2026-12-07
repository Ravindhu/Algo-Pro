r"""
start_all.py - ONE launcher for the whole local stack.

Starts, in order, and verifies each one before moving on:

    1. free the ports       (5000 OpenAlgo, 8050 Dash, 8765 WebSocket)
    2. [optional] updates   (pip / pin check / data)  -- OFF by default
    3. OpenAlgo             via Docker if available, else natively
    4. WebSocket proxy      whatever OpenAlgo did NOT already start
    5. Dash terminal        always native (no Docker image exists for it)

WHY IT IS WRITTEN THIS WAY
--------------------------
Ports first, always. The most common failure is not a crash - it is
"[Errno 10048] address already in use" because a previous run was never
stopped. This script asks before killing, and kills the whole PROCESS TREE
(a stale launcher holds a child, which holds the port; killing only the
parent leaves the port held).

Verify, do not assume. "The process started" is not "the service works".
Each service is polled over HTTP until it answers, with a timeout, and the
run exits non-zero if one never does. A green exit means every port answered.

UPDATES ARE OFF BY DEFAULT. `pip install -U` and a repo update can break a working desk,
and they take minutes. Pass --update to
opt in. They run BEFORE anything starts, never against a live service.

WHAT THIS SCRIPT DELIBERATELY DOES NOT DO
-----------------------------------------
* It never logs into the broker. OpenAlgo restores a session from
  _restored/; if that session is stale you log in yourself at /broker.
  Automating TOTP/credentials is not a launcher's job and is not safe.
* It never edits the OpenAlgo tree. All local state stays in _restored/
  and is bridged in by scripts/ops/start_openalgo.py.
* It never reaches the network except for the opt-in --update.

DOCKER
------
`docker info` must answer, not just `docker --version` - Docker Desktop
installs the CLI long before the daemon is up. If only the OpenAlgo
container is wanted, this still starts Dash natively afterwards, because
Dash has no image.

USAGE
-----
    python scripts\ops\start_all.py              # start everything (no updates)
    python scripts\ops\start_all.py --check      # ports + prerequisites only
    python scripts\ops\start_all.py --update     # update deps/data first
    python scripts\ops\start_all.py --no-docker  # force the native path
    python scripts\ops\start_all.py --stop       # stop everything
    python scripts\ops\start_all.py --force      # kill port holders without asking

    # or double-click install.bat (installs, updates and starts)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]          # my-trading-system/
# Vendored OpenAlgo tree (decision 0013). Was ROOT/'openalgo', a git-ignored clone that does
# not exist in a fresh checkout; fixed 2026-11-27 to match scripts/verify/upgrade_check.py.
OPENALGO_DIR = ROOT / "src" / "quant" / "openalgo_platform"
LOG_DIR = ROOT / "Temp" / "run"
PID_FILE = LOG_DIR / "start_all.pids.json"

OPENALGO_PORT = int(os.getenv("OPENALGO_PORT", "5000"))
WS_PORT = int(os.getenv("WEBSOCKET_PORT", "8765"))
DASHBOARD_PORT = 8050                                # dashboard/app.py (plan 2026-11-29 A)
DASHBOARD_APP = ROOT / "dashboard" / "app.py"
USERS_FILE = ROOT / "data" / "dashboard_users.json"

sys.path.insert(0, str(ROOT / "src"))
from quant.core import autostart  # noqa: E402

VENV_PY_CANDIDATES = [
    ROOT / ".venv" / "Scripts" / "python.exe",
    OPENALGO_DIR / ".venv" / "Scripts" / "python.exe",
    ROOT / ".venv" / "bin" / "python",                  # Linux / Codespace
    OPENALGO_DIR / ".venv" / "bin" / "python",          # Linux / Codespace
]

LINE = "-" * 62


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
def say(msg: str) -> None:
    print(msg, flush=True)


def ok(msg: str) -> None:
    print(f"  [ok]   {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"  [warn] {msg}", flush=True)


def fail(msg: str) -> None:
    print(f"  [FAIL] {msg}", flush=True)


def step(n: str, msg: str) -> None:
    print(f"\n{LINE}\n{n}. {msg}\n{LINE}", flush=True)


# --------------------------------------------------------------------------- #
# Prerequisites
# --------------------------------------------------------------------------- #
def venv_python() -> Optional[Path]:
    for candidate in VENV_PY_CANDIDATES:
        if candidate.is_file():
            return candidate
    return None


def docker_available() -> bool:
    """True only when the DAEMON answers.

    `docker --version` succeeds the moment Docker Desktop is installed, even
    with the daemon stopped. Asking `docker info` is the difference between
    "Docker is installed" and "Docker can start a container".
    """
    if shutil.which("docker") is None:
        return False
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True, text=True, timeout=15)
        return result.returncode == 0 and bool(result.stdout.strip())
    except (subprocess.SubprocessError, OSError):
        return False


# --------------------------------------------------------------------------- #
# Ports
# --------------------------------------------------------------------------- #
def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def port_owners(port: int) -> List[int]:
    """PIDs listening on ``port`` (Windows via netstat, Linux via ss, else lsof)."""
    pids: List[int] = []
    if os.name != "nt":
        # Codespace / Linux: netstat -p TCP does not exist here, so the owner was never found.
        for cmd in (["ss", "-ltnpH", f"sport = :{port}"],
                    ["lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"]):
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=15).stdout
            except (subprocess.SubprocessError, OSError):
                continue
            for pid in re.findall(r"pid=(\d+)", out) or re.findall(r"^(\d+)$", out, re.M):
                if int(pid) not in pids:
                    pids.append(int(pid))
            if pids:
                return pids
        return pids
    try:
        netstat = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
            timeout=15).stdout
        for line in netstat.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[1].endswith(f":{port}") \
                    and parts[3].upper() == "LISTENING":
                pid = int(parts[4])
                if pid and pid not in pids:
                    pids.append(pid)
    except (subprocess.SubprocessError, OSError, ValueError):
        pass
    return pids


def kill_tree(pid: int) -> bool:
    """Kill a PID and all its children.

    A stale launcher is a parent whose child actually holds the port. Killing
    only the parent leaves the child listening, which is exactly how a port
    stays "busy" after you thought you stopped everything.
    """
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, text=True, timeout=20)
        return True
    except (subprocess.SubprocessError, OSError):
        try:
            os.kill(pid, signal.SIGTERM)
            return True
        except OSError:
            return False


def docker_containers_on_port(port: int) -> List[str]:
    """Names of running Docker containers that publish ``port`` on the host.

    docker-proxy runs as root, so ``ss`` cannot name it without sudo. Asking Docker
    directly is the reliable way to see that a container (not a plain process) owns the port.
    """
    if not docker_available():
        return []
    try:
        out = subprocess.run(
            ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=30).stdout
    except (subprocess.SubprocessError, OSError):
        return []
    return [name.strip() for name in out.splitlines() if name.strip()]


def _confirm(question: str) -> bool:
    """y/N prompt. No console (stdin closed) counts as no."""
    try:
        return input(question).strip().lower() == "y"
    except EOFError:
        return False


def free_ports(force: bool, autostart_mode: bool = False) -> bool:
    """Free every port we need. Returns False if one could not be freed.

    autostart_mode (scheduled runs, plan 2026-11-29 A): never kill and never prompt, because
    there is no console. A port already answering is kept, and its service is skipped later.
    """
    ports = (OPENALGO_PORT, WS_PORT, DASHBOARD_PORT)
    busy = {p: port_owners(p) for p in ports}
    busy = {p: pids for p, pids in busy.items() if port_in_use(p) or pids}
    if not busy:
        ok("ports 5000 / 8050 / 8765 are free")
        return True
    if autostart_mode:
        for port in busy:
            say(f"  [info] port {port} already in use - kept (service skipped if it answers)")
        return True

    # Ports held by a Docker container: stop that container (start_openalgo brings it back).
    holders = {p: docker_containers_on_port(p) for p in busy}
    containers = sorted({name for names in holders.values() for name in names})
    if containers:
        warn(f"Docker container(s) hold the ports: {containers}")
        if not force and not _confirm(f"    stop container(s) {containers}? [y/N] "):
            fail("port(s) left in use by Docker - cannot start (pass --force to stop them)")
            return False
        for name in containers:
            if subprocess.call(["docker", "stop", name], timeout=180,
                               stdout=subprocess.DEVNULL) == 0:
                ok(f"stopped container {name}")
            else:
                fail(f"could not stop container {name}")
                return False
        time.sleep(1.5)
        busy = {p: port_owners(p) for p in ports}
        busy = {p: pids for p, pids in busy.items() if port_in_use(p) or pids}
        if not busy:
            ok("ports 5000 / 8050 / 8765 freed")
            return True

    for port, pids in busy.items():
        warn(f"port {port} in use by PID(s) {pids or 'unknown'}")
        if not pids:
            fail(f"port {port} is held but the owner could not be identified; "
                 f"free it manually (netstat -ano | findstr :{port})")
            return False
        if not force:
            if not _confirm(f"    kill PID {pids} on port {port}? [y/N] "):
                fail(f"port {port} left in use - cannot start")
                return False
        for pid in pids:
            kill_tree(pid)

    time.sleep(1.5)
    still = [p for p in ports if port_in_use(p)]
    if still:
        fail(f"still in use after kill: {still}")
        return False
    ok("ports 5000 / 8050 / 8765 freed")
    return True


# --------------------------------------------------------------------------- #
# Optional updates (opt-in only)
# --------------------------------------------------------------------------- #
def refresh_dotenv() -> bool:
    """OpenAlgo resolves .env relative to its own root at import time, so a
    change in _restored/.env must be bridged in BEFORE the app is imported.
    start_openalgo.py does this too; doing it here keeps --check meaningful.
    """
    src = ROOT / "_restored" / ".env"
    dst = OPENALGO_DIR / ".env"
    if not src.is_file():
        warn("_restored/.env not found - OpenAlgo will boot unconfigured")
        return False
    if dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime:
        ok("openalgo .env in the tree is current")
        return True
    shutil.copy2(src, dst)
    ok("openalgo .env in the tree refreshed from _restored/.env")
    return True


def run_updates(args: argparse.Namespace) -> bool:
    """Dependency, upstream and data refresh. Runs BEFORE anything starts."""
    py = venv_python()
    if py is None:
        fail("no project venv found (.venv/Scripts/python.exe)")
        return False

    say("  pip: upgrading project dependencies ...")
    rc = subprocess.call([str(py), "-m", "pip", "install", "-U", "-r",
                          str(ROOT / "requirements.txt"), "-q"],
                         cwd=str(ROOT))
    if rc != 0:
        warn(f"pip exited {rc} - continuing with the installed set")
    else:
        ok("dependencies up to date")

    # The OpenAlgo tree is vendored and tracked by THIS repo (decision 0013) - it has no
    # .git of its own, so a `git pull` inside it is a no-op at best and a fork at worst.
    # OpenAlgo moves only by a repo commit that re-vendors the tree and updates the pin.
    say("  openalgo: vendored tree - updated by this repo, no separate pull")
    pin = ROOT / "openalgo.UPSTREAM_PIN"
    if pin.is_file():
        ok(f"openalgo pinned at {pin.read_text(encoding='utf-8').strip()[:40]}")
    else:
        warn("openalgo.UPSTREAM_PIN missing - run scripts/verify/upgrade_check.py")

    return True


# --------------------------------------------------------------------------- #
# Service launch
# --------------------------------------------------------------------------- #
def spawn(name: str, cmd: List[str], cwd: Path) -> bool:
    """Return True when the launch was handed off, False when it could not start."""
    """Start a service that OUTLIVES this launcher and its console.

    WHAT WAS TRIED AND FAILED (2026-10-23):
      * ``Popen(creationflags=CREATE_NEW_PROCESS_GROUP)`` - killed with the
        terminal's job object.
      * ``DETACHED_PROCESS`` and ``CREATE_BREAKAWAY_FROM_JOB`` - same.
      * ``cmd /c ...`` - the host survived briefly but the child did not.

    WHAT WORKS: ``Start-Process -WindowStyle Hidden``. It hands the child to
    the shell's process manager rather than to this launcher, so the service
    keeps running after the window closes. Verified on this host.

    Output is redirected by cmd into Temp/run/<name>.log, never to a pipe: an
    undrained pipe blocks the child once its buffer fills, which is
    indistinguishable from a hang.
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{name}.log"
    quoted = " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd)

    # Write the command to a .cmd file and launch THAT. Passing a nested
    # cmd.exe command through powershell -Command requires three levels of
    # quoting, and a single mis-escaped character makes Start-Process
    # fail silently (no process, no error) - which cost several debugging
    # rounds on 2026-10-23. A script file has no escaping problem at all and
    # is also far easier to read when something goes wrong.
    script_path = LOG_DIR / f"{name}.cmd"
    script_path.write_text(
        "@echo off\r\n"
        f'cd /d "{cwd}"\r\n'
        f'{quoted} > "{log_path}" 2>&1\r\n',
        encoding="utf-8",
    )

    if os.name != "nt":
        # Codespace / Linux: no PowerShell. A new session keeps the child alive after this launcher exits.
        try:
            with open(log_path, "ab") as log_fh:
                subprocess.Popen(cmd, cwd=str(cwd), stdout=log_fh, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as exc:
            fail(f"{name} could not start: {exc}")
            return False
        ok(f"{name} started -> {log_path.relative_to(ROOT)}")
        return True

    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / \
        "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        subprocess.run(
            [str(powershell), "-NoProfile", "-WindowStyle", "Hidden",
             "-Command",
             f"Start-Process -FilePath '{script_path}' -WindowStyle Hidden"],
            check=False, timeout=30,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        ok(f"{name} started -> {log_path.relative_to(ROOT)}")
        return True
    except (subprocess.SubprocessError, OSError) as exc:
        fail(f"{name} could not start: {exc}")
        return False


def find_by_cmdline(marker: str) -> List[int]:
    """PIDs whose command line contains ``marker``.

    The ``cmd /c`` host exits at once, so its PID is useless for tracking a
    long-running service. We identify the real process by what it is running.
    """
    pids: List[int] = []
    try:
        listing = subprocess.run(
            ["wmic", "process", "where", "name='python.exe'" "",
             "get", "ProcessId,CommandLine", "/format:csv"],
            capture_output=True, text=True, timeout=20).stdout
        for line in listing.splitlines():
            if marker.lower() in line.lower():
                tail = line.rsplit(",", 1)[-1].strip()
                if tail.isdigit():
                    pids.append(int(tail))
    except (subprocess.SubprocessError, OSError):
        pass
    return pids


def http_ready(url: str, timeout: float = 120.0) -> bool:
    """True once ``url`` answers with anything below 500."""
    started = time.time()
    while time.time() - started < timeout:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                if response.status < 500:
                    return True
        except urllib.error.HTTPError as exc:
            if exc.code < 500:      # a redirect/401 still proves it is serving
                return True
        except (urllib.error.URLError, OSError, TimeoutError):
            pass
        time.sleep(2)
    return False


def wait_http(name: str, url: str, timeout: float = 120.0,
              accept_any: bool = False) -> bool:
    """Poll until the URL answers. The only proof a service actually works."""
    started = time.time()
    while time.time() - started < timeout:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                if accept_any or response.status < 500:
                    ok(f"{name} answered HTTP {response.status} "
                       f"({time.time() - started:.0f}s)")
                    return True
        except urllib.error.HTTPError as exc:
            # An auth redirect / 4xx still proves the server is listening.
            if exc.code < 500:
                ok(f"{name} answered HTTP {exc.code} "
                   f"({time.time() - started:.0f}s)")
                return True
        except (urllib.error.URLError, OSError, TimeoutError):
            pass
        time.sleep(2)
    fail(f"{name} did not answer within {timeout:.0f}s "
         f"(see Temp/run/{name}.log)")
    return False


def wait_port(name: str, port: int, timeout: float = 60.0) -> bool:
    started = time.time()
    while time.time() - started < timeout:
        if port_in_use(port):
            ok(f"{name} listening on {port} ({time.time() - started:.0f}s)")
            return True
        time.sleep(1)
    fail(f"{name} never listened on {port}")
    return False


def start_openalgo(args: argparse.Namespace) -> bool:
    py = venv_python()
    if py is None:
        fail("no project venv found")
        return False

    if args.use_docker:
        say("  mode: Docker (openalgo container)")
        if not (OPENALGO_DIR / "docker-compose.yaml").is_file():
            warn("docker-compose.yaml not in the OpenAlgo tree - using the native path")
            args.use_docker = False
    if args.use_docker:
        rc = subprocess.call(
            ["docker", "compose", "up", "-d"],
            cwd=str(OPENALGO_DIR))
        if rc != 0:
            warn("docker compose failed - falling back to the native path")
            args.use_docker = False
        else:
            ok("openalgo container requested")
            return wait_http("openalgo", f"http://127.0.0.1:{OPENALGO_PORT}/",
                             timeout=180)

    say("  mode: native (start_openalgo.py)")
    # --no-websocket: app.py starts its own proxy thread. Starting a second
    # one is what produces "address already in use" on 8765.
    # OpenAlgo's own imports (flask, ...) live in the tree venv, which start_openalgo.py also
    # prefers. The root venv lacks them, so the launcher must run under the tree venv.
    tree_py = next((p for p in (OPENALGO_DIR / ".venv" / "Scripts" / "python.exe",
                                OPENALGO_DIR / ".venv" / "bin" / "python") if p.is_file()), py)
    # No --no-websocket here: OpenAlgo starts the 8765 proxy itself. Passing the flag left 8765 empty.
    return spawn("openalgo", [str(tree_py), str(ROOT / "scripts" / "ops" /
                                          "start_openalgo.py")],
                 cwd=ROOT)


def start_websocket() -> bool:
    """OpenAlgo owns the WebSocket proxy - this must NOT start a second one.

    AUDIT (2026-10-23): OpenAlgo's app_integration.py starts
    ``WebSocketProxy(port=8765)`` at boot and REFUSES to run if that port is
    taken:

        RuntimeError: WebSocket port 8765 is already in use on 127.0.0.1.
        Cannot start WebSocket server with port switching as it would break
        SDK clients.

    So launching ``python -m websocket_proxy.server`` first does not merely
    duplicate a service - it makes OpenAlgo fail to start entirely. That was
    the real reason every earlier attempt died. This function therefore only
    waits for the port that OpenAlgo's own thread opens.
    """
    if wait_port("websocket (via OpenAlgo)", WS_PORT, timeout=60):
        return True
    warn("WebSocket proxy not listening - OpenAlgo starts it at boot; "
         "check Temp/run/openalgo.log for the boot error")
    return False


def start_engine() -> bool:
    """Start the trading engine through the ONE start path (dashboard START uses the same).

    Item C (2026-12-01): this used to spawn supervise_bot.py directly, with no PID file and no
    lock, so the dashboard could start a second chain. It now calls engine_control.start_engine,
    which takes the start lock, refuses while a chain holds a lock, and writes the PID file.

    OFF BY DEFAULT. Starting the engine is a trading decision, not a convenience: this launcher
    only guarantees the platform underneath it. Pass --engine to opt in.
    """
    from quant.core import engine_control
    ok_, message, pid = engine_control.start_engine(
        kill_active=False, mode=engine_control.bot_mode())
    (ok if ok_ else fail)(message)
    return ok_


def start_dashboard(autostart_mode: bool = False) -> bool:
    """Start the dashboard (dashboard/app.py, port 8050). Plan 2026-11-29 item A.

    Verified over HTTP like the other services. A dashboard that already answers is kept.
    """
    py = venv_python()
    if py is None:
        fail("no project venv found")
        return False
    if port_in_use(DASHBOARD_PORT):
        ok(f"dashboard already answering on {DASHBOARD_PORT} - kept")
        return True
    spawn("dashboard", autostart.dashboard_command(py, DASHBOARD_APP), cwd=ROOT)
    return wait_http("dashboard", f"http://127.0.0.1:{DASHBOARD_PORT}/", timeout=180)


def owner_check() -> None:
    """Warn (never block) when the owner account or its 2FA is missing. Plan 2026-11-29 item D."""
    st = autostart.owner_status(USERS_FILE)
    if not st["has_owner"]:
        warn("no owner account - run: python scripts\\ops\\create_dashboard_user.py --name <you> --role owner")
    elif not st["totp_enrolled"]:
        warn("owner has no 2FA yet - sign in to the dashboard and enrol the authenticator")
    else:
        ok(f"owner account ready ({', '.join(st['owners'])}), 2FA on")


# --------------------------------------------------------------------------- #
# PID bookkeeping (so --stop can find what we started)
# --------------------------------------------------------------------------- #
def save_pids(entries: Dict[str, int]) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(json.dumps(entries, indent=2), encoding="utf-8")


def load_pids() -> Dict[str, int]:
    try:
        return json.loads(PID_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def stop_openalgo_container() -> bool:
    """Stop the OpenAlgo Docker container that start_openalgo() brought up.

    `docker compose stop`, not `down`: the containers and their volumes are kept, so the
    next start is the same as a restart. Only runs when the daemon answers and the compose
    project has a running container. Returns True when a container was stopped.
    """
    if not docker_available() or not (OPENALGO_DIR / "docker-compose.yaml").is_file():
        return False
    try:
        running = subprocess.run(
            ["docker", "compose", "ps", "-q", "--status", "running"],
            cwd=str(OPENALGO_DIR), capture_output=True, text=True, timeout=60)
        if running.returncode != 0 or not running.stdout.strip():
            return False
        rc = subprocess.call(["docker", "compose", "stop"], cwd=str(OPENALGO_DIR), timeout=180)
    except (subprocess.SubprocessError, OSError):
        return False
    return rc == 0


def stop_all() -> int:
    step("STOP", "stopping the local stack")
    stopped = 0
    if stop_openalgo_container():
        ok("stopped openalgo container (docker compose stop)")
        stopped += 1
    for name, pid in load_pids().items():
        if kill_tree(pid):
            ok(f"stopped {name} (pid {pid})")
            stopped += 1
    for port in (OPENALGO_PORT, WS_PORT, DASHBOARD_PORT):
        for pid in port_owners(port):
            if kill_tree(pid):
                ok(f"stopped pid {pid} holding {port}")
                stopped += 1
    try:
        PID_FILE.unlink()
    except OSError:
        pass
    if not stopped:
        say("  nothing was running")
    return 0


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Start the whole local stack: OpenAlgo, WebSocket, Dash.")
    p.add_argument("--check", action="store_true",
                   help="Check prerequisites and ports, then exit")
    p.add_argument("--update", action="store_true",
                   help="Update dependencies / OpenAlgo / data first "
                        "(OFF by default - can break a working desk)")
    p.add_argument("--no-docker", action="store_true",
                   help="Force the native OpenAlgo path")
    p.add_argument("--force", action="store_true",
                   help="Kill port holders without asking")
    p.add_argument("--stop", action="store_true", help="Stop the whole stack")
    p.add_argument("--autostart", action="store_true",
                   help="Scheduled run: never kill or prompt; keep services already answering")
    p.add_argument("--engine", action="store_true",
                   help="Also start the trading engine under the supervisor "
                        "(never auto-resumed after a safety stop)")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    if args.stop:
        return stop_all()

    say(f"\n{LINE}\nMy Trading System - local stack\n{LINE}")
    say(f"  root     : {ROOT}")
    say(f"  python   : {venv_python() or 'NOT FOUND'}")
    args.use_docker = (not args.no_docker) and docker_available()
    say(f"  docker   : {'available' if args.use_docker else 'not available (native path)'}")
    say(f"  updates  : {'ON' if args.update else 'off'}")

    if venv_python() is None:
        fail("project venv missing - run: python -m venv .venv")
        return 1

    step("1", "Free the ports")
    if not free_ports(args.force, args.autostart) and not args.check:
        return 1

    step("2", "Configuration")
    if not args.check:
        refresh_dotenv()

    step("3", "Updates" + ("" if args.update else " (skipped - pass --update)"))
    if args.update and not run_updates(args):
        return 1
    if not args.update:
        say("  dependencies, OpenAlgo and data left untouched")

    if args.check:
        step("DONE", "check only - nothing started")
        return 0

    return start_stack(args)


def start_stack(args: argparse.Namespace) -> int:
    """Launch all three, persist PIDs, then verify over HTTP."""
    failures: List[str] = []
    pids: Dict[str, int] = {}

    step("4", "OpenAlgo")
    if args.autostart and port_in_use(OPENALGO_PORT):
        ok("OpenAlgo already answering on 5000 - kept")
    elif start_openalgo(args):
        save_pids(pids)
    else:
        failures.append("openalgo")

    step("5", "WebSocket proxy (started by OpenAlgo)")
    if not start_websocket():
        failures.append("websocket")

    step("6", "Dashboard (port 8050)")
    if not start_dashboard(args.autostart):
        failures.append("dashboard")

    step("7", "Owner account")
    owner_check()

    step("8", "Trading engine" + ("" if args.engine else " (skipped - pass --engine)"))
    if not args.engine:
        say("  the platform is up but NO engine is trading (safe default)")
    elif not start_engine():
        failures.append("engine")

    _record_port_owners(pids)

    step("9", "Verify (this takes a moment)")
    if "openalgo" not in failures:
        # OpenAlgo takes ~200s cold on this box: it bridges _restored/, runs
        # the upgrade check, loads the master contract and starts the strategy
        # module. 180s was too tight and reported a healthy server as failed.
        if not http_ready(f"http://127.0.0.1:{OPENALGO_PORT}/",
                          timeout=300):
            fail("openalgo did not answer within 300s "
                 f"(see Temp/run/openalgo.log)")
            failures.append("openalgo")
        else:
            ok("openalgo answered")
    if "websocket" not in failures:
        if not port_in_use(WS_PORT):
            failures.append("websocket")
    _record_port_owners(pids)

    if "dashboard" not in failures and not port_in_use(DASHBOARD_PORT):
        failures.append("dashboard")
    step("RESULT", "stack status")
    say(f"  OpenAlgo  : http://127.0.0.1:{OPENALGO_PORT}")
    say(f"  WebSocket : ws://127.0.0.1:{WS_PORT}")
    say(f"  Dashboard : http://127.0.0.1:{DASHBOARD_PORT}")
    say(f"  logs      : {LOG_DIR}")
    say("  stop with : python scripts\\ops\\start_all.py --stop")
    say("  services run detached - you can close this window")
    if failures:
        fail(f"not healthy: {', '.join(failures)}")
        return 1
    ok("all services answered")
    return 0


def _record_port_owners(pids: Dict[str, int]) -> None:
    """Persist the PIDs that actually own the ports.

    The ``cmd /c`` hosts exit immediately, so their PIDs are useless for
    ``--stop``. The listener on each port is the real service process.
    """
    for name, port in (("openalgo", OPENALGO_PORT),
                       ("websocket", WS_PORT),
                       ("dashboard", DASHBOARD_PORT)):
        owners = port_owners(port)
        if owners:
            pids[name] = owners[0]
    save_pids(pids)


if __name__ == "__main__":
    sys.exit(main())
