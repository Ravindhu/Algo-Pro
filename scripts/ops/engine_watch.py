r"""engine_watch.py - read-only watcher for the live trading engine.

It never starts, stops, or changes the engine, the kill switch, or any order. It only reads:

    data/bot_live/audit.jsonl        the bot's audit trail (one row per event)
    data/bot_live/kill.json          kill switch state
    data/run/*.lock                  which supervisor / bot process holds the chain
    data/run/engine.pid              the supervisor PID the dashboard uses

WHAT IT FLAGS
-------------
CRITICAL  kill switch active; a lock says the chain is alive but the PID is dead;
          the audit trail has gone silent during NSE hours; a strategy_error; a failed
          startup reconciliation; open positions unmanaged; an alert at CRITICAL level.
WARN      a symbol with repeated "no fresh bars" (feed problem); repeated HTF "stale" bars;
          entries blocked; an alert at WARN level.

USAGE
-----
    python scripts/ops/engine_watch.py                   # one report, exit 0 ok / 1 warn / 2 critical
    python scripts/ops/engine_watch.py --follow          # poll every 60 s, print only new findings
    python scripts/ops/engine_watch.py --follow --interval 30 --minutes 10

Findings are also appended to Temp/run/engine_watch.log in --follow mode.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "data" / "bot_live" / "audit.jsonl"
KILL = ROOT / "data" / "bot_live" / "kill.json"
LOCKS = {"supervisor": ROOT / "data" / "run" / "supervisor.lock",
         "bot": ROOT / "data" / "run" / "bot.lock"}
LOG = ROOT / "Temp" / "run" / "engine_watch.log"

IST = ZoneInfo("Asia/Kolkata")
SILENT_AFTER = timedelta(minutes=5)     # no audit row for this long during NSE hours = silent engine
REPEAT_NO_BARS = 3                      # same symbol with "no fresh bars" this often in the window
REPEAT_HTF_STALE = 5                    # HTF "stale" cycle lines in the window

Finding = Tuple[str, str]               # (level, message)


def _parse_ts(text: str) -> Optional[datetime]:
    try:
        ts = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def read_audit(path: Path = AUDIT, since: Optional[datetime] = None) -> List[dict]:
    """Audit rows at or after ``since`` (all rows when None). Bad lines are skipped, never fatal."""
    if not path.is_file():
        return []
    rows: List[dict] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            ts = _parse_ts(row.get("ts", ""))
            if ts is None or (since is not None and ts < since):
                continue
            row["_ts"] = ts
            rows.append(row)
    return rows


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def lock_pid(path: Path) -> Optional[int]:
    try:
        match = re.search(r"pid=(\d+)", path.read_text(encoding="utf-8"))
    except OSError:
        return None
    return int(match.group(1)) if match else None


def in_nse_hours(now: datetime) -> bool:
    local = now.astimezone(IST)
    return local.weekday() < 5 and dtime(9, 15) <= local.time() <= dtime(15, 30)


def analyze(now: datetime, minutes: int, audit: Path = AUDIT, kill: Path = KILL,
            locks: Dict[str, Path] = LOCKS) -> List[Finding]:
    findings: List[Finding] = []

    # --- processes and kill switch
    for name, path in locks.items():
        pid = lock_pid(path)
        if pid is not None and not pid_alive(pid):
            findings.append(("CRITICAL", f"{name} lock says pid {pid} but the process is gone"))
    try:
        kill_state = json.loads(kill.read_text(encoding="utf-8"))
        if kill_state.get("active"):
            findings.append(("CRITICAL", f"kill switch ACTIVE: {kill_state.get('reason') or 'no reason'}"))
    except (OSError, ValueError):
        pass

    # --- audit trail freshness
    all_rows = read_audit(audit)
    if all_rows:
        last = all_rows[-1]["_ts"]
        if in_nse_hours(now) and now - last > SILENT_AFTER:
            findings.append(("CRITICAL", f"audit silent for {int((now - last).total_seconds() // 60)} min "
                                         "during NSE hours"))

    window = read_audit(audit, since=now - timedelta(minutes=minutes))
    kinds = Counter(r.get("kind") for r in window)
    for row in window:
        kind, payload = row.get("kind"), row.get("payload") or {}
        if kind == "strategy_error":
            findings.append(("CRITICAL", f"strategy_error {payload.get('strategy')}/{payload.get('symbol')}: "
                                         f"{payload.get('error')}"))
        elif kind == "positions_unmanaged":
            findings.append(("CRITICAL", f"{payload.get('count')} position(s) unmanaged"))
        elif kind == "alert":
            level = str(payload.get("level", "WARN")).upper()
            findings.append(("CRITICAL" if level == "CRITICAL" else "WARN", f"alert: {payload.get('message')}"))
    recon = [r for r in window if r.get("kind") == "startup_recon"]
    for row in recon:
        status = (row.get("payload") or {}).get("status")
        if status not in ("match", None):
            findings.append(("CRITICAL", f"startup recon status '{status}'"))

    no_bars = Counter((r.get("payload") or {}).get("symbol") for r in window
                      if r.get("kind") == "symbol_skipped"
                      and (r.get("payload") or {}).get("reason") == "no fresh bars")
    for sym, count in no_bars.items():
        if count >= REPEAT_NO_BARS:
            findings.append(("WARN", f"{sym}: no fresh bars {count}x in {minutes} min (feed problem)"))

    htf_stale = Counter((r.get("payload") or {}).get("symbol") for r in window
                        if r.get("kind") == "cycle_status"
                        and (r.get("payload") or {}).get("feed_reason") == "htf:stale")
    if sum(htf_stale.values()) >= REPEAT_HTF_STALE:
        names = ", ".join(sorted(s for s in htf_stale if s))
        findings.append(("WARN", f"HTF bars stale {sum(htf_stale.values())}x in {minutes} min: {names}"))

    if kinds.get("entries_blocked"):
        findings.append(("WARN", f"entries blocked {kinds['entries_blocked']}x in {minutes} min"))
    return findings


def report(now: datetime, minutes: int) -> Tuple[List[Finding], int]:
    findings = analyze(now, minutes)
    code = 0
    if any(level == "WARN" for level, _ in findings):
        code = 1
    if any(level == "CRITICAL" for level, _ in findings):
        code = 2
    return findings, code


def _emit(stamp: str, findings: List[Finding]) -> None:
    for level, message in findings:
        line = f"{stamp} {level:<8} {message}"
        print(line, flush=True)
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            with LOG.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--follow", action="store_true", help="keep watching; print only new findings")
    parser.add_argument("--interval", type=int, default=60, help="seconds between checks in --follow")
    parser.add_argument("--minutes", type=int, default=15, help="look-back window for repeat checks")
    args = parser.parse_args()

    if not args.follow:
        now = datetime.now(timezone.utc)
        findings, code = report(now, args.minutes)
        if not findings:
            print(f"OK  no findings in last {args.minutes} min")
        _emit(now.astimezone(IST).strftime("%H:%M:%S"), findings)
        return code

    seen: set = set()
    while True:
        now = datetime.now(timezone.utc)
        findings, _ = report(now, args.minutes)
        fresh = [f for f in findings if f not in seen]
        seen = set(findings)  # a finding that clears and returns is reported again
        _emit(now.astimezone(IST).strftime("%H:%M:%S"), fresh)
        time.sleep(max(5, args.interval))


if __name__ == "__main__":
    sys.exit(main())
