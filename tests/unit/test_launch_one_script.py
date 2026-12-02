"""launch.py: the one launcher. Plan order, scheduled and Codespace modes, engine never started, .env safety.

Uses temp folders only. Never touches the real .env, _restored/ or the dashboard.
"""
import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "launch.py"
spec = importlib.util.spec_from_file_location("launch", SCRIPT)
launch = importlib.util.module_from_spec(spec)
sys.modules["launch"] = launch  # dataclasses look the module up by name
spec.loader.exec_module(launch)

Options = launch.Options


def test_default_plan_order():
    assert launch.build_plan(Options()) == [
        "preflight", "update", "deps", "openalgo", "env", "setup", "sync", "owner", "start"]


def test_scheduled_run_never_pulls_or_upgrades():
    plan = launch.build_plan(Options(scheduled=True))
    assert "update" not in plan
    assert plan[-1] == "start"


def test_no_update_flag_skips_pull_only():
    plan = launch.build_plan(Options(no_update=True))
    assert "update" not in plan and "deps" in plan


def test_no_start_drops_the_start_step():
    assert "start" not in launch.build_plan(Options(no_start=True))


def test_engine_is_never_started_by_any_mode():
    for o in (Options(), Options(scheduled=True), Options(dashboard_only=True),
              Options(scheduled=True, dashboard_only=True)):
        cmd = launch.start_command(o)
        assert cmd is None or "--engine" not in cmd


def test_scheduled_start_uses_autostart():
    assert launch.start_command(Options(scheduled=True)) == ["scripts/ops/start_all.py", "--autostart"]


def test_dashboard_only_does_not_run_the_stack():
    # None means: start the dashboard alone (never OpenAlgo, never the engine).
    assert launch.start_command(Options(dashboard_only=True)) is None


def test_env_is_created_from_example_and_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "ROOT", tmp_path)
    (tmp_path / ".env.example").write_text("EXAMPLE_LINE=template\n", encoding="utf-8")
    report = launch.Report()
    assert launch.step_env(Options(), report)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "EXAMPLE_LINE=template\n"
    (tmp_path / ".env").write_text("OWNER_LINE=keep-me\n", encoding="utf-8")
    assert launch.step_env(Options(), report)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "OWNER_LINE=keep-me\n"


def test_report_counts_failures_and_warnings(capsys):
    report = launch.Report()
    report.warn("w")
    report.fail("f")
    assert (report.warnings, report.failures) == (1, 1)
    out = capsys.readouterr().out
    assert "[warn]" in out and "[FAIL]" in out


def test_launcher_source_has_no_engine_start_or_value_printing():
    text = SCRIPT.read_text(encoding="utf-8")
    assert '"--engine"' not in text  # the launcher never passes --engine
    assert "os.environ" not in text  # it never reads secret values from the environment
