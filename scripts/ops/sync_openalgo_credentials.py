"""sync_openalgo_credentials.py - copy the OpenAlgo and Broker logins into _restored/.env.

Plain English: the dashboard's OpenAlgo and Broker tabs save into the repo `.env`. OpenAlgo
boots from `_restored/.env`. This script copies those credential lines across so OpenAlgo
always has the current login. It runs at install and before each OpenAlgo start.

Rules:
* Only the credential names in the dashboard's OpenAlgo and Broker tabs are copied (see
  ``quant.core.credential_update.GROUPS``). Every other line in `_restored/.env` is left alone.
* Direction is repo `.env` -> `_restored/.env`. A key that is empty in the repo `.env` is skipped,
  so an empty field never wipes a value OpenAlgo already has.
* Values are never printed or logged. The output lists key NAMES only.
* Copies only the broker and OpenAlgo login names from the repo `.env`. Separately, on the first
  install only (no OpenAlgo database yet), it adds the keys OpenAlgo needs to boot to `_restored/.env`
  and generates fresh random values for APP_KEY, API_KEY_PEPPER and FERNET_SALT. Existing values are
  never changed, and nothing is generated once a database exists.

Run: python scripts/ops/sync_openalgo_credentials.py            (sync now)
     python scripts/ops/sync_openalgo_credentials.py --dry-run  (show what would change)
"""
from __future__ import annotations

import argparse
import re
import secrets
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from quant.core import credential_update as cu  # noqa: E402
from quant.core.env_write import write_env_values_or_create  # noqa: E402
from quant.core.openalgo_apikey import read_env_value  # noqa: E402

SYNC_GROUPS = ("openalgo", "broker")
#: Shown by the dashboard but written by the login flow, so never copied from here.
NEVER_COPY = {"OPENALGO_API_KEY"}


def credential_names() -> List[str]:
    """The names this script copies: editable fields of the OpenAlgo and Broker tabs."""
    names: List[str] = []
    for group in cu.GROUPS:
        if group["id"] not in SYNC_GROUPS:
            continue
        for field in group["fields"]:
            if field["editable"] and field["name"] not in NEVER_COPY:
                names.append(field["name"])
    return names


def plan(source: Path, target: Path) -> Tuple[Dict[str, str], List[str], List[str]]:
    """(updates, unchanged, skipped_empty). Values stay in memory only."""
    updates: Dict[str, str] = {}
    unchanged: List[str] = []
    skipped: List[str] = []
    for name in credential_names():
        src_value = read_env_value(source, name)
        if not src_value:
            skipped.append(name)
            continue
        if read_env_value(target, name) == src_value:
            unchanged.append(name)
        else:
            updates[name] = src_value
    return updates, unchanged, skipped


#: The keys OpenAlgo refuses to boot without (openalgo_platform/utils/env_check.py, required_vars).
OPENALGO_REQUIRED = (
    "ENV_CONFIG_VERSION", "APP_KEY", "API_KEY_PEPPER", "DATABASE_URL", "NGROK_ALLOW", "HOST_SERVER",
    "FLASK_HOST_IP", "FLASK_PORT", "FLASK_DEBUG", "FLASK_ENV", "LOGIN_RATE_LIMIT_MIN",
    "LOGIN_RATE_LIMIT_HOUR", "API_RATE_LIMIT", "ORDER_RATE_LIMIT", "SMART_ORDER_RATE_LIMIT",
    "WEBHOOK_RATE_LIMIT", "STRATEGY_RATE_LIMIT", "SESSION_EXPIRY_TIME", "WEBSOCKET_HOST",
    "WEBSOCKET_PORT", "WEBSOCKET_URL", "LOG_TO_FILE", "LOG_LEVEL", "LOG_DIR", "LOG_FORMAT", "LOG_RETENTION",
    "VALID_BROKERS",
)
#: Fresh random values, the same shapes OpenAlgo's own first-run code uses (env_check._NEW_ENV_SECRETS).
FRESH_SECRETS = {"APP_KEY": lambda: secrets.token_hex(32),
                 "API_KEY_PEPPER": lambda: secrets.token_hex(32),
                 "FERNET_SALT": lambda: secrets.token_hex(16)}
OPENALGO_SAMPLE = ROOT / "src" / "quant" / "openalgo_platform" / ".sample.env"
OPENALGO_DB_DIR = ROOT / "src" / "quant" / "openalgo_platform" / "db"


def _has_key(path: Path, name: str) -> bool:
    if not path.is_file():
        return False
    return re.search(rf"^\s*(?:export\s+)?{re.escape(name)}\s*=", path.read_text(encoding="utf-8"), re.M) is not None


def _sample_value(name: str) -> str:
    """The value .sample.env ships for a key, without quotes or a trailing comment."""
    for line in OPENALGO_SAMPLE.read_text(encoding="utf-8").splitlines():
        m = re.match(rf"^\s*{re.escape(name)}\s*=\s*(.*)$", line)
        if not m:
            continue
        raw = m.group(1).strip()
        if raw[:1] in ("'", '"'):
            end = raw.find(raw[0], 1)
            return raw[1:end] if end > 0 else raw[1:]
        return raw.split(" #", 1)[0].strip()
    return ""


def database_exists() -> bool:
    """True when an OpenAlgo database already exists. Then no new secret may be written."""
    for folder in (cu.RESTORED_ENV.parent / "db", OPENALGO_DB_DIR):
        if folder.is_dir() and any(p.name.endswith((".db", ".duckdb")) for p in folder.iterdir()):
            return True
    return False


def complete_openalgo_env(target: Path = cu.RESTORED_ENV, dry_run: bool = False) -> List[str]:
    """Add the required OpenAlgo keys that _restored/.env lacks. Returns the names added.

    Existing lines are never changed. Secrets are generated only when no database exists, because
    a new key would make a stored password or broker session unreadable.
    """
    if database_exists() or not OPENALGO_SAMPLE.is_file():
        return []
    missing = [name for name in OPENALGO_REQUIRED if not _has_key(target, name)]
    if not missing or dry_run:
        return missing
    updates = {name: (FRESH_SECRETS[name]() if name in FRESH_SECRETS else _sample_value(name))
               for name in missing}
    target.parent.mkdir(parents=True, exist_ok=True)
    write_env_values_or_create(target, updates)
    return missing


def sync(source: Path = cu.REPO_ENV, target: Path = cu.RESTORED_ENV, dry_run: bool = False) -> dict:
    """Copy changed credentials from source to target. Returns names only."""
    added = complete_openalgo_env(target, dry_run=dry_run)
    updates, unchanged, skipped = plan(source, target)
    if updates and not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        write_env_values_or_create(target, updates)
    return {"added": sorted(added), "changed": sorted(updates), "unchanged": unchanged,
            "skipped_empty": skipped, "dry_run": dry_run}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    args = parser.parse_args(argv)
    try:
        report = sync(dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001 - report the failure, never the value
        print(f"[FAIL] credential sync failed: {type(exc).__name__}")
        return 1
    verb = "would copy" if args.dry_run else "copied"
    print(f"[sync] {'would add' if args.dry_run else 'added'} missing OpenAlgo keys: "
          f"{', '.join(report['added']) or 'none'}")
    print(f"[sync] {verb}: {', '.join(report['changed']) or 'nothing new'}")
    print(f"[sync] already the same: {len(report['unchanged'])}  "
          f"empty in repo .env (skipped): {', '.join(report['skipped_empty']) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
