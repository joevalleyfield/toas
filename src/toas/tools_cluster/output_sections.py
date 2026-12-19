"""Extract explicit and xtrace-driven section boundaries from captured streams."""

from __future__ import annotations

import json
import posixpath
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path, PurePosixPath

from .xtrace_pipelines import (
    ActivePipeline,
    PipelineSpec,
    advance_active_pipeline,
    pipelines_from_result,
)
from .xtrace_progress import XTRACE_PREFIX

_HEADER = re.compile(r"^::toas:section[ \t]+(\S(?:[^\r\n]*\S)?)[ \t]*$")
_XTRACE_LINE = re.compile(r"^(\+{1,})" + re.escape(XTRACE_PREFIX) + r"(?:(\d+):|\S+:)? (.*)$")
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*")
_SED_RANGE_RE = re.compile(r"^\s*(\d+)(?:\s*,\s*(\d+|\$))?\s*p\s*$")
_READER_DIAGNOSTIC_RE = re.compile(
    r"^(?:cat|head|tail|sed): .*(?:No such file|Is a directory|Permission denied|cannot open|can't read|Not a directory)"
)


@dataclass(frozen=True)
class ReaderInvocation:
    command_name: str
    path: str
    line_start: int | None = None
    line_end: int | None = None
    max_lines: int | None = None
    open_ended_from: int | None = None
    bounded: bool = False


@dataclass(frozen=True)
class OutputSection:
    label: str | None
    content: str
    command: str | None = None
    reader: ReaderInvocation | None = None
    resolved_path: str | None = None
    preceding_assignments: tuple[str, ...] = ()
    pipeline_stages: tuple[str, ...] = ()


def _strip_command_prefix(tokens: list[str]) -> list[str]:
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


def _parse_head_tail_option(args: list[str], idx: int, *, allow_plus: bool) -> tuple[int, str, str] | None:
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
        for prefix, kind in (("--lines=", "lines"), ("--bytes=", "bytes"), ("-n", "lines"), ("-c", "bytes")):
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


def _parse_head_tail_options(args: list[str], *, allow_plus: bool, reject_follow: bool) -> tuple[str, str, str] | None:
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
    if arg == "--in-place" or arg.startswith("--in-place=") or arg in {"-f", "--file"} or arg.startswith("--file="):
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
    return ReaderInvocation("sed", files[0], line_start=line_start, line_end=line_end, open_ended_from=open_from, bounded=True)


_READER_PARSERS: dict[str, Callable[[list[str]], ReaderInvocation | None]] = {
    "cat": _parse_cat_reader,
    "head": _parse_head_reader,
    "tail": _parse_tail_reader,
    "sed": _parse_sed_reader,
}


def parse_reader_command(tokens: list[str]) -> ReaderInvocation | None:
    stripped = _strip_command_prefix(tokens)
    if not stripped or not stripped[0]:
        return None
    parser = _READER_PARSERS.get(PurePosixPath(stripped[0]).name)
    return parser(stripped[1:]) if parser is not None else None


def resolve_reader_line_bounds(reader: ReaderInvocation, content: str) -> tuple[int | None, int | None]:
    line_count = len(content.splitlines())
    if reader.max_lines is not None:
        return reader.line_start, min(reader.max_lines, line_count)
    if reader.open_ended_from is not None:
        return reader.open_ended_from, reader.open_ended_from + line_count - 1
    if reader.line_start is not None and reader.line_end is not None:
        return reader.line_start, min(reader.line_end, reader.line_start + line_count - 1)
    return reader.line_start, reader.line_end


def _split_shell_tokens(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _parse_cd_command(command: str) -> tuple[bool, str | None]:
    tokens = _strip_command_prefix(_split_shell_tokens(command))
    if not tokens or PurePosixPath(tokens[0]).name != "cd":
        return False, None
    operands: list[str] = []
    stop_opts = False
    for arg in tokens[1:]:
        if not stop_opts and arg == "--":
            stop_opts = True
        elif not stop_opts and arg in {"-L", "-P", "-e", "-@"}:
            continue
        else:
            operands.append(arg)
    if len(operands) != 1 or not operands[0] or operands[0] == "-" or operands[0].startswith("~"):
        return True, None
    return True, operands[0]


def _is_abs_path(raw_path: str) -> bool:
    return raw_path.startswith("/") or (len(raw_path) >= 2 and raw_path[1] == ":")


def _relative_to_workspace(raw_path: str, workspace_root: Path | None) -> str | None:
    if workspace_root is None:
        return None
    try:
        return Path(raw_path).resolve().relative_to(workspace_root.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def _advance_cwd(current_rel: str | None, target: str | None, workspace_root: Path | None) -> str | None:
    if target is None:
        return None
    if _is_abs_path(target):
        return _relative_to_workspace(target, workspace_root)
    if current_rel is None:
        return None
    norm = posixpath.normpath(posixpath.join(current_rel, target))
    return None if norm == ".." or norm.startswith("../") else norm


def _resolve_reader_path(current_rel: str | None, raw_path: str, workspace_root: Path | None) -> str:
    if _is_abs_path(raw_path):
        rel = _relative_to_workspace(raw_path, workspace_root)
        return rel if rel is not None else PurePosixPath(raw_path).as_posix()
    if current_rel is None:
        return PurePosixPath(raw_path).as_posix()
    return posixpath.normpath(posixpath.join(current_rel, raw_path))


@dataclass
class _SectionState:
    xtrace: bool
    current_rel_cwd: str | None
    workspace_root: Path | None
    pipelines: tuple[PipelineSpec, ...] = ()
    sections: list[OutputSection] = field(default_factory=list)
    label: str | None = None
    command: str | None = None
    lines: list[str] = field(default_factory=list)
    assignments: list[str] = field(default_factory=list)
    active_pipeline: ActivePipeline | None = None

    def flush(self) -> None:
        if not self.lines:
            if self.xtrace and self.command is not None:
                is_cd, target = _parse_cd_command(self.command)
                if is_cd:
                    self.current_rel_cwd = _advance_cwd(self.current_rel_cwd, target, self.workspace_root)
            return
        body = "".join(self.lines)
        stages = self.active_pipeline.format_stages() if self.active_pipeline is not None else ()
        pipeline_stages = stages if len(stages) >= 2 else ()
        command = " | ".join(pipeline_stages) if pipeline_stages else self.command
        reader = parse_reader_command(_split_shell_tokens(command)) if (self.xtrace and command and not pipeline_stages) else None
        resolved = _resolve_reader_path(self.current_rel_cwd, reader.path, self.workspace_root) if reader is not None else None
        self.sections.append(OutputSection(self.label, body, command=command, reader=reader, resolved_path=resolved, preceding_assignments=tuple(self.assignments), pipeline_stages=pipeline_stages))
        self.lines, self.label, self.command, self.active_pipeline = [], None, None, None
        self.assignments.clear()

    def on_header(self, new_label: str) -> None:
        self.flush()
        self.label, self.command, self.active_pipeline = new_label, None, None
        self.assignments.clear()

    def on_xtrace(self, next_cmd: str, lineno: int | None = None) -> None:
        saved_label = self.label if not self.lines else None
        next_active, continuing = advance_active_pipeline(
            self.pipelines, self.active_pipeline, has_output=bool(self.lines), lineno=lineno, command=next_cmd,
        )
        if not self.lines and not continuing:
            if self.command and _ASSIGNMENT_RE.fullmatch(self.command):
                self.assignments.append(self.command)
            else:
                self.assignments.clear()
        self.flush()
        self.label, self.command, self.active_pipeline = saved_label, next_cmd, next_active


def _assignment_context(section: OutputSection) -> str:
    return "".join(f"[preceding assignment trace] {assignment}\n" for assignment in section.preceding_assignments)


def _section_prefix(section: OutputSection) -> str:
    context = _assignment_context(section)
    if section.label is not None:
        return f"{context}::toas:section {section.label}\n"
    if section.command is not None:
        return f"{context}$ {section.command}\n"
    return context


def _cap_sections(sections: list[OutputSection], max_blocks: int) -> list[OutputSection]:
    if len(sections) <= max_blocks:
        return sections
    kept = sections[: max_blocks - 1]
    overflow = "".join(f"{_section_prefix(item)}{item.content}" for item in sections[max_blocks - 1 :])
    return [*kept, OutputSection("remaining output (max_blocks reached)", overflow)]


def extract_output_sections(
    content: str,
    *,
    max_blocks: int,
    xtrace: bool = False,
    initial_rel_cwd: str = ".",
    workspace_root: Path | None = None,
    pipelines: tuple[PipelineSpec, ...] = (),
) -> list[OutputSection]:
    """Extract explicit and/or xtrace-delimited output sections up to ``max_blocks``."""
    state = _SectionState(xtrace=xtrace, current_rel_cwd=initial_rel_cwd, workspace_root=workspace_root, pipelines=pipelines)
    for line in content.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if xtrace and (trace_match := _XTRACE_LINE.fullmatch(stripped)) is not None:
            if len(trace_match.group(1)) == 1:
                lineno = int(trace_match.group(2)) if trace_match.group(2) is not None else None
                state.on_xtrace(trace_match.group(3), lineno=lineno)
            continue
        if (header_match := _HEADER.fullmatch(stripped)) is not None:
            state.on_header(header_match.group(1))
            continue
        state.lines.append(line)
    state.flush()
    return _cap_sections(state.sections, max_blocks)


@dataclass(frozen=True)
class SectionRenderOptions:
    stream: str
    tool_name: str
    max_blocks: int
    render_block: Callable[..., str]
    fence_for: Callable[[str], str]
    sections_mode: str = "auto"
    initial_rel_cwd: str = "."
    workspace_root: Path | None = None
    render_reader: Callable[..., str] | None = None
    pipelines: tuple[PipelineSpec, ...] = ()

    @classmethod
    def from_result(cls, result: dict, *, stream: str, tool_name: str, render_block: Callable[..., str], fence_for: Callable[[str], str], render_reader: Callable[..., str] | None = None) -> SectionRenderOptions:
        return cls(
            stream=stream, tool_name=tool_name, max_blocks=result.get("max_blocks", 20),
            render_block=render_block, fence_for=fence_for, sections_mode=result["sections"],
            initial_rel_cwd=result.get("script_rel_cwd", "."), workspace_root=workspace_root_from_result(result),
            render_reader=render_reader, pipelines=pipelines_from_result(result),
        )


def _is_reader_diagnostic(content: str) -> bool:
    lines = content.splitlines()
    return len(lines) == 1 and _READER_DIAGNOSTIC_RE.match(lines[0]) is not None


def _render_section_part(section: OutputSection, *, index: int, options: SectionRenderOptions) -> str:
    if section.reader is not None and section.resolved_path is not None and options.render_reader is not None and not _is_reader_diagnostic(section.content):
        line_start, line_end = resolve_reader_line_bounds(section.reader, section.content)
        rendered = options.render_reader(
            content=section.content,
            path=section.resolved_path,
            source=section.command or f"tool.{options.tool_name}",
            line_start=line_start,
            line_end=line_end,
            bounded=section.reader.bounded,
        )
        label = f"::toas:section {section.label}\n" if section.label is not None else ""
        return f"{_assignment_context(section)}{label}{rendered}"
    identity = json.dumps([options.tool_name, options.stream, section.label or section.command, index, section.content])
    block_id = f"ib_{sha256(identity.encode('utf-8')).hexdigest()[:16]}" if section.label is not None else None
    rendered = options.render_block(content=section.content, block_id=block_id)
    if section.label is not None:
        return f"{_section_prefix(section)}{rendered}"
    inline = rendered.split("\n", 1)[1].removesuffix("\n```") if rendered.startswith("```text ") and rendered.endswith("\n```") else rendered
    return f"{_section_prefix(section)}{inline}"


def render_sectioned_output(content: str, *, options: SectionRenderOptions) -> str | None:
    is_xtrace = options.sections_mode == "xtrace"
    sections = extract_output_sections(
        content,
        max_blocks=options.max_blocks,
        xtrace=is_xtrace,
        initial_rel_cwd=options.initial_rel_cwd,
        workspace_root=options.workspace_root,
        pipelines=options.pipelines,
    )
    if is_xtrace and not sections:
        return ""
    if not is_xtrace and not any(section.label is not None for section in sections):
        return None
    parts = [_render_section_part(section, index=index, options=options) for index, section in enumerate(sections)]
    body = "\n".join(parts)
    fence = options.fence_for(body)
    return f"{fence}text toas-output kind={options.stream} source=tool.{options.tool_name} potency=inert sections={options.sections_mode}\n{body}\n{fence}"


def workspace_root_from_result(result: dict) -> Path | None:
    rel, cwd_str = result.get("script_rel_cwd"), result.get("cwd")
    if not isinstance(rel, str) or not isinstance(cwd_str, str) or not cwd_str:
        return None
    cwd_path = Path(cwd_str)
    if rel == ".":
        return cwd_path
    parts = PurePosixPath(rel).parts
    return cwd_path.parents[len(parts) - 1] if len(cwd_path.parents) >= len(parts) else None


def has_output_section(content: str) -> bool:
    return any(_HEADER.fullmatch(line) is not None for line in content.splitlines())
