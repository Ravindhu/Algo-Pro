"""NSE holiday list refresh at owner dashboard login (plan docs/IMPLEMENTATION_PLAN_2026-11-29_HOLIDAY_CALENDAR.md).

When the owner signs in, the NSE holiday fetch (scripts/research/fetch_nse_holidays.py) runs if the
last successful fetch is REFRESH_DAYS old or more, or has never run.

Status: PHASE 3 IMPLEMENTED (2026-11-29, runtime check and owner-login fetch; popup UI not yet built)

Safety:
* The CSV is replaced only after the response parses and has rows for the current year.
  Years not in the response keep their old rows.
* A failure keeps the old CSV, records popup_required in the state file, and writes a CRITICAL
  system alert to the audit trail.
* Fetch never places orders. It only updates the calendar file.
"""
from __future__ import annotations

import csv
import datetime as dt
import importlib.util
import json
import os
import pathlib
from typing import Any, Callable, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
REFRESH_DAYS = 7
FIELDS = ["date", "exchange", "name"]


def _load_fetch_module(path: pathlib.Path):
    spec = importlib.util.spec_from_file_location("fetch_nse_holidays", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_state(path: pathlib.Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(path: pathlib.Path, state: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def is_due(state: Dict[str, Any], now: dt.datetime) -> bool:
    """True when there is no successful fetch on record, or it is REFRESH_DAYS old or more."""
    last = state.get("last_success")
    if not last:
        return True
    try:
        last_dt = dt.datetime.fromisoformat(str(last))
    except ValueError:
        return True
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=IST)
    return (now - last_dt) >= dt.timedelta(days=REFRESH_DAYS)


def read_rows(csv_path: pathlib.Path) -> List[Dict[str, str]]:
    if not csv_path.exists():
        return []
    with csv_path.open(newline="", encoding="utf-8") as fh:
        return [{"date": r["date"], "exchange": r.get("exchange") or "NSE", "name": r.get("name") or ""}
                for r in csv.DictReader(fh) if r.get("date")]


def merge_rows(existing: Iterable[Dict[str, str]], fetched: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Replace the old rows of every year the fetch covers. Other years are kept. One row per date."""
    fetched_years = {int(r["date"][:4]) for r in fetched}
    new = [{"date": r["date"], "exchange": "NSE",
            "name": (r.get("description") or r.get("segment") or "").strip()} for r in fetched]
    kept = [r for r in existing if int(r["date"][:4]) not in fetched_years]
    by_date: Dict[str, Dict[str, str]] = {}
    for row in kept + new:
        by_date.setdefault(row["date"], row)
    return sorted(by_date.values(), key=lambda r: r["date"])


def write_rows(csv_path: pathlib.Path, rows: List[Dict[str, str]]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = csv_path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, csv_path)


def refresh(now: dt.datetime, *, fetch_script: pathlib.Path, csv_path: pathlib.Path,
            state_path: pathlib.Path, audit_append: Callable[[str, Dict[str, Any]], None],
            payload_fn: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """Fetch, validate, merge and write. Never raises: a failure is recorded and returned."""
    state = read_state(state_path)
    try:
        mod = _load_fetch_module(fetch_script)
        payload = (payload_fn or mod.fetch_payload)()
        fetched: List[Dict[str, Any]] = []
        for year in (now.year, now.year + 1):
            fetched += mod.parse_rows(payload, year)
        if not any(int(r["date"][:4]) == now.year for r in fetched):
            raise ValueError(f"NSE response has no {now.year} trading holidays; list not changed")
        rows = merge_rows(read_rows(csv_path), fetched)
        write_rows(csv_path, rows)
        state.update({"last_success": now.isoformat(), "rows": len(rows),
                      "popup_required": False, "last_error": ""})
        write_state(state_path, state)
        audit_append("holiday_fetch", {"ok": True, "rows": len(rows)})
        return {"status": "updated", "rows": len(rows)}
    except Exception as exc:  # noqa: BLE001 - a failed refresh must never stop the dashboard
        reason = f"{type(exc).__name__}: {exc}"
        state.update({"popup_required": True, "last_error": reason[:300], "last_attempt": now.isoformat()})
        write_state(state_path, state)
        audit_append("holiday_fetch", {"ok": False, "reason": reason[:300]})
        audit_append("alert", {"level": "CRITICAL", "category": "system",
                               "message": "NSE holiday list not updated; owner must update it: " + reason[:200]})
        return {"status": "failed", "reason": reason}


def run_if_due(*, fetch_script: pathlib.Path, csv_path: pathlib.Path, state_path: pathlib.Path,
               audit_append: Callable[[str, Dict[str, Any]], None],
               now: Optional[dt.datetime] = None,
               payload_fn: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    now = now or dt.datetime.now(IST)
    if not is_due(read_state(state_path), now):
        return {"status": "fresh"}
    return refresh(now, fetch_script=fetch_script, csv_path=csv_path, state_path=state_path,
                   audit_append=audit_append, payload_fn=payload_fn)
