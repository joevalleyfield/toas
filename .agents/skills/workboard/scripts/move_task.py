"""Move a task between queues and refresh the repository workboard."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("close", "reopen"))
    parser.add_argument("task_id", help="Task filename without the .md suffix")
    parser.add_argument("--dry-run", action="store_true", help="Show the move without writing")
    args = parser.parse_args()
    task_id = args.task_id
    if not task_id or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-" for char in task_id):
        parser.error("task ID must contain only lowercase letters, digits, and hyphens")

    tasks = Path("tasks")
    sync_script = tasks / "scripts" / "sync_workboard.py"
    workboard = tasks / "WORKBOARD.md"
    if not sync_script.is_file() or not workboard.is_file():
        parser.error("run this script from a repository with a TOAS-format task workboard")

    source_queue, destination_queue = ("open", "closed") if args.action == "close" else ("closed", "open")
    source = tasks / source_queue / f"{task_id}.md"
    destination = tasks / destination_queue / source.name
    if destination.exists() or destination.is_symlink():
        parser.error(f"destination already exists: {destination}")
    if not source.is_file() or source.is_symlink():
        parser.error(f"task file not found: {source}")
    if not destination.parent.is_dir():
        parser.error(f"destination queue not found: {destination.parent}")

    print(f"Move {source} to {destination} and refresh {workboard}.", flush=True)
    if args.dry_run:
        return 0

    source.rename(destination)
    try:
        subprocess.run([sys.executable, str(sync_script)], check=True)
    except (OSError, subprocess.CalledProcessError):
        destination.rename(source)
        print(f"Workboard refresh failed. Moved {source} back to {source_queue}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
