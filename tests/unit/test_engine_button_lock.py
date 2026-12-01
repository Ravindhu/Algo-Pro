"""START ENGINE button: locked and red while the engine runs, green and enabled when stopped.

Owner request 2026-12-01. These are static checks on the dashboard page, so they run without a
browser or a broker.
"""
from __future__ import annotations

import re
from pathlib import Path

PAGE = (Path(__file__).resolve().parents[2] / "dashboard" / "main_dashboard.html").read_text(encoding="utf-8")


def test_running_state_is_red_and_not_clickable():
    css = re.search(r"button#engstart\.running\s*\{([^}]*)\}", PAGE)
    assert css, "running (locked) style for START ENGINE is missing"
    assert "var(--bad)" in css.group(1)
    assert "cursor: not-allowed" in css.group(1)


def test_stopped_state_is_green_by_default():
    css = re.search(r"button#engstart\s*\{([^}]*)\}", PAGE)
    assert css and "background: var(--ok)" in css.group(1)


def test_button_is_disabled_exactly_while_the_engine_runs():
    assert '$("engstart").disabled = running;' in PAGE


def test_locked_button_explains_how_to_unlock():
    assert "Locked: the engine is running. Press STOP first" in PAGE
