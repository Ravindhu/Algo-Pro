"""One 2FA code unlocks one strip tab (owner request 2026-11-30).

Rules under test:
1. A correct code unlocks ONE tab for UNLOCK_SECONDS. Other tabs stay locked.
2. Saves and clears in an unlocked tab need no code.
3. Saves in a locked tab are refused, even with no code.
4. A wrong code never unlocks anything.
5. An expired unlock is locked again. Sign-out locks every tab.
"""
import json
import time

import pytest

from quant.core import credential_update as cu
from quant.core import dashboard_accounts as acc

SECRET = acc.generate_totp_secret()


def _code(now=None):
    stamp = time.time() if now is None else now
    return acc._totp_code(SECRET, int(stamp // acc.TOTP_PERIOD))


@pytest.fixture(autouse=True)
def _clear_unlocks():
    cu._UNLOCKS.clear()
    yield
    cu._UNLOCKS.clear()


@pytest.fixture
def env(tmp_path):
    users = tmp_path / "users.json"
    users.write_text(json.dumps({"users": {"owner": {"totp_secret": SECRET}}}), encoding="utf-8")
    repo = tmp_path / ".env"
    repo.write_text("SCREENER_USERNAME=old\n", encoding="utf-8")
    restored = tmp_path / "_restored" / ".env"
    restored.parent.mkdir(parents=True)
    restored.write_text("OPENALGO_USERNAME=old\n", encoding="utf-8")
    return {"users": users, "repo": repo, "restored": restored,
            "files": {"SCREENER_USERNAME": repo, "OPENALGO_USERNAME": restored}}


def test_one_code_unlocks_only_that_tab(env):
    ok, _ = cu.unlock("owner", "screener", _code(), users_path=env["users"])
    assert ok
    assert "screener" in cu.unlocked_groups("owner")
    assert "openalgo" not in cu.unlocked_groups("owner")


def test_save_in_unlocked_tab_needs_no_code(env):
    cu.unlock("owner", "screener", _code(), users_path=env["users"])
    ok, _ = cu.update("SCREENER_USERNAME", "newuser", owner="owner", totp_code="",
                      users_path=env["users"], files=env["files"])
    assert ok
    assert "newuser" in env["repo"].read_text(encoding="utf-8")


def test_save_in_locked_tab_is_refused_without_code(env):
    ok, reason = cu.update("OPENALGO_USERNAME", "x", owner="owner", totp_code="",
                           users_path=env["users"], files=env["files"])
    assert not ok and "unlock" in reason
    assert "OPENALGO_USERNAME=old" in env["restored"].read_text(encoding="utf-8")


def test_wrong_code_unlocks_nothing(env):
    ok, _ = cu.unlock("owner", "screener", "000000", users_path=env["users"])
    wrong = "000000" if _code() != "000000" else "111111"
    ok, _ = cu.unlock("owner", "screener", wrong, users_path=env["users"])
    assert not ok and cu.unlocked_groups("owner") == {}


def test_clear_in_unlocked_tab_needs_no_code(env):
    cu.unlock("owner", "screener", _code(), users_path=env["users"])
    ok, _ = cu.clear("SCREENER_USERNAME", owner="owner", totp_code="",
                     users_path=env["users"], files=env["files"])
    assert ok
    assert "SCREENER_USERNAME=" not in env["repo"].read_text(encoding="utf-8")


def test_unlock_expires_after_the_window(env):
    start = 1000.0
    cu.unlock("owner", "screener", _code(), users_path=env["users"], now=start)
    assert cu.is_unlocked("owner", "SCREENER_USERNAME", now=start + cu.UNLOCK_SECONDS - 1)
    assert not cu.is_unlocked("owner", "SCREENER_USERNAME", now=start + cu.UNLOCK_SECONDS + 1)


def test_sign_out_locks_every_tab(env):
    cu.unlock("owner", "screener", _code(), users_path=env["users"])
    cu.unlock("owner", "broker", _code(), users_path=env["users"])
    cu.lock_owner("owner")
    assert cu.unlocked_groups("owner") == {}


def test_other_owner_is_not_unlocked(env):
    cu.unlock("owner", "screener", _code(), users_path=env["users"])
    assert cu.unlocked_groups("someone-else") == {}
