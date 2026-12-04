"""Remove regenerable build and cache output to keep the workspace small.

Dry run by default: prints what would go and how much space it frees.
Pass --apply to actually delete.

Removes ONLY:
  * graphify-out/<YYYY-MM-DD>/   same-day graph snapshots (live graph is kept)
  * __pycache__/, .pytest_cache/, .numba_cache/, .llvm_tmp/ folders

Never touches: .git, any .venv, node_modules, Temp/ (parked code), data/,
graphify-out/graph.json or its cache/, or any source file.

Usage:
  python scripts/ops/prune_generated.py            # dry run
  python scripts/ops/prune_generated.py --apply    # delete
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CACHE_DIR_NAMES = {"__pycache__", ".pytest_cache", ".numba_cache", ".llvm_tmp"}
SKIP_DIR_NAMES = {".git", ".venv", "node_modules", "venv"}
DATED_SNAPSHOT = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def find_targets(root: Path) -> list[Path]:
    targets: list[Path] = []
    snapshots = root / "graphify-out"
    if snapshots.is_dir():
        for child in snapshots.iterdir():
            if child.is_dir() and DATED_SNAPSHOT.match(child.name):
                targets.append(child)

    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or entry.is_symlink():
                continue
            if entry.name in CACHE_DIR_NAMES:
                targets.append(entry)
                continue  # no need to descend into a cache we are removing
            if entry.name in SKIP_DIR_NAMES:
                continue
            stack.append(entry)
    return sorted(targets)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true",
                        help="delete the targets (default: dry run)")
    args = parser.parse_args()

    targets = find_targets(ROOT)
    total = 0
    for target in targets:
        size = dir_size(target)
        total += size
        print(f"{size / 1e6:9.2f} MB  {target.relative_to(ROOT)}")

    verb = "Deleted" if args.apply else "Would delete"
    print(f"\n{verb} {len(targets)} folder(s), {total / 1e6:.2f} MB total.")
    if not args.apply:
        print("Dry run only. Re-run with --apply to delete.")
        return 0

    failed = 0
    for target in targets:
        try:
            shutil.rmtree(target)
        except OSError as exc:
            failed += 1
            print(f"could not remove {target}: {exc}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
