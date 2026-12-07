"""Home-page data: screener list and portfolio analysis (TWRR, Sharpe, drawdown).

Read-only. Nothing here sends orders or writes files.

* Screener list: the Blue Engine screener's last saved run
  (``engines/screener/last_screen.json``, written by its CLI with ``--save``).
  A BSE-linked row is a bare 6-digit security code; its company name is filled
  from the BSE/NSE symbol master so the dashboard shows a name, not a number.
* Portfolio analysis (REAL money): the Blue Engine NAV store, built from the broker's view of the live book, read through
  ``quant.engines.portfolio.risk_report.report``, the same code the desk uses.

A missing file, too few NAV rows, or a Blue Engine import error gives an empty
state with a short note. It never raises into the dashboard poll.

Flow stage: Dashboard
Status: PHASE 3 IMPLEMENTED (read-only; no order path)
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[3]
# The screener CLI writes ``--save`` output next to itself; ``data/screened/`` is the
# path the dashboard's RUN SCREENER button and the ops scripts use. Reading only the
# first made the panel report "not run" while a full 14-row screen sat on disk.
SCREEN_PATHS = (
    ROOT / "data" / "screened" / "last_screen.json",
    ROOT / "src" / "quant" / "engines" / "screener" / "last_screen.json",
)
MAX_ROWS = 600       # = screener max_symbols, so every screened row shows (was 250, 2026-12-07)
CACHE_S = 60.0       # the NAV store changes once a day; no need to re-read every poll

_analysis_cache: Dict[str, Any] = {"at": None, "value": None}


def _latest_screen_path() -> Path:
    """Newest existing screen file, or the primary path when none exists (state=not_run).

    "Newest" is judged by the file's ``as_of`` stamp when it has one, and by its modification
    time otherwise (audit 2026-11-26). Picking by mtime alone let the admin show ``last_screen.json``
    - the hour-old selection, with no band or surveillance filter applied - simply because it had
    been written a moment later than the fresh ``latest.json``. The panel then reported names the
    bot had already refused to trade.
    """
    found = [p for p in SCREEN_PATHS if p.is_file()]
    if not found:
        return SCREEN_PATHS[0]
    return max(found, key=_screen_clock)


def _screen_clock(path: Path) -> float:
    """Sort key: the file's ``as_of`` as a timestamp, else its mtime. Never raises."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        stamp = str((payload or {}).get("as_of") or "").strip()
        if stamp:
            return datetime.fromisoformat(stamp).timestamp()
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def hide_screener_names(view: Dict[str, Any], use_screener: bool) -> Dict[str, Any]:
    """Panel view for the A switch (owner request 2026-11-30).

    A on: the view is returned unchanged. A off: only manual rows stay; Screener.in names are
    hidden. The saved screen itself is not touched (it is still received and kept fresh).
    """
    if use_screener:
        return view
    manual = [r for r in view.get("rows", []) if r.get("status") == "manual"]
    hidden = int(view.get("count", 0)) - len([r for r in view.get("rows", []) if r.get("status") == "manual"])
    out = dict(view)
    out["rows"] = manual
    out["count"] = len(manual)
    out["hidden_count"] = max(0, hidden)
    out["state"] = "hidden" if not manual else "ok"
    out["note"] = "Screener.in names are hidden (A is off). They are still received." if view.get("state") != "not_run" else view.get("note", "")
    return out


def read_screener(path: Optional[Path] = None, *,
                  ticker_fn: Optional[Callable[[str], Optional[str]]] = None) -> Dict[str, Any]:
    """The selected names from the last screener run, or an empty state.

    Each row shows the broker's own ticker (the OpenAlgo symbol) and the price. A
    6-digit BSE code is translated with the OpenAlgo symbol module (``ticker_fn``,
    default ``openalgo_bse_lookup``). A code the module cannot translate gives an
    empty ticker, so the dashboard never shows a bare number. Company names are not shown.
    """
    _ensure_engines_path()
    from quant.data.bse_symbol import openalgo_bse_lookup
    lookup = openalgo_bse_lookup if ticker_fn is None else ticker_fn
    path = _latest_screen_path() if path is None else Path(path)
    if not path.is_file():
        return {"state": "not_run", "as_of": None, "source": None, "count": 0, "rows": [],
                "note": "No screener output yet."}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "error", "as_of": None, "source": None, "count": 0, "rows": [],
                "note": "Screener file could not be read."}
    results = payload.get("results") if isinstance(payload, dict) else None
    if results is None and isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        # The scraper writes the engine's own shape: {ok, data: {results}} (2026-11-27).
        results = payload["data"].get("results")
    results = results if isinstance(results, list) else []
    selected = [r for r in results if isinstance(r, dict) and r.get("selected")]
    # Owner request 2026-11-27: manual symbols first, then the Screener.in names (stable order).
    selected.sort(key=lambda r: 0 if r.get("source") == "manual" else 1)
    rows: List[Dict[str, Any]] = [{
        "symbol": _ticker_for(str(r.get("symbol") or ""), lookup),
        "status": "manual" if r.get("source") == "manual" else "selected",
        "reason": str(r.get("reason") or "")[:120],
        "price": _price(r),
    } for r in selected[:MAX_ROWS]]
    return {"state": "ok" if rows else "empty",
            "as_of": payload.get("as_of") if isinstance(payload, dict) else None,
            "source": str(payload.get("source") or "")[:120] if isinstance(payload, dict) else None,
            "count": len(selected), "rows": rows,
            "note": "" if rows else "The last screener run selected no names."}


BOT_SCREEN_PATH = ROOT / "data" / "screened" / "latest.json"


def bot_screen(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """The bot's own screen (``latest.json``), keyed by symbol, in the bot's trigger order.

    The bot rebuilds this file every cycle with a fresh broker LTP and keeps the rows in the
    order it trades them (``read_screen`` in strategy_bot). The Screener.in run saves no price,
    so the panel reads both price and order from here. Missing or unreadable gives {}.
    """
    target = BOT_SCREEN_PATH if path is None else Path(path)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    as_of = str(payload.get("as_of") or "")[:40] or None
    out: Dict[str, Dict[str, Any]] = {}
    for index, row in enumerate(payload.get("results") or []):
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").strip().upper()
        if symbol and symbol not in out:
            out[symbol] = {"order": index, "price": _price(row), "as_of": as_of}
    return out


def arrange_candidates(view: Dict[str, Any], manual: List[str],
                       bot: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Screener panel rows in the bot's trigger order (owner request 2026-12-04).

    * Each row gets the bot's live price when the bot has one. The saved Screener.in price is the fallback.
    * Owner manual symbols are always listed, even when the Screener.in run does not name them.
    * Rows the bot has not seen today go after the bot rows, keeping their own order.
    """
    rows = [dict(r) for r in view.get("rows", [])]
    manual_set = {str(s).strip().upper() for s in manual if str(s).strip()}
    listed = {r.get("symbol") for r in rows}
    for row in rows:
        if row.get("symbol") in manual_set:
            row["status"] = "manual"
    added = 0
    for symbol in manual:
        ticker = str(symbol).strip().upper()
        if ticker and ticker not in listed:
            rows.append({"symbol": ticker, "status": "manual", "reason": "", "price": None})
            listed.add(ticker)
            added += 1
    for row in rows:
        seen = bot.get(row.get("symbol") or "")
        if seen and seen.get("price") is not None:
            row["price"] = seen["price"]
            row["price_as_of"] = seen.get("as_of")
    rows.sort(key=lambda r: (0, bot[r["symbol"]]["order"]) if r.get("symbol") in bot else (1, 0))
    out = dict(view)
    out["rows"] = rows[:MAX_ROWS]
    out["count"] = int(view.get("count", 0)) + added
    if rows and view.get("state") in ("not_run", "empty", "error"):
        out["state"] = "ok"
        out["note"] = ""
    return out


def _ticker_for(symbol: str, lookup: Callable[[str], Optional[str]]) -> str:
    """Broker ticker for a screener symbol. NSE symbols pass through unchanged.

    A 6-digit BSE code goes through ``lookup`` (OpenAlgo symbol master). Any failure or
    unknown code gives "" (fail closed): the row shows a dash, never the number.
    """
    from quant.data.bse_symbol import is_bse_code
    text = (symbol or "").strip().upper()[:20]
    if not text:
        return ""
    if not is_bse_code(text):
        return text
    try:
        resolved = lookup(text)
    except Exception:  # noqa: BLE001 - display only; a failed lookup is not an error
        return ""
    return str(resolved or "").strip().upper()[:20]


def _price(row: Dict[str, Any]) -> Optional[float]:
    """Current price, rounded; None when absent.

    Owner 2026-11-30: the broker price saved with the candidate (last traded, else previous close)
    comes first, so the panel shows a real price after market hours too. The Screener.in CMP is the fallback.
    """
    metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
    for value in (row.get("price"), metrics.get("current_price", row.get("current_price"))):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            continue
        return round(float(value), 2)
    return None


def _pct(value: Any) -> Optional[float]:
    """Fraction to percent, rounded; None stays None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(float(value) * 100.0, 2)


def _ensure_engines_path() -> None:
    """The engine lives at ``quant.engines``, so the ``src`` folder must be on sys.path."""
    import sys
    entry = str(ROOT / "src")
    if entry not in sys.path:
        sys.path.append(entry)


def _load_nav_rows() -> List[Dict[str, Any]]:
    _ensure_engines_path()
    from quant.engines.portfolio import tracker  # imported here: heavy, and optional at runtime
    return tracker.read_nav(months=12)


def portfolio_analysis(*, now: Optional[float] = None,
                       rows_fn: Callable[[], List[Dict[str, Any]]] = _load_nav_rows) -> Dict[str, Any]:
    """TWRR, annualised return, Sharpe and max drawdown from the Blue Engine NAV store (cached 60 s)."""
    clock = time.time() if now is None else now
    if _analysis_cache["at"] is not None and clock - _analysis_cache["at"] < CACHE_S:
        return _analysis_cache["value"]
    value = _compute_analysis(rows_fn)
    _analysis_cache.update(at=clock, value=value)
    return value


def _compute_analysis(rows_fn: Callable[[], List[Dict[str, Any]]]) -> Dict[str, Any]:
    try:
        _ensure_engines_path()
        from quant.engines.portfolio.risk_report import report
    except Exception as exc:  # name the error type only
        return {"state": "unavailable", "note": f"Blue Engine not importable ({type(exc).__name__})"}
    try:
        rows = rows_fn()
    except Exception as exc:
        return {"state": "unavailable", "note": f"NAV store not readable ({type(exc).__name__})"}
    path = [{"date": str(r.get("date"))[:10], "nav": float(r["nav"])} for r in rows
            if isinstance(r.get("nav"), (int, float)) and not isinstance(r.get("nav"), bool)][-260:]
    if len(rows) < 2:
        return {"state": "needs_nav", "nav_rows": len(rows), "nav_path": path,
                "note": "Needs at least two daily NAV rows from the Blue Engine portfolio."}
    try:
        rep = report(rows)
    except Exception as exc:
        return {"state": "unavailable", "note": f"Analysis failed ({type(exc).__name__})"}
    summary = (rep.get("performance") or {}).get("summary") or {}
    return {
        "state": "ok",
        "nav_rows": len(rows),
        "days": rep.get("n_returns"),
        "twrr_pct": _pct(summary.get("twrr")),
        "annual_return_pct": _pct(summary.get("annual_return")),
        "sharpe": summary.get("sharpe") if isinstance(summary.get("sharpe"), (int, float)) else None,
        "max_drawdown_pct": _pct(summary.get("max_drawdown")),
        "nav_path": path,
        "note": "",
    }
