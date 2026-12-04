"""Strategy bot runner: config/bot.yaml -> StrategyBot -> one cycle every interval_minutes. PAPER ONLY.

Usage:
  python scripts/run/run_strategy_bot.py --base-url http://127.0.0.1:5000 --paper-capital 100000
  Stop: create the file <state-dir>/stop.flag (the loop checks it every second).

Needs OPENALGO_API_KEY in the environment or the repo-root .env.
Paper capital is simulated. The default is 1000000 (10 lakh, same as config/settings.yaml risk_budget). Set 0 to approve no entries.
This runner refuses analyze and live mode. The bot itself also refuses live (live_enabled must stay false).
Flow stage: Algo router, Risk gate, Approved order queue, Audit log
Status: PHASE 3 IMPLEMENTED (paper only; the data source must be approved in config/data_sources.yaml)
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import time
from datetime import datetime, time as dtime
from typing import Any, Callable, Optional, Tuple

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from quant.audit.log import AuditLog  # noqa: E402
from quant.core.config import RiskLimits  # noqa: E402
from quant.core.time_ist import naive_ist  # noqa: E402
from quant.execution.openalgo_client import OpenAlgoClient, PaperBroker, http_transport  # noqa: E402
from quant.execution.readonly_client import OpenAlgoReadOnly  # noqa: E402
from quant.execution.strategy_bot import load_bot_config, BotConfig, BotRefused, PaperSender, StrategyBot  # noqa: E402
from quant.data.live_bars import LiveBars  # noqa: E402
from quant.data.mtf_bars import MultiTimeframeBars  # noqa: E402
from quant.core.setup_store import load_timeframes  # noqa: E402
from quant.engines.alpha.strategies.engulf_sequence_strategy import SequenceStrategy  # noqa: E402
from quant.engines.alpha.strategies.owner_patterns import SEQUENCE_KINDS  # noqa: E402
from quant.monitor.paper_loop import now_ist  # noqa: E402
from quant.monitor.safe_mode import SafeMode  # noqa: E402
from quant.notify.alerts import Alerts  # noqa: E402
from quant.risk.controls import HaltHandler  # noqa: E402
from quant.risk.gate import RiskState  # noqa: E402
from quant.risk.kill_switch import KillSwitch  # noqa: E402
from quant.risk.squareoff import MIS_PRODUCTS  # noqa: E402

STOP_FLAG = "stop.flag"
#: End-of-session stop rules (IST), owner-approved 2026-12-04. Checked in this order:
#:   1. Open MIS after MIS_SQUARE_OFF: the bot squares it off, then the runner stops (never before flat).
#:   2. Flat after FLAT_STOP: stop.
#:   3. Open CNC at EMPTY_STOP (market close): keep managing its stop and target until then, then stop
#:      and log a normal overnight CNC notice (not a CRITICAL unmanaged-position error).
#:   4. Otherwise (before 15:30): keep running.
MIS_SQUARE_OFF = dtime(15, 15)
FLAT_STOP = dtime(15, 25)
EMPTY_STOP = dtime(15, 30)
OVERNIGHT_CNC = "overnight CNC held"


def end_of_session_stop(now: dtime, positions, mis_squared_off: bool = False) -> Optional[str]:
    """Reason to stop the runner now, or None to keep running. Rules are in the module header.

    positions: the bot's open positions (values with a .product attribute). A blank product (saved before
    the field existed) counts as held overnight, i.e. not MIS.
    mis_squared_off: True when an MIS position was open at or after MIS_SQUARE_OFF earlier in this run.
    The runner stops once that MIS is flat. Any MIS still open keeps the runner alive, so the bot's
    square-off can close it.
    """
    products = [str(getattr(p, "product", "") or "").strip().upper() for p in positions]
    if any(code in MIS_PRODUCTS for code in products):
        return None  # rule 1: the bot squares MIS off first; never stop while it is open
    if mis_squared_off and not products:
        return "MIS squared off after 15:15"  # rule 1: square off, then stop
    if not products and now >= FLAT_STOP:
        return "flat after 15:25"  # rule 2
    if products and now >= EMPTY_STOP:
        return OVERNIGHT_CNC  # rule 3: CNC left at market close; the caller logs a notice, not a CRITICAL
    return None  # rule 4


def _strategy_params(bot_cfg_path) -> dict:
    """Read strategies.<name>.params from config/bot.yaml. Empty dict when absent.

    Schema:
      strategies:
        - ocl
          params:
            symbol: RELIANCE
            htf_interval: 5m
    Unknown top-level keys are already refused by BotConfig.from_yaml; the params block is
    read separately here so the dataclass schema stays untouched.
    """
    try:
        data = yaml.safe_load(pathlib.Path(bot_cfg_path).read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    out = {}
    for entry in data.get("strategies", []):
        if isinstance(entry, str):
            out.setdefault(entry, {})
        elif isinstance(entry, dict) and isinstance(entry.get("name"), str):
            out[entry["name"]] = entry.get("params") or {}
    return out
PAPER_SYMBOL_LABEL = "PORTFOLIO"  # the engulfing class needs a symbol; the bot uses the screen's symbols instead


def _make_strategy(name: str, strategy_params: Optional[dict] = None, feed=None,
                   equity: Optional[float] = None, loss_ceiling: Optional[float] = None):
    if name in SEQUENCE_KINDS:
        if feed is None:
            raise BotRefused(f"{name} needs MTF, HTF and LTF set in the trade setup; the runner does not start without them")
        from quant.engines.alpha.strategies.risk_ladder import load_cycle_settings
        cyc = load_cycle_settings(ROOT / "config" / "settings.yaml")
        return SequenceStrategy(feed, name, SEQUENCE_KINDS[name], target_r=cyc["target_r"],
                                equity=equity, loss_ceiling=loss_ceiling,
                                symbol_allocation_pct=cyc["symbol_allocation_pct"],
                                aggressive_share=cyc["aggressive_share"])
    raise BotRefused(f"strategy {name!r} is not wired into the bot runner")


def build_bot(*, bot_cfg_path, limits_path, state_dir, reader, api_key: str,
              paper_capital: float, broker=None, alerts: Optional[Alerts] = None,
              on_critical: Optional[Callable[[str], None]] = None,
              timeframes: Optional[dict] = None) -> Tuple[StrategyBot, AuditLog]:
    """Wire the bot from config. Raises BotRefused for any mode other than paper."""
    cfg = load_bot_config(bot_cfg_path)
    if cfg.mode != "paper":
        raise BotRefused(f"this runner is paper only; config mode is {cfg.mode!r}")
    if cfg.live_enabled:
        raise BotRefused("live_enabled must stay false")
    strategy_params = _strategy_params(bot_cfg_path)
    from quant.engines.alpha.strategies.risk_ladder import load_cycle_settings as _load_cycle
    cycle_cfg = _load_cycle(ROOT / "config" / "settings.yaml")  # owner N and loss ceiling (None = not set)
    tf = timeframes or {}
    feed = None
    if all(tf.get(k) for k in ("mtf", "htf", "ltf")):
        feed = MultiTimeframeBars(reader, api_key, {k: tf[k] for k in ("mtf", "htf", "ltf")})
    state_dir = pathlib.Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    audit = AuditLog(state_dir / "audit.jsonl")
    alerts = alerts or Alerts(on_critical=on_critical)
    bot = StrategyBot(
        cfg=cfg,
        strategies=[_make_strategy(n, strategy_params, feed, equity=float(paper_capital),
                                   loss_ceiling=cycle_cfg["loss_ceiling"]) for n in cfg.strategies],
        bars=LiveBars(reader, api_key),
        sender=PaperSender(broker or PaperBroker()),
        audit=audit,
        api_key=api_key,
        read_funds=lambda: float(paper_capital),
        limits=RiskLimits.from_yaml(limits_path),
        kill=KillSwitch(state_dir / "kill.json"),
        safe=SafeMode(audit),
        halt=HaltHandler(),
        state=RiskState(),
        alerts=alerts,
        cycle_loss_ceiling=cycle_cfg["loss_ceiling"],
        cycle_portfolio_loss_ceiling=cycle_cfg["portfolio_loss_ceiling"],
        cycle_symbol_allocation_pct=cycle_cfg["symbol_allocation_pct"],
    )
    bot.run_startup_recon(None)  # paper: no broker book to compare, so entries are allowed
    return bot, audit


CYCLE_ERROR_ALERT_AFTER = 3


def _escalate_cycle_failures(bot, failures: int, exc: Exception) -> None:
    """Repeated cycle errors: CRITICAL alert, and entries blocked by the kill switch. Exits still run each cycle."""
    msg = f"{failures} cycles in a row failed ({exc!r}); new entries blocked, check exits and positions"
    alert = getattr(bot, "_alert", None)
    if callable(alert):
        alert("CRITICAL", msg)
    kill = getattr(bot, "_kill", None)
    if kill is not None and not kill.active:
        kill.trip(f"repeated cycle failures: {failures}", source="automatic")


SCREEN_REFRESH_EVERY_SECONDS = 300  # the bot refuses a screen older than 10 minutes; refresh every 5


def run(bot: StrategyBot, audit: AuditLog, *, state_dir, clock: Callable[[], datetime] = now_ist,
        sleep: Callable[[float], None] = time.sleep, max_cycles: Optional[int] = None,
        refresh: Optional[Callable[[datetime], Any]] = None,
        refresh_every_seconds: float = SCREEN_REFRESH_EVERY_SECONDS,
        session_end: bool = True) -> int:
    """Run cycles until max_cycles, the stop flag, or an end-of-session rule. An error in one cycle is logged; the loop goes on.

    refresh (optional): called before a cycle when refresh_every_seconds have passed since the last
    refresh (and once at the start). It rewrites the screen file. A refresh error is audited and never
    stops the loop; the screen then goes stale and the bot stops NEW entries after its 10-minute limit.

    session_end: apply end_of_session_stop() (IST rules). False = no session-end stop.
    """
    stop = pathlib.Path(state_dir) / STOP_FLAG
    done = 0
    failures = 0  # consecutive cycles that raised (audit fix 3, 2026-11-26)
    last_refresh: Optional[datetime] = None

    mis_late = False  # an MIS position was open at or after MIS_SQUARE_OFF in this run

    def session_reason() -> Optional[str]:
        nonlocal mis_late
        if not session_end:
            return None
        now_t = naive_ist(clock()).time()
        positions = list(getattr(bot, "_positions", {}).values())
        if now_t >= MIS_SQUARE_OFF and any(
                str(getattr(p, "product", "") or "").strip().upper() in MIS_PRODUCTS for p in positions):
            mis_late = True
        return end_of_session_stop(now_t, positions, mis_squared_off=mis_late)

    while max_cycles is None or done < max_cycles:
        if stop.exists():
            audit.append("runner_stopped", {"reason": "stop flag", "cycles": done})
            break
        reason = session_reason()
        if reason is not None:
            if reason == OVERNIGHT_CNC:
                # Normal end-of-day notice. CNC is held overnight with its broker stop; not a CRITICAL error.
                held = sorted(getattr(bot, "_positions", {}).keys())
                audit.append("overnight_cnc_notice", {"positions": held, "count": len(held),
                                                      "note": "CNC held overnight; exits managed on the next run"})
            audit.append("runner_stopped", {"reason": f"session end: {reason}", "cycles": done})
            break
        if refresh is not None:
            now = clock()
            if last_refresh is None or (now - last_refresh).total_seconds() >= refresh_every_seconds:
                last_refresh = now
                try:
                    audit.append("screen_refresh", {"result": refresh(now)})
                except Exception as exc:  # noqa: BLE001 - a refresh problem must not stop the bot
                    audit.append("screen_refresh_error", {"error": repr(exc)})
        try:
            bot.cycle(clock())
            failures = 0
        except BotRefused:
            raise
        except Exception as exc:  # noqa: BLE001 - one bad cycle must not kill the runner
            failures += 1
            audit.append("cycle_error", {"error": repr(exc), "consecutive": failures})
            if failures % CYCLE_ERROR_ALERT_AFTER == 0:
                _escalate_cycle_failures(bot, failures, exc)
        # 2026-12-04: the live loop must close the history-call counter too, or no history_feed entry is written.
        closer = getattr(bot, "close_history_cycle", None)
        if closer is not None:
            closer()
        done += 1
        if max_cycles is not None and done >= max_cycles:
            break
        tick = getattr(bot, "vwap_tick", None)
        poll_s = max(1, int(bot.cfg.vwap_poll_seconds))
        for i in range(int(bot.cfg.interval_minutes * 60)):  # sleep 1 s at a time so STOP is quick
            if stop.exists():
                break
            if session_reason() is not None:
                break  # the top of the loop audits the session-end stop
            if tick is not None and i % poll_s == 0:
                try:
                    tick(clock())
                except Exception as exc:  # noqa: BLE001 - a quote problem must not stop the bot
                    audit.append("vwap_tick_error", {"error": repr(exc)})
            peg_tick = getattr(bot, "peg_slicer_tick", None)
            if peg_tick is not None and i % poll_s == 0:
                try:
                    peg_tick(clock())
                except Exception as exc:  # noqa: BLE001 - one peg problem must not stop the bot
                    audit.append("peg_tick_error", {"error": repr(exc)})
            sleep(1)
    return done


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", default=str(ROOT / "config" / "bot.yaml"))
    p.add_argument("--limits", default=str(ROOT / "config" / "risk_limits.yaml"))
    p.add_argument("--settings", default=str(ROOT / "config" / "settings.yaml"))
    p.add_argument("--state-dir", default=str(ROOT / "data" / "bot"))
    p.add_argument("--base-url", required=True, help="OpenAlgo server URL (read-only history)")
    p.add_argument("--paper-capital", type=float, default=1_000_000.0,
                   help="simulated capital in INR (default 10 lakh; 0 approves no entries)")
    p.add_argument("--max-cycles", type=int, default=None)
    args = p.parse_args(argv)

    # Item B (2026-12-01): one trading process at a time. Taken before any other work.
    from quant.core import single_instance as si
    if not si.acquire(si.bot_lock_path()):
        print(f"run_strategy_bot: refused - another trading process holds {si.BOT_LOCK} "
              f"({si.holder_info(si.bot_lock_path())})", flush=True)
        return si.EXIT_ALREADY_RUNNING

    api_key = OpenAlgoClient.api_key_from_env()
    reader = OpenAlgoReadOnly(args.base_url, http_transport)
    bot, audit = build_bot(
        bot_cfg_path=args.config, limits_path=args.limits, state_dir=args.state_dir, reader=reader,
        api_key=api_key, paper_capital=args.paper_capital,
        timeframes=load_timeframes(args.settings),
        on_critical=lambda msg: print(f"CRITICAL: {msg}", flush=True),
    )
    from quant.data.screen_refresh import make_screen_refresher, make_screener_scraper
    source = ROOT / "data" / "screened" / "last_screen.json"
    refresh = make_screen_refresher(
        reader, api_key,
        source=source,
        target=ROOT / bot.cfg.screen_path,
        # Scrape screener.in only when last_screen.json is missing or an hour old, so the
        # selection follows the saved screen without re-hitting the site every 5 minutes.
        scrape=make_screener_scraper(source=source),
        # Phase 3 (audit item 9): paper uses the same owner switches (M and A) as live, so the
        # paper universe matches the live universe.
        manual_path=ROOT / "data" / "screened" / "manual_symbols.json",
        mode_path=ROOT / "data" / "screened" / "source_mode.json",
    )
    run(bot, audit, state_dir=args.state_dir, max_cycles=args.max_cycles, refresh=refresh)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
