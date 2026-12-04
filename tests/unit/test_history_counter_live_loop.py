"""The live runner's loop closes the history-call counter once per cycle (2026-12-04).

Without this, the live process never wrote a history_feed audit entry: the live path runs run() in
scripts/run/run_strategy_bot.py, not StrategyBot.run_loop.
"""
import importlib.util
import pathlib
import sys
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

spec = importlib.util.spec_from_file_location("paper_runner_history", ROOT / "scripts" / "run" / "run_strategy_bot.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class _Cfg:
    vwap_poll_seconds = 1
    interval_minutes = 0  # no wait between cycles in tests


class _Bot:
    cfg = _Cfg()

    def __init__(self):
        self.cycles = 0
        self.closed = 0

    def cycle(self, now):
        self.cycles += 1

    def close_history_cycle(self):
        self.closed += 1


class _Audit:
    def __init__(self):
        self.rows = []

    def append(self, kind, payload):
        self.rows.append(kind)


def test_each_cycle_closes_the_history_counter(tmp_path):
    bot = _Bot()
    runner.run(bot, _Audit(), state_dir=tmp_path, clock=lambda: datetime(2026, 12, 4, 10, 0),
               sleep=lambda s: None, max_cycles=3)
    assert bot.cycles == 3
    assert bot.closed == 3


def test_a_bot_without_the_counter_still_runs(tmp_path):
    class Plain:
        cfg = _Cfg()

        def __init__(self):
            self.cycles = 0

        def cycle(self, now):
            self.cycles += 1

    bot = Plain()
    runner.run(bot, _Audit(), state_dir=tmp_path, clock=lambda: datetime(2026, 12, 4, 10, 0),
               sleep=lambda s: None, max_cycles=2)
    assert bot.cycles == 2
