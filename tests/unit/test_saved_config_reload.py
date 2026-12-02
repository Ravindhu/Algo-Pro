"""A save to .env reaches a running process on its next load; a shell export still wins."""
import os

from quant.core.env import load_env_file


def test_saved_value_replaces_the_one_loaded_earlier(tmp_path, monkeypatch):
    monkeypatch.delenv("ENV_RELOAD_KEY", raising=False)
    target = tmp_path / ".env"
    target.write_text("ENV_RELOAD_KEY=old\n", encoding="utf-8")
    load_env_file(target)
    assert os.environ["ENV_RELOAD_KEY"] == "old"

    target.write_text("ENV_RELOAD_KEY=new\n", encoding="utf-8")
    load_env_file(target)
    assert os.environ["ENV_RELOAD_KEY"] == "new"


def test_shell_export_is_never_replaced(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV_RELOAD_SHELL", "from-shell")
    target = tmp_path / ".env"
    target.write_text("ENV_RELOAD_SHELL=from-file\n", encoding="utf-8")
    load_env_file(target)
    assert os.environ["ENV_RELOAD_SHELL"] == "from-shell"
