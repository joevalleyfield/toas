"""Isolated read-only inference worker for explicit skill delegation."""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

from ..graph import extract_plan
from ..llm import BackendResponse, call_backend
from ..skills.discovery import Skill, SkillCatalog, discover_skills

READ_ONLY_DELEGATION_TOOLS: frozenset[str] = frozenset({"read_file", "search", "find", "get_structure", "code_survey"})
DEFAULT_DELEGATION_MAX_TURNS = 4
MAX_DELEGATION_TURNS_CEILING = 12
DEFAULT_DELEGATION_TIMEOUT_S = 60.0
MAX_PACKET_TEXT_CHARS = 8000
MAX_CONTEXT_FILE_CHARS = 4000
MAX_TRACE_TEXT_CHARS = 2000
TERMINAL_STATUSES: frozenset[str] = frozenset({"completed", "blocked", "failed", "timed_out"})
_PARENT_HISTORY_NAMES: frozenset[str] = frozenset({"events.jsonl", "session.md"})
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HANDOFF_FENCE_RE = re.compile(r"(?ms)```(?:json|ya?ml)\s*\n(.*?)^```[ \t]*$")

ModelRunner = Callable[[list[dict[str, str]]], BackendResponse | str]
_DELEGATED_MODEL_RUNNER: ContextVar[ModelRunner | None] = ContextVar("toas_delegated_model_runner", default=None)


@contextmanager
def delegated_model_runner(runner: ModelRunner | None):
    """Bind an explicit model runner for delegated skill worker calls in this context."""
    token = _DELEGATED_MODEL_RUNNER.set(runner)
    try:
        yield
    finally:
        _DELEGATED_MODEL_RUNNER.reset(token)


@dataclass(frozen=True)
class ContextFileSpec:
    path: str
    start_line: int | None = None
    end_line: int | None = None


@dataclass(frozen=True)
class DelegationContextPacket:
    task: str
    inputs: dict[str, Any] = field(default_factory=dict)
    context_files: tuple[ContextFileSpec, ...] = ()


@dataclass(frozen=True)
class DelegationPolicy:
    allowed_tools: tuple[str, ...]
    rejected_tools: tuple[str, ...]
    max_turns: int
    timeout_s: float
    persist_trace: bool | None = None


@dataclass(frozen=True)
class DelegatedWorkerResult:
    run_id: str
    skill: str
    status: str
    summary: str
    outputs: dict[str, Any] = field(default_factory=dict)
    turns_used: int = 0
    allowed_tools: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()
    trace_path: str | None = None

    def to_tool_result(self) -> dict[str, Any]:
        ok = self.status == "completed"
        headline = f"{self.skill} [{self.status}]: {self.summary}"
        payload: dict[str, Any] = {
            "run_id": self.run_id, "skill": self.skill, "status": self.status,
            "turns_used": self.turns_used, "allowed_tools": list(self.allowed_tools),
            "summary": self.summary, "outputs": dict(self.outputs), "diagnostics": list(self.diagnostics),
        }
        if self.trace_path is not None:
            payload["trace_path"] = self.trace_path
        rendered_body = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True).strip()
        result: dict[str, Any] = {
            "tool_name": "delegate_skill", "ok": ok, "status": self.status,
            "run_id": self.run_id, "skill": self.skill, "summary": headline,
            "worker_summary": self.summary, "outputs": dict(self.outputs),
            "turns_used": self.turns_used, "allowed_tools": list(self.allowed_tools),
            "diagnostics": list(self.diagnostics), "content": rendered_body,
        }
        if self.trace_path is not None:
            result["trace_path"] = self.trace_path
        if not ok:
            result["error"] = f"{headline}\n{rendered_body}"
        return result


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class _TraceWriter:
    run_id: str
    path: Path
    rel_path: str

    def append(self, kind: str, **fields: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record = {"kind": kind, "run_id": self.run_id, "ts": _utc_now_iso(), **fields}
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
            fh.flush()


def _resolve_trace_writer(workspace_root: Path, run_id: str, persist_trace: bool | None) -> _TraceWriter | None:
    enabled = (workspace_root / ".toas").is_dir() if persist_trace is None else persist_trace
    if not enabled:
        return None
    return _TraceWriter(
        run_id=run_id,
        path=workspace_root / ".toas" / "delegations" / f"{run_id}.jsonl",
        rel_path=f".toas/delegations/{run_id}.jsonl",
    )


def _default_model_runner(messages: list[dict[str, str]]) -> BackendResponse:
    return call_backend(messages)


def _sanitize_text(text: str, *, limit: int = MAX_PACKET_TEXT_CHARS) -> str:
    cleaned = _CONTROL_CHARS_RE.sub("", text).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit] + "\n...[truncated]"


def _is_parent_history_path(path: Path) -> bool:
    return path.name in _PARENT_HISTORY_NAMES


def _resolve_bounded_read_path(raw_path: str, *, workspace_root: Path) -> Path:
    root = workspace_root.resolve()
    candidate = Path(raw_path).expanduser()
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    if resolved != root and root not in resolved.parents:
        raise RuntimeError(f"context file outside workspace: {raw_path}")
    if _is_parent_history_path(resolved):
        raise RuntimeError(f"parent history file is not accessible to delegated worker: {raw_path}")
    return resolved


def _parse_optional_line(value: Any, *, field_name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise RuntimeError(f"invalid arguments for tool delegate_skill: {field_name} must be a positive int")
    return value


def _parse_context_files(raw_files: Any) -> tuple[ContextFileSpec, ...]:
    if raw_files is None:
        return ()
    if not isinstance(raw_files, list):
        raise RuntimeError("invalid arguments for tool delegate_skill: context_files must be a list")
    specs: list[ContextFileSpec] = []
    for entry in raw_files:
        if isinstance(entry, str) and entry.strip():
            specs.append(ContextFileSpec(path=entry.strip()))
        elif isinstance(entry, Mapping):
            raw_path = entry.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise RuntimeError("invalid arguments for tool delegate_skill: context_files entry requires path")
            start_line = _parse_optional_line(entry.get("start_line"), field_name="start_line")
            end_line = _parse_optional_line(entry.get("end_line"), field_name="end_line")
            specs.append(ContextFileSpec(path=raw_path.strip(), start_line=start_line, end_line=end_line))
        else:
            raise RuntimeError("invalid arguments for tool delegate_skill: context_files items must be path strings or mappings")
    return tuple(specs)


def parse_context_packet(args: Mapping[str, Any]) -> DelegationContextPacket:
    task = args.get("task")
    if not isinstance(task, str) or not task.strip():
        raise RuntimeError("invalid arguments for tool delegate_skill: task must be a non-empty string")
    raw_inputs = args.get("inputs")
    if raw_inputs is None:
        inputs: dict[str, Any] = {}
    elif isinstance(raw_inputs, Mapping):
        inputs = json.loads(json.dumps(dict(raw_inputs), default=str))
    else:
        raise RuntimeError("invalid arguments for tool delegate_skill: inputs must be a mapping")
    return DelegationContextPacket(
        task=_sanitize_text(task), inputs=inputs, context_files=_parse_context_files(args.get("context_files")),
    )


def _normalize_tool_names(raw: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(item.strip() for item in raw if isinstance(item, str) and item.strip()))


def resolve_delegation_policy(
    *, skill: Skill, parent_allowed_tools: Iterable[str] | None = None,
    requested_tools: Iterable[str] | None = None, requested_max_turns: int | None = None,
    requested_timeout_s: float | None = None, persist_trace: bool | None = None,
) -> DelegationPolicy:
    effective = set(READ_ONLY_DELEGATION_TOOLS)
    rejected: list[str] = []
    skill_delegation = skill.delegation
    for candidate_set in (parent_allowed_tools, skill_delegation.allowed_tools or None, requested_tools):
        if candidate_set is None:
            continue
        normalized = _normalize_tool_names(candidate_set)
        for tool_name in normalized:
            if tool_name not in READ_ONLY_DELEGATION_TOOLS and tool_name not in rejected:
                rejected.append(tool_name)
        effective.intersection_update(normalized)

    turn_limits = [MAX_DELEGATION_TURNS_CEILING]
    if skill_delegation.max_turns is not None:
        turn_limits.append(skill_delegation.max_turns)
    if requested_max_turns is not None:
        if isinstance(requested_max_turns, bool) or not isinstance(requested_max_turns, int) or requested_max_turns < 1:
            raise RuntimeError("invalid arguments for tool delegate_skill: max_turns must be a positive int")
        turn_limits.append(requested_max_turns)
    elif skill_delegation.max_turns is None:
        turn_limits.append(DEFAULT_DELEGATION_MAX_TURNS)

    timeout_s = DEFAULT_DELEGATION_TIMEOUT_S if requested_timeout_s is None else requested_timeout_s
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise RuntimeError("invalid arguments for tool delegate_skill: timeout_s must be a positive number")
    if persist_trace is not None and not isinstance(persist_trace, bool):
        raise RuntimeError("invalid arguments for tool delegate_skill: persist_trace must be a bool")

    return DelegationPolicy(
        allowed_tools=tuple(sorted(effective)), rejected_tools=tuple(rejected),
        max_turns=min(turn_limits), timeout_s=float(timeout_s), persist_trace=persist_trace,
    )


def _render_context_files(specs: tuple[ContextFileSpec, ...], *, workspace_root: Path) -> tuple[str, list[str]]:
    if not specs:
        return "", []
    blocks, diagnostics = [], []
    for spec in specs:
        try:
            lines = _resolve_bounded_read_path(spec.path, workspace_root=workspace_root).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError, RuntimeError) as exc:
            diagnostics.append(f"context_file '{spec.path}': {exc}")
            continue
        start_idx = (spec.start_line - 1) if spec.start_line is not None else 0
        end_idx = spec.end_line if spec.end_line is not None else len(lines)
        snippet = _sanitize_text("\n".join(lines[start_idx:end_idx]), limit=MAX_CONTEXT_FILE_CHARS)
        header = f"{spec.path}:{spec.start_line or 1}-{spec.end_line or len(lines)}" if (spec.start_line or spec.end_line) else spec.path
        blocks.append(f"### {header}\n```text\n{snippet}\n```")
    return "\n\n".join(blocks), diagnostics


def build_worker_messages(
    *, skill: Skill, packet: DelegationContextPacket, policy: DelegationPolicy, workspace_root: Path,
) -> tuple[list[dict[str, str]], list[str]]:
    tools_desc = ", ".join(policy.allowed_tools) if policy.allowed_tools else "(none)"
    system_parts = [
        f"You are an isolated read-only TOAS skill worker executing skill `{skill.name}`.",
        "You have zero access to the parent conversation transcript or history.",
        f"Allowed read-only tools: {tools_desc}.",
        f"Turn budget: {policy.max_turns} turns.",
        "To call a permitted tool, emit a single fenced ```yaml block with `operation` and `arguments`.",
        'When finished, do NOT emit a tool call. Return a concise final response or a fenced ```json block with `{"status": "completed"|"blocked", "summary": "...", "outputs": {...}}`.',
        "", f"## Skill Instructions ({skill.name})", skill.content,
    ]
    user_parts = [f"## Task\n{packet.task}"]
    if packet.inputs:
        user_parts.append(f"## Structured Inputs\n```yaml\n{yaml.safe_dump(packet.inputs, sort_keys=True, allow_unicode=True).strip()}\n```")
    rendered_files, file_diagnostics = _render_context_files(packet.context_files, workspace_root=workspace_root)
    if rendered_files:
        user_parts.append(f"## Curated File Context\n{rendered_files}")
    return [{"role": "system", "content": "\n".join(system_parts)}, {"role": "user", "content": "\n\n".join(user_parts)}], file_diagnostics


def _parse_terminal_handoff(content: str) -> tuple[str, str, dict[str, Any]]:
    for match in reversed(list(_HANDOFF_FENCE_RE.finditer(content))):
        try:
            parsed = yaml.safe_load(match.group(1))
        except yaml.YAMLError:
            continue
        if not isinstance(parsed, dict):
            continue
        raw_status = str(parsed.get("status", "completed")).strip().lower()
        status = raw_status if raw_status in {"completed", "blocked"} else "completed"
        raw_summary = parsed.get("summary")
        summary = _sanitize_text(str(raw_summary), limit=400) if raw_summary else _sanitize_text(content, limit=400)
        raw_outputs = parsed.get("outputs")
        outputs = dict(raw_outputs) if isinstance(raw_outputs, dict) else {}
        return status, summary, outputs
    summary = _sanitize_text(content, limit=400) or "completed with empty response"
    return "completed", summary, {}


def _run_single_worker_call(
    call: dict[str, Any], *, allowed_tools: tuple[str, ...], turn: int,
) -> tuple[str, str | None, dict[str, Any]]:
    from ..tools import execute_call, shape_result_content

    tool_name = str(call.get("tool_name", ""))
    if tool_name not in allowed_tools:
        allowed_label = ", ".join(allowed_tools) or "none"
        rendered = f"[ERROR] {tool_name}: tool not permitted for delegated worker (allowed: {allowed_label})"
        diag = f"turn {turn}: rejected disallowed tool '{tool_name}'"
        return rendered, diag, {"tool_name": tool_name, "status": "rejected", "diagnostic": diag}
    call_args = call.get("args", {})
    if isinstance(call_args, Mapping) and isinstance(call_args.get("path"), str):
        if _is_parent_history_path(Path(call_args["path"])):
            rendered = f"[ERROR] {tool_name}: parent history file is not accessible to delegated worker"
            diag = f"turn {turn}: blocked access to parent history path '{call_args['path']}'"
            return rendered, diag, {"tool_name": tool_name, "status": "blocked", "diagnostic": diag}
    try:
        rendered = shape_result_content(execute_call(call))
        return rendered, None, {"tool_name": tool_name, "status": "ok", "output_preview": _sanitize_text(rendered, limit=240)}
    except Exception as exc:
        rendered = f"[ERROR] {tool_name}: {exc}"
        diag = f"turn {turn}: {tool_name} failed: {exc}"
        return rendered, diag, {"tool_name": tool_name, "status": "error", "diagnostic": diag}


def _execute_worker_plan(
    plan: list[dict[str, Any]], *, allowed_tools: tuple[str, ...], workspace_root: Path, turn: int,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    from ..tools import workspace_policy

    rendered_parts: list[str] = []
    diagnostics: list[str] = []
    outcomes: list[dict[str, Any]] = []
    with workspace_policy(roots=[str(workspace_root)], mode="strict", base=str(workspace_root)):
        for call in plan:
            rendered, diag, outcome = _run_single_worker_call(call, allowed_tools=allowed_tools, turn=turn)
            rendered_parts.append(rendered)
            outcomes.append(outcome)
            if diag is not None:
                diagnostics.append(diag)
    return "\n\n".join(rendered_parts), diagnostics, outcomes


@dataclass
class _WorkerRun:
    run_id: str
    skill: Skill
    policy: DelegationPolicy
    workspace_root: Path
    diagnostics: list[str]
    runner: ModelRunner
    clock: Callable[[], float]
    deadline: float
    trace: _TraceWriter | None = None

    def trace_event(self, kind: str, **fields: Any) -> None:
        if self.trace is not None:
            self.trace.append(kind, **fields)

    def trace_turn(
        self, turn: int, messages: list[dict[str, str]], *,
        response: str | None, tool_outcomes: list[dict[str, Any]], error: str | None = None,
    ) -> None:
        req = {
            "message_count": len(messages),
            "last_role": messages[-1]["role"],
            "last_content": _sanitize_text(messages[-1]["content"], limit=MAX_TRACE_TEXT_CHARS),
        }
        payload: dict[str, Any] = {
            "turn": turn, "request": req,
            "response": None if response is None else _sanitize_text(response, limit=MAX_TRACE_TEXT_CHARS),
            "tool_outcomes": tool_outcomes,
        }
        if error is not None:
            payload["error"] = error
        self.trace_event("turn", **payload)

    def finish(
        self, status: str, summary: str, turns_used: int, outputs: dict[str, Any] | None = None,
    ) -> DelegatedWorkerResult:
        final_outputs = outputs or {}
        self.trace_event(
            "handoff", skill=self.skill.name, status=status, summary=summary,
            outputs=final_outputs, turns_used=turns_used,
            allowed_tools=list(self.policy.allowed_tools), diagnostics=list(self.diagnostics),
        )
        return DelegatedWorkerResult(
            run_id=self.run_id, skill=self.skill.name, status=status, summary=summary,
            outputs=final_outputs, turns_used=turns_used, allowed_tools=self.policy.allowed_tools,
            diagnostics=tuple(self.diagnostics), trace_path=self.trace.rel_path if self.trace else None,
        )


def _step_worker_turn(run: _WorkerRun, messages: list[dict[str, str]], *, turn: int) -> DelegatedWorkerResult | None:
    if run.clock() >= run.deadline:
        run.diagnostics.append(f"timeout budget exhausted ({run.policy.timeout_s:g}s) before turn {turn}")
        run.trace_turn(turn, messages, response=None, tool_outcomes=[], error="timeout before turn")
        return run.finish("timed_out", f"delegated worker timed out after {turn - 1} turn(s)", turn - 1)
    try:
        response = run.runner(list(messages))
    except Exception as exc:
        run.diagnostics.append(f"turn {turn}: model call failed: {exc}")
        err_text = _sanitize_text(str(exc), limit=240)
        run.trace_turn(turn, messages, response=None, tool_outcomes=[], error=err_text)
        return run.finish("failed", f"model call failed on turn {turn}: {err_text}", turn)
    if run.clock() >= run.deadline:
        run.diagnostics.append(f"timeout budget exhausted ({run.policy.timeout_s:g}s) on turn {turn}")
        run.trace_turn(turn, messages, response=None, tool_outcomes=[], error="timeout on turn")
        return run.finish("timed_out", f"delegated worker timed out on turn {turn}", turn)

    content = response.content if isinstance(response, BackendResponse) else str(response)
    plan = extract_plan(content, yaml_position="tail")
    if plan:
        feedback, step_diags, outcomes = _execute_worker_plan(
            plan, allowed_tools=run.policy.allowed_tools, workspace_root=run.workspace_root, turn=turn,
        )
        run.diagnostics.extend(step_diags)
        run.trace_turn(turn, messages, response=content, tool_outcomes=outcomes)
        messages.extend(({"role": "assistant", "content": content}, {"role": "user", "content": feedback}))
        return None

    run.trace_turn(turn, messages, response=content, tool_outcomes=[])
    messages.append({"role": "assistant", "content": content})
    status, summary, outputs = _parse_terminal_handoff(content)
    return run.finish(status, summary, turn, outputs)


def run_delegated_skill(
    *, skill: Skill, packet: DelegationContextPacket, policy: DelegationPolicy,
    workspace_root: Path, model_runner: ModelRunner | None = None, clock: Callable[[], float] = time.monotonic,
) -> DelegatedWorkerResult:
    run_id = f"dsw_{uuid4().hex[:12]}"
    runner = model_runner or _DELEGATED_MODEL_RUNNER.get() or _default_model_runner
    run = _WorkerRun(
        run_id=run_id, skill=skill, policy=policy, workspace_root=workspace_root,
        diagnostics=[f"stripped disallowed tool '{name}'" for name in policy.rejected_tools],
        runner=runner, clock=clock, deadline=0.0,
        trace=_resolve_trace_writer(workspace_root, run_id, policy.persist_trace),
    )
    run.trace_event(
        "start", skill=skill.name, task=packet.task, inputs=packet.inputs,
        context_files=[{"path": s.path, "start_line": s.start_line, "end_line": s.end_line} for s in packet.context_files],
        allowed_tools=list(policy.allowed_tools), rejected_tools=list(policy.rejected_tools),
        max_turns=policy.max_turns, timeout_s=policy.timeout_s,
    )
    if not skill.delegation.delegatable:
        run.diagnostics.append(f"skill '{skill.name}' declares delegatable=false")
        return run.finish("blocked", f"skill '{skill.name}' is not delegatable", 0)

    messages, file_diags = build_worker_messages(skill=skill, packet=packet, policy=policy, workspace_root=workspace_root)
    run.diagnostics.extend(file_diags)
    run.deadline = clock() + policy.timeout_s
    for turn in range(1, policy.max_turns + 1):
        terminal = _step_worker_turn(run, messages, turn=turn)
        if terminal is not None:
            return terminal

    run.diagnostics.append(f"exceeded max_turns budget ({policy.max_turns})")
    return run.finish("timed_out", f"delegated worker exhausted turn budget ({policy.max_turns} turns)", policy.max_turns)


def run_delegate_skill_tool(
    args: Mapping[str, Any], *, workspace_root: Path, catalog: SkillCatalog | None = None,
    parent_allowed_tools: Iterable[str] | None = None, model_runner: ModelRunner | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    name = args.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("invalid arguments for tool delegate_skill: name must be a non-empty string")
    active_catalog = catalog or discover_skills(workspace_root=workspace_root)
    skill = active_catalog.get(name.strip())
    if skill is None:
        raise RuntimeError(f"skill not found: {name.strip()}")

    raw_allowed = args.get("allowed_tools")
    if raw_allowed is not None and not isinstance(raw_allowed, list):
        raise RuntimeError("invalid arguments for tool delegate_skill: allowed_tools must be a list of tool names")

    packet = parse_context_packet(args)
    policy = resolve_delegation_policy(
        skill=skill, parent_allowed_tools=parent_allowed_tools, requested_tools=raw_allowed,
        requested_max_turns=args.get("max_turns"), requested_timeout_s=args.get("timeout_s"),
        persist_trace=args.get("persist_trace"),
    )
    return run_delegated_skill(
        skill=skill, packet=packet, policy=policy, workspace_root=workspace_root,
        model_runner=model_runner, clock=clock,
    ).to_tool_result()
