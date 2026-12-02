"""sync_openalgo_credentials: repo .env -> _restored/.env copy of the OpenAlgo and Broker logins.

Temp files only. Never touches the real .env or _restored/.env.
"""
import ast
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "sync_openalgo_credentials.py"
spec = importlib.util.spec_from_file_location("sync_openalgo_credentials", SCRIPT)
sync_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync_mod)


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_copies_changed_credentials_and_keeps_other_lines(tmp_path):
    source = _write(tmp_path / "repo.env", "OPENALGO_USERNAME=alice\nBROKER_NAME=mstock\nSCREENER_PASSWORD=zzz\n")
    target = _write(tmp_path / "restored.env", "APP_KEY=keep-me\nOPENALGO_USERNAME=old\n")
    report = sync_mod.sync(source=source, target=target)
    text = target.read_text(encoding="utf-8")
    assert "OPENALGO_USERNAME" in report["changed"] and "BROKER_NAME" in report["changed"]
    assert sync_mod.read_env_value(target, "OPENALGO_USERNAME") == "alice"
    assert sync_mod.read_env_value(target, "BROKER_NAME") == "mstock"
    assert "APP_KEY=keep-me" in text            # untouched
    assert "SCREENER_PASSWORD" not in text      # not an OpenAlgo/Broker key, never copied


def test_empty_source_value_never_wipes_target(tmp_path):
    source = _write(tmp_path / "repo.env", "BROKER_API_KEY=\n")
    target = _write(tmp_path / "restored.env", "BROKER_API_KEY=live-value\n")
    report = sync_mod.sync(source=source, target=target)
    assert "BROKER_API_KEY" in report["skipped_empty"]
    assert sync_mod.read_env_value(target, "BROKER_API_KEY") == "live-value"


def test_dry_run_writes_nothing(tmp_path):
    source = _write(tmp_path / "repo.env", "BROKER_NAME=mstock\n")
    target = _write(tmp_path / "restored.env", "APP_KEY=x\n")
    report = sync_mod.sync(source=source, target=target, dry_run=True)
    assert report["changed"] == ["BROKER_NAME"]
    assert target.read_text(encoding="utf-8") == "APP_KEY=x\n"


def test_never_copies_api_key_managed_by_login(tmp_path):
    assert "OPENALGO_API_KEY" not in sync_mod.credential_names()


def test_creates_missing_target_with_owner_only_file(tmp_path):
    source = _write(tmp_path / "repo.env", "BROKER_NAME=mstock\n")
    target = tmp_path / "new" / ".env"
    sync_mod.sync(source=source, target=target)
    assert sync_mod.read_env_value(target, "BROKER_NAME") == "mstock"


def test_scripts_parse():
    for path in (SCRIPT, SCRIPT.parent / "start_openalgo.py"):
        ast.parse(path.read_text(encoding="utf-8-sig"))


def test_completes_missing_core_keys_and_keeps_existing_lines(tmp_path, monkeypatch):
    target = _write(tmp_path / "restored.env", "APP_KEY=mine-keep\nOPENALGO_USERNAME=alice\n")
    monkeypatch.setattr(sync_mod, "database_exists", lambda: False)
    added = sync_mod.complete_openalgo_env(target)
    assert "FLASK_PORT" in added and "VALID_BROKERS" in added
    assert "APP_KEY" not in added                                  # an existing secret is never replaced
    assert sync_mod.read_env_value(target, "APP_KEY") == "mine-keep"
    assert sync_mod.read_env_value(target, "FLASK_PORT") == "5000"  # the shipped sample value
    assert sync_mod.read_env_value(target, "OPENALGO_USERNAME") == "alice"


def test_generates_fresh_secrets_only_for_a_new_install(tmp_path, monkeypatch):
    target = _write(tmp_path / "restored.env", "OPENALGO_USERNAME=alice\n")
    monkeypatch.setattr(sync_mod, "database_exists", lambda: False)
    sync_mod.complete_openalgo_env(target)
    assert len(sync_mod.read_env_value(target, "APP_KEY")) == 64
    assert len(sync_mod.read_env_value(target, "API_KEY_PEPPER")) == 64
    assert "OPENALGO_PLACEHOLDER" not in target.read_text(encoding="utf-8")


def test_writes_nothing_when_a_database_exists(tmp_path, monkeypatch):
    target = _write(tmp_path / "restored.env", "OPENALGO_USERNAME=alice\n")
    monkeypatch.setattr(sync_mod, "database_exists", lambda: True)
    assert sync_mod.complete_openalgo_env(target) == []
    assert target.read_text(encoding="utf-8") == "OPENALGO_USERNAME=alice\n"
