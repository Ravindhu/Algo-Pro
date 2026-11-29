"""Turn Full Auto ON or OFF from the owner's PC (plan: docs/IMPLEMENTATION_PLAN_2026-11-29_AUTOSTART.md, item C).

    .venv\\Scripts\\python.exe scripts\\ops\\full_auto_switch.py --status
    .venv\\Scripts\\python.exe scripts\\ops\\full_auto_switch.py --on
    .venv\\Scripts\\python.exe scripts\\ops\\full_auto_switch.py --off

Full Auto runs the daily SANDBOX start (08:45-15:10 IST, weekdays) inside the dashboard process.
It never places real-money orders. Same effect as the dashboard switch; the actor is recorded
as local-shell:<user> in the audit log. Agents must not run --on on a machine they do not own.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from quant.core import autostart  # noqa: E402

AUDIT = ROOT / "data" / "paper" / "audit.jsonl"
STATE = ROOT / "data" / "full_auto" / "state.json"
PID = ROOT / "data" / "run" / "engine.pid"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Full Auto switch (sandbox daily start).")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true", help="show the switch (read only)")
    group.add_argument("--on", action="store_true", help="turn Full Auto ON")
    group.add_argument("--off", action="store_true", help="turn Full Auto OFF and stop the engine")
    parser.add_argument("--state-file", type=Path, default=STATE)
    parser.add_argument("--audit-file", type=Path, default=AUDIT)
    parser.add_argument("--pid-file", type=Path, default=PID)
    args = parser.parse_args(argv)

    if args.status:
        print(autostart.full_auto_status(args.state_file))
        return 0
    actor = "local-shell:" + getpass.getuser()
    result = autostart.set_full_auto(args.on, actor=actor, audit_path=args.audit_file,
                                     state_path=args.state_file, pid_path=args.pid_file)
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
