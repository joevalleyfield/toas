"""Read-only export and editor comparison for completed background runs."""

import argparse
import difflib
import json
import sys
from pathlib import Path

from .runtime.rendering_edges import apply_newline_style
from .runtime.run_recovery import RunRecovery, find_recovery, recovery_state


def _write_recovery_diff(match: RunRecovery, session_arg: str | None, *, from_stdin: bool) -> None:
    if from_stdin:
        text, label = sys.stdin.read(), "<stdin>"
    else:
        label = session_arg or match.session_path
        target = Path(session_arg) if session_arg else Path.cwd() / match.session_path
        if not target.is_file():
            raise ValueError(f"Session file not found: {label}")
        text = target.read_text(encoding="utf-8")
    current = apply_newline_style(text, "\n")
    recovered = apply_newline_style(match.transcript, "\n")
    diff_lines = list(
        difflib.unified_diff(
            current.splitlines(keepends=True),
            recovered.splitlines(keepends=True),
            fromfile=label,
            tofile=f"recovered:{match.run_id}",
        )
    )
    if diff_lines:
        sys.stdout.write(
            "".join(
                line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n"
                for line in diff_lines
            )
        )
        return
    sys.stdout.write(
        f"No differences between {label} and recovered:{match.run_id} "
        f"(state: {match.state(text)}).\n"
    )


def run_recover_cli(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="toas recover")
    parser.add_argument("run_id", nargs="?")
    parser.add_argument("--session")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true")
    mode.add_argument("--diff", action="store_true")
    parser.add_argument("--stdin", action="store_true")
    args = parser.parse_args(argv)
    if not (args.run_id or args.session) or (args.stdin and not (args.json or args.diff)):
        parser.error("supply a run ID or --session PATH, and use --json or --diff with --stdin")
    match = find_recovery(
        Path.cwd(), args.session, args.run_id, archived=not (args.json and args.stdin)
    )
    if args.json:
        text = sys.stdin.read() if args.stdin else None
        if match and text is None and args.session and Path(args.session).is_file():
            text = Path(args.session).read_text(encoding="utf-8")
        print(json.dumps(recovery_state(match, text)))
    elif match is None:
        raise ValueError(
            "No completed transcript for this run and surface. "
            "Check toas board --local --json and verify effects before retrying."
        )
    elif args.diff:
        _write_recovery_diff(match, args.session, from_stdin=args.stdin)
    else:
        sys.stdout.write(match.transcript)
