"""Isolated inference worker for explicit skill delegation."""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

from ..config import OperatorConfig
from ..graph import extract_plan
from ..llm import BackendResponse, Settings, call_backend
from ..skills.discovery import Skill, SkillCatalog, discover_skills
from .delegated_skill_policy import (
    WRITE_DELEGATION_TOOLS,
    DelegationContextPacket,
    DelegationPolicy,
    build_worker_messages,
    effective_parent_allowed_tools,
    is_parent_history_path,
    parse_context_packet,
    resolve_delegation_policy,
    sanitize_text,
    skill_policy_blocked_reason,
)
from .delegation_guard import _ACTIVE_WORKER, delegated_worker_active
from .model_invocation_contracts import resolve_active_model_settings
from .policy_edges import load_operator_config_for_workdir
from .request_ops import resolve_events_path

MAX_TRACE_TEXT_CHARS = 2000
TERMINAL_STATUSES: frozenset[str] = frozenset({"completed", "blocked", "failed", "timed_out"})
_HANDOFF_FENCE_RE = re.compile(r"(?ms)```(?:json|ya?ml)\s*\n(.*?)^```[ \t]*$")


@dataclass(frozen=True)
class DelegationRuntimeContext:
    operator_config: OperatorConfig | None = None
    working: tuple[dict[str, Any], ...] | None = None
    events: tuple[dict[str, Any], ...] | None = None


ModelRunner = Callable[[list[dict[str, str]]], BackendResponse | str]
_DELEGATED_MODEL_RUNNER: ContextVar[ModelRunner | None] = ContextVar("toas_delegated_model_runner", default=None)
_DELEGATION_CONTEXT: ContextVar[DelegationRuntimeContext | None] = ContextVar("toas_delegation_context", default=None)


@contextmanager
def delegated_model_runner(runner: ModelRunner | None):
    """Bind an explicit model runner for delegated skill worker calls in this context."""
    token = _DELEGATED_MODEL_RUNNER.set(runner)
    try:
        yield
    finally:
        _DELEGATED_MODEL_RUNNER.reset(token)


@contextmanager
def delegation_runtime_context(
    *,
    operator_config: OperatorConfig | None = None,
    working: Iterable[dict[str, Any]] | None = None,
    events: Iterable[dict[str, Any]] | None = None,
):
    """Bind active operator config and branch messages for delegated skill calls."""
    ctx = DelegationRuntimeContext(
        operator_config=operator_config,
        working=tuple(working) if working is not None else None,
        events=tuple(events) if events is not None else None,
    )
    token = _DELEGATION_CONTEXT.set(ctx)
    try:
        yield
    finally:
        _DELEGATION_CONTEXT.reset(token)


@dataclass
class ArtifactHandoff:
    workspace: str | None = None
    paths: list[str] = field(default_factory=list)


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
    handoff: ArtifactHandoff = field(default_factory=ArtifactHandoff)

    def to_tool_result(self) -> dict[str, Any]:
        ok = self.status == "completed"
        headline = f"{self.skill} [{self.status}]: {self.summary}"
        payload: dict[str, Any] = {
            "run_id": self.run_id, "skill": self.skill, "status": self.status,
            "turns_used": self.turns_used, "allowed_tools": list(self.allowed_tools),
            "summary": self.summary, "outputs": dict(self.outputs), "diagnostics": list(self.diagnostics),
        }
        if self.handoff.workspace is not None:
            payload["workspace"] = self.handoff.workspace
            payload["artifacts"] = self.handoff.paths
        if self.trace_path is not None:
            payload["trace_path"] = self.trace_path
        rendered_body = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True).strip()
        result: dict[str, Any] = {
            **payload, "tool_name": "delegate_skill", "ok": ok,
            "summary": headline, "worker_summary": self.summary, "content": rendered_body,
        }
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


def _default_model_runner(messages: list[dict[str, str]], *, settings: Settings | None = None) -> BackendResponse:
    return call_backend(messages, settings=settings)


def _resolve_worker_runner(workspace_root: Path, model_runner: ModelRunner | None) -> ModelRunner:
    if explicit := (model_runner or _DELEGATED_MODEL_RUNNER.get()):
        return explicit
    ctx = _DELEGATION_CONTEXT.get()
    settings = resolve_active_model_settings(
        workspace_root=workspace_root,
        operator_config=ctx.operator_config if ctx is not None else None,
        working=list(ctx.working) if ctx is not None and ctx.working is not None else None,
        events=list(ctx.events) if ctx is not None and ctx.events is not None else None,
    )
    return lambda messages: _default_model_runner(messages, settings=settings)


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
        summary = sanitize_text(str(raw_summary), limit=400) if raw_summary else sanitize_text(content, limit=400)
        raw_outputs = parsed.get("outputs")
        outputs = dict(raw_outputs) if isinstance(raw_outputs, dict) else {}
        return status, summary, outputs
    summary = sanitize_text(content, limit=400) or "completed with empty response"
    return "completed", summary, {}


def _blocked_history_path(call: dict[str, Any], tool_name: str) -> Any:
    call_args = call.get("args", {})
    if isinstance(call_args, Mapping):
        from ..tools_cluster.search_paths import split_search_path_tokens

        raw_path = call_args.get("path")
        path_candidates: list[str] = []
        if isinstance(raw_path, str):
            path_candidates = split_search_path_tokens(raw_path) if tool_name == "search" else [raw_path]
        elif tool_name == "search" and isinstance(raw_path, list):
            path_candidates = [item for item in raw_path if isinstance(item, str)]
        for candidate in path_candidates:
            if is_parent_history_path(Path(candidate)):
                return raw_path
    return None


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
    if (blocked_path := _blocked_history_path(call, tool_name)) is not None:
        rendered = f"[ERROR] {tool_name}: parent history file is not accessible to delegated worker"
        diag = f"turn {turn}: blocked access to parent history path '{blocked_path}'"
        return rendered, diag, {"tool_name": tool_name, "status": "blocked", "diagnostic": diag}
    try:
        result = execute_call(call)
        rendered = shape_result_content(result)
        outcome = {"tool_name": tool_name, "status": "ok" if result.get("ok") else "error", "output_preview": sanitize_text(rendered, limit=240)}
        if tool_name in WRITE_DELEGATION_TOOLS and result.get("ok"):
            outcome["artifacts"] = result.get("files_touched", [result["path"]] if "path" in result else [])
        return rendered, None, outcome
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
    handoff: ArtifactHandoff = field(default_factory=ArtifactHandoff)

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
            "last_content": sanitize_text(messages[-1]["content"], limit=MAX_TRACE_TEXT_CHARS),
        }
        payload: dict[str, Any] = {
            "turn": turn, "request": req,
            "response": None if response is None else sanitize_text(response, limit=MAX_TRACE_TEXT_CHARS),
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
            workspace=self.handoff.workspace, artifacts=self.handoff.paths,
        )
        return DelegatedWorkerResult(
            run_id=self.run_id, skill=self.skill.name, status=status, summary=summary,
            outputs=final_outputs, turns_used=turns_used, allowed_tools=self.policy.allowed_tools,
            diagnostics=tuple(self.diagnostics), trace_path=self.trace.rel_path if self.trace else None,
            handoff=self.handoff,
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
        err_text = sanitize_text(str(exc), limit=240)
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
        run.handoff.paths[:] = dict.fromkeys([*run.handoff.paths, *(path for outcome in outcomes for path in outcome.get("artifacts", []))])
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
    run = _WorkerRun(
        run_id=run_id, skill=skill, policy=policy, workspace_root=policy.execution_root or workspace_root,
        handoff=ArtifactHandoff(str(policy.execution_root) if policy.execution_root else None),
        diagnostics=[f"stripped disallowed tool '{name}'" for name in policy.rejected_tools],
        runner=_default_model_runner, clock=clock, deadline=0.0,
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
    if policy.blocked_reason is not None:
        run.diagnostics.append(policy.blocked_reason)
        return run.finish("blocked", policy.blocked_reason, 0)

    run.runner = _resolve_worker_runner(workspace_root, model_runner)
    messages, file_diags = build_worker_messages(skill=skill, packet=packet, policy=policy, workspace_root=run.workspace_root)
    run.diagnostics.extend(file_diags)
    run.deadline = clock() + policy.timeout_s
    for turn in range(1, policy.max_turns + 1):
        terminal = _step_worker_turn(run, messages, turn=turn)
        if terminal is not None:
            return terminal

    run.diagnostics.append(f"exceeded max_turns budget ({policy.max_turns})")
    return run.finish("timed_out", f"delegated worker exhausted turn budget ({policy.max_turns} turns)", policy.max_turns)


def _resolve_execution_workspace(args: Mapping[str, Any], workspace_root: Path) -> Path | None:
    from ..tools import _workspace_path

    write_enabled = args.get("write_enabled", False)
    if not isinstance(write_enabled, bool):
        raise RuntimeError("delegate_skill write_enabled must be a bool")
    if write_enabled and args.get("allowed_tools") is None:
        raise RuntimeError("write-enabled delegation requires explicit allowed_tools")
    if not write_enabled and "workspace" not in args:
        return None
    execution_root = _workspace_path(args.get("workspace", str(workspace_root)))
    if not execution_root.is_dir():
        raise RuntimeError("delegation workspace must be an existing authorized directory")
    return execution_root


def _protected_paths(workspace_root: Path) -> tuple[Path, ...]:
    from ..tools import _EXECUTION_SESSION_CONTEXT

    session = _EXECUTION_SESSION_CONTEXT.get()
    return (resolve_events_path(workspace_root).resolve(), (session.path if session else workspace_root / "session.md").resolve())


def run_delegate_skill_tool(
    args: Mapping[str, Any], *, workspace_root: Path, catalog: SkillCatalog | None = None,
    parent_allowed_tools: Iterable[str] | None = None, model_runner: ModelRunner | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if delegated_worker_active():
        raise RuntimeError("nested skill delegation is prohibited")
    name = args.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("invalid arguments for tool delegate_skill: name must be a non-empty string")
    active_catalog = catalog or discover_skills(workspace_root=workspace_root)
    skill = active_catalog.get(name.strip())
    if skill is None:
        raise RuntimeError(f"skill not found: {name.strip()}")
    if args.get("allowed_tools") is not None and not isinstance(args.get("allowed_tools"), list):
        raise RuntimeError("invalid arguments for tool delegate_skill: allowed_tools must be a list of tool names")

    execution_root = _resolve_execution_workspace(args, workspace_root)
    ctx = _DELEGATION_CONTEXT.get()
    capability = (ctx.operator_config if (ctx is not None and ctx.operator_config is not None) else load_operator_config_for_workdir(workspace_root)).capability_advertisement
    policy = resolve_delegation_policy(
        skill=skill, parent_allowed_tools=effective_parent_allowed_tools(parent_allowed_tools, capability, write_enabled=bool(args.get("write_enabled"))),
        requested_tools=args.get("allowed_tools"), requested_max_turns=args.get("max_turns"),
        args=args, execution_root=execution_root,
    )
    if (blocked_reason := skill_policy_blocked_reason(skill, active_catalog, capability)) is not None:
        policy = replace(policy, blocked_reason=blocked_reason)
    token = _ACTIVE_WORKER.set(_protected_paths(workspace_root))
    try:
        return run_delegated_skill(
            skill=skill, packet=parse_context_packet(args), policy=policy, workspace_root=workspace_root,
            model_runner=model_runner, clock=clock,
        ).to_tool_result()
    finally:
        _ACTIVE_WORKER.reset(token)
