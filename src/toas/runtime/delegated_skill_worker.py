"""Isolated inference worker for explicit skill delegation."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml

from ..config import OperatorConfig
from ..llm import BackendResponse, Settings, call_backend
from ..skills.discovery import Skill, SkillCatalog, discover_skills
from ..tools_cluster.rendering import active_tool_visibility
from .delegated_skill_execution import (
    TURN_CALL_HOOKS,
    TraceWriter,
    WorkerControl,
    invoke_worker_model,
    resolve_trace_writer,
    worker_execution_scope,
)
from .delegated_skill_policy import (
    WRITE_DELEGATION_TOOLS,
    DelegationContextPacket,
    DelegationPolicy,
    blocked_history_path,
    build_worker_messages,
    effective_parent_allowed_tools,
    parse_context_packet,
    parse_terminal_handoff,
    resolve_delegation_policy,
    resolve_parent_max_tokens,
    sanitize_text,
    skill_policy_blocked_reason,
)
from .delegation_guard import _ACTIVE_WORKER, delegated_worker_active
from .model_invocation_contracts import resolve_active_model_settings
from .output_watch import output_watch
from .policy_edges import load_operator_config_for_workdir
from .request_ops import resolve_events_path
from .shell_time_limit import ShellRunCancelled, current_active_run
from .tool_plan_normalization import extract_plan

MAX_TRACE_TEXT_CHARS = 2000
TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"completed", "blocked", "failed", "cancelled", "timed_out"}
)


@dataclass(frozen=True)
class DelegationRuntimeContext:
    operator_config: OperatorConfig | None = None
    working: tuple[dict[str, Any], ...] | None = None
    events: tuple[dict[str, Any], ...] | None = None
    is_cancelled: Callable[[], bool] | None = None


ModelRunner = Callable[[list[dict[str, str]]], BackendResponse | str]
_DELEGATED_MODEL_RUNNER: ContextVar[ModelRunner | None] = ContextVar(
    "toas_delegated_model_runner", default=None
)
_DELEGATION_CONTEXT: ContextVar[DelegationRuntimeContext | None] = ContextVar(
    "toas_delegation_context", default=None
)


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
    is_cancelled: Callable[[], bool] | None = None,
):
    """Bind active operator config, branch messages, and cancellation hook for delegated skill calls."""
    ctx = DelegationRuntimeContext(
        operator_config=operator_config,
        working=tuple(working) if working is not None else None,
        events=tuple(events) if events is not None else None,
        is_cancelled=is_cancelled,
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
    trace_path: str | None = None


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
    max_tokens: int | None = None
    handoff: ArtifactHandoff = field(default_factory=ArtifactHandoff)

    @property
    def trace_path(self) -> str | None:
        return self.handoff.trace_path

    def to_tool_result(self) -> dict[str, Any]:
        ok = self.status == "completed"
        headline = f"{self.skill} [{self.status}]: {self.summary}"
        payload: dict[str, Any] = {
            "run_id": self.run_id,
            "skill": self.skill,
            "status": self.status,
            "turns_used": self.turns_used,
            "allowed_tools": list(self.allowed_tools),
            "summary": self.summary,
            "outputs": dict(self.outputs),
            "diagnostics": list(self.diagnostics),
        }
        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens
        if self.handoff.workspace is not None:
            payload["workspace"] = self.handoff.workspace
            payload["artifacts"] = self.handoff.paths
        if self.trace_path is not None:
            payload["trace_path"] = self.trace_path
        rendered_body = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True).strip()
        result: dict[str, Any] = {
            **payload,
            "tool_name": "delegate_skill",
            "ok": ok,
            "summary": headline,
            "worker_summary": self.summary,
            "content": rendered_body,
        }
        if not ok:
            result["error"] = f"{headline}\n{rendered_body}"
        return result


def _default_model_runner(
    messages: list[dict[str, str]], *, settings: Settings | None = None
) -> BackendResponse:
    max_tokens, on_delta, on_stream_open = TURN_CALL_HOOKS.get() or (None, None, None)
    return call_backend(
        messages,
        settings=settings,
        max_tokens=max_tokens,
        on_delta=on_delta,
        on_stream_open=on_stream_open,
    )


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


def _run_single_worker_call(
    call: dict[str, Any],
    *,
    allowed_tools: tuple[str, ...],
    turn: int,
) -> tuple[str, str | None, dict[str, Any], bool]:
    from ..tools import execute_call, shape_result_content

    tool_name = str(call.get("tool_name", ""))
    if tool_name not in allowed_tools:
        allowed_label = ", ".join(allowed_tools) or "none"
        rendered = f"[ERROR] {tool_name}: tool not permitted for delegated worker (allowed: {allowed_label})"
        diag = f"turn {turn}: rejected disallowed tool '{tool_name}'"
        return (
            rendered,
            diag,
            {"tool_name": tool_name, "status": "rejected", "diagnostic": diag},
            False,
        )
    if (blocked_path := blocked_history_path(call, tool_name)) is not None:
        rendered = f"[ERROR] {tool_name}: parent history file is not accessible to delegated worker"
        diag = f"turn {turn}: blocked access to parent history path '{blocked_path}'"
        return (
            rendered,
            diag,
            {"tool_name": tool_name, "status": "blocked", "diagnostic": diag},
            False,
        )
    try:
        result = output_watch().result(execute_call(call))
        rendered = shape_result_content(result)
        outcome = {
            "tool_name": tool_name,
            "status": "ok" if result.get("ok") else "error",
            "output_preview": sanitize_text(rendered, limit=240),
        }
        if tool_name in WRITE_DELEGATION_TOOLS and result.get("ok"):
            outcome["artifacts"] = result.get(
                "files_touched", [result["path"]] if "path" in result else []
            )
        return rendered, None, outcome, False
    except ShellRunCancelled:
        diag = f"turn {turn}: {tool_name} cancelled"
        return (
            f"[ERROR] {tool_name}: cancelled",
            diag,
            {"tool_name": tool_name, "status": "cancelled", "diagnostic": diag},
            True,
        )
    except Exception as exc:
        detail = output_watch().command(str(exc))
        diag = f"turn {turn}: {tool_name} failed: {detail}"
        outcome = {"tool_name": tool_name, "status": "error", "diagnostic": diag}
        return f"[ERROR] {tool_name}: {detail}", diag, outcome, False


def _execute_worker_plan(
    plan: list[dict[str, Any]],
    *,
    run: _WorkerRun,
    turn: int,
) -> tuple[str, list[str], list[dict[str, Any]], str | None]:
    rendered_parts: list[str] = []
    diagnostics: list[str] = []
    outcomes: list[dict[str, Any]] = []
    aborted: str | None = None
    with (
        worker_execution_scope(
            workspace_root=run.workspace_root,
            parent_workspace_root=run.parent_workspace_root,
            control=run.control,
            delegation_ctx=_DELEGATION_CONTEXT.get(),
        ),
        active_tool_visibility(visible_tools=run.policy.allowed_tools, lane="text-callable"),
    ):
        for call in plan:
            rendered, diag, outcome, was_cancelled = _run_single_worker_call(
                call,
                allowed_tools=run.policy.allowed_tools,
                turn=turn,
            )
            rendered_parts.append(rendered)
            outcomes.append(outcome)
            if diag is not None:
                diagnostics.append(diag)
            if (
                aborted := _resolve_abort_status(run, "cancelled" if was_cancelled else None)
            ) is not None:
                break
    return "\n\n".join(rendered_parts), diagnostics, outcomes, aborted


@dataclass
class _WorkerRun:
    run_id: str
    skill: Skill
    policy: DelegationPolicy
    workspace_root: Path
    diagnostics: list[str]
    runner: ModelRunner
    control: WorkerControl
    parent_workspace_root: Path
    trace: TraceWriter | None = None
    handoff: ArtifactHandoff = field(default_factory=ArtifactHandoff)

    def trace_event(self, kind: str, **fields: Any) -> None:
        if self.trace is not None:
            self.trace.append(kind, **fields)

    def trace_turn(
        self,
        turn: int,
        messages: list[dict[str, str]],
        *,
        response: str | None,
        tool_outcomes: list[dict[str, Any]],
        error: str | None = None,
    ) -> None:
        req = {
            "message_count": len(messages),
            "last_role": messages[-1]["role"],
            "last_content": sanitize_text(messages[-1]["content"], limit=MAX_TRACE_TEXT_CHARS),
        }
        payload: dict[str, Any] = {
            "turn": turn,
            "request": req,
            "response": None
            if response is None
            else sanitize_text(response, limit=MAX_TRACE_TEXT_CHARS),
            "tool_outcomes": tool_outcomes,
        }
        if error is not None:
            payload["error"] = error
        self.trace_event("turn", **payload)

    def finish(
        self,
        status: str,
        summary: str,
        turns_used: int,
        outputs: dict[str, Any] | None = None,
    ) -> DelegatedWorkerResult:
        final_outputs = outputs or {}
        self.handoff.trace_path = self.trace.rel_path if self.trace else None
        self.trace_event(
            "handoff",
            skill=self.skill.name,
            status=status,
            summary=summary,
            outputs=final_outputs,
            turns_used=turns_used,
            max_tokens=self.policy.max_tokens,
            allowed_tools=list(self.policy.allowed_tools),
            diagnostics=list(self.diagnostics),
            workspace=self.handoff.workspace,
            artifacts=self.handoff.paths,
        )
        return DelegatedWorkerResult(
            run_id=self.run_id,
            skill=self.skill.name,
            status=status,
            summary=summary,
            outputs=final_outputs,
            turns_used=turns_used,
            allowed_tools=self.policy.allowed_tools,
            diagnostics=tuple(self.diagnostics),
            max_tokens=self.policy.max_tokens,
            handoff=self.handoff,
        )


def _abort_result(
    run: _WorkerRun,
    messages: list[dict[str, str]],
    *,
    status: str,
    turn: int,
    turns_used: int,
    extra: tuple[str | None, list[dict[str, Any]], str] = (None, [], "on turn"),
) -> DelegatedWorkerResult:
    response, outcomes, phase = extra
    label = "cancelled" if status == "cancelled" else "timed out"
    diag = (
        f"delegated worker cancelled {phase} {turn}"
        if status == "cancelled"
        else f"timeout budget exhausted ({run.policy.timeout_s:g}s) {phase} {turn}"
    )
    run.diagnostics.append(diag)
    run.trace_turn(
        turn, messages, response=response, tool_outcomes=outcomes, error=f"{label} {phase}"
    )
    summary = (
        f"delegated worker {label} after {turns_used} turn(s)"
        if turns_used < turn
        else f"delegated worker {label} on turn {turn}"
    )
    return run.finish(status, summary, turns_used)


def _resolve_abort_status(run: _WorkerRun, explicit: str | None = None) -> str | None:
    if explicit is not None:
        return explicit
    if run.control.clock() >= run.control.deadline:
        return "timed_out"
    return None


def _pre_turn_check(run: _WorkerRun) -> tuple[str | None, float]:
    if run.control.cancelled():
        return "cancelled", 0.0
    now = run.control.clock()
    if now >= run.control.deadline:
        return "timed_out", now
    return None, now


def _run_plan_turn(
    run: _WorkerRun,
    messages: list[dict[str, str]],
    *,
    content: str,
    plan: list[dict[str, Any]],
    turn: int,
) -> DelegatedWorkerResult | None:
    feedback, step_diags, outcomes, tool_aborted = _execute_worker_plan(plan, run=run, turn=turn)
    run.diagnostics.extend(step_diags)
    run.handoff.paths[:] = dict.fromkeys(
        [
            *run.handoff.paths,
            *(path for outcome in outcomes for path in outcome.get("artifacts", [])),
        ]
    )
    if tool_aborted is not None:
        return _abort_result(
            run,
            messages,
            status=tool_aborted,
            turn=turn,
            turns_used=turn,
            extra=(content, outcomes, "during tools on turn"),
        )
    run.trace_turn(turn, messages, response=content, tool_outcomes=outcomes)
    messages.extend(
        ({"role": "assistant", "content": content}, {"role": "user", "content": feedback})
    )
    return None


def _step_worker_turn(
    run: _WorkerRun, messages: list[dict[str, str]], *, turn: int
) -> DelegatedWorkerResult | None:
    pre_abort, now = _pre_turn_check(run)
    if pre_abort is not None:
        return _abort_result(
            run,
            messages,
            status=pre_abort,
            turn=turn,
            turns_used=turn - 1,
            extra=(None, [], "before turn"),
        )
    try:
        response, aborted = invoke_worker_model(
            run.runner,
            messages,
            control=run.control,
            max_tokens=run.policy.max_tokens,
            remaining_s=max(0.001, run.control.deadline - now),
        )
    except Exception as exc:
        run.diagnostics.append(f"turn {turn}: model call failed: {exc}")
        err_text = sanitize_text(str(exc), limit=240)
        run.trace_turn(turn, messages, response=None, tool_outcomes=[], error=err_text)
        return run.finish("failed", f"model call failed on turn {turn}: {err_text}", turn)
    if (abort_status := _resolve_abort_status(run, aborted)) is not None:
        return _abort_result(run, messages, status=abort_status, turn=turn, turns_used=turn)

    content = response.content if isinstance(response, BackendResponse) else str(response)
    if plan := extract_plan(content, yaml_position="tail"):
        return _run_plan_turn(run, messages, content=content, plan=plan, turn=turn)

    run.trace_turn(turn, messages, response=content, tool_outcomes=[])
    messages.append({"role": "assistant", "content": content})
    status, summary, outputs = parse_terminal_handoff(content)
    return run.finish(status, summary, turn, outputs)


def run_delegated_skill(
    *,
    skill: Skill,
    packet: DelegationContextPacket,
    policy: DelegationPolicy,
    workspace_root: Path,
    model_runner: ModelRunner | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> DelegatedWorkerResult:
    run_id = f"dsw_{uuid4().hex[:12]}"
    ctx = _DELEGATION_CONTEXT.get()
    run = _WorkerRun(
        run_id=run_id,
        skill=skill,
        policy=policy,
        workspace_root=policy.execution_root or workspace_root,
        handoff=ArtifactHandoff(str(policy.execution_root) if policy.execution_root else None),
        diagnostics=[f"stripped disallowed tool '{name}'" for name in policy.rejected_tools],
        runner=_default_model_runner,
        control=WorkerControl(
            clock=clock,
            is_cancelled=ctx.is_cancelled if ctx is not None else None,
            active_run=current_active_run(),
        ),
        parent_workspace_root=workspace_root,
        trace=resolve_trace_writer(workspace_root, run_id, policy.persist_trace),
    )
    run.trace_event(
        "start",
        skill=skill.name,
        task=packet.task,
        inputs=packet.inputs,
        context_files=[
            {"path": s.path, "start_line": s.start_line, "end_line": s.end_line}
            for s in packet.context_files
        ],
        allowed_tools=list(policy.allowed_tools),
        rejected_tools=list(policy.rejected_tools),
        max_turns=policy.max_turns,
        max_tokens=policy.max_tokens,
        timeout_s=policy.timeout_s,
    )
    if not skill.delegation.delegatable:
        run.diagnostics.append(f"skill '{skill.name}' declares delegatable=false")
        return run.finish("blocked", f"skill '{skill.name}' is not delegatable", 0)
    if policy.blocked_reason is not None:
        run.diagnostics.append(policy.blocked_reason)
        return run.finish("blocked", policy.blocked_reason, 0)

    run.runner = _resolve_worker_runner(workspace_root, model_runner)
    messages, file_diags = build_worker_messages(
        skill=skill, packet=packet, policy=policy, workspace_root=run.workspace_root
    )
    run.diagnostics.extend(file_diags)
    run.control.deadline = clock() + policy.timeout_s
    for turn in range(1, policy.max_turns + 1):
        terminal = _step_worker_turn(run, messages, turn=turn)
        if terminal is not None:
            return terminal

    run.diagnostics.append(f"exceeded max_turns budget ({policy.max_turns})")
    return run.finish(
        "timed_out",
        f"delegated worker exhausted turn budget ({policy.max_turns} turns)",
        policy.max_turns,
    )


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
    return (
        resolve_events_path(workspace_root).resolve(),
        (session.path if session else workspace_root / "session.md").resolve(),
    )


def _resolve_tool_policy(
    args: Mapping[str, Any],
    *,
    workspace_root: Path,
    skill: Skill,
    active_catalog: SkillCatalog,
    parent_allowed_tools: Iterable[str] | None,
) -> DelegationPolicy:
    execution_root = _resolve_execution_workspace(args, workspace_root)
    ctx = _DELEGATION_CONTEXT.get()
    operator_config = (
        ctx.operator_config
        if (ctx is not None and ctx.operator_config is not None)
        else load_operator_config_for_workdir(workspace_root)
    )
    capability = operator_config.capability_advertisement
    parent_max_tokens = resolve_parent_max_tokens(
        workspace_root=workspace_root,
        operator_config=operator_config,
        working=list(ctx.working) if ctx is not None and ctx.working is not None else None,
        events=list(ctx.events) if ctx is not None and ctx.events is not None else None,
    )
    policy = resolve_delegation_policy(
        skill=skill,
        parent_allowed_tools=effective_parent_allowed_tools(
            parent_allowed_tools, capability, write_enabled=bool(args.get("write_enabled"))
        ),
        args=args,
        execution_root=execution_root,
        parent_max_tokens=parent_max_tokens,
    )
    if (
        blocked_reason := skill_policy_blocked_reason(skill, active_catalog, capability)
    ) is not None:
        return replace(policy, blocked_reason=blocked_reason)
    return policy


def run_delegate_skill_tool(
    args: Mapping[str, Any],
    *,
    workspace_root: Path,
    catalog: SkillCatalog | None = None,
    parent_allowed_tools: Iterable[str] | None = None,
    model_runner: ModelRunner | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if delegated_worker_active():
        raise RuntimeError("nested skill delegation is prohibited")
    name = args.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError(
            "invalid arguments for tool delegate_skill: name must be a non-empty string"
        )
    active_catalog = catalog or discover_skills(workspace_root=workspace_root)
    skill = active_catalog.get(name.strip())
    if skill is None:
        raise RuntimeError(f"skill not found: {name.strip()}")
    if args.get("allowed_tools") is not None and not isinstance(args.get("allowed_tools"), list):
        raise RuntimeError(
            "invalid arguments for tool delegate_skill: allowed_tools must be a list of tool names"
        )

    policy = _resolve_tool_policy(
        args,
        workspace_root=workspace_root,
        skill=skill,
        active_catalog=active_catalog,
        parent_allowed_tools=parent_allowed_tools,
    )
    token = _ACTIVE_WORKER.set(_protected_paths(workspace_root))
    try:
        return run_delegated_skill(
            skill=skill,
            packet=parse_context_packet(args),
            policy=policy,
            workspace_root=workspace_root,
            model_runner=model_runner,
            clock=clock,
        ).to_tool_result()
    finally:
        _ACTIVE_WORKER.reset(token)
