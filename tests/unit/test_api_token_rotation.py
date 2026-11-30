"""Automatic rotation of the dashboard API token file (data/dashboard_api_token.key).

Uses the same rotation module as the login key (src/quant/core/key_rotation.py).
Plan: docs/IMPLEMENTATION_PLAN_2026-11-29_FIXES.md (decision D3).
No route reads this token yet, so these tests cover the file rotation only.
"""
import os
import stat

from quant.core import key_rotation as kr

DAY = 86400.0


def _token(tmp_path, text="old-token-value", age_s=0.0):
    path = tmp_path / "data" / "dashboard_api_token.key"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    stamp = 1_000_000_000.0
    os.utime(path, (stamp, stamp))
    return path, stamp + age_s


def test_token_not_yet_due_is_left_alone(tmp_path):
    path, now = _token(tmp_path, age_s=2 * DAY)
    assert kr.rotate_if_due(path, 30 * DAY, now=now) == (False, "not due")
    assert path.read_text(encoding="utf-8").strip() == "old-token-value"


def test_token_due_is_replaced_owner_only(tmp_path):
    path, now = _token(tmp_path, age_s=31 * DAY)
    rotated, reason = kr.rotate_if_due(path, 30 * DAY, now=now)
    assert (rotated, reason) == (True, "rotated")
    new_value = path.read_text(encoding="utf-8").strip()
    assert new_value and new_value != "old-token-value"
    # 0o600 is POSIX-only. On Windows os.chmod only toggles the read-only bit and
    # S_IMODE returns 0o666, so assert the exact bits only where they are meaningful.
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_env_pinned_token_is_never_rotated(tmp_path):
    path, now = _token(tmp_path, age_s=365 * DAY)
    rotated, reason = kr.rotate_if_due(path, 30 * DAY, now=now, env_pinned=True)
    assert rotated is False and "pinned" in reason
    assert path.read_text(encoding="utf-8").strip() == "old-token-value"


def test_max_age_zero_turns_token_rotation_off(tmp_path):
    path, now = _token(tmp_path, age_s=365 * DAY)
    assert kr.rotate_if_due(path, 0.0, now=now)[0] is False
    assert path.read_text(encoding="utf-8").strip() == "old-token-value"


def test_missing_token_file_is_not_created_by_rotation(tmp_path):
    path = tmp_path / "data" / "dashboard_api_token.key"
    assert kr.rotate_if_due(path, 30 * DAY) == (False, "no key file yet")
    assert not path.exists()
