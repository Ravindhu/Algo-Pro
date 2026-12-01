"""single_instance.py - only ONE trading chain at a time, enforced by the operating system.

WHY
---
A PID file can be stale, reused or missing. Two supervisor chains (or a bot left running
after its supervisor died) can then both send orders. An OS lock on a file is different:
the lock is held by the process that opened it, and the OS releases it when that process
exits, even if it was killed. So the lock is the truth about "is something trading?".

TWO LOCKS
---------
* ``supervisor.lock`` - held by the one supervisor (scripts/ops/supervise_bot.py).
* ``bot.lock``        - held by the one trading process (paper or live bot runner).

HOW
---
Linux/macOS: ``fcntl.flock`` (non-blocking, exclusive). Windows: ``msvcrt.locking``.
The lock file folder is ``data/run`` in the repo, or ``$QUANT_RUN_DIR`` when set (tests, ops).
Lock files are never deleted, so no process can race on deletion.

Status: PHASE 1 IMPLEMENTED (items A-F, 2026-12-01: OS locks, entry refusals, one start path,
stop waits for locks, order-client guard).

Exit code 6 (EXIT_ALREADY_RUNNING) means "another chain already holds the lock".
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Dict, Optional

ROOT = Path(__file__).resolve().parents[3]

SUPERVISOR_LOCK = "supervisor.lock"
BOT_LOCK = "bot.lock"
EXIT_ALREADY_RUNNING = 6

#: Locks this process holds, kept open for the life of the process.
_held: Dict[str, object] = {}


def run_dir() -> Path:
    """The folder for lock and PID files: ``$QUANT_RUN_DIR`` if set, else ``data/run``."""
    override = os.environ.get("QUANT_RUN_DIR", "").strip()
    return Path(override) if override else ROOT / "data" / "run"


def supervisor_lock_path(folder: Optional[Path] = None) -> Path:
    return Path(folder or run_dir()) / SUPERVISOR_LOCK


def bot_lock_path(folder: Optional[Path] = None) -> Path:
    return Path(folder or run_dir()) / BOT_LOCK


def _key(path: Path) -> str:
    return str(Path(path).absolute())


def _try_lock(fh) -> bool:
    """Try to take the lock on ``fh`` without waiting. True if we got it."""
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def acquire(path: Path, retries: int = 3, pause: float = 0.2) -> bool:
    """Take the lock at ``path`` for this process. False if another process holds it.

    A short retry covers the moment another process is checking the lock (see ``is_held``).
    Calling this twice in the same process returns True (it already holds it).
    """
    key = _key(path)
    if key in _held:
        return True
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+", encoding="utf-8")
    for attempt in range(max(1, retries)):
        if _try_lock(fh):
            fh.seek(0)
            fh.truncate()
            fh.write(f"pid={os.getpid()} started={int(time.time())}\n")
            fh.flush()
            _held[key] = fh
            return True
        if attempt + 1 < retries:
            time.sleep(pause)
    fh.close()
    return False


def holds(path: Path) -> bool:
    """True if THIS process holds the lock at ``path``."""
    return _key(path) in _held


def is_held(path: Path) -> bool:
    """True if ANY process holds the lock at ``path`` (checked by a quick try-lock)."""
    if holds(path):
        return True
    if not Path(path).exists():
        return False
    with open(path, "a+", encoding="utf-8") as fh:
        if _try_lock(fh):
            _unlock(fh)
            return False
    return True


def holder_info(path: Path) -> str:
    """The text the holder wrote (``pid=... started=...``), or '' if unknown."""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def release_all() -> None:
    """Drop every lock this process holds. Used by tests; a real process just exits."""
    for fh in list(_held.values()):
        _unlock(fh)
        try:
            fh.close()
        except OSError:
            pass
    _held.clear()
