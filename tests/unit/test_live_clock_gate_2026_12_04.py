"""The live compliance gate needs a clock check (2026-12-04).

Blocker: build_live_bot built ComplianceGate without a clock_check, so clock_ok() always refused
("NTP sync unverified") and every live order was refused by OpenAlgoClient's live guard.
The runner must pass a real NTP check, reused for a short time so each order does not wait on UDP.
"""
import importlib.util
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from quant.risk.compliance import ComplianceConfig, ComplianceGate  # noqa: E402

spec = importlib.util.spec_from_file_location("live_runner_clock", ROOT / "scripts" / "run" / "run_strategy_bot_live.py")
live_runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live_runner)


def _gate(tmp_path, check):
    return ComplianceGate(ComplianceConfig(audit_dir=str(tmp_path)), clock_check=check)


def test_synced_clock_passes_the_gate(tmp_path):
    check = live_runner.make_clock_check(fetch=lambda: time.time())
    assert _gate(tmp_path, check).clock_ok().ok


def test_skewed_clock_refuses(tmp_path):
    check = live_runner.make_clock_check(fetch=lambda: time.time() - 30.0)
    res = _gate(tmp_path, check).clock_ok()
    assert not res.ok
    assert "clock not synced" in res.reasons[0]


def test_good_answer_is_reused_within_the_ttl(tmp_path):
    calls = []

    def fetch():
        calls.append(1)
        return time.time()

    now = [1000.0]
    check = live_runner.make_clock_check(fetch=fetch, ttl_s=60.0, clock=lambda: now[0])
    gate = _gate(tmp_path, check)
    assert gate.clock_ok().ok and gate.clock_ok().ok
    assert len(calls) == 1
    now[0] += 61.0
    assert gate.clock_ok().ok
    assert len(calls) == 2


def test_refusal_is_never_reused(tmp_path):
    calls = []

    def fetch():
        calls.append(1)
        return time.time() - 30.0

    check = live_runner.make_clock_check(fetch=fetch, ttl_s=60.0, clock=lambda: 1000.0)
    gate = _gate(tmp_path, check)
    assert not gate.clock_ok().ok and not gate.clock_ok().ok
    assert len(calls) == 2
