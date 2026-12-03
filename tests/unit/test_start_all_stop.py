"""--stop also stops the OpenAlgo Docker container (gap found 2026-12-03). Hermetic: no docker, no processes."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


start_all = _load("start_all_stop_under_test", "scripts/ops/start_all.py")


class _Done:
    def __init__(self, stdout: str = "", returncode: int = 0):
        self.stdout = stdout
        self.returncode = returncode


def _patch(monkeypatch, *, docker_ok: bool, running_ids: str, stop_rc: int = 0):
    calls: list = []
    monkeypatch.setattr(start_all, "docker_available", lambda: docker_ok)

    def fake_run(cmd, **kw):
        calls.append(("run", cmd, kw.get("cwd")))
        return _Done(stdout=running_ids)

    def fake_call(cmd, **kw):
        calls.append(("call", cmd, kw.get("cwd")))
        return stop_rc

    monkeypatch.setattr(start_all.subprocess, "run", fake_run)
    monkeypatch.setattr(start_all.subprocess, "call", fake_call)
    return calls


def test_stops_running_container_with_compose_stop_not_down(monkeypatch):
    calls = _patch(monkeypatch, docker_ok=True, running_ids="abc123\n")
    assert start_all.stop_openalgo_container() is True
    stop = [c for c in calls if c[0] == "call"]
    assert stop == [("call", ["docker", "compose", "stop"], str(start_all.OPENALGO_DIR))]
    assert not any("down" in c[1] for c in calls)


def test_no_running_container_means_nothing_to_stop(monkeypatch):
    calls = _patch(monkeypatch, docker_ok=True, running_ids="")
    assert start_all.stop_openalgo_container() is False
    assert not [c for c in calls if c[0] == "call"]


def test_docker_daemon_down_is_skipped_without_calling_docker(monkeypatch):
    calls = _patch(monkeypatch, docker_ok=False, running_ids="abc123\n")
    assert start_all.stop_openalgo_container() is False
    assert calls == []


def test_failed_compose_stop_is_reported_as_not_stopped(monkeypatch):
    _patch(monkeypatch, docker_ok=True, running_ids="abc123\n", stop_rc=1)
    assert start_all.stop_openalgo_container() is False


def test_timeout_is_handled(monkeypatch):
    monkeypatch.setattr(start_all, "docker_available", lambda: True)

    def boom(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 60)

    monkeypatch.setattr(start_all.subprocess, "run", boom)
    assert start_all.stop_openalgo_container() is False
