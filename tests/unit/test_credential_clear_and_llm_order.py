"""Clear a saved credential, and the LLM chain order (2026-11-29, owner).

Rules under test:
1. Clear needs a correct 2FA code and an allow-listed name; it removes every line that
   assigns the key, and keeps the other lines.
2. The clear result never carries the value.
3. The LLM chain order is Ollama -> Anthropic -> OpenRouter.
4. A backend that raises is skipped and the next backend answers.
"""
import json
import time

import pytest

from quant.core import credential_update as cu
from quant.core import dashboard_accounts as acc
from quant.core.env_write import remove_env_value
from quant.engines.core.llm import router as rt
from quant.engines.core.llm.protocol import ChatResult

SECRET = acc.generate_totp_secret()


def _code():
    return acc._totp_code(SECRET, int(time.time() // acc.TOTP_PERIOD))


@pytest.fixture
def env(tmp_path, monkeypatch):
    users = tmp_path / "users.json"
    users.write_text(json.dumps({"users": {"owner": {"totp_secret": SECRET}}}), encoding="utf-8")
    restored = tmp_path / "_restored" / ".env"
    restored.parent.mkdir(parents=True)
    restored.write_text("# keep me\nOPENALGO_USERNAME=old\nOPENALGO_USERNAME=older\nOTHER=1\n", encoding="utf-8")
    repo = tmp_path / ".env"
    repo.write_text("OPENROUTER_API_KEY='sk-secret-value'\nSCREENER_USERNAME=x\n", encoding="utf-8")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return {"users": users, "restored": restored, "repo": repo,
            "files": {"OPENALGO_USERNAME": restored, "OPENROUTER_API_KEY": repo}}


def test_clear_removes_all_lines_and_keeps_others(env):
    ok, reason = cu.clear("OPENALGO_USERNAME", owner="owner", totp_code=_code(),
                          users_path=env["users"], files=env["files"])
    assert ok and "cleared" in reason
    text = env["restored"].read_text(encoding="utf-8")
    assert "OPENALGO_USERNAME" not in text
    assert "# keep me" in text and "OTHER=1" in text


def test_clear_result_never_carries_the_value(env):
    ok, reason = cu.clear("OPENROUTER_API_KEY", owner="owner", totp_code=_code(),
                          users_path=env["users"], files=env["files"])
    assert ok
    assert "sk-secret-value" not in reason
    assert "OPENROUTER_API_KEY" not in env["repo"].read_text(encoding="utf-8")


def test_clear_refused_without_2fa(env):
    ok, reason = cu.clear("OPENALGO_USERNAME", owner="owner", totp_code="000000",
                          users_path=env["users"], files=env["files"])
    assert not ok and "2FA" in reason
    assert "OPENALGO_USERNAME=old" in env["restored"].read_text(encoding="utf-8")


def test_clear_refuses_unknown_name(env):
    ok, _ = cu.clear("PATH", owner="owner", totp_code=_code(),
                     users_path=env["users"], files=env["files"])
    assert not ok


def test_clear_reports_not_set_when_absent(env):
    ok, reason = cu.clear("OPENALGO_USERNAME", owner="owner", totp_code=_code(),
                          users_path=env["users"], files=env["files"])
    assert ok
    ok2, reason2 = cu.clear("OPENALGO_USERNAME", owner="owner", totp_code=_code(),
                            users_path=env["users"], files=env["files"])
    assert ok2 and "not set" in reason2


def test_remove_env_value_missing_file_is_refused(tmp_path):
    from quant.core.env_write import EnvWriteError
    with pytest.raises(EnvWriteError):
        remove_env_value(tmp_path / "nope.env", "X")


def test_chain_order_is_ollama_then_anthropic_then_openrouter():
    secrets = {"OLLAMA_HOST": "http://127.0.0.1:11434", "ANTHROPIC_API_KEY": "a", "OPENROUTER_API_KEY": "o"}
    client = rt.LLMClient.from_config({}, secrets=secrets.get)
    names = [b.name for b in client.backends]
    assert names.index("ollama") < names.index("anthropic") < names.index("openrouter")


class _Boom:
    name = "boom"
    def available(self): return True
    def complete(self, *a, **k): raise RuntimeError("network exploded")
    def status(self): return {"backend": self.name}


class _Ok:
    name = "ok"
    def available(self): return True
    def complete(self, *a, **k): return ChatResult(ok=True, backend=self.name, text="{}")
    def status(self): return {"backend": self.name}


def test_exception_in_one_backend_falls_through_to_next():
    client = rt.LLMClient([_Boom(), _Ok()])
    result = client.complete([])
    assert result.ok and result.backend == "ok"
    assert any(a.get("reason", "").startswith("error:RuntimeError") for a in result.attempts)
