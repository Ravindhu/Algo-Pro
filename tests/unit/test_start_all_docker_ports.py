"""free_ports() must stop a Docker container that holds a port, not fail with
"owner could not be identified" (seen 2026-12-07). Hermetic: no docker, no sockets."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location(
        "start_all_docker_ports_under_test", ROOT / "scripts/ops/start_all.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


start_all = _load()


def test_docker_held_port_is_freed_by_stopping_container(monkeypatch):
    stopped: list = []
    state = {"held": True}

    monkeypatch.setattr(start_all, "port_owners", lambda port: [])
    monkeypatch.setattr(start_all, "port_in_use", lambda port: state["held"])
    monkeypatch.setattr(start_all, "docker_containers_on_port",
                        lambda port: ["openalgo-web"] if port == 5000 else [])
    monkeypatch.setattr(start_all.time, "sleep", lambda s: None)

    def fake_call(cmd, **kw):
        stopped.append(cmd)
        state["held"] = False
        return 0

    monkeypatch.setattr(start_all.subprocess, "call", fake_call)

    assert start_all.free_ports(force=True) is True
    assert stopped == [["docker", "stop", "openalgo-web"]]


def test_docker_held_port_without_consent_is_refused(monkeypatch):
    stopped: list = []

    monkeypatch.setattr(start_all, "port_owners", lambda port: [])
    monkeypatch.setattr(start_all, "port_in_use", lambda port: True)
    monkeypatch.setattr(start_all, "docker_containers_on_port",
                        lambda port: ["openalgo-web"])
    monkeypatch.setattr(start_all, "_confirm", lambda question: False)
    monkeypatch.setattr(start_all.subprocess, "call",
                        lambda cmd, **kw: stopped.append(cmd) or 0)

    assert start_all.free_ports(force=False) is False
    assert stopped == []
