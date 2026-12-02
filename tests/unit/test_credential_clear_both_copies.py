"""Clearing a dashboard credential removes it from BOTH .env copies (repo .env and _restored/.env).

Temp files only. Regression: clearing BROKER_NAME left it in _restored/.env, so OpenAlgo kept booting with it.
"""
from pathlib import Path

from quant.core import credential_update as cu


def _setup(monkeypatch, tmp_path, repo_text, restored_text):
    repo = tmp_path / "repo.env"
    restored = tmp_path / "restored.env"
    repo.write_text(repo_text, encoding="utf-8")
    restored.write_text(restored_text, encoding="utf-8")
    monkeypatch.setattr(cu, "REPO_ENV", repo)
    monkeypatch.setattr(cu, "RESTORED_ENV", restored)
    monkeypatch.setattr(cu, "ALLOWED", {"BROKER_NAME": repo, "BROKER_USERNAME": restored})
    monkeypatch.setattr(cu, "owner_totp_ok", lambda *a, **k: True)
    return repo, restored


def test_clear_repo_field_also_clears_restored_copy(monkeypatch, tmp_path):
    repo, restored = _setup(monkeypatch, tmp_path,
                            "BROKER_NAME='mstock'\nOTHER=1\n", "BROKER_NAME='mstock'\nBROKER_USERNAME='u'\n")
    ok, reason = cu.clear("BROKER_NAME", owner="o", totp_code="000000")
    assert ok and reason == "cleared BROKER_NAME"
    assert "BROKER_NAME" not in repo.read_text(encoding="utf-8")
    assert "BROKER_NAME" not in restored.read_text(encoding="utf-8")
    assert "BROKER_USERNAME='u'" in restored.read_text(encoding="utf-8")   # other keys untouched


def test_clear_with_wrong_code_removes_nothing(monkeypatch, tmp_path):
    repo, restored = _setup(monkeypatch, tmp_path, "BROKER_NAME='mstock'\n", "BROKER_NAME='mstock'\n")
    monkeypatch.setattr(cu, "owner_totp_ok", lambda *a, **k: False)
    ok, _ = cu.clear("BROKER_NAME", owner="o", totp_code="000000")
    assert not ok
    assert "mstock" in repo.read_text(encoding="utf-8") and "mstock" in restored.read_text(encoding="utf-8")
