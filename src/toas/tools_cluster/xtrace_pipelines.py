"""Extract POSIX shell pipeline structure and correlate xtrace stages."""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*")
_HEREDOC_RE = re.compile(r"<<(-?)[ \t]*(?:'([^']+)'|\"([^\"]+)\"|([^\s;&|<>()#]+))")
_STATEMENT_BREAKS = frozenset({";", ";;", "&", "&&", "||", "\n"})
_PREFIX_KEYWORDS = frozenset({"do", "then", "else", "elif", "fi", "done", "!", "time"})
_BLOCK_CLOSERS = {"for": "done", "while": "done", "until": "done", "if": "fi", "case": "esac"}
_COMPOUND_OPENERS = frozenset({"(", "{", *_BLOCK_CLOSERS})
_CMD_START_PREV = _STATEMENT_BREAKS | {"|", "|&", "do", "then", "else", "elif", "(", "{"}


@dataclass(frozen=True)
class PipelineStage:
    start_line: int
    end_line: int
    compound: bool
    text: str
    head_cmd: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "start_line": self.start_line,
            "end_line": self.end_line,
            "compound": self.compound,
            "text": self.text,
        }
        if self.head_cmd is not None:
            data["head_cmd"] = self.head_cmd
        return data

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> PipelineStage:
        return cls(
            start_line=int(raw["start_line"]),
            end_line=int(raw["end_line"]),
            compound=bool(raw["compound"]),
            text=str(raw["text"]),
            head_cmd=str(raw["head_cmd"]) if isinstance(raw.get("head_cmd"), str) else None,
        )


@dataclass(frozen=True)
class PipelineSpec:
    start_line: int
    end_line: int
    stages: tuple[PipelineStage, ...]
    ordinary_pipe: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_line": self.start_line,
            "end_line": self.end_line,
            "stages": [stage.to_dict() for stage in self.stages],
            "ordinary_pipe": self.ordinary_pipe,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> PipelineSpec:
        return cls(
            start_line=int(raw["start_line"]),
            end_line=int(raw["end_line"]),
            stages=tuple(PipelineStage.from_dict(item) for item in raw["stages"]),
            ordinary_pipe=bool(raw.get("ordinary_pipe")),
        )


def pipelines_from_result(result: Mapping[str, Any]) -> tuple[PipelineSpec, ...]:
    raw = result.get("xtrace_pipelines")
    if not isinstance(raw, list):
        return ()
    return tuple(PipelineSpec.from_dict(item) for item in raw if isinstance(item, Mapping))


@dataclass(frozen=True)
class _Tok:
    kind: str
    text: str
    start_line: int
    end_line: int


def _skip_single_quote(script: str, i: int, line: int) -> tuple[int, int]:
    i += 1
    while i < len(script):
        if script[i] == "\n":
            line += 1
        elif script[i] == "'":
            return i + 1, line
        i += 1
    return i, line


def _skip_double_quote(script: str, i: int, line: int) -> tuple[int, int]:
    i += 1
    while i < len(script):
        ch = script[i]
        if ch == "\\" and i + 1 < len(script):
            line += int(script[i + 1] == "\n")
            i += 2
            continue
        if ch == "\n":
            line += 1
        elif ch == '"':
            return i + 1, line
        i += 1
    return i, line


def _skip_heredocs(
    script: str, i: int, line: int, pending: list[tuple[str, bool]]
) -> tuple[int, int]:
    for delim, strip_tabs in pending:
        while i < len(script):
            nl = script.find("\n", i)
            end = len(script) if nl == -1 else nl
            candidate = script[i:end].rstrip("\r")
            if strip_tabs:
                candidate = candidate.lstrip("\t")
            i = len(script) if nl == -1 else nl + 1
            line += int(nl != -1)
            if candidate == delim:
                break
    pending.clear()
    return i, line


def _scan_word(script: str, i: int, line: int) -> tuple[str, int, int]:
    start = i
    n = len(script)
    while i < n and script[i] not in " \t\r\n;|&()":
        ch = script[i]
        if ch == "\\" and i + 1 < n:
            if script[i + 1] == "\n":
                line += 1
            i += 2
        elif ch == "'":
            i, line = _skip_single_quote(script, i, line)
        elif ch == '"':
            i, line = _skip_double_quote(script, i, line)
        else:
            i += 1
    return script[start:i], i, line


def _collect_heredoc(script: str, i: int, pending: list[tuple[str, bool]]) -> int:
    match = _HEREDOC_RE.match(script, i)
    if match is None:
        return 0
    delim = match.group(2) or match.group(3) or match.group(4)
    pending.append((delim, bool(match.group(1))))
    return match.end() - i


def _tokenize_shell(script: str) -> list[_Tok]:
    tokens: list[_Tok] = []
    pending_heredocs: list[tuple[str, bool]] = []
    i, n, line = 0, len(script), 1
    while i < n:
        ch = script[i]
        if ch in " \t\r":
            i += 1
        elif ch == "\\" and i + 1 < n and script[i + 1] == "\n":
            i, line = i + 2, line + 1
        elif ch == "#":
            nl = script.find("\n", i)
            i = n if nl == -1 else nl
        elif ch == "\n":
            tokens.append(_Tok("op", "\n", line, line))
            i, line = i + 1, line + 1
            if pending_heredocs:
                i, line = _skip_heredocs(script, i, line, pending_heredocs)
        elif script[i : i + 2] == "<<" and (
            consumed := _collect_heredoc(script, i, pending_heredocs)
        ):
            tokens.append(_Tok("word", script[i : i + consumed], line, line))
            i += consumed
        elif script[i : i + 2] in {"||", "&&", "|&", ";;"}:
            tokens.append(_Tok("op", script[i : i + 2], line, line))
            i += 2
        elif ch in "|&;()":
            tokens.append(_Tok("op", ch, line, line))
            i += 1
        else:
            start_line = line
            word, i, line = _scan_word(script, i, line)
            tokens.append(_Tok("word", word, start_line, line))
    return tokens


def _extract_head_cmd(tokens: list[_Tok]) -> str | None:
    idx = 0
    while (
        idx < len(tokens)
        and tokens[idx].kind == "word"
        and _ASSIGNMENT_RE.fullmatch(tokens[idx].text)
    ):
        idx += 1
    if idx < len(tokens) and tokens[idx].text == "command":
        idx += 1
    if idx >= len(tokens) or tokens[idx].kind != "word":
        return None
    raw = tokens[idx].text
    if any(marker in raw for marker in ("$", "`", "(", "{", "*", "?")):
        return None
    cleaned = raw.strip("'\"")
    return PurePosixPath(cleaned).name if cleaned else None


def _build_stage(raw_tokens: list[_Tok]) -> PipelineStage | None:
    tokens = [tok for tok in raw_tokens if tok.text != "\n"]
    while tokens and tokens[0].text in _PREFIX_KEYWORDS:
        tokens.pop(0)
    if not tokens:
        return None
    first = tokens[0].text
    compound = first in _COMPOUND_OPENERS
    text = " ".join(tok.text for tok in tokens).replace(" ;", ";")
    head_cmd = None if compound else _extract_head_cmd(tokens)
    return PipelineStage(
        start_line=tokens[0].start_line,
        end_line=tokens[-1].end_line,
        compound=compound,
        text=text,
        head_cmd=head_cmd,
    )


def _flush_pipeline(
    raw_stages: list[list[_Tok]], out: list[PipelineSpec], ordinary_pipe: bool
) -> None:
    if len(raw_stages) < 2:
        tokens = [tok for tok in raw_stages[0] if tok.text != "\n"]
        while tokens and tokens[0].text in _PREFIX_KEYWORDS:
            tokens.pop(0)
        if len(tokens) >= 3 and tokens[0].text in _COMPOUND_OPENERS:
            _extract_from_tokens(tokens[1:-1], out)
        return
    stages = tuple(stage for raw in raw_stages if (stage := _build_stage(raw)) is not None)
    if len(stages) >= 2:
        out.append(PipelineSpec(stages[0].start_line, stages[-1].end_line, stages, ordinary_pipe))


def _update_nesting(
    tok: _Tok, prev_text: str | None, state: list[int], kw_stack: list[str]
) -> None:
    if tok.text == "(":
        state[0] += 1
    elif tok.text == ")" and state[0] > 0:
        state[0] -= 1
    elif tok.text == "{" and prev_text in _CMD_START_PREV:
        state[1] += 1
    elif tok.text == "}" and state[1] > 0:
        state[1] -= 1
    elif tok.text in _BLOCK_CLOSERS and prev_text in _CMD_START_PREV:
        kw_stack.append(_BLOCK_CLOSERS[tok.text])
    elif kw_stack and tok.text == kw_stack[-1]:
        kw_stack.pop()


def _extract_from_tokens(tokens: list[_Tok], out: list[PipelineSpec]) -> None:
    stages: list[list[_Tok]] = [[]]
    depth = [0, 0]  # [paren_depth, brace_depth]
    kw_stack: list[str] = []
    expect_stage = False
    ordinary_pipe = True
    prev_text: str | None = "\n"

    for tok in tokens:
        if depth == [0, 0] and not kw_stack:
            if tok.text in {"|", "|&"}:
                ordinary_pipe = ordinary_pipe and tok.text == "|"
                stages.append([])
                expect_stage = True
                prev_text = tok.text
                continue
            if tok.text == "\n" and expect_stage:
                continue
            if tok.text in _STATEMENT_BREAKS:
                _flush_pipeline(stages, out, ordinary_pipe)
                stages, expect_stage, prev_text = [[]], False, tok.text
                ordinary_pipe = True
                continue
        expect_stage = False
        _update_nesting(tok, prev_text, depth, kw_stack)
        stages[-1].append(tok)
        prev_text = tok.text

    _flush_pipeline(stages, out, ordinary_pipe)


def extract_script_pipelines(script: str) -> tuple[PipelineSpec, ...]:
    """Extract top-level and control-body POSIX pipelines with 1-based line spans."""
    pipelines: list[PipelineSpec] = []
    _extract_from_tokens(_tokenize_shell(script), pipelines)
    return tuple(pipelines)


def _trace_head_cmd(command: str) -> str | None:
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    idx = 0
    while idx < len(tokens) and _ASSIGNMENT_RE.fullmatch(tokens[idx]):
        idx += 1
    if idx < len(tokens) and tokens[idx] == "command":
        idx += 1
    return PurePosixPath(tokens[idx]).name if idx < len(tokens) and tokens[idx] else None


def _stage_matches(stage: PipelineStage, lineno: int | None, cmd_head: str | None) -> bool:
    if lineno is not None and not (stage.start_line <= lineno <= stage.end_line):
        return False
    if stage.compound:
        return lineno is not None
    if stage.head_cmd is not None:
        return cmd_head == stage.head_cmd
    return lineno is not None


@dataclass
class ActivePipeline:
    spec: PipelineSpec
    stages: dict[int, list[str]] = field(default_factory=dict)

    def can_accept(self, stage_idx: int) -> bool:
        return stage_idx not in self.stages or self.spec.stages[stage_idx].compound

    def add(self, stage_idx: int, command: str) -> None:
        self.stages.setdefault(stage_idx, []).append(command)

    def format_stages(self) -> tuple[str, ...]:
        formatted: list[str] = []
        for idx in sorted(self.stages):
            stage = self.spec.stages[idx]
            cmds = self.stages[idx]
            if not stage.compound:
                formatted.append(cmds[-1])
            elif stage.text.startswith("("):
                formatted.append(f"({'; '.join(cmds)})")
            elif stage.text.startswith("{"):
                formatted.append(f"{{ {'; '.join(cmds)}; }}")
            else:
                formatted.append(stage.text)
        return tuple(formatted)


def _find_matching_stage(
    spec: PipelineSpec,
    *,
    lineno: int | None,
    cmd_head: str | None,
    active: ActivePipeline | None = None,
) -> int | None:
    if lineno is not None and not (spec.start_line <= lineno <= spec.end_line):
        return None
    for prefer_named in (True, False):
        for idx, stage in enumerate(spec.stages):
            if active is not None and not active.can_accept(idx):
                continue
            if prefer_named and stage.head_cmd is None:
                continue
            if _stage_matches(stage, lineno, cmd_head):
                return idx
    return None


def match_pipeline_stage(
    pipelines: tuple[PipelineSpec, ...],
    *,
    lineno: int | None,
    command: str,
    active: ActivePipeline | None,
) -> tuple[PipelineSpec, int] | None:
    """Match an xtrace command to a pipeline stage, preferring named stages and the active pipeline."""
    cmd_head = _trace_head_cmd(command)
    if active is not None:
        idx = _find_matching_stage(active.spec, lineno=lineno, cmd_head=cmd_head, active=active)
        if idx is not None:
            return active.spec, idx
    for spec in pipelines:
        idx = _find_matching_stage(spec, lineno=lineno, cmd_head=cmd_head)
        if idx is not None:
            return spec, idx
    return None


def advance_active_pipeline(
    pipelines: tuple[PipelineSpec, ...],
    active: ActivePipeline | None,
    *,
    has_output: bool,
    lineno: int | None,
    command: str,
) -> tuple[ActivePipeline | None, bool]:
    """Return (next_active_pipeline, continued_same_pipeline) for an incoming trace line."""
    matched = (
        match_pipeline_stage(pipelines, lineno=lineno, command=command, active=active)
        if pipelines
        else None
    )
    if matched is None:
        return None, False
    spec, stage_idx = matched
    if (
        not has_output
        and active is not None
        and spec is active.spec
        and active.can_accept(stage_idx)
    ):
        active.add(stage_idx, command)
        return active, True
    next_active = ActivePipeline(spec)
    next_active.add(stage_idx, command)
    return next_active, False
