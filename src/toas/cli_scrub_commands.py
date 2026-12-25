from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from .cli_usage import SCRUB_USAGE
from .history_scrub import (
    NeedleInputSpec,
    ScrubFileOutcome,
    ScrubMessageRef,
    ScrubOptions,
    load_needles,
    scrub_events_file,
)


@dataclass
class _ParsedScrubArgs:
    events_path: Path | None = None
    needle_files: list[Path] = field(default_factory=list)
    needle_envs: list[str] = field(default_factory=list)
    use_stdin: bool = False
    options: ScrubOptions = field(default_factory=ScrubOptions)


_BOOL_FLAGS = frozenset({"--needle-stdin", "--drop-malformed", "--apply", "--force", "--no-backup"})
_VALUE_OPTIONS = frozenset(
    {"--needle-file", "--needle-env", "--focus-head", "--export-restep", "--output", "-o"}
)


def _apply_flag(parsed: _ParsedScrubArgs, token: str) -> None:
    if token == "--needle-stdin":
        parsed.use_stdin = True
    elif token == "--drop-malformed":
        parsed.options = ScrubOptions(**{**parsed.options.__dict__, "drop_malformed": True})
    elif token == "--apply":
        parsed.options = ScrubOptions(**{**parsed.options.__dict__, "apply": True})
    elif token == "--force":
        parsed.options = ScrubOptions(**{**parsed.options.__dict__, "force": True})
    else:
        parsed.options = ScrubOptions(**{**parsed.options.__dict__, "backup": False})


def _apply_value_option(parsed: _ParsedScrubArgs, token: str, value: str) -> None:
    if token == "--needle-file":
        parsed.needle_files.append(Path(value))
    elif token == "--needle-env":
        parsed.needle_envs.append(value)
    elif token == "--focus-head":
        parsed.options = ScrubOptions(**{**parsed.options.__dict__, "focus_head": value})
    elif token == "--export-restep":
        parsed.options = ScrubOptions(
            **{**parsed.options.__dict__, "export_restep_path": Path(value)}
        )
    else:
        parsed.options = ScrubOptions(**{**parsed.options.__dict__, "output_path": Path(value)})


def _parse_scrub_args(
    args: list[str], *, default_events_path: Path
) -> tuple[Path, NeedleInputSpec, ScrubOptions]:
    parsed = _ParsedScrubArgs()
    idx = 0
    while idx < len(args):
        token = args[idx]
        if token == "--needle" or token.startswith("--needle="):
            raise SystemExit(
                "raw --needle on argv is disallowed; "
                "use --needle-file, --needle-env, --needle-stdin, or hidden prompt"
            )
        if token in _BOOL_FLAGS:
            _apply_flag(parsed, token)
            idx += 1
        elif token in _VALUE_OPTIONS:
            if idx + 1 >= len(args):
                raise SystemExit(SCRUB_USAGE)
            _apply_value_option(parsed, token, args[idx + 1])
            idx += 2
        elif token.startswith("-"):
            raise SystemExit(f"unknown scrub option: {token.split('=', 1)[0]}\n{SCRUB_USAGE}")
        elif parsed.events_path is None:
            parsed.events_path = Path(token)
            idx += 1
        else:
            raise SystemExit(SCRUB_USAGE)

    if parsed.options.apply and parsed.options.output_path is not None:
        raise SystemExit("scrub accepts only one of --apply or --output")
    spec = NeedleInputSpec(
        needle_files=tuple(parsed.needle_files),
        needle_envs=tuple(parsed.needle_envs),
        use_stdin=parsed.use_stdin,
    )
    return (parsed.events_path or default_events_path), spec, parsed.options


def _format_refs(refs: tuple[ScrubMessageRef, ...]) -> str:
    return ", ".join(
        f"{ref.message_id} (role={ref.role}{f', channel={ref.channel}' if ref.channel else ''})"
        for ref in refs
    )


def _format_header_line(outcome: ScrubFileOutcome) -> str:
    result = outcome.result
    lengths = ",".join(str(n) for n in result.needle_lengths)
    focus_label = (
        f"{result.descendants.focus_head_id or 'none'} ({result.descendants.focus_head_status})"
    )
    after_count = len(result.kept_events)
    if result.status == "clean":
        return (
            f"history scrub (clean): source={outcome.source_path} "
            f"needles={len(result.needle_lengths)} (lengths=[{lengths}]) "
            f"events={after_count} focus_head={focus_label}"
        )
    before_count = after_count + len(result.drops.pruned_messages) + result.drops.non_message_total
    mode = (
        "applied"
        if outcome.output_path == outcome.source_path
        else "written"
        if outcome.output_path is not None
        else "dry-run"
    )
    return (
        f"history scrub ({mode}): source={outcome.source_path} "
        f"needles={len(result.needle_lengths)} (lengths=[{lengths}]) "
        f"events={before_count}->{after_count} "
        f"dropped_messages={len(result.drops.pruned_messages)} "
        f"(roots={len(result.drops.pruned_subtree_roots)}) "
        f"dropped_non_messages={result.drops.non_message_total} "
        f"dropped_malformed={result.drops.dropped_malformed_count} "
        f"focus_head={focus_label}"
    )


def _format_drop_and_descendant_lines(outcome: ScrubFileOutcome) -> list[str]:
    result = outcome.result
    drops, desc = result.drops, result.descendants
    lines: list[str] = []
    if drops.pruned_subtree_roots:
        lines.append(f"pruned subtree roots: {_format_refs(drops.pruned_subtree_roots)}")
    if drops.directly_tainted_messages:
        lines.append(f"tainted messages: {_format_refs(drops.directly_tainted_messages)}")
    if drops.non_message_counts:
        summary = ", ".join(f"{kind}={count}" for kind, count in drops.non_message_counts)
        lines.append(f"dropped non-message records: {summary}")
    if drops.malformed_lines:
        line_nums = ", ".join(str(item.line_number) for item in drops.malformed_lines)
        tainted_count = sum(1 for item in drops.malformed_lines if item.tainted)
        lines.append(
            f"malformed lines: {len(drops.malformed_lines)} "
            f"(lines: {line_nums}; tainted={tainted_count})"
        )
        if not drops.dropped_malformed_count:
            lines.append("note: pass --drop-malformed to drop malformed lines")
    if desc.at_risk:
        lines.append(f"at-risk clean descendants on focus_head: {_format_refs(desc.at_risk)}")
        if outcome.output_path is None:
            lines.append(
                "note: --apply requires --force or restepping first "
                "(use --export-restep <path> to export clean turns)"
            )
    if desc.already_restepped:
        lines.append(
            f"already-restepped descendants (safe to prune): {_format_refs(desc.already_restepped)}"
        )
    if desc.abandoned:
        lines.append(
            "abandoned side-branch clean descendants (outside focus_head): "
            f"{_format_refs(desc.abandoned)}"
        )
    return lines


def _format_scrub_lines(outcome: ScrubFileOutcome) -> list[str]:
    result = outcome.result
    lines = [_format_header_line(outcome), *_format_drop_and_descendant_lines(outcome)]
    for hit in result.sealed_segment_hits:
        lines.append(
            f"WARNING: sealed segment {hit.path} contains {hit.hit_count} needle hit(s) "
            "(read-only; not modified)"
        )
    if outcome.restep_export_path is not None:
        lines.append(
            f"restep export: {outcome.restep_export_path} "
            f"(turns={len(result.descendants.export_messages)})"
        )
    if outcome.backup_path is not None:
        lines.append(f"backup: {outcome.backup_path}")
    if outcome.output_path is not None:
        lines.append(f"wrote: {outcome.output_path}")
    elif result.status != "clean":
        lines.append("run with --apply (writes backup and rebuilds events.idx) or --output <path>")
    if outcome.index_rebuilt:
        lines.append("index: rebuilt")
    return lines


def run_cli_scrub(
    args: list[str],
    *,
    default_events_path: Path | None = None,
    print_fn: Callable[..., None] = print,
    stdin: TextIO | None = None,
    getpass_fn: Callable[[str], str] | None = None,
) -> None:
    if default_events_path is None:
        from .runtime.request_ops import resolve_events_path

        default_events_path = Path(resolve_events_path())

    events_path, needle_spec, options = _parse_scrub_args(
        args, default_events_path=default_events_path
    )
    try:
        needles = load_needles(needle_spec, stdin=stdin, getpass_fn=getpass_fn)
        outcome = scrub_events_file(events_path, needles=needles, options=options)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None

    for line in _format_scrub_lines(outcome):
        print_fn(line)
