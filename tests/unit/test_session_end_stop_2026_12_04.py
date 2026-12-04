"""End-of-session stop rules for the runner (owner approved 2026-12-04).

  1. Open MIS after 15:15: the bot squares it off, then the runner stops (never before flat).
  2. Flat after 15:25: stop.
  3. Open CNC at 15:30 (market close): keep managing it until then, then stop with a normal overnight
     CNC notice (not a CRITICAL unmanaged-position error).
  4. Before 15:30: keep running if none of the above has triggered.
"""
import importlib.util
import pathlib
import sys
from datetime import datetime, time as dtime
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

spec = importlib.util.spec_from_file_location("session_end_runner", ROOT / "scripts" / "run" / "run_strategy_bot.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

MIS = SimpleNamespace(product="MIS")
CNC = SimpleNamespace(product="CNC")
BLANK = SimpleNamespace(product="")


def test_open_mis_keeps_running_until_bot_squares_it_off():
    assert runner.end_of_session_stop(dtime(15, 20), [MIS]) is None
    assert runner.end_of_session_stop(dtime(15, 40), [MIS], mis_squared_off=True) is None


def test_mis_squared_off_after_1515_then_stops_once_flat():
    assert runner.end_of_session_stop(dtime(15, 18), [], mis_squared_off=True) == "MIS squared off after 15:15"


def test_flat_stops_at_1525():
    assert runner.end_of_session_stop(dtime(15, 24, 59), []) is None
    assert runner.end_of_session_stop(dtime(15, 25), []) == "flat after 15:25"


def test_open_cnc_is_managed_until_1530_then_overnight_notice():
    assert runner.end_of_session_stop(dtime(15, 29, 59), [CNC]) is None
    assert runner.end_of_session_stop(dtime(15, 30), [CNC]) == runner.OVERNIGHT_CNC


def test_blank_product_counts_as_held_not_mis():
    assert runner.end_of_session_stop(dtime(15, 30), [BLANK]) == runner.OVERNIGHT_CNC


def test_before_1530_otherwise_keeps_running():
    assert runner.end_of_session_stop(dtime(10, 0), []) is None
    assert runner.end_of_session_stop(dtime(15, 24), [CNC]) is None


class _Cfg:
    vwap_poll_seconds = 1
    interval_minutes = 5


class _Bot:
    cfg = _Cfg()

    def __init__(self, positions=None):
        self.cycles = 0
        self._positions = positions or {}

    def cycle(self, now):
        self.cycles += 1


class _Audit:
    def __init__(self):
        self.rows = []

    def append(self, kind, payload):
        self.rows.append((kind, payload))


def test_loop_stops_flat_after_1525_before_cycling(tmp_path):
    bot, audit = _Bot(), _Audit()
    runner.run(bot, audit, state_dir=tmp_path, clock=lambda: datetime(2026, 12, 4, 15, 26),
               sleep=lambda s: None)
    assert bot.cycles == 0
    assert audit.rows[-1] == ("runner_stopped", {"reason": "session end: flat after 15:25", "cycles": 0})


def test_loop_keeps_managing_cnc_until_1530_then_logs_notice_not_critical(tmp_path):
    bot, audit = _Bot({"HDFC": CNC}), _Audit()
    clock = iter([datetime(2026, 12, 4, 15, 29)] + [datetime(2026, 12, 4, 15, 31)] * 20)
    runner.run(bot, audit, state_dir=tmp_path, clock=lambda: next(clock), sleep=lambda s: None)
    assert bot.cycles == 1  # cycled normally before 15:30
    kinds = [k for k, _ in audit.rows]
    assert "overnight_cnc_notice" in kinds
    assert audit.rows[-1][1]["reason"] == "session end: overnight CNC held"
    assert all("CRITICAL" not in str(p) for _, p in audit.rows)


def test_loop_keeps_running_with_open_mis_after_1530(tmp_path):
    bot, audit = _Bot({"RELIANCE": MIS}), _Audit()
    runner.run(bot, audit, state_dir=tmp_path, clock=lambda: datetime(2026, 12, 4, 15, 45),
               sleep=lambda s: None, max_cycles=2)
    assert bot.cycles == 2
    assert all(kind != "runner_stopped" for kind, _ in audit.rows)


def test_loop_before_1530_keeps_running(tmp_path):
    bot, audit = _Bot(), _Audit()
    runner.run(bot, audit, state_dir=tmp_path, clock=lambda: datetime(2026, 12, 4, 10, 0),
               sleep=lambda s: None, max_cycles=2)
    assert bot.cycles == 2


def test_session_end_false_disables_the_rules(tmp_path):
    bot, audit = _Bot(), _Audit()
    runner.run(bot, audit, state_dir=tmp_path, clock=lambda: datetime(2026, 12, 4, 16, 0),
               sleep=lambda s: None, max_cycles=1, session_end=False)
    assert bot.cycles == 1
