"""Recognize source-faithful file readers in expanded shell traces."""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from .xtrace_pipelines import ActivePipeline

_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*")
_SED_RANGE_RE = re.compile(r"^\s*(\d+)(?:\s*,\s*(\d+|\$))?\s*p\s*$")


@dataclass(frozen=True)
class ReaderInvocation:
    command_name: str
    path: str
    line_start: int | None = None
    line_end: int | None = None
    max_lines: int | None = None
    open_ended_from: int | None = None
    bounded: bool = False


def strip_command_prefix(tokens: list[str]) -> list[str]:
    idx = 0
    while idx < len(tokens) and _ASSIGNMENT_RE.fullmatch(tokens[idx]):
        idx += 1
    if idx < len(tokens) and tokens[idx] == "command":
        idx += 1
    return tokens[idx:]


def _parse_cat_reader(args: list[str]) -> ReaderInvocation | None:
    files: list[str] = []
    stop_opts = False
    for arg in args:
        if not stop_opts and arg == "--":
            stop_opts = True
        elif not stop_opts and arg.startswith("-") and arg != "-":
            continue
        else:
            files.append(arg)
    return ReaderInvocation("cat", files[0]) if len(files) == 1 and files[0] != "-" else None


def _parse_head_tail_option(
    args: list[str], idx: int, *, allow_plus: bool
) -> tuple[int, str, str] | None:
    arg = args[idx]
    result: tuple[int, str, str] | None = None
    if arg in {"-n", "-c", "--lines", "--bytes"}:
        if idx + 1 < len(args):
            result = (2, "lines" if arg in {"-n", "--lines"} else "bytes", args[idx + 1])
    elif len(arg) > 1 and arg[0] == "-" and arg[1:].isdigit():
        result = (1, "lines", arg[1:])
    elif allow_plus and len(arg) > 1 and arg[0] == "+" and arg[1:].isdigit():
        result = (1, "lines", arg)
    else:
        for prefix, kind in (
            ("--lines=", "lines"),
            ("--bytes=", "bytes"),
            ("-n", "lines"),
            ("-c", "bytes"),
        ):
            if arg.startswith(prefix) and len(arg) > len(prefix):
                result = (1, kind, arg[len(prefix) :])
                break
        if result is None and arg.startswith("-") and arg != "-":
            result = (1, "flag", arg)
    return result


def _is_follow_flag(arg: str) -> bool:
    if arg == "--follow" or arg.startswith("--follow="):
        return True
    return arg.startswith("-") and not arg.startswith("--") and ("f" in arg[1:] or "F" in arg[1:])


def _parse_head_tail_options(
    args: list[str], *, allow_plus: bool, reject_follow: bool
) -> tuple[str, str, str] | None:
    files: list[str] = []
    mode, raw_count = "lines", ""
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--":
            files.extend(args[idx + 1 :])
            break
        if reject_follow and _is_follow_flag(arg):
            return None
        parsed = _parse_head_tail_option(args, idx, allow_plus=allow_plus)
        if parsed is None:
            if arg in {"-n", "-c", "--lines", "--bytes"}:
                return None
            files.append(arg)
            idx += 1
            continue
        step, kind, val = parsed
        if kind != "flag":
            mode, raw_count = kind, val
        idx += step
    return (files[0], raw_count, mode) if len(files) == 1 and files[0] != "-" else None


def _parse_head_reader(args: list[str]) -> ReaderInvocation | None:
    parsed = _parse_head_tail_options(args, allow_plus=False, reject_follow=False)
    if parsed is None:
        return None
    path, raw_count, mode = parsed
    if mode == "bytes":
        return ReaderInvocation("head", path, bounded=True)
    if raw_count.startswith("-") and raw_count[1:].isdigit():
        return ReaderInvocation("head", path, line_start=1, open_ended_from=1, bounded=True)
    count = int(raw_count) if raw_count.isdigit() else 10
    return ReaderInvocation("head", path, line_start=1, max_lines=count, bounded=True)


def _parse_tail_reader(args: list[str]) -> ReaderInvocation | None:
    parsed = _parse_head_tail_options(args, allow_plus=True, reject_follow=True)
    if parsed is None:
        return None
    path, raw_count, mode = parsed
    if mode == "lines" and raw_count.startswith("+") and raw_count[1:].isdigit():
        start = max(1, int(raw_count[1:]))
        return ReaderInvocation("tail", path, line_start=start, open_ended_from=start, bounded=True)
    return ReaderInvocation("tail", path, bounded=True)


def _consume_sed_short_flags(args: list[str], idx: int) -> tuple[int, bool, str | None] | None:
    flags = args[idx][1:]
    if "i" in flags or "f" in flags:
        return None
    quiet = "n" in flags
    if "e" not in flags:
        return 1, quiet, None
    tail = flags[flags.index("e") + 1 :]
    if tail:
        return 1, quiet, tail
    return (2, quiet, args[idx + 1]) if idx + 1 < len(args) else None


def _consume_sed_flag(args: list[str], idx: int) -> tuple[int, bool, str | None] | None:
    arg = args[idx]
    result: tuple[int, bool, str | None] | None = (0, False, None)
    if (
        arg == "--in-place"
        or arg.startswith("--in-place=")
        or arg in {"-f", "--file"}
        or arg.startswith("--file=")
    ):
        result = None
    elif arg in {"--quiet", "--silent"}:
        result = (1, True, None)
    elif arg in {"-e", "--expression"}:
        result = (2, False, args[idx + 1]) if idx + 1 < len(args) else None
    elif arg.startswith("--expression="):
        result = (1, False, arg.split("=", 1)[1])
    elif arg.startswith("-") and not arg.startswith("--"):
        result = _consume_sed_short_flags(args, idx)
    return result


def _sed_bounds(expr: str) -> tuple[int | None, int | None, int | None]:
    match = _SED_RANGE_RE.fullmatch(expr)
    if match is None:
        return None, None, None
    start = int(match.group(1))
    end_tok = match.group(2)
    if start < 1:
        return None, None, None
    if end_tok is None:
        return start, start, None
    if end_tok == "$":
        return start, None, start
    end = int(end_tok)
    return (start, end, None) if end >= start else (None, None, None)


def _parse_sed_reader(args: list[str]) -> ReaderInvocation | None:
    quiet, expr, files = False, None, []
    idx = 0
    while idx < len(args):
        if args[idx] == "--":
            rest = args[idx + 1 :]
            if expr is None and rest:
                expr, *rest = rest
            files.extend(rest)
            break
        consumed = _consume_sed_flag(args, idx)
        if consumed is None:
            return None
        step, is_quiet, found_expr = consumed
        quiet = quiet or is_quiet
        if found_expr is not None:
            expr = found_expr
        if step == 0:
            if expr is None:
                expr = args[idx]
            else:
                files.append(args[idx])
            idx += 1
        else:
            idx += step
    if not quiet or expr is None or len(files) != 1 or files[0] == "-":
        return None
    line_start, line_end, open_from = _sed_bounds(expr)
    return ReaderInvocation(
        "sed",
        files[0],
        line_start=line_start,
        line_end=line_end,
        open_ended_from=open_from,
        bounded=True,
    )


_READER_PARSERS: dict[str, Callable[[list[str]], ReaderInvocation | None]] = {
    "cat": _parse_cat_reader,
    "head": _parse_head_reader,
    "tail": _parse_tail_reader,
    "sed": _parse_sed_reader,
}


def parse_reader_command(tokens: list[str]) -> ReaderInvocation | None:
    stripped = strip_command_prefix(tokens)
    if not stripped or not stripped[0]:
        return None
    parser = _READER_PARSERS.get(PurePosixPath(stripped[0]).name)
    return parser(stripped[1:]) if parser is not None else None


def parse_pipeline_reader(
    active: ActivePipeline, stages: tuple[str, ...]
) -> ReaderInvocation | None:
    # Xtrace omits redirections and pipe operators. Only a complete ordinary
    # two-stage pipeline with simple source syntax is eligible for provenance.
    spec = active.spec
    if not spec.ordinary_pipe or len(spec.stages) != 2 or len(stages) != 2:
        return None
    if any(stage.compound or re.search(r"[<>]", stage.text) for stage in spec.stages):
        return None
    producer, consumer = (strip_command_prefix(split_shell_tokens(stage)) for stage in stages)
    if len(producer) != 2 or producer[0] != "cat" or producer[1].startswith("-"):
        return None
    # Accept only options known to emit contiguous whole lines from stdin.
    sink = " ".join(consumer)
    if not re.fullmatch(
        r"head(?: -[1-9][0-9]*| -n [1-9][0-9]*)?|tail -n \+[1-9][0-9]*|sed -n [0-9]+(?:,(?:[0-9]+|\$))?p",
        sink,
    ):
        return None
    reader = parse_reader_command([*consumer, producer[1]])
    return reader if reader is not None and reader.line_start is not None else None


def resolve_reader_line_bounds(
    reader: ReaderInvocation, content: str
) -> tuple[int | None, int | None]:
    line_count = len(content.splitlines())
    if reader.max_lines is not None:
        return reader.line_start, min(reader.max_lines, line_count)
    if reader.open_ended_from is not None:
        return reader.open_ended_from, reader.open_ended_from + line_count - 1
    if reader.line_start is not None and reader.line_end is not None:
        return reader.line_start, min(reader.line_end, reader.line_start + line_count - 1)
    return reader.line_start, reader.line_end


def split_shell_tokens(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return []
