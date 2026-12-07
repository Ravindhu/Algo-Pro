"""Regression test: the live runner passes the owner-tree cycle caps to StrategyBot.

Bug (2026-12-07): run_strategy_bot_live.build_live_bot built StrategyBot without
cycle_portfolio_loss_ceiling / cycle_symbol_allocation_pct. The bot then built an empty allocation map,
the strategies still emitted tree decisions, and every tree order failed closed (tree_no_allocation).
The test builds the live bot with a recording StrategyBot and no network, and checks the caps arrive.
"""
import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))


class _Captured(Exception):
    """Raised by the fake StrategyBot once its kwargs are recorded, so nothing else runs."""


class _Reader:
    def analyzer_mode(self, api_key):
        return True

    def funds(self, api_key):
        return {"status": "success", "data": {"availablecash": "100000.00"}}


def _load_runner():
    spec = importlib.util.spec_from_file_location("live_runner_under_test",
                                                  ROOT / "scripts" / "run" / "run_strategy_bot_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _settings(tmp_path, body):
    path = tmp_path / "settings.yaml"
    path.write_text(body, encoding="utf-8")
    return path


@pytest.fixture
def recorded(tmp_path, monkeypatch):
    runner = _load_runner()
    captured = {}

    def fake_bot(**kwargs):
        captured.update(kwargs)
        raise _Captured()

    monkeypatch.setattr(runner, "StrategyBot", fake_bot)
    settings = _settings(tmp_path, (
        "trade_setup:\n"
        "  timeframes:\n"
        "    mtf: 1d\n"
        "    htf: 1h\n"
        "    ltf: 5m\n"
        "cycle:\n"
        "  loss_ceiling: 0.01\n"
        "  portfolio_loss_ceiling: 0.05\n"
        "  symbol_allocation_pct: 4.0\n"
        "  target_r: 2.1\n"
        "  aggressive_share: 0.3\n"
    ))

    def build():
        with pytest.raises(_Captured):
            runner.build_live_bot(
                bot_cfg_path=ROOT / "config" / "bot.yaml",
                limits_path=ROOT / "config" / "risk_limits.yaml",
                state_dir=tmp_path / "state",
                base_url="http://127.0.0.1:5000",
                api_key="test-key",
                transport=lambda url, payload: {},
                reader=_Reader(),
                startup_fn=lambda **kw: {"ok": True, "capital_cap": 100000.0, "reasons": []},
                settings_path=settings,
                sandbox=True,
                on_critical=lambda msg: None,
            )
        return captured

    return build


def test_live_runner_passes_cycle_caps_to_strategy_bot(recorded):
    kwargs = recorded()
    assert kwargs["cycle_portfolio_loss_ceiling"] == pytest.approx(0.05)
    assert kwargs["cycle_symbol_allocation_pct"] == pytest.approx(4.0)
    assert kwargs["cycle_loss_ceiling"] == pytest.approx(0.01)


def test_live_strategies_size_on_fixed_capital_cap(recorded):
    # equity None makes the tree path refuse every order, so the strategies must get the fixed cap.
    kwargs = recorded()
    assert kwargs["strategies"], "no strategies were built"
    for strat in kwargs["strategies"]:
        assert strat.equity == pytest.approx(100000.0)
