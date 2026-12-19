"""Extract explicit and xtrace-driven section boundaries from captured streams."""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path, PurePosixPath

from .output_readers import (
    ReaderInvocation,
    parse_pipeline_reader,
    parse_reader_command,
    resolve_reader_line_bounds,
    split_shell_tokens,
    strip_command_prefix,
)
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
_READER_DIAGNOSTIC_RE = re.compile(
    r"^(?:cat|head|tail|sed): .*(?:No such file|Is a directory|Permission denied|cannot open|can't read|Not a directory)"
)


@dataclass(frozen=True)
class OutputSection:
    label: str | None
    content: str
    command: str | None = None
    reader: ReaderInvocation | None = None
    resolved_path: str | None = None
    preceding_assignments: tuple[str, ...] = ()
    pipeline_stages: tuple[str, ...] = ()


def _parse_cd_command(command: str) -> tuple[bool, str | None]:
    tokens = strip_command_prefix(split_shell_tokens(command))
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
        reader = (
            parse_pipeline_reader(self.active_pipeline, pipeline_stages) if self.active_pipeline is not None
            else parse_reader_command(split_shell_tokens(command)) if self.xtrace and command else None
        )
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
