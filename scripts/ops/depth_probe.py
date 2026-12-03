"""Depth probe (2026-12-03): asks OpenAlgo for depth per symbol and prints what came back.

Read-only. Run it during market hours (09:15-15:30 IST) on the live PC to check that the
symbols, exchange and token codes give a book. Prints one line per symbol:
symbol, status, bid levels, ask levels, and the time taken.

Usage:
  set OPENALGO_API_KEY=...        (or pass --api-key)
  python scripts/ops/depth_probe.py --base-url http://127.0.0.1:5000 --symbols INFY TCS ITC
"""
from __future__ import annotations

import argparse
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from quant.execution.openalgo_client import http_transport  # noqa: E402
from quant.execution.readonly_client import OpenAlgoReadOnly  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default=os.getenv("OPENALGO_BASE_URL", "http://127.0.0.1:5000"))
    ap.add_argument("--api-key", default=os.getenv("OPENALGO_API_KEY", ""))
    ap.add_argument("--exchange", default="NSE")
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--symbols", nargs="+", required=True)
    args = ap.parse_args(argv)
    if not args.api_key:
        print("no API key: set OPENALGO_API_KEY or pass --api-key")
        return 2

    ro = OpenAlgoReadOnly(args.base_url, transport=lambda url, payload: http_transport(url, payload, timeout=args.timeout))
    failed = 0
    for sym in args.symbols:
        started = time.monotonic()
        try:
            reply = ro.depth(args.api_key, sym, args.exchange)
        except Exception as exc:  # noqa: BLE001 - report and continue with the next symbol
            failed += 1
            print(f"{sym:12} ERROR {type(exc).__name__}: {exc} ({time.monotonic() - started:.1f}s)")
            continue
        took = time.monotonic() - started
        data = reply.get("data") if isinstance(reply, dict) else None
        ok = isinstance(reply, dict) and reply.get("status") == "success" and isinstance(data, dict)
        bids = len(data.get("bids", [])) if ok else 0
        asks = len(data.get("asks", [])) if ok else 0
        if not (ok and bids):
            failed += 1
        status = "success" if ok else str(reply.get("status") if isinstance(reply, dict) else "bad_reply")
        print(f"{sym:12} {status:8} bids={bids} asks={asks} ({took:.1f}s)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
