"""Read-only export and editor comparison for completed background runs."""

import argparse
import json
import sys
from pathlib import Path

from .runtime.run_recovery import find_recovery, recovery_state


def run_recover_cli(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="toas recover")
    parser.add_argument("run_id", nargs="?")
    parser.add_argument("--session")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--stdin", action="store_true")
    args = parser.parse_args(argv)
    if not (args.run_id or args.session) or (args.stdin and not args.json):
        parser.error("supply a run ID or --session PATH, and use --json with --stdin")
    match = find_recovery(Path.cwd(), args.session, args.run_id, archived=not args.stdin)
    if args.json:
        text = sys.stdin.read() if args.stdin else None
        if match and text is None and args.session and Path(args.session).is_file():
            text = Path(args.session).read_text(encoding="utf-8")
        print(json.dumps(recovery_state(match, text)))
    elif match:
        sys.stdout.write(match.transcript)
    else:
        raise ValueError(
            "No completed transcript for this run and surface. "
            "Check toas board --local --json and verify effects before retrying."
        )
