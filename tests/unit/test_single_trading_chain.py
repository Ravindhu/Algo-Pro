"""Only ONE trading chain at a time (2026-12-01, items A-F).

The lock tests use real subprocesses: a second process must fail to take a lock the first one
holds, and the OS must free the lock when that process dies. The Windows msvcrt path is not run
on Linux; the owner must run this file on the PC.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from quant.core import single_instance as si  # noqa: E402
from quant.core import engine_control as eng  # noqa: E402
from quant.engines.core.supervisor import Supervisor, SupervisorConfig  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_locks():
    yield
    si.release_all()


def _hold(lock_path: Path) -> subprocess.Popen:
    """Start a child process that takes ``lock_path`` and keeps it until its stdin closes."""
    code = ("import sys, pathlib; sys.path.insert(0, sys.argv[1]);"
            "from quant.core import single_instance as si;"
            "assert si.acquire(pathlib.Path(sys.argv[2]));"
            "print('ready', flush=True); sys.stdin.read()")
    proc = subprocess.Popen([sys.executable, "-c", code, str(SRC), str(lock_path)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "ready"
    return proc


def _release_child(proc: subprocess.Popen) -> None:
    if proc.stdin:
        proc.stdin.close()
    proc.wait(timeout=20)


def _env(run_dir: Path) -> dict:
    return dict(os.environ, QUANT_RUN_DIR=str(run_dir), PYTHONPATH=str(SRC))


# A. OS-level lock ------------------------------------------------------------
def test_second_process_cannot_take_a_held_lock(tmp_path):
    lock = tmp_path / si.BOT_LOCK
    child = _hold(lock)
    try:
        assert si.acquire(lock, retries=1) is False
        assert si.is_held(lock) is True
    finally:
        _release_child(child)
    assert si.is_held(lock) is False          # released by the OS when the child exited
    assert si.acquire(lock, retries=1) is True


def test_lock_is_freed_even_when_the_holder_is_killed(tmp_path):
    lock = tmp_path / si.SUPERVISOR_LOCK
    child = _hold(lock)
    child.kill()                              # hard kill: no cleanup code runs
    child.wait(timeout=20)
    assert si.acquire(lock, retries=1) is True


def test_same_process_may_reacquire_its_own_lock(tmp_path):
    lock = tmp_path / si.BOT_LOCK
    assert si.acquire(lock, retries=1) is True
    assert si.acquire(lock, retries=1) is True
    assert si.holds(lock) is True
    assert "pid=" in si.holder_info(lock)


def test_lock_folder_follows_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_RUN_DIR", str(tmp_path))
    assert si.run_dir() == tmp_path
    assert si.bot_lock_path() == tmp_path / si.BOT_LOCK
    assert si.supervisor_lock_path() == tmp_path / si.SUPERVISOR_LOCK


# B. Entry points refuse a second copy ----------------------------------------
def test_second_supervisor_refuses_and_starts_nothing(tmp_path):
    child = _hold(tmp_path / si.SUPERVISOR_LOCK)
    try:
        res = subprocess.run([sys.executable, str(ROOT / "scripts/ops/supervise_bot.py"),
                              "--once", "--no-preflight"],
                             env=_env(tmp_path), capture_output=True, text=True, timeout=120)
    finally:
        _release_child(child)
    assert res.returncode == si.EXIT_ALREADY_RUNNING
    assert "refused" in res.stdout
    assert "screener session" not in res.stdout   # refused before any screener login


@pytest.mark.parametrize("script", ["scripts/run/run_strategy_bot.py",
                                    "scripts/run/run_strategy_bot_live.py"])
def test_second_bot_process_refuses(tmp_path, script):
    child = _hold(tmp_path / si.BOT_LOCK)
    try:
        res = subprocess.run([sys.executable, str(ROOT / script), "--base-url", "http://127.0.0.1:1"],
                             env=_env(tmp_path), capture_output=True, text=True, timeout=120)
    finally:
        _release_child(child)
    assert res.returncode == si.EXIT_ALREADY_RUNNING
    assert "another trading process holds" in res.stdout


def test_supervisor_does_not_restart_on_already_running():
    sup = Supervisor(SupervisorConfig(command=["x"], preflight_on_start=False))
    decision = sup.should_restart(si.EXIT_ALREADY_RUNNING)
    assert decision["restart"] is False
    assert "bot.lock" in decision["reason"]


# C. One start path ------------------------------------------------------------
def test_start_all_uses_the_dashboard_start_path(monkeypatch):
    spec = importlib.util.spec_from_file_location("start_all_mod", ROOT / "scripts/ops/start_all.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    calls = []
    monkeypatch.setattr(eng, "start_engine",
                        lambda **kw: (calls.append(kw) or (True, "started", 4242)))
    monkeypatch.setattr(eng, "bot_mode", lambda *a, **k: "paper")
    assert mod.start_engine() is True
    assert calls == [{"kill_active": False, "mode": "paper"}]


# D. Dashboard start/stop read the locks, not only the PID file ----------------
def test_start_refused_when_bot_lock_held_and_pid_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(eng, "_spawn_supervisor",
                        lambda **k: pytest.fail("must not spawn while a chain holds a lock"))
    child = _hold(tmp_path / si.BOT_LOCK)     # orphan bot after its supervisor died
    try:
        ok, msg, pid = eng.start_engine(kill_active=False, pid_path=tmp_path / "engine.pid",
                                        log_path=tmp_path / "e.log", mode="paper")
    finally:
        _release_child(child)
    assert ok is False and pid is None
    assert "bot.lock" in msg


def test_start_refused_when_supervisor_lock_held_and_pid_file_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(eng, "_spawn_supervisor",
                        lambda **k: pytest.fail("must not spawn while a supervisor holds its lock"))
    (tmp_path / "engine.pid").write_text(json.dumps({"pid": 999999999}), encoding="utf-8")
    child = _hold(tmp_path / si.SUPERVISOR_LOCK)
    try:
        ok, msg, _ = eng.start_engine(kill_active=False, pid_path=tmp_path / "engine.pid",
                                      log_path=tmp_path / "e.log", mode="paper")
    finally:
        _release_child(child)
    assert ok is False
    assert "supervisor" in msg


def test_stop_keeps_pid_file_while_bot_lock_is_still_held(tmp_path, monkeypatch):
    pid_path = tmp_path / "engine.pid"
    pid_path.write_text(json.dumps({"pid": 777}), encoding="utf-8")
    monkeypatch.setattr(eng, "running_pid", lambda *a, **k: 777)
    monkeypatch.setattr(eng, "_signal_engine", lambda pid, sig: None)
    monkeypatch.setattr(eng, "_wait_for_exit", lambda pid, timeout: True)
    child = _hold(tmp_path / si.BOT_LOCK)
    try:
        ok, msg, _ = eng.stop_engine(pid_path=pid_path, wait_seconds=0.5)
        assert ok is False
        assert pid_path.exists()              # not confirmed stopped, so the PID file stays
    finally:
        _release_child(child)
    assert "bot.lock" in msg


def test_stop_clears_pid_file_once_both_locks_are_free(tmp_path, monkeypatch):
    pid_path = tmp_path / "engine.pid"
    pid_path.write_text(json.dumps({"pid": 777}), encoding="utf-8")
    monkeypatch.setattr(eng, "running_pid", lambda *a, **k: 777)
    monkeypatch.setattr(eng, "_signal_engine", lambda pid, sig: None)
    monkeypatch.setattr(eng, "_wait_for_exit", lambda pid, timeout: True)
    ok, _, _ = eng.stop_engine(pid_path=pid_path, wait_seconds=0.5)
    assert ok is True
    assert not pid_path.exists()


# E. Orders need bot.lock ------------------------------------------------------
def test_order_client_refuses_without_bot_lock(tmp_path, monkeypatch):
    from quant.execution.openalgo_client import OpenAlgoClient

    monkeypatch.setenv("QUANT_RUN_DIR", str(tmp_path))
    calls = []

    def transport(url, payload):
        calls.append(url)
        return {"status": "success", "data": {"analyze_mode": True}}

    client = OpenAlgoClient("http://127.0.0.1:5000", transport, mode="analyze",
                            require_trading_lock=True)
    with pytest.raises(PermissionError, match="bot.lock"):
        client._check_session_guard("key")
    assert calls == []                        # refused before any call to OpenAlgo

    assert si.acquire(si.bot_lock_path(), retries=1)
    client._check_session_guard("key")        # holds the lock: the analyzer check runs
    assert calls


def test_order_client_without_flag_keeps_old_behaviour(tmp_path, monkeypatch):
    from quant.execution.openalgo_client import OpenAlgoClient

    monkeypatch.setenv("QUANT_RUN_DIR", str(tmp_path))
    client = OpenAlgoClient("http://127.0.0.1:5000",
                            lambda url, p: {"status": "success", "data": {"analyze_mode": True}},
                            mode="analyze")
    client._check_session_guard("key")        # no lock needed when the flag is off
