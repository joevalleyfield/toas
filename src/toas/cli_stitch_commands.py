from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .cli_usage import STITCH_USAGE
from .history_stitch import StitchFileOutcome, stitch_events_file


def _parse_stitch_args(
    args: list[str], *, default_events_path: Path
) -> tuple[Path, Path | None, bool, bool]:
    events_path: Path | None = None
    output_path: Path | None = None
    in_place = False
    backup = True

    idx = 0
    while idx < len(args):
        token = args[idx]
        if token == "--in-place":
            in_place = True
            idx += 1
        elif token == "--no-backup":
            backup = False
            idx += 1
        elif token in {"--output", "-o"}:
            if idx + 1 >= len(args):
                raise SystemExit(STITCH_USAGE)
            output_path = Path(args[idx + 1])
            idx += 2
        elif token.startswith("-"):
            raise SystemExit(f"unknown stitch option: {token}\n{STITCH_USAGE}")
        elif events_path is None:
            events_path = Path(token)
            idx += 1
        else:
            raise SystemExit(STITCH_USAGE)

    if in_place and output_path is not None:
        raise SystemExit("stitch accepts only one of --in-place or --output")
    return (events_path or default_events_path), output_path, in_place, backup


def _format_stitch_lines(outcome: StitchFileOutcome, *, before_count: int) -> list[str]:
    result = outcome.result
    after_count = len(result.repaired_events)
    if result.status == "clean":
        lines = [f"history stitch: clean (source={outcome.source_path}, events={after_count})"]
        if outcome.output_path is not None:
            lines.append(f"wrote: {outcome.output_path}")
        return lines

    mode = "applied" if outcome.output_path is not None else "dry-run"
    lines = [
        f"history stitch ({mode}): source={outcome.source_path} "
        f"events={before_count}->{after_count} "
        f"collapsed={len(result.collapsed)} "
        f"reparented={len(result.reparented)} "
        f"remapped_records={result.remapped_record_count}",
        "collapsed:",
    ]
    for dup in result.collapsed:
        parent = dup.parent_id or "n0"
        channel = f", channel={dup.channel}" if dup.channel else ""
        lines.append(
            f"  {dup.duplicate_id} -> {dup.canonical_id} (parent={parent}, role={dup.role}{channel})"
        )
    if result.reparented:
        lines.append("reparented:")
        for rep in result.reparented:
            lines.append(f"  {rep.message_id}: {rep.old_parent_id} -> {rep.new_parent_id}")
    if outcome.backup_path is not None:
        lines.append(f"backup: {outcome.backup_path}")
    if outcome.output_path is not None:
        lines.append(f"wrote: {outcome.output_path}")
    else:
        lines.append("run with --in-place (writes backup) or --output <path> to apply")
    if outcome.index_rebuilt:
        lines.append("index: rebuilt")
    return lines


def run_cli_stitch(
    args: list[str],
    *,
    default_events_path: Path | None = None,
    print_fn: Callable[..., None] = print,
) -> None:
    if default_events_path is None:
        from .runtime.request_ops import resolve_events_path

        default_events_path = Path(resolve_events_path())

    events_path, output_path, in_place, backup = _parse_stitch_args(
        args,
        default_events_path=default_events_path,
    )
    try:
        outcome = stitch_events_file(
            events_path,
            output_path=output_path,
            in_place=in_place,
            backup=backup,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(str(exc)) from None

    before_count = len(outcome.result.repaired_events) + len(outcome.result.collapsed)
    for line in _format_stitch_lines(outcome, before_count=before_count):
        print_fn(line)
