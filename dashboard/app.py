"""FastAPI dashboard. Reads the paper ledger, audit log and kill switch. Never sends orders.

Writes need the signed-in owner account (no API token; login key is auto-created, 2026-11-12):
    POST /api/limits       save user-set risk limits
    POST /api/kill/trip    block new entries (reason required, audited)
    POST /api/kill/reset   clear the kill switch (reason required, audited)
Reads: GET /api/overview, /api/positions, /api/events, /api/health, /api/kill.
Portfolio header: GET /api/portfolio reads broker holdings through OpenAlgo (read-only, 30 s cache, decision 0032).

Run (after installing requirements, on the owner's machine):
    python dashboard/app.py            # serves http://127.0.0.1:8050
Flow stage: Dashboard
Status: PHASE 3 IMPLEMENTED (paper data only; FastAPI imported at run time)
Data logic: src/quant/reporting/dashboard_data.py
"""
# No `from __future__ import annotations` here: FastAPI reads route annotations
# from module globals, and `Request` is a local name inside create_app.
import hmac
import json
import os
import platform
import sys
import threading
import time
from pathlib import Path
from typing import Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from quant.audit.log import AuditLog  # noqa: E402
from quant.core.config import RiskLimits  # noqa: E402
from quant.core.env import load_env_file  # noqa: E402
from quant.core.limits_store import apply_limit_updates, validate_limit_updates  # noqa: E402
from quant.monitor.ledger import Ledger  # noqa: E402
from quant.reporting.dashboard_data import build_overview  # noqa: E402
from quant.reporting.flow_status import node_statuses  # noqa: E402
from quant.core.setup_store import apply_setup_updates, load_mtf_borrowed, read_setup  # noqa: E402
from quant.reporting.portfolio_view import apply_margin, capital_block  # noqa: E402
from quant.execution.mstock_funds import read_mtf  # noqa: E402
from quant.core.setup_store import BUDGET_OWNED_LIMITS, SETUP_LIMIT_KEYS  # noqa: E402
from quant.core import recommendations as recs  # noqa: E402
from quant.risk.kill_switch import KillSwitch  # noqa: E402
from quant.core.trading_mode import request_mode, trading_mode_status  # noqa: E402
from quant.core.calendar import TradingCalendar  # noqa: E402
from quant.monitor.paper_loop import loop_status, now_ist, session_reason, spawn_loop, start_loop, stop_loop  # noqa: E402
from quant.core import dashboard_accounts as accounts  # noqa: E402
from quant.core import engine_control  # noqa: E402
from quant.core import env_editor  # noqa: E402
from quant.core import key_rotation  # noqa: E402
from quant.core.broker_signin import login_after_signin  # noqa: E402
from quant.reporting.feed_status import FeedProbeCache  # noqa: E402
from quant.core import schedule_settings as sched  # noqa: E402
from quant.execution.openalgo_client import OpenAlgoClient, http_transport  # noqa: E402
from quant.reporting.portfolio_view import HoldingsReader  # noqa: E402
from quant.execution.order_details import OrderDetailStore  # noqa: E402
from quant.reporting import home_view  # noqa: E402
from quant.reporting import notifications
from quant.data import manual_symbols, source_mode  # noqa: E402

REASON_MAX = 200
ACTOR = "dashboard-api"

MANUAL_SYMBOLS_PATH = ROOT / "data" / "screened" / "manual_symbols.json"
SOURCE_MODE_PATH = ROOT / "data" / "screened" / "source_mode.json"
DEFAULT_PATHS = {
    "ledger": ROOT / "data" / "paper" / "ledger.jsonl",
    "audit": ROOT / "data" / "paper" / "audit.jsonl",
    "kill": ROOT / "data" / "paper" / "kill_switch.json",
    "bot_kill": ROOT / "data" / "bot" / "kill.json",          # paper strategy bot (run_strategy_bot.py)
    "live_kill": ROOT / "data" / "bot_live" / "kill.json",    # live strategy bot (run_strategy_bot_live.py)
    "order_details": ROOT / "data" / "bot_live" / "order_details.json",  # per-order strategy/risk/levels (live bot)
    "bot_audits": (ROOT / "data" / "bot_live" / "audit.jsonl",   # bot audit trails read for the Notification tab
                   ROOT / "data" / "bot" / "audit.jsonl"),
    "limits": ROOT / "config" / "risk_limits.yaml",
    "settings": ROOT / "config" / "settings.yaml",
    "strategies": ROOT / "config" / "strategies",
    "page": ROOT / "dashboard" / "main_dashboard.html",  # main dashboard (decision 0027)
    "full_auto_state": ROOT / "data" / "full_auto" / "state.json",   # Full Auto switch + last run (2026-11-27)
    "pnl_state": ROOT / "data" / "bot_live" / "pnl_state.json",      # live/sandbox bot daily P&L (report input)
    "reports": ROOT / "data" / "reports",                             # day-end reports (JSON + Markdown)
    "flow": ROOT / "dashboard" / "assets" / "flow_svg.js",
    "loop": ROOT / "data" / "paper" / "loop",
    "holidays": ROOT / "config" / "calendar" / "holidays.csv",
    "mode_state": ROOT / "data" / "mode.json",          # requested mode (decision 0030)
    "schedule": ROOT / "data" / "schedule_settings.json",
    "users": ROOT / "data" / "dashboard_users.json",
    "recs": ROOT / "data" / "paper" / "recommendations.json",  # agent recommendations (Part B 1)
    "session_secret": ROOT / "data" / "session_secret.key",  # login signing key, created on first start
    "api_token": ROOT / "data" / "dashboard_api_token.key",  # DASHBOARD_API_TOKEN value; rotated like the login key (no route reads it yet)
}
LOOP_INTERVAL_S = 60  # paper loop cycle (decision 0029)
#: Feed card probe (decision 0033): one quote call cached for 30 s.
FEED_PROBE = FeedProbeCache()

API_INDEX = {
    "service": "Algo-Pro dashboard",
    "page": "/ui",
    "endpoints": [
        "/api/overview", "/api/positions", "/api/events", "/api/health", "/api/kill", "/api/setup",
        "POST /api/limits (token)", "POST /api/kill/trip (token)", "POST /api/kill/reset (token)",
        "POST /api/setup (token)", "/api/trading-mode", "POST /api/trading-mode (token)",
        "/api/loop", "POST /api/loop/start (token)", "POST /api/loop/stop (token)",
        "/api/portfolio", "/api/infrastructure", "/api/account",
        "POST /api/account/login", "POST /api/account/signup", "POST /api/account/logout",
        "POST /api/account/forgot-password", "POST /api/account/reset-password",
        "POST /api/account/change-password (account)", "POST /api/account/avatar (account)",
        "POST /api/account/totp/enroll (owner)", "GET /api/account/totp (owner)",
        "POST /api/account/totp/remove (owner)",
        "/api/schedule", "POST /api/schedule (token or account)",
        "/api/engine", "POST /api/engine/start (token or account)",
        "POST /api/screener/session (owner; saves the Screener.in sessionid to .env, value never returned)",
        "/api/flow/recommendations", "POST /api/flow/apply (owner; loosening needs the typed phrase)",
    ],
}


def load_or_create_secret(path: Path) -> str:
    """The login signing key. Created once with a random value and reused on every start.

    The file is written owner-read-only (0600). Nothing needs to be typed in.
    """
    import secrets

    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_urlsafe(48)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(value)
    return value


def kill_switches(paths) -> list:
    """Every kill file that stops a running engine: paper runner, paper bot and live bot (2026-11-15).

    A STOP writes all three. A RESET clears all three. The overview shows ON if any is ON.
    """
    return [KillSwitch(paths[k]) for k in ("kill", "bot_kill", "live_kill") if k in paths]


def kill_state(paths) -> dict:
    """{"active", "reason"} for the dashboard: ON when any engine's kill file is ON."""
    active = [s for s in kill_switches(paths) if s.active]
    return {"active": bool(active), "reason": "; ".join(s.reason for s in active)}


def read_settings(path: Path) -> Dict[str, object]:
    """Dashboard section of settings.yaml. Missing file or key gives the defaults."""
    import yaml

    if not path.exists():
        return {"pnl_visible_default": True}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {"pnl_visible_default": True, **(data.get("dashboard") or {})}


def load_state(paths: Dict[str, Path], last_prices: Optional[Dict[str, float]] = None) -> Dict[str, object]:
    """Read every source once and build the overview. Missing files mean an empty, safe state."""
    ledger = Ledger(paths["ledger"])
    audit = AuditLog(paths["audit"])
    kill = kill_state(paths)
    limits = RiskLimits.from_yaml(paths["limits"]) if paths["limits"].exists() else RiskLimits()
    fills = [e for e in ledger.events() if e.get("event") == "fill"]
    overview = build_overview(
        fills=fills,
        audit_records=audit.read_all(),
        kill=kill,
        limits={k: getattr(limits, k) for k in limits.__dataclass_fields__},
        last_prices=last_prices or {},
    )
    overview["settings"] = read_settings(paths["settings"])
    # The feed card reads a real probe (decision 0033): owner-approved source +
    # one cached quote call. Used to be a hard-coded "not connected".
    overview["feed"] = FEED_PROBE.get()
    overview["trading_mode"] = trading_mode_status()
    holidays = Path(paths.get("holidays", DEFAULT_PATHS["holidays"]))
    cal = TradingCalendar.from_csv(holidays) if holidays.exists() else TradingCalendar(set(), verified=False)
    is_open, reason = session_reason(now_ist(), cal)
    overview["market"] = {"open": is_open, "reason": reason, "verified": cal.verified,
                          "holidays_loaded": len(cal.holidays)}
    overview["loop"] = loop_status(Path(paths.get("loop", DEFAULT_PATHS["loop"])), time.time(), LOOP_INTERVAL_S)
    try:  # saved strategy, for the flow's Strategy node
        overview["trade_strategy"] = read_setup(paths["settings"], paths["strategies"], paths["limits"]).get("strategy")
    except Exception:
        overview["trade_strategy"] = None
    # ``paths`` may be a PARTIAL dict: a caller (a test, or a future route) should
    # not have to know every key. Every other source here already resolves through
    # DEFAULT_PATHS, and this one raised KeyError when 'recs' was absent.
    overview["flow"] = node_statuses(
        overview, recs.live(paths.get("recs", DEFAULT_PATHS["recs"])))  # popup nodes + agent recommendations
    # Home page: screener list (last saved run) and portfolio analysis (Blue Engine NAV store). Read-only.
    overview["screener"] = home_view.read_screener()
    overview["manual_symbols"] = manual_symbols.read(paths.get("manual_symbols", MANUAL_SYMBOLS_PATH))  # owner-entered (2026-11-27)
    # Live bot price and the bot's trigger order (2026-12-04): before the A switch filters the rows.
    overview["screener"] = home_view.arrange_candidates(overview["screener"], overview["manual_symbols"],
                                                        home_view.bot_screen())
    source_state = source_mode.read(paths.get("source_mode", SOURCE_MODE_PATH))
    use_manual, use_screener = source_mode.effective(source_state)
    overview["screener_source"] = {**source_state, "use_manual": use_manual, "use_screener": use_screener}
    overview["screener"] = home_view.hide_screener_names(overview["screener"], use_screener)  # A off: manual only
    from quant.core import full_auto_steps  # Full Auto status (read-only; 2026-11-27)
    overview["full_auto"] = full_auto_steps.status(paths.get("full_auto_state", DEFAULT_PATHS["full_auto_state"]),
                                                   paths.get("live_kill", DEFAULT_PATHS["live_kill"]))
    overview["analysis"] = home_view.portfolio_analysis()
    # Execution log > Notification tab: alerts and warnings from the bot's audit trail (read-only).
    # Split 2026-11-28: trading alerts on Notification, machine/system alerts on Alert.
    bot_audits = paths.get("bot_audits", DEFAULT_PATHS["bot_audits"])
    overview["notifications"] = notifications.recent(bot_audits, category="trading")
    overview["alerts"] = notifications.recent(bot_audits, category="system")
    return overview


def create_app(paths: Optional[Dict[str, Path]] = None):
    """Build the FastAPI app. Import happens here so the module loads without FastAPI installed."""
    from fastapi import FastAPI, Request
    from fastapi.responses import FileResponse, JSONResponse

    load_env_file()  # reads the repo-root .env without overriding shell variables
    env_editor.load_saved_secrets()  # encrypted secrets saved from Settings (owner decision 2026-11-24)
    paths = {**DEFAULT_PATHS, **(paths or {})}
    app = FastAPI(title="Algo-Pro dashboard", version="0.1.0")
    # Read-only holdings. mode is not used: get_holdings sends no order.
    openalgo = OpenAlgoClient(os.environ.get("OPENALGO_URL", "http://127.0.0.1:5000"),
                              transport=http_transport, mode="analyze")
    order_details_path = Path(paths["order_details"])
    # Read the file on each lookup: the live bot writes it while this dashboard runs.
    portfolio = HoldingsReader(openalgo.get_holdings, OpenAlgoClient.api_key_from_env, time.time,
                               trades=openalgo.get_tradebook,
                               details=lambda orderid: OrderDetailStore(order_details_path).get(orderid))

    async def reason_from(request: Request):
        """(reason, None) when valid, else (None, 422 response)."""
        try:
            body = await request.json()
        except ValueError:  # JSON errors are ValueError subclasses
            body = None
        reason = body.get("reason") if isinstance(body, dict) else None
        if not isinstance(reason, str) or not 0 < len(reason.strip()) <= REASON_MAX:
            return None, JSONResponse({"error": f"reason is required (1-{REASON_MAX} characters)"},
                                      status_code=422)
        return reason.strip(), None

    async def _json_body(request: Request):
        """Parsed JSON body dict, or {}. Never raises."""
        try:
            body = await request.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    @app.get("/")
    def index():
        return JSONResponse(API_INDEX)

    @app.get("/ui")
    def ui():
        """The one page: reads /api/overview every 2 s, writes through the token-protected POST routes."""
        return FileResponse(paths["page"], media_type="text/html")

    @app.get("/assets/flow_svg.js")
    def flow_asset():
        return FileResponse(paths["flow"], media_type="application/javascript")

    @app.get("/assets/miro_map.js")
    def miro_asset():
        return FileResponse(ROOT / "dashboard" / "assets" / "miro_map.js", media_type="application/javascript")

    # Phone install files (M2). The service worker must be served from the root to cover /ui.
    PWA = ROOT / "dashboard" / "assets"

    @app.get("/manifest.webmanifest")
    def pwa_manifest():
        return FileResponse(PWA / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js")
    def pwa_service_worker():
        return FileResponse(PWA / "sw.js", media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/assets/pwa.js")
    def pwa_script():
        return FileResponse(PWA / "pwa.js", media_type="application/javascript")

    @app.get("/assets/icon.svg")
    def pwa_icon():
        return FileResponse(PWA / "icon.svg", media_type="image/svg+xml")

    @app.post("/api/limits")
    async def set_limits(request: Request):
        """Save user-set risk limits. Owner account only."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            if isinstance(body, dict) and set(body) & set(BUDGET_OWNED_LIMITS):
                raise ValueError("max daily loss and max strategy loss are set as % of capital in Trade setup")
            result = apply_limit_updates(paths["limits"], body)
        except ValueError as exc:  # JSON errors are ValueError subclasses too
            return JSONResponse({"error": str(exc)}, status_code=422)
        AuditLog(paths["audit"]).append("limits_changed", {**result, "actor": ACTOR})
        return JSONResponse({"changed": result})

    @app.get("/api/kill")
    def kill_status():
        return JSONResponse(kill_state(paths))

    @app.post("/api/kill/trip")
    async def kill_trip(request: Request):
        """Block new entries. Open positions are closed by the paper runner, never by this API."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        reason, bad = await reason_from(request)
        if bad is not None:
            return bad
        for switch in kill_switches(paths):
            switch.trip(reason, source=ACTOR)
        AuditLog(paths["audit"]).append("kill_switch", {"action": "trip", "reason": reason, "actor": ACTOR})
        return JSONResponse(kill_state(paths))

    @app.post("/api/kill/reset")
    async def kill_reset(request: Request):
        """Clear the kill switch. The reset is written to the override log."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        reason, bad = await reason_from(request)
        if bad is not None:
            return bad
        for switch in kill_switches(paths):
            switch.reset(ACTOR, reason, audit=AuditLog(paths["audit"]))
        return JSONResponse(kill_state(paths))

    @app.get("/api/live/status")
    def live_status(request: Request):
        """Owner only, read-only: the live start gate, as a list of what is still missing."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("run_live", ROOT / "scripts" / "run" / "run_live.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            checks = mod.startup_checks(
                limits_path=paths["limits"], mode_file=paths["mode_state"],
                holidays_file=paths["holidays"],
                kill_path=paths["live_kill"], settings_path=paths["settings"])
        except Exception as exc:  # any failure means not ready (fail closed)
            return JSONResponse({"ready": False, "reasons": [f"status check failed: {exc}"],
                                 "kill_live": None, "capital_cap": None})
        return JSONResponse({"ready": checks["ok"], "reasons": checks["reasons"],
                             "kill_live": KillSwitch(paths["live_kill"]).active,
                             "capital_cap": checks["capital_cap"]})

    @app.get("/api/setup")
    def setup_status():
        return JSONResponse(read_setup(paths["settings"], paths["strategies"], paths["limits"]))

    @app.post("/api/setup")
    async def setup_save(request: Request):
        """Save risk per trade, trades per day and strategy. Needs the token."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            result = apply_setup_updates(paths["settings"], paths["strategies"], paths["limits"], body)
        except ValueError as exc:  # JSON errors are ValueError subclasses too
            return JSONResponse({"error": str(exc)}, status_code=422)
        audit = AuditLog(paths["audit"])
        audit.append("setup_changed", {**result, "actor": ACTOR})
        limit_keys = [k for k in SETUP_LIMIT_KEYS if k in result["new"]]  # these caps are risk limits
        if limit_keys:
            audit.append("limits_changed", {"old": {k: result["old"].get(k) for k in limit_keys},
                                            "new": {k: result["new"][k] for k in limit_keys},
                                            "actor": ACTOR})
        return JSONResponse({"changed": result})

    @app.get("/api/trading-mode")
    def trading_mode():
        return JSONResponse(trading_mode_status(
            state_path=paths.get("mode_state"),
            limits_path=paths.get("limits")))

    @app.post("/api/trading-mode")
    async def set_trading_mode(request: Request):
        """Select paper or live. Needs the token.

        The mode is a REQUEST. Live orders are sent only while OpenAlgo's analyzer is off
        (2026-11-25: LiveApproval removed). Each request is audited.
        """
        denied = owner_denied(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
        except ValueError:
            body = None
        mode = body.get("mode") if isinstance(body, dict) else None
        audit = AuditLog(paths["audit"])
        accepted, message = request_mode(
            mode,
            state_path=paths.get("mode_state"),
            limits_path=paths.get("limits"), audit=audit)
        audit.append("trading_mode_requested",
                     {"requested": mode, "accepted": accepted, "message": message, "actor": ACTOR})
        if not accepted:
            return JSONResponse({"error": message}, status_code=409 if mode == "live" else 422)
        return JSONResponse(trading_mode_status(
            state_path=paths.get("mode_state"),
            limits_path=paths.get("limits")))

    @app.get("/api/loop")
    def loop_state():
        return JSONResponse(loop_status(paths["loop"], time.time(), LOOP_INTERVAL_S))

    @app.post("/api/loop/start")
    async def loop_start(request: Request):
        """Start the paper loop in the background. Refused while the kill switch is on. Needs the token."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        kill_active = KillSwitch(paths["kill"]).active
        ok, message = start_loop(paths["loop"], kill_active, LOOP_INTERVAL_S,
                                 lambda: spawn_loop(ROOT, paths["loop"], LOOP_INTERVAL_S))
        AuditLog(paths["audit"]).append("loop_start_requested", {"accepted": ok, "message": message, "actor": ACTOR})
        if not ok:
            return JSONResponse({"error": message}, status_code=409)
        return JSONResponse({"message": message})

    @app.post("/api/loop/stop")
    async def loop_stop(request: Request):
        """Ask the paper loop to stop. Does not close positions (the kill switch does that). Needs the token."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        ok, message = stop_loop(paths["loop"], LOOP_INTERVAL_S)
        AuditLog(paths["audit"]).append("loop_stop_requested", {"message": message, "actor": ACTOR})
        return JSONResponse({"message": message})

    # ---------------- accounts, schedule, engine, infrastructure ----------------
    SESSION_COOKIE = "algo_session"
    login_limiter = accounts.AttemptLimiter(max_attempts=10, window_seconds=600)  # per client address
    openalgo_last_open = [0.0]  # cooldown for the OpenAlgo handoff (seconds since epoch)

    # Env DASHBOARD_SESSION_SECRET wins and is never rotated (an explicit pin).
    # Otherwise the key lives in data/session_secret.key and is rotated automatically
    # once older than DASHBOARD_KEY_MAX_AGE_DAYS (default 30). Plan: KEY_ROTATION 2026-11-25.
    ENV_PIN = os.environ.get("DASHBOARD_SESSION_SECRET", "")
    key_holder = {"value": ENV_PIN or load_or_create_secret(paths["session_secret"])}

    def session_secret() -> str:
        return key_holder["value"]

    # DASHBOARD_API_TOKEN: env value wins and is never rotated (same pin rule).
    # The file value is created on first start and rotated on the same schedule.
    # No route reads it yet, so rotating it changes no access until one does.
    TOKEN_PIN = os.environ.get("DASHBOARD_API_TOKEN", "")
    if not TOKEN_PIN:
        load_or_create_secret(paths["api_token"])

    def check_key_rotation() -> None:
        """Rotate the login key and the API token when due; audit each (no value). Never raises."""
        try:
            rotated, reason = key_rotation.rotate_if_due(
                paths["session_secret"], key_rotation.max_age_seconds(), env_pinned=bool(ENV_PIN))
            if rotated:
                key_holder["value"] = paths["session_secret"].read_text(encoding="utf-8").strip()
                AuditLog(paths["audit"]).append("session_key_rotated", {"reason": reason, "actor": ACTOR})
        except Exception as exc:  # a failed check must never stop the dashboard
            print(f"[dashboard] login key rotation check failed: {type(exc).__name__}", flush=True)
        try:
            token_rotated, token_reason = key_rotation.rotate_if_due(
                paths["api_token"], key_rotation.max_age_seconds(), env_pinned=bool(TOKEN_PIN))
            if token_rotated:
                AuditLog(paths["audit"]).append("api_token_rotated", {"reason": token_reason, "actor": ACTOR})
        except Exception as exc:
            print(f"[dashboard] API token rotation check failed: {type(exc).__name__}", flush=True)

    def _rotation_loop() -> None:
        while True:
            time.sleep(3600)  # hourly; a due key is only rotated once its age passes the limit
            check_key_rotation()

    check_key_rotation()  # at start: a key already past its age is replaced before any sign-in
    if not (ENV_PIN and TOKEN_PIN):
        threading.Thread(target=_rotation_loop, daemon=True, name="login-key-rotation").start()

    # Full Auto (owner decision 2026-11-27): once a minute, run whatever is due (daily start, day-end report).
    # Does nothing while the switch is OFF. Tests pass paths={"full_auto_loop": False}.
    from quant.core import full_auto_steps
    fa_tick_lock = threading.Lock()
    fa_base_url = os.environ.get("OPENALGO_URL", "http://127.0.0.1:5000")

    def _fa_steps():
        from quant.execution.openalgo_client import OpenAlgoClient as _Client, http_transport as _http
        from quant.execution.readonly_client import OpenAlgoReadOnly
        from quant.engines.core.broker_auth import run_scheduled_login
        from quant.data.screen_refresh import owner_signin_job
        return full_auto_steps.make_steps(
            readonly_factory=lambda: OpenAlgoReadOnly(fa_base_url, _http),
            api_key=_Client.api_key_from_env,
            login=lambda: run_scheduled_login(enable=True, allow_live=False),  # never live from Full Auto
            signin=lambda: owner_signin_job(ACTOR, paths["audit"],
                                            ROOT / "data" / "screened" / "last_screen.json"),
            kill_path=paths["live_kill"], pid_path=engine_control.PID_FILE,
            log_path=engine_control.MANUAL_LOG, runner=engine_control.RUNNER)

    def _fa_report(day: str) -> None:
        full_auto_steps.report_for_day(day, audit_paths=[paths["audit"], *paths.get("bot_audits", ())],
                                       pnl_state_path=paths["pnl_state"], reports_dir=paths["reports"])

    def _fa_loop() -> None:
        from quant.core.full_auto import ist_now
        while True:
            time.sleep(60)
            with fa_tick_lock:
                full_auto_steps.tick(ist_now(), state_path=paths["full_auto_state"], audit_path=paths["audit"],
                                     steps=_fa_steps(), report=_fa_report)

    if paths.get("full_auto_loop", True):
        threading.Thread(target=_fa_loop, daemon=True, name="full-auto").start()

    def signed_in(request: Request) -> Optional[str]:
        return accounts.read_session(request.cookies.get(SESSION_COOKIE, ""), session_secret(),
                                     users_path=paths["users"])

    def owner_denied(request: Request):
        """None only for the signed-in owner. Every write uses the account login (no API token).

        401 = not signed in. 403 = signed in as a viewer.
        """
        name = signed_in(request)
        if accounts.is_owner(name, paths["users"]):
            return None
        if name:
            return JSONResponse({"error": "forbidden: owner account needed"}, status_code=403)
        return JSONResponse({"error": "unauthorized: sign in as the owner"}, status_code=401)

    @app.get("/api/account")
    def account_status(request: Request):
        name = signed_in(request)
        return JSONResponse({"signed_in": name,
                             "role": accounts.account_role(name, paths["users"]) if name else None,
                             "is_owner": accounts.is_owner(name, paths["users"]),
                             "avatar": f"/avatars/{name}.png" if name and accounts.avatar_file(name) else None,
                             "totp_enabled": accounts.totp_pending(name) if name else False,
                             "needs_owner": not accounts.has_owner(paths["users"]),
                             "login_enabled": True})

    def cookie_secure(request: Request) -> bool:
        """Secure flag on the session cookie: on for HTTPS, or when DASHBOARD_COOKIE_SECURE=1 behind a proxy."""
        return request.url.scheme == "https" or os.environ.get("DASHBOARD_COOKIE_SECURE", "") == "1"

    @app.post("/api/account/login")
    async def account_login(request: Request):
        client = request.client.host if request.client else "unknown"
        if not login_limiter.allow(client):
            return JSONResponse({"error": "too many sign-in attempts from this address; wait 10 minutes"},
                                status_code=429)
        if not session_secret():
            return JSONResponse({"error": "account login is off: DASHBOARD_SESSION_SECRET is not set"},
                                status_code=503)
        try:
            body = await request.json()
        except ValueError:
            body = None
        name = body.get("name") if isinstance(body, dict) else None
        password = body.get("password") if isinstance(body, dict) else None
        totp = body.get("totp_code") if isinstance(body, dict) else None
        if not isinstance(name, str) or not isinstance(password, str):
            return JSONResponse({"error": "name and password are required"}, status_code=422)
        ok, reason = accounts.verify_login(name, password, paths["users"], totp_code=str(totp or ""))
        AuditLog(paths["audit"]).append("account_login", {"accepted": ok, "reason": reason,
                                                         "name": name[:32], "actor": ACTOR})
        if not ok:
            # The 2FA field shows when the account has 2FA, never because the password was right.
            return JSONResponse({"error": reason,
                                 "totp_required": accounts.totp_pending(name, paths["users"])},
                                status_code=401)
        thread = threading.Thread(target=login_after_signin, args=(name[:32], paths["audit"]),
                                 daemon=True)
        import quant.core.broker_signin as signin_mod
        signin_mod.last_thread = thread
        thread.start()
        if accounts.is_owner(name, paths["users"]):
            # Owner only (2026-11-27): Screener.in session, then the saved-screen scrape if stale.
            from quant.data.screen_refresh import owner_signin_job
            threading.Thread(target=owner_signin_job,
                             args=(name[:32], paths["audit"], ROOT / "data" / "screened" / "last_screen.json"),
                             daemon=True).start()
            # Owner login refreshes the holiday list from OpenAlgo when it is 7+ days old (plan 2026-11-29).
            from quant.data.holiday_refresh import run_if_due
            threading.Thread(target=run_if_due, daemon=True, kwargs={
                "base_url": os.environ.get("OPENALGO_URL", "http://127.0.0.1:5000"),
                "api_key_provider": OpenAlgoClient.api_key_from_env,
                "transport": http_transport,
                "force": True,  # refresh on every owner login (owner decision 2026-11-29)
                "csv_path": ROOT / "config" / "calendar" / "holidays.csv",
                "state_path": ROOT / "data" / "calendar" / "fetch_state.json",
                "audit_append": lambda kind, data: AuditLog(paths["audit"]).append(kind, data),
            }).start()
        response = JSONResponse({"signed_in": name,
                                 "role": accounts.account_role(name, paths["users"]),
                                 "avatar": (accounts.avatar_file(name) is not None)})
        response.set_cookie(SESSION_COOKIE,
                            accounts.make_session(name, session_secret(),
                                                  epoch=accounts.session_epoch(name, paths["users"])),
                            httponly=True, samesite="strict", secure=cookie_secure(request),
                            max_age=accounts.SESSION_TTL)
        return response

    @app.post("/api/account/signup")
    async def account_signup(request: Request):
        """Sign-up is off: the owner account is the only account on this dashboard."""
        return JSONResponse({"error": "sign-up is off: the owner account is the only account"},
                            status_code=403)
        if not session_secret():
            return JSONResponse({"error": "signup is off: DASHBOARD_SESSION_SECRET is not set"},
                                status_code=503)
        body = await _json_body(request)
        name = body.get("name") if isinstance(body, dict) else None
        password = body.get("password") if isinstance(body, dict) else None
        if not isinstance(name, str) or not isinstance(password, str):
            return JSONResponse({"error": "name and password are required"}, status_code=422)
        try:
            accounts.signup(name, password, paths["users"])
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        AuditLog(paths["audit"]).append("account_created", {"name": name[:32], "role": "viewer",
                                                            "actor": "signup:" + name[:32]})
        return JSONResponse({"created": name, "role": "viewer"})

    @app.post("/api/account/bootstrap-owner")
    async def account_bootstrap_owner(request: Request):
        """First run only: create the owner account from the web page. Closed once any owner exists."""
        if not session_secret():
            return JSONResponse({"error": "owner setup is off: DASHBOARD_SESSION_SECRET is not set"},
                                status_code=503)
        body = await _json_body(request)
        name = body.get("name") if isinstance(body, dict) else None
        password = body.get("password") if isinstance(body, dict) else None
        if not isinstance(name, str) or not isinstance(password, str):
            return JSONResponse({"error": "name and password are required"}, status_code=422)
        try:
            accounts.bootstrap_owner(name, password, paths["users"])
        except PermissionError as exc:
            return JSONResponse({"error": str(exc)}, status_code=403)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        AuditLog(paths["audit"]).append("account_created", {"name": name[:32], "role": "owner",
                                                            "actor": "bootstrap:" + name[:32]})
        return JSONResponse({"created": name, "role": "owner"})

    @app.post("/api/account/forgot-password")
    async def account_forgot(request: Request):
        """Start a reset: a one-use token, printed to the SERVER console only.

        The response never says whether the name exists (no enumeration). The
        owner copies the token from the machine that runs the dashboard.
        """
        body = await _json_body(request)
        name = body.get("name") if isinstance(body, dict) else None
        if not isinstance(name, str) or not name:
            return JSONResponse({"error": "name is required"}, status_code=422)
        raw = accounts.issue_reset_token(name, paths["users"])
        if raw:
            print(f"[dashboard] password reset token for {name!r}: {raw}", flush=True)
        AuditLog(paths["audit"]).append("password_reset_requested", {"name": name[:32], "actor": ACTOR})
        return JSONResponse({"requested": True,
                             "note": "if the account exists, a one-use token was printed on the server console (15 min)"})

    @app.post("/api/account/reset-password")
    async def account_reset(request: Request):
        body = await _json_body(request)
        name = body.get("name") if isinstance(body, dict) else None
        token = body.get("token") if isinstance(body, dict) else None
        password = body.get("password") if isinstance(body, dict) else None
        if not all(isinstance(x, str) and x for x in (name, token, password)):
            return JSONResponse({"error": "name, token and password are required"}, status_code=422)
        ok, reason = accounts.reset_password(name, token, password, paths["users"])
        AuditLog(paths["audit"]).append("password_reset", {"accepted": ok, "reason": reason,
                                                           "name": name[:32], "actor": ACTOR})
        if not ok:
            return JSONResponse({"error": reason}, status_code=401)
        return JSONResponse({"reset": True})

    @app.post("/api/account/change-password")
    async def account_change_password(request: Request):
        name = signed_in(request)
        if not name:
            return JSONResponse({"error": "sign in first"}, status_code=401)
        body = await _json_body(request)
        old = body.get("old_password") if isinstance(body, dict) else None
        new = body.get("new_password") if isinstance(body, dict) else None
        if not all(isinstance(x, str) for x in (old, new)):
            return JSONResponse({"error": "old_password and new_password are required"}, status_code=422)
        ok, reason = accounts.change_password(name, old, new, paths["users"])
        AuditLog(paths["audit"]).append("password_changed", {"accepted": ok, "reason": reason,
                                                             "name": name[:32], "actor": ACTOR})
        if not ok:
            return JSONResponse({"error": reason}, status_code=401)
        return JSONResponse({"changed": True})

    @app.post("/api/account/avatar")
    async def account_avatar(request: Request):
        """Upload a profile picture (PNG/JPEG, <=256 KB) for the signed-in account."""
        name = signed_in(request)
        if not name:
            return JSONResponse({"error": "sign in first"}, status_code=401)
        ctype = request.headers.get("content-type", "")
        if ctype not in ("image/png", "image/jpeg"):
            return JSONResponse({"error": "send the raw picture with content-type image/png or image/jpeg"},
                                status_code=422)
        data = await request.body()
        try:
            served = accounts.set_avatar(name, data, paths["users"])
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        AuditLog(paths["audit"]).append("avatar_set", {"name": name[:32], "actor": ACTOR})
        return JSONResponse({"avatar": served})

    @app.get("/avatars/{name}.{ext}")
    def avatar_serve(name: str, ext: str):
        from fastapi.responses import Response

        path = accounts.avatar_file(name)
        if path is None or not path.is_file():
            return JSONResponse({"error": "no picture"}, status_code=404)
        media = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        return Response(content=path.read_bytes(), media_type=media)

    @app.post("/api/account/totp/enroll")
    async def totp_enroll_route(request: Request):
        """Owner-only: generate a TOTP secret and return the otpauth:// URI.

        The URI (and the plain key) is shown ONCE so it can be typed into
        Google Authenticator. From then on, login needs the 6-digit code.
        """
        name = signed_in(request)
        if not accounts.is_owner(name, paths["users"]):
            return JSONResponse({"error": "owner account required"}, status_code=403)
        secret = accounts.generate_totp_secret()
        try:
            uri = accounts.totp_enroll(name, secret, paths["users"])
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        AuditLog(paths["audit"]).append("totp_enrolled", {"name": name[:32], "actor": ACTOR})
        return JSONResponse({"secret": secret, "otpauth_uri": uri,
                             "note": "store this key now; it is shown once. Login will require the 6-digit code."})

    @app.get("/api/account/totp")
    def totp_show(request: Request):
        """Owner-only: re-show the enrolled key + otpauth URI for re-enrolment in a new app."""
        name = signed_in(request)
        if not accounts.is_owner(name, paths["users"]):
            return JSONResponse({"error": "owner account required"}, status_code=403)
        try:
            secret, uri = accounts.totp_provision(name, paths["users"])
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        return JSONResponse({"secret": secret, "otpauth_uri": uri})

    @app.get("/api/account/totp/qr")
    def totp_qr(request: Request):
        """Owner-only: the otpauth:// URI as a QR PNG. Built in memory; never written to disk."""
        import io

        name = signed_in(request)
        if not accounts.is_owner(name, paths["users"]):
            return JSONResponse({"error": "owner account required"}, status_code=403)
        try:
            _, uri = accounts.totp_provision(name, paths["users"])
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        import segno

        buf = io.BytesIO()
        segno.make(uri, error="h").save(buf, kind="png", scale=6, border=2)
        from fastapi.responses import Response

        return Response(content=buf.getvalue(), media_type="image/png")

    @app.post("/api/account/totp/remove")
    async def totp_remove_route(request: Request):
        name = signed_in(request)
        if not accounts.is_owner(name, paths["users"]):
            return JSONResponse({"error": "owner account required"}, status_code=403)
        removed = accounts.totp_remove(name, paths["users"])
        AuditLog(paths["audit"]).append("totp_removed", {"name": name[:32], "removed": removed,
                                                         "actor": ACTOR})
        return JSONResponse({"removed": removed})

    @app.post("/api/account/logout")
    def account_logout(request: Request):
        name = signed_in(request)
        if name:
            accounts.revoke_sessions(name, paths["users"])  # a copied cookie stops working at once
        response = JSONResponse({"signed_in": None})
        response.delete_cookie(SESSION_COOKIE)
        return response

    @app.get("/api/schedule")
    def schedule_get():
        settings, warning = sched.load(paths["schedule"])
        return JSONResponse({"settings": settings.to_dict(), "warning": warning,
                             "errors": settings.errors(), "preview": None})

    @app.post("/api/schedule")
    async def schedule_save(request: Request):
        """Save scheduler details and the engine toggle. OS/time changes need an install run (root)."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"error": "JSON object expected"}, status_code=422)
        current, _ = sched.load(paths["schedule"])
        fields = {k: body[k] for k in sched.ScheduleSettings.__dataclass_fields__ if k in body}
        candidate = sched.ScheduleSettings(**{**current.to_dict(), **fields})
        if candidate.errors():
            return JSONResponse({"error": "; ".join(candidate.errors())}, status_code=422)
        sched.save(candidate, paths["schedule"])
        AuditLog(paths["audit"]).append("schedule_saved", {"settings": candidate.to_dict(), "actor": ACTOR})
        return JSONResponse({"saved": candidate.to_dict(),
                             "note": "saved. There is no timed login job: START ENGINE logs in, then starts the engine."})

    @app.get("/api/engine")
    def engine_status():
        pid = engine_control.running_pid()
        return JSONResponse({"running": pid is not None, "pid": pid,
                             "mode": engine_control.bot_mode()})

    @app.post("/api/engine/stop")
    async def engine_stop(request: Request):
        """Button: stop the engine process only. No broker logout, no kill switch, no order or position change."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        ok, message, pid = engine_control.stop_engine()
        AuditLog(paths["audit"]).append("engine_stop_requested", {"accepted": ok, "message": message,
                                                                 "pid": pid, "actor": ACTOR})
        if not ok:
            return JSONResponse({"error": message}, status_code=409)
        return JSONResponse({"ok": True, "message": message, "pid": pid})

    @app.get("/api/full-auto")
    def full_auto_status():
        """Read-only Full Auto status: switch, last start result, kill-switch reason."""
        return JSONResponse(full_auto_steps.status(paths["full_auto_state"], paths["live_kill"]))

    @app.post("/api/full-auto")
    async def full_auto_switch(request: Request):
        """Owner switch. ON: the daily start runs within a minute if the window is open.
        OFF: stops the engine. Sign-ins and the kill switch are left as they are. Sandbox only."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        body = await _json_body(request)
        on = body.get("on")
        if not isinstance(on, bool):
            return JSONResponse({"error": "on must be true or false"}, status_code=422)
        if on:
            from quant.core.full_auto import set_enabled
            set_enabled(actor=ACTOR, audit_path=paths["audit"], state_path=paths["full_auto_state"], on=True)
            return JSONResponse({"ok": True, "enabled": True})
        result = full_auto_steps.switch_off(audit_path=paths["audit"], state_path=paths["full_auto_state"],
                                            pid_path=engine_control.PID_FILE)
        return JSONResponse({"ok": True, **result})

    @app.get("/api/credentials")
    def credentials_status(request: Request):
        """Owner only: which credentials are set and in which file. Never a value."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        from quant.core import credential_update
        return JSONResponse({"credentials": credential_update.status()})

    @app.post("/api/credentials")
    async def credentials_update(request: Request):
        """Owner-only credential save, with the owner's 2FA code. Saves into .env at once.
        The value is never logged or returned."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        body = await _json_body(request)
        name, value, code = body.get("name"), body.get("value"), body.get("totp_code")
        clearing = body.get("clear") is True  # {"clear": true} removes the saved value
        if not isinstance(name, str) or not isinstance(code, str) or (not clearing and not isinstance(value, str)):
            return JSONResponse({"error": "name, value and totp_code are required"}, status_code=422)
        from quant.core import credential_update
        owner = signed_in(request) or ""
        if clearing:
            ok, reason = credential_update.clear(name, owner=owner, totp_code=code,
                                                 users_path=paths["users"])
        else:
            ok, reason = credential_update.update(name, value, owner=owner, totp_code=code,
                                                  users_path=paths["users"])
        AuditLog(paths["audit"]).append("credential_clear" if clearing else "credential_update",
                                        {"name": name[:40], "ok": ok,
                                         "reason": reason[:200], "actor": owner[:32]})
        return JSONResponse({"ok": ok, "reason": reason}, status_code=200 if ok else 422)

    @app.post("/api/openalgo/open")
    async def openalgo_open(request: Request):
        """Owner button: sign in to OpenAlgo now and open its /dashboard already signed in.

        Runs the OpenAlgo login leg once (password, plus its own 2FA if enabled), then hands the
        session cookie to this browser and redirects to OpenAlgo's dashboard. On failure it returns
        a JSON error and sets no cookie. The cookie value is never logged or shown on a page.
        """
        denied = owner_denied(request)
        if denied is not None:
            return denied
        from starlette.concurrency import run_in_threadpool
        from fastapi.responses import RedirectResponse
        from quant.core.autostart import (OPENALGO_BASE_URL, OPENALGO_COOKIE_NAME,
                                          openalgo_dashboard_url, openalgo_handoff_cookie)
        from quant.engines.core.broker_auth import AuthResult, BrokerAuth

        # Phase B (2026-12-03): first run only. OpenAlgo has no user yet, so send the owner to its
        # signup page. Once a user exists this is False and the automatic login below runs.
        from quant.core.openalgo_setup import openalgo_needs_signup
        if openalgo_needs_signup(OPENALGO_BASE_URL):
            AuditLog(paths["audit"]).append("openalgo_first_run", {"actor": (signed_in(request) or "")[:32]})
            return RedirectResponse(OPENALGO_BASE_URL + "/setup", status_code=303)

        if time.time() - openalgo_last_open[0] < 60:
            return JSONResponse({"error": "wait a minute before opening OpenAlgo again"}, status_code=429)
        openalgo_last_open[0] = time.time()
        actor = (signed_in(request) or "")[:32]

        def _login():
            # Both legs, like the scheduled login: OpenAlgo (password + its 2FA), then the broker
            # TOTP so the OpenAlgo dashboard opens already connected (owner request 2026-11-30).
            auth = BrokerAuth(OPENALGO_BASE_URL)
            result = AuthResult()
            try:
                result = auth.preflight()
                if result.ok:
                    result = auth.login_openalgo(result)
                if result.ok:
                    result = auth.login_broker(result)
                if result.ok:
                    result = auth.sync_api_key(result)  # Phase D (2026-12-03): keep OPENALGO_API_KEY current
            except Exception as exc:  # never show the exception text: it may carry a URL or detail
                result.ok = False
                result.reason = f"OpenAlgo login error ({type(exc).__name__})"
            if not result.ok:
                return result, None  # no cookie is handed over unless both legs passed
            return result, openalgo_handoff_cookie(auth.session.jar)

        result, value = await run_in_threadpool(_login)
        ok = bool(value)
        reason = "" if ok else (str(result.reason or "")[:200] or "OpenAlgo did not return a session")
        AuditLog(paths["audit"]).append("openalgo_handoff", {"ok": ok, "reason": reason, "actor": actor})
        if not ok:
            return JSONResponse({"error": reason}, status_code=502)
        # Send the browser to OpenAlgo on the same host it used for this dashboard (localhost on
        # Windows/Ubuntu, the forwarded name-5000 address in a Codespace). Fixed 127.0.0.1 is only
        # reachable on the machine that runs the browser.
        scheme = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
        target = openalgo_dashboard_url(request.headers.get("host"), scheme or "http")
        response = RedirectResponse(target, status_code=303)
        response.set_cookie(OPENALGO_COOKIE_NAME, value, path="/", httponly=True, samesite="lax")
        return response

    @app.get("/api/readiness")
    def readiness_route(request: Request):
        """Owner only, read-only: the ready-to-start-engine checks (Phase E). Names only, no values."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        from quant.core.autostart import OPENALGO_BASE_URL
        from quant.core.readiness import readiness_report
        return JSONResponse(readiness_report(OPENALGO_BASE_URL))

    @app.post("/api/engine/start")
    async def engine_start(request: Request):
        """Button: start the bot. Broker login already happened at dashboard sign-in.

        `mode` (paper|live, default paper) picks the runner. It does NOT decide where orders
        go: the bot's OpenAlgoClient sends anywhere only while OpenAlgo's analyzer (sandbox)
        switch is OFF, which is the owner's control in the OpenAlgo UI.
        """
        denied = owner_denied(request)
        if denied is not None:
            return denied
        body = await _json_body(request)
        mode = str(body.get("mode") or "paper").strip().lower()
        if mode not in ("paper", "live", "analyze"):
            return JSONResponse({"error": f"mode must be paper or live, got {mode!r}"}, status_code=422)
        if mode in ("analyze", "live"):
            # Phase E (2026-12-03): analyze and live need the whole setup. Paper is not gated.
            from quant.core.autostart import OPENALGO_BASE_URL
            from quant.core.readiness import readiness_report
            report = readiness_report(OPENALGO_BASE_URL)
            if not report["ready"]:
                AuditLog(paths["audit"]).append("engine_start_refused_not_ready",
                                                {"mode": mode, "failing": report["failing"], "actor": ACTOR})
                return JSONResponse({"error": "not ready to start: " + ", ".join(report["failing"])},
                                    status_code=409)
        kill_active = KillSwitch(paths["kill"]).active
        ok, message, pid = engine_control.request_manual_start(kill_active=kill_active, mode=mode)
        AuditLog(paths["audit"]).append("engine_start_requested", {"accepted": ok, "message": message,
                                                                  "mode": mode, "actor": ACTOR})
        if not ok:
            return JSONResponse({"error": message}, status_code=409)
        return JSONResponse({"message": message, "pid": pid, "mode": mode})

    @app.post("/api/screener/session")
    async def screener_session(request: Request):
        """Sign in to Screener.in with username + password and save the sessionid to .env.

        Owner only. Writes .env (git-ignored) and never returns or logs the cookie value.
        A failure is a fact to report, not an error: the engine start is unaffected.
        """
        denied = owner_denied(request)
        if denied is not None:
            return denied
        from quant.data.screener_session import refresh_session, SESSION_KEY

        result = refresh_session()
        AuditLog(paths["audit"]).append(
            "screener_session_refreshed",
            {"ok": result["ok"], "saved": result["saved"], "reason": result["reason"],
             "key": SESSION_KEY, "actor": ACTOR})
        status_code = 200 if result["saved"] else (409 if not result["ok"] else 500)
        return JSONResponse(result, status_code=status_code)

    @app.post("/api/screener/refresh")
    def screener_refresh(request: Request):
        """Owner: the Refresh button on the screener panel. Re-scrapes the saved screen now.

        Session: reused if already signed in today. Scrape: always (no staleness wait). It writes
        only data/screened/last_screen.json; no order is ever placed here. Audited with the actor.
        """
        denied = owner_denied(request)
        if denied is not None:
            return denied
        from quant.data.screen_refresh import make_screen_refresher, owner_signin_job
        from quant.execution.openalgo_client import OpenAlgoClient as _Client, http_transport as _http
        from quant.execution.readonly_client import OpenAlgoReadOnly
        from quant.monitor.paper_loop import now_ist

        actor = signed_in(request) or ACTOR
        source = ROOT / "data" / "screened" / "last_screen.json"
        # Live pages (no 6 h cache), then the bot's own band and ASM/GSM check into latest.json,
        # so the next bot cycle and this panel both use the same verified list.
        api_key = _Client.api_key_from_env()
        refresher = None
        if api_key:
            bot_refresh = make_screen_refresher(
                OpenAlgoReadOnly(os.environ.get("OPENALGO_URL", "http://127.0.0.1:5000"), _http),
                api_key, source=source, target=ROOT / "data" / "screened" / "latest.json",
                manual_path=ROOT / "data" / "screened" / "manual_symbols.json",
                mode_path=ROOT / "data" / "screened" / "source_mode.json")
            refresher = lambda: bot_refresh(now_ist())  # noqa: E731
        result = owner_signin_job(actor, paths["audit"], source, every_minutes=0,
                                  fresh=True, refresh=refresher)
        if refresher is None:
            result["screen_file"] = {"exit_code": 1, "reason": "OPENALGO_API_KEY not set; "
                                     "the bot will refresh on its next cycle"}
        return JSONResponse(result)

    @app.post("/api/screener/manual")
    async def screener_manual(request: Request):
        """Owner: add or remove one manual symbol (2026-11-27). Applies at the next bot refresh.

        A manual symbol still needs a live quote, a valid circuit band and no ASM/GSM flag at
        refresh time, so this route cannot put an untradable name on the screen. Audited.
        """
        denied = owner_denied(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
        except ValueError:
            body = None
        action = body.get("action") if isinstance(body, dict) else None
        symbol = body.get("symbol") if isinstance(body, dict) else None
        if action not in ("add", "remove"):
            return JSONResponse({"error": "action must be add or remove"}, status_code=422)
        actor = signed_in(request) or ACTOR
        fn = manual_symbols.add if action == "add" else manual_symbols.remove
        ok, reason, symbols = fn(paths.get("manual_symbols", MANUAL_SYMBOLS_PATH), symbol)
        AuditLog(paths["audit"]).append("screener_manual_symbol", {
            "action": action, "symbol": manual_symbols.normalise(symbol) or str(symbol)[:20],
            "ok": ok, "reason": reason, "actor": actor})
        return JSONResponse({"ok": ok, "reason": reason, "symbols": symbols},
                            status_code=200 if ok else 422)

    @app.get("/api/screener/symbol-search")
    def screener_symbol_search(q: str = ""):
        """Suggest NSE symbols as the owner types (2026-11-29). Read only; adding goes through POST /manual."""
        from quant.data.symbol_search import search_nse
        try:
            key = OpenAlgoClient.api_key_from_env()
        except RuntimeError:
            return JSONResponse({"matches": [], "error": "OpenAlgo API key is not set"}, status_code=503)
        return JSONResponse(search_nse(q, base_url=os.environ.get("OPENALGO_URL", "http://127.0.0.1:5000"),
                                       api_key=key, transport=http_transport))

    @app.post("/api/screener/source")
    async def screener_source(request: Request):
        """Owner: switch M (manual symbols) or A (Screener.in automation) on or off (2026-11-27).

        Both off or both on = both paths work. Applies at the next bot refresh. Audited.
        """
        denied = owner_denied(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
        except ValueError:
            body = None
        key = body.get("key") if isinstance(body, dict) else None
        on = body.get("on") if isinstance(body, dict) else None
        if key not in source_mode.KEYS or not isinstance(on, bool):
            return JSONResponse({"error": "key must be manual or automation, on must be true or false"},
                                status_code=422)
        actor = signed_in(request) or ACTOR
        path = paths.get("source_mode", SOURCE_MODE_PATH)
        state = source_mode.set_flag(path, key, on)
        use_manual, use_screener = source_mode.effective(state)
        AuditLog(paths["audit"]).append("screener_source_mode", {
            "key": key, "on": on, "use_manual": use_manual, "use_screener": use_screener, "actor": actor})
        return JSONResponse({"state": state, "use_manual": use_manual, "use_screener": use_screener})

    @app.get("/api/env")
    def env_status(request: Request):
        """Which broker and OpenAlgo secrets are set. Never returns a value. Owner only."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        return JSONResponse({"set": env_editor.status(), "editable": list(env_editor.EDITABLE_KEYS)})

    @app.post("/api/env")
    async def env_save(request: Request):
        """Save secrets to .env. An empty field keeps the saved value. Owner only. Audit: key names only."""
        denied = owner_denied(request)
        if denied is not None:
            return denied
        body = await _json_body(request)
        values = body.get("values") if isinstance(body, dict) else None
        if not isinstance(values, dict):
            return JSONResponse({"error": "values must be an object"}, status_code=422)
        try:
            changed = env_editor.apply_updates(values)
        except env_editor.EnvEditError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        AuditLog(paths["audit"]).append("env_saved", {"keys": env_editor.describe_keys(changed),
                                                     "actor": ACTOR})
        return JSONResponse({"saved": changed, "set": env_editor.status()})

    @app.get("/api/infrastructure")
    def infrastructure():
        """Plain list of what the desk depends on. Read-only; a closed port is a fact, not an error."""
        import socket
        from urllib.parse import urlparse

        def port_up(url: str, default_port: int) -> bool:
            parsed = urlparse(url)
            try:
                with socket.create_connection((parsed.hostname or "127.0.0.1", parsed.port or default_port),
                                              timeout=0.5):
                    return True
            except OSError:
                return False

        settings, _ = sched.load(paths["schedule"])
        detected = "windows" if platform.system() == "Windows" else "ubuntu"
        users_present = paths["users"].is_file()
        items = [
            {"name": "Dashboard server", "ok": True, "detail": "this page is being served"},
            {"name": "OpenAlgo platform", "ok": port_up(os.environ.get("OPENALGO_URL", "http://127.0.0.1:5000"), 5000),
             "detail": "port 5000"},
            {"name": "WebSocket proxy", "ok": port_up("http://127.0.0.1:8765", 8765), "detail": "port 8765"},
            {"name": "Kill switch", "ok": not KillSwitch(paths["kill"]).active,
             "detail": "tripped = engine blocked"},
            {"name": "Engine", "ok": engine_control.running_pid() is not None,
             "detail": "started by the button or the schedule"},
            {"name": "Machine OS", "ok": detected != "unsupported", "detail": detected},
            {"name": "Dashboard accounts", "ok": users_present, "detail": "data/dashboard_users.json"},
            {"name": "Login key", "ok": True,
             "detail": "auto-created in data/session_secret.key (or DASHBOARD_SESSION_SECRET)"},
            {"name": "Login key rotation", "ok": (not ENV_PIN) and key_rotation.max_age_seconds() > 0,
             "detail": ("pinned by DASHBOARD_SESSION_SECRET: rotation off" if ENV_PIN else
                        "off (DASHBOARD_KEY_MAX_AGE_DAYS = 0)" if key_rotation.max_age_seconds() <= 0 else
                        f"automatic every {int(key_rotation.max_age_seconds() // 86400)} days")},
        ]
        return JSONResponse({"items": items})

    @app.get("/api/portfolio")
    def portfolio_header():
        """Broker holdings for the portfolio popup. Read-only; the reader caches for 30 s."""
        payload = portfolio.read()
        try:
            borrowed = load_mtf_borrowed(paths["settings"])
        except Exception:  # a bad settings file must not take the holdings page down
            borrowed = 0.0
        source, note = "manual", None
        try:
            live = read_mtf()  # Mstock fundsummary, read-only, cached 60 s; never raises
        except Exception as exc:
            live = {"state": "unavailable", "error": str(exc), "mtf": None}
        if live.get("state") == "ok" and live["mtf"].get("mtf_utilize") is not None:
            borrowed, source = live["mtf"]["mtf_utilize"], "mstock"
        elif live.get("state") != "not_configured":
            note = "Mstock MTF unavailable: " + str(live.get("error") or "unknown") + " (using Trade setup value)"
        payload = apply_margin(payload, borrowed, source=source, source_note=note)
        # Broker capital for the header = OpenAlgo's funds total (cash + collateral). Read-only; never raises.
        try:
            funds_reply = openalgo.get_funds(OpenAlgoClient.api_key_from_env())
            payload["capital"] = capital_block(funds_reply)
        except Exception as exc:  # name the error type only: never echo the key or payload
            payload["capital"] = {"state": "unavailable", "capital_inr": None, "available_cash_inr": None,
                                  "collateral_inr": None, "error": type(exc).__name__}
        return JSONResponse(payload)

    # ---------------- agent recommendations (apply-to-backend) ----------------
    # A recommendation is the agent's ADVICE for one parameter, stored by the
    # pipeline in data/paper/recommendations.json. Applying it is a WRITE to
    # the real backend (config/risk_limits.yaml), so the route is owner-only,
    # one-use, and guarded by the same validation as a manual limit save
    # (plan: docs/IMPLEMENTATION_PLAN_ACCOUNTS_AND_RECOMMENDATIONS.md Part B).
    LOOSEN_PHRASE_PAPER = "APPLY LIMIT"
    LOOSEN_PHRASE_LIVE = "APPLY LIVE LIMIT"

    def _loosens(current, recommended, parameter: str) -> bool:
        """True when the recommended value RAISES a limit (or sets an unset
        one, which opens entries). Tightening is never a loosening."""
        if parameter == "blocked":
            return recommended is False  # unblocking entries is loosening
        try:
            rec, cur = float(recommended), float(current) if current is not None else None
        except (TypeError, ValueError):
            return True  # cannot prove it is not a loosening: demand the phrase
        return cur is None or rec > cur

    @app.get("/api/flow/recommendations")
    def flow_recommendations():
        """Live recommendations for the node popups. Public read."""
        return JSONResponse({"recommendations": recs.live(paths["recs"])})

    @app.post("/api/flow/apply")
    async def flow_apply(request: Request):
        """Apply ONE recommendation to the backend limits file. Owner only.

        Checks in order (plan Part B step 4): owner session (the write token is
        NOT accepted here), recommendation exists and is not expired, the
        stored current value still matches the live file (else 409, refresh),
        the value passes validate_limit_updates, a veto is never turned off,
        and a LOOSENING needs the typed phrase. Then: write through
        apply_limit_updates, one audit row, remove the entry (one use).
        """
        name = signed_in(request)
        if not accounts.is_owner(name, paths["users"]):
            return JSONResponse({"error": "owner account required"}, status_code=403)
        body = await _json_body(request)
        rec_id = body.get("id")
        if not isinstance(rec_id, str) or not rec_id:
            return JSONResponse({"error": "id is required"}, status_code=422)
        entry = recs.get(rec_id, paths["recs"])
        if entry is None:
            return JSONResponse({"error": "recommendation is gone or expired"}, status_code=409)
        parameter = str(entry["parameter"])
        recommended = entry["recommended"]
        stored_current = entry.get("current")
        # The current value in the file must still equal what the advice was
        # made against: a drifted file means the popup is stale.
        import yaml as _yaml
        live_limits = _yaml.safe_load(paths["limits"].read_text(encoding="utf-8")) or {} \
            if paths["limits"].exists() else {}
        if live_limits.get(parameter, None) != stored_current \
                and not (stored_current is None and parameter not in live_limits):
            return JSONResponse({"error": "the value has changed since the advice; refresh the popup",
                                 "stale": True}, status_code=409)
        try:
            clean = validate_limit_updates({parameter: recommended})
        except ValueError as exc:
            return JSONResponse({"error": f"the recommended value is not valid: {exc}"}, status_code=422)
        # A risk veto is never turned off by an agent recommendation.
        if parameter == "blocked" and clean.get("blocked") is False:
            return JSONResponse({"error": "a risk veto is never turned off by a recommendation"},
                                status_code=422)
        loosening = _loosens(stored_current, recommended, parameter)
        mode = trading_mode_status(state_path=paths.get("mode_state"),
                                   limits_path=paths.get("limits")).get("mode", "paper")
        needed = (LOOSEN_PHRASE_LIVE if mode == "live" else LOOSEN_PHRASE_PAPER) if loosening else None
        phrase = body.get("phrase") if isinstance(body.get("phrase"), str) else ""
        if needed and phrase.strip() != needed:
            return JSONResponse({"error": f"typing exactly '{needed}' is required to loosen this limit",
                                 "phrase_required": needed}, status_code=422)
        try:
            result = apply_limit_updates(paths["limits"], clean)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        recs.remove(rec_id, paths["recs"])  # one use: a second click cannot apply twice
        AuditLog(paths["audit"]).append("recommendation_applied", {
            "id": rec_id, "parameter": parameter, "old": result["old"].get(parameter),
            "new": result["new"].get(parameter), "mode": mode, "actor": name,
            "phrase_used": bool(needed and phrase.strip() == needed)})
        return JSONResponse({"applied": True, "parameter": parameter,
                             "old": result["old"].get(parameter),
                             "new": result["new"].get(parameter)})

    @app.get("/api/overview")
    def overview():
        return JSONResponse(load_state(paths))

    @app.get("/api/positions")
    def positions():
        return JSONResponse(load_state(paths)["positions"])

    @app.get("/api/events")
    def events():
        return JSONResponse(load_state(paths)["events"])

    @app.get("/api/health")
    def health():
        state = load_state(paths)
        return JSONResponse({"feed": state["feed"], "mode": state["mode"],
                             "kill_switch": state["kill_switch"]["active"]})

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(), host="127.0.0.1", port=8050)
