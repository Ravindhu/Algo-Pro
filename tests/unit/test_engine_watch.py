"""engine_watch.analyze(): each rule fires on the case it names. Hermetic: temp files only."""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("engine_watch_under_test",
                                                  ROOT / "scripts/ops/engine_watch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ew = _load()
NOW = datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)


def _row(ts: datetime, kind: str, **payload) -> str:
    return json.dumps({"ts": ts.isoformat(), "kind": kind, "payload": payload})


def _run(tmp_path, rows, kill=None, locks=None):
    audit = tmp_path / "audit.jsonl"
    audit.write_text("\n".join(rows) + "\n", encoding="utf-8")
    kill_path = tmp_path / "kill.json"
    kill_path.write_text(json.dumps(kill or {"active": False, "reason": ""}), encoding="utf-8")
    return ew.analyze(NOW, 15, audit=audit, kill=kill_path, locks=locks or {})


def test_no_findings_on_healthy_window(tmp_path):
    rows = [_row(NOW - timedelta(minutes=1), "cycle_status", status="no_view", feed_reason="")]
    assert _run(tmp_path, rows) == []


def test_active_kill_switch_is_critical(tmp_path):
    findings = _run(tmp_path, [], kill={"active": True, "reason": "daily loss"})
    assert ("CRITICAL", "kill switch ACTIVE: daily loss") in findings


def test_dead_lock_pid_is_critical(tmp_path, monkeypatch):
    lock = tmp_path / "bot.lock"
    lock.write_text("pid=999999 started=1\n", encoding="utf-8")
    monkeypatch.setattr(ew, "pid_alive", lambda pid: False)
    findings = _run(tmp_path, [], locks={"bot": lock})
    assert any(level == "CRITICAL" and "bot lock says pid 999999" in msg for level, msg in findings)


def test_silent_audit_during_hours_is_critical(tmp_path, monkeypatch):
    monkeypatch.setattr(ew, "in_nse_hours", lambda now: True)
    rows = [_row(NOW - timedelta(minutes=20), "cycle_status", status="no_view", feed_reason="")]
    findings = _run(tmp_path, rows)
    assert any(level == "CRITICAL" and "audit silent" in msg for level, msg in findings)


def test_repeated_no_fresh_bars_is_warn(tmp_path):
    rows = [_row(NOW - timedelta(minutes=i), "symbol_skipped", symbol="INFY", reason="no fresh bars")
            for i in range(3)]
    findings = _run(tmp_path, rows)
    assert ("WARN", "INFY: no fresh bars 3x in 15 min (feed problem)") in findings


def test_repeated_htf_stale_is_warn(tmp_path):
    rows = [_row(NOW - timedelta(minutes=1), "cycle_status", symbol="CEMPRO", feed_reason="htf:stale")
            for _ in range(5)]
    findings = _run(tmp_path, rows)
    assert any(level == "WARN" and "HTF bars stale 5x" in msg for level, msg in findings)


def test_strategy_error_and_unmanaged_positions_are_critical(tmp_path):
    rows = [_row(NOW - timedelta(minutes=1), "strategy_error", strategy="engulfing", symbol="X", error="boom"),
            _row(NOW - timedelta(minutes=1), "positions_unmanaged", count=2)]
    findings = _run(tmp_path, rows)
    assert ("CRITICAL", "strategy_error engulfing/X: boom") in findings
    assert ("CRITICAL", "2 position(s) unmanaged") in findings


def test_old_rows_outside_window_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(ew, "in_nse_hours", lambda now: False)  # silence rule is not under test here
    rows = [_row(NOW - timedelta(hours=2), "strategy_error", strategy="a", symbol="b", error="old")]
    assert _run(tmp_path, rows) == []
