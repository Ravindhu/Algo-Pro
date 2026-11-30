"""Holiday calendar refresh from the OpenAlgo market calendar (plan docs/IMPLEMENTATION_PLAN_2026-11-29_HOLIDAY_CALENDAR.md).

Status: PHASE 3 IMPLEMENTED (2026-11-29). Source changed to OpenAlgo's holiday API (owner decision).

At owner dashboard login the refresh runs when the last successful refresh is REFRESH_DAYS old or more,
or has never run. It asks OpenAlgo POST /api/v1/market/holidays for the current and next year.

Closures used: holiday_type TRADING_HOLIDAY with NSE in closed_exchanges. SPECIAL_SESSION (for example
Muhurat trading) is NOT a closure, so it is skipped.

Safety:
* The CSV is replaced only after OpenAlgo answers with status success and the current year has
  closure rows. A year the answer does not cover keeps its old rows.
* A failure keeps the old CSV, records popup_required in the state file, and writes a CRITICAL
  system alert to the audit trail. Nothing here places orders.
* The API key is read only when a request is made and is never written to the state or audit files.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import pathlib
from typing import Any, Callable, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
REFRESH_DAYS = 7
FIELDS = ["date", "exchange", "name"]
HOLIDAY_PATH = "/api/v1/market/holidays"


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
    """True when there is no successful refresh on record, or it is REFRESH_DAYS old or more."""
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


def closure_rows(response: Dict[str, Any], year: int) -> List[Dict[str, str]]:
    """NSE trading closures for `year` from an OpenAlgo holiday answer. Other types are skipped."""
    rows: List[Dict[str, str]] = []
    for entry in response.get("data") or []:
        try:
            day = dt.date.fromisoformat(str(entry.get("date") or "")[:10])
        except ValueError:
            continue
        if day.year != year:
            continue
        if str(entry.get("holiday_type") or "").upper() != "TRADING_HOLIDAY":
            continue
        exchanges = entry.get("closed_exchanges") or []
        if isinstance(exchanges, str):
            exchanges = [exchanges]
        if "NSE" not in {str(x).upper() for x in exchanges}:
            continue
        rows.append({"date": day.isoformat(), "exchange": "NSE",
                     "name": str(entry.get("description") or "").strip()})
    return rows


def read_rows(csv_path: pathlib.Path) -> List[Dict[str, str]]:
    if not csv_path.exists():
        return []
    with csv_path.open(newline="", encoding="utf-8") as fh:
        return [{"date": r["date"], "exchange": r.get("exchange") or "NSE", "name": r.get("name") or ""}
                for r in csv.DictReader(fh) if r.get("date")]


def merge_rows(existing: Iterable[Dict[str, str]], fetched: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Replace the old rows of every year the answer covers. Other years are kept. One row per date."""
    fetched_years = {int(r["date"][:4]) for r in fetched}
    kept = [r for r in existing if int(r["date"][:4]) not in fetched_years]
    by_date: Dict[str, Dict[str, str]] = {}
    for row in kept + fetched:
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


def refresh(now: dt.datetime, *, base_url: str, api_key_provider: Callable[[], str],
            csv_path: pathlib.Path, state_path: pathlib.Path,
            audit_append: Callable[[str, Dict[str, Any]], None],
            transport: Optional[Callable[..., Dict[str, Any]]] = None,
            payload_fn: Optional[Callable[[int], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Ask OpenAlgo, validate, merge and write. Never raises: a failure is recorded and returned.

    ``payload_fn(year)`` replaces the HTTP call in tests. The API key is never put in a result or log.
    """
    state = read_state(state_path)
    try:
        fetched: List[Dict[str, str]] = []
        if payload_fn is None:
            if transport is None:
                raise ValueError("no HTTP transport given to the holiday refresh")
            api_key = api_key_provider()
            url = base_url.rstrip("/") + HOLIDAY_PATH
        for year in (now.year, now.year + 1):
            if payload_fn is not None:
                answer = payload_fn(year)
            else:
                answer = transport(url, {"apikey": api_key, "year": year})
            if not isinstance(answer, dict) or answer.get("status") != "success":
                raise ValueError(f"OpenAlgo holiday answer for {year} was not a success")
            fetched += closure_rows(answer, year)
        if not any(int(r["date"][:4]) == now.year for r in fetched):
            raise ValueError(f"OpenAlgo has no {now.year} NSE trading closures; list not changed")
        rows = merge_rows(read_rows(csv_path), fetched)
        write_rows(csv_path, rows)
        state.update({"last_success": now.isoformat(), "rows": len(rows),
                      "popup_required": False, "last_error": ""})
        write_state(state_path, state)
        audit_append("holiday_fetch", {"ok": True, "rows": len(rows), "source": "openalgo"})
        return {"status": "updated", "rows": len(rows)}
    except Exception as exc:  # noqa: BLE001 - a failed refresh must never stop the dashboard
        reason = f"{type(exc).__name__}: {exc}"[:300]
        state.update({"popup_required": True, "last_error": reason, "last_attempt": now.isoformat()})
        try:
            write_state(state_path, state)
        except Exception:  # noqa: BLE001 - best-effort: a state write error must not escape the thread
            pass
        # Audit + alert are best-effort. A failure to log (e.g. a contended or corrupt
        # audit file) must NOT escape this function: refresh() advertises "never raises"
        # and runs in a daemon thread, where an escape becomes an unhandled-thread error.
        try:
            audit_append("holiday_fetch", {"ok": False, "reason": reason})
            audit_append("alert", {"level": "CRITICAL", "category": "system",
                                   "message": "NSE holiday list not updated from OpenAlgo; owner must check: " + reason[:200]})
        except Exception:  # noqa: BLE001 - logging a failure must never become a failure
            pass
        return {"status": "failed", "reason": reason}


def run_if_due(*, base_url: str, api_key_provider: Callable[[], str], csv_path: pathlib.Path,
               state_path: pathlib.Path, audit_append: Callable[[str, Dict[str, Any]], None],
               now: Optional[dt.datetime] = None,
               transport: Optional[Callable[..., Dict[str, Any]]] = None,
               payload_fn: Optional[Callable[[int], Dict[str, Any]]] = None,
               force: bool = False) -> Dict[str, Any]:
    """Refresh the CSV. force=True (owner login, owner decision 2026-11-29) refreshes every time."""
    now = now or dt.datetime.now(IST)
    if not force and not is_due(read_state(state_path), now):
        return {"status": "fresh"}
    return refresh(now, base_url=base_url, api_key_provider=api_key_provider, csv_path=csv_path,
                   state_path=state_path, audit_append=audit_append, transport=transport,
                   payload_fn=payload_fn)
