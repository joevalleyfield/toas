"""Explicit phase execution engine for user-stepped state transitions."""

from __future__ import annotations

import copy
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import append_state_step_records, read_log
from ..graph import state_step_records as _state_step_records
from .state_step_artifacts import ToolOutcomeError, capture_tool_outcome_artifacts
from .state_step_inference import StepContext, run_inference_phase
from .tool_plan_normalization import normalize_tool_plan
from .tool_stream_context import emit_tool_done, emit_tool_start, is_tool_done_emitted


@dataclass(frozen=True)
class _BatchCallSpec:
    transition_id: str
    index: int
    total: int
    call: dict[str, Any]
    source: str


@dataclass(frozen=True)
class _BatchLoopConfig:
    transition_id: str
    source: str
    batch_coe: bool
    run_one: Callable[
        [StepContext, _BatchCallSpec, dict[str, Any]], tuple[dict[str, Any], dict[str, Any], bool]
    ]


def _normalize_calls(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized, error = normalize_tool_plan(calls)
    if normalized is None:
        raise ValueError(error or "invalid state-step tool call")
    return normalized


def _resolve_call_stdin(call: dict[str, Any], workspace_root: Path) -> None:
    args = call.get("args")
    if not (
        isinstance(args, dict) and "input" not in args and (call.get("stdin") or args.get("stdin"))
    ):
        return
    from .executable_fence_lanes import _resolve_fence_stdin

    spec = call.get("stdin") or args.get("stdin")
    resolved = _resolve_fence_stdin(str(spec), workspace_root=workspace_root)
    if resolved is None:
        raise ValueError(f"could not resolve stdin source: {spec}")
    args["input"] = resolved


def _batch_status(outcomes: list[dict[str, Any]], total_calls: int) -> str:
    if len(outcomes) == total_calls and all(item["status"] == "completed" for item in outcomes):
        return "completed"
    return next((item["status"] for item in outcomes if item["status"] != "completed"), "failed")


def _append_state_update(
    ctx: StepContext, transition_id: str, before: dict[str, Any], after: dict[str, Any]
) -> None:
    patch = ctx.batch_hooks.state_delta(before, after)
    append_state_step_records(
        ctx.path,
        [
            {"kind": "state_diff", "transition_id": transition_id, "patch": patch},
            {"kind": "state_snapshot", "transition_id": transition_id, "state": after},
        ],
    )


def _record_call_exception(
    ctx: StepContext, spec: _BatchCallSpec, tool_name: str, exc: Exception
) -> dict[str, Any]:
    if isinstance(exc, ToolOutcomeError):
        tname, status = exc.tool_name or tool_name, exc.status
        tb = exc.traceback or traceback.format_exc().strip()
        outcome: dict[str, Any] = {
            "index": spec.index,
            "tool_name": tname,
            "status": status,
            "error": str(exc),
            "source": spec.source,
        }
        if tb and tb != "NoneType: None":
            outcome["traceback"] = tb
    else:
        tname, status, tb = tool_name, "failed", traceback.format_exc().strip()
        outcome = {
            "index": spec.index,
            "tool_name": tname,
            "status": status,
            "error": str(exc),
            "traceback": tb,
            "source": spec.source,
        }
    ctx.batch_hooks.log_tool_failure(
        path=ctx.path,
        transition_id=spec.transition_id,
        index=spec.index,
        tool_name=tname,
        call=spec.call,
        status=status,
        error=str(exc),
        traceback=tb,
    )
    return outcome


def _run_call_loop(
    ctx: StepContext,
    calls: list[dict[str, Any]],
    current_state: dict[str, Any],
    cfg: _BatchLoopConfig,
) -> tuple[list[dict[str, Any]], dict[str, Any], bool]:
    outcomes: list[dict[str, Any]] = []
    state_modified = False
    for index, call in enumerate(calls):
        call_coe = bool(
            call.get("continue_on_error") if "continue_on_error" in call else cfg.batch_coe
        )
        spec = _BatchCallSpec(cfg.transition_id, index, len(calls), call, cfg.source)
        outcome, current_state, call_mod = cfg.run_one(ctx, spec, current_state)
        state_modified = state_modified or call_mod
        append_state_step_records(
            ctx.path, [{"kind": "state_tool_result", "transition_id": cfg.transition_id, **outcome}]
        )
        outcomes.append(outcome)
        if outcome["status"] != "completed" and not call_coe:
            break
    return outcomes, current_state, state_modified


def _build_carried_compound(
    existing: dict[str, Any], observation: Any, outcomes: list[dict[str, Any]]
) -> dict[str, Any]:
    carried = existing.get("observation", {})
    return {
        "kind": "toas.compound-observation/1",
        "operator_observation": carried.get("operator_observation")
        if isinstance(carried, dict)
        else observation,
        "tool_outcomes": [
            *(carried.get("tool_outcomes", []) if isinstance(carried, dict) else []),
            *outcomes,
        ],
    }


def _finalize_running_user_origin(
    ctx: StepContext, existing: dict[str, Any], outcomes: list[dict[str, Any]]
) -> None:
    transition_id = existing["transition_id"]
    calls = existing.get("tool_calls", [])
    if outcomes and outcomes[-1].get("status") != "completed":
        existing["status"] = outcomes[-1].get("status", "failed")
    elif len(outcomes) < len(calls):
        outcome = {
            "index": len(outcomes),
            "status": "indeterminate",
            "error": "state-step stopped while executing this user-authored tool batch; it was not retried",
            "source": "user",
        }
        append_state_step_records(
            ctx.path, [{"kind": "state_tool_result", "transition_id": transition_id, **outcome}]
        )
        outcomes.append(outcome)
        existing["status"] = "indeterminate"
    else:
        existing["status"] = (
            "completed"
            if all(item.get("status") == "completed" for item in outcomes)
            else next(
                (
                    item.get("status", "failed")
                    for item in outcomes
                    if item.get("status") != "completed"
                ),
                "failed",
            )
        )
    append_state_step_records(
        ctx.path,
        [
            {
                "kind": "state_transition",
                "transition_id": transition_id,
                "status": existing["status"],
            }
        ],
    )
    compound = _build_carried_compound(existing, ctx.inputs.observation, outcomes)
    append_state_step_records(
        ctx.path,
        [{"kind": "state_observation", "transition_id": transition_id, "observation": compound}],
    )


def _recover_user_origin_transition(
    ctx: StepContext, records: list[dict[str, Any]], user_origin: dict[str, Any]
) -> dict[str, Any]:
    transition_id = user_origin["transition_id"]
    latest_status = next(
        (
            rec
            for rec in reversed(records)
            if rec.get("kind") == "state_transition" and rec.get("transition_id") == transition_id
        ),
        user_origin,
    )
    existing = {**user_origin, **latest_status}
    outcomes = [
        {k: v for k, v in rec.items() if k not in {"kind", "transition_id"}}
        for rec in records
        if rec.get("kind") == "state_tool_result" and rec.get("transition_id") == transition_id
    ]
    if existing.get("status") == "running":
        _finalize_running_user_origin(ctx, existing, outcomes)

    obs_record = next(
        (
            rec
            for rec in reversed(_state_step_records(ctx.path))
            if rec.get("kind") == "state_observation" and rec.get("transition_id") == transition_id
        ),
        None,
    )
    if obs_record is None:
        compound: Any = _build_carried_compound(existing, ctx.inputs.observation, outcomes)
        append_state_step_records(
            ctx.path,
            [
                {
                    "kind": "state_observation",
                    "transition_id": transition_id,
                    "observation": compound,
                }
            ],
        )
    else:
        compound = obs_record.get("observation")

    latest_snapshot = next(
        (
            rec.get("state")
            for rec in reversed(records)
            if rec.get("kind") == "state_snapshot" and rec.get("transition_id") == transition_id
        ),
        None,
    )
    returned_state = (
        latest_snapshot
        if latest_snapshot is not None
        else existing.get("state_after", ctx.inputs.state)
    )
    return {
        "phase": "consolidate_user",
        "transition_id": transition_id,
        "state": returned_state,
        "outcomes": outcomes,
        "observation": compound,
        "status": existing.get("status", "completed"),
    }


def _check_terminal_transition(
    ctx: StepContext, records: list[dict[str, Any]], transitions: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not (
        transitions
        and transitions[-1].get("outcome") == "complete"
        and transitions[-1].get("status") == "completed"
        and ctx.inputs.state == transitions[-1].get("state_after")
        and ctx.inputs.user_turn_digest is None
        and not ctx.batches.reopen_terminal
    ):
        return None
    term_res: dict[str, Any] = {
        "phase": "terminal",
        "transition_id": transitions[-1]["transition_id"],
        "state": ctx.inputs.state,
        "outcomes": [],
        "status": "completed",
    }
    if transitions[-1].get("report"):
        term_res["report"] = ctx.batch_hooks.expand_report_references(
            transitions[-1]["report"], records, Path(ctx.path)
        )
    return term_res


def _prepare_pending_transition(
    ctx: StepContext, records: list[dict[str, Any]]
) -> dict[str, Any] | None:
    pending = ctx.batch_hooks.latest_pending(records)
    if pending is not None and ctx.batch_hooks.is_stale_pending(
        pending,
        records,
        session_text=ctx.inputs.session_text,
        pending_tool_calls=ctx.batches.pending_tool_calls,
        infer_from=ctx.inputs.infer_from,
    ):
        append_state_step_records(
            ctx.path,
            [
                {
                    "kind": "state_transition",
                    "transition_id": pending["transition_id"],
                    "status": "cancelled",
                }
            ],
        )
        pending = None

    if pending is None and ctx.batches.pending_tool_calls and ctx.inputs.infer_from is None:
        transition_id = f"st_{uuid.uuid4().hex}"
        record: dict[str, Any] = {
            "kind": "state_transition",
            "transition_id": transition_id,
            "source": "operator",
            "status": "pending",
            "state_before": ctx.inputs.state,
            "state_after": ctx.inputs.state,
            "state_patch": {},
            "observation": ctx.inputs.observation,
            "tool_calls": ctx.batches.pending_tool_calls,
        }
        if ctx.batches.continue_on_error:
            record["continue_on_error"] = True
        if ctx.inputs.state_message_id is not None:
            record["message_id"] = ctx.inputs.state_message_id
        append_state_step_records(ctx.path, [record])
        pending = {
            "transition_id": transition_id,
            "status": "pending",
            "source": "operator",
            "tool_calls": ctx.batches.pending_tool_calls,
        }
        if ctx.batches.continue_on_error:
            pending["continue_on_error"] = True
    return pending


def _run_pending_call(
    ctx: StepContext, spec: _BatchCallSpec, current_state: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    tool_name = spec.call.get("tool_name") or spec.call.get("operation") or "unknown"
    emit_tool_start(operation=str(tool_name), index=spec.index + 1, total=spec.total)
    modified = False
    try:
        normalized_call = _normalize_calls([spec.call])[0]
        tool_name = normalized_call.get("tool_name", tool_name)
        _resolve_call_stdin(normalized_call, ctx.workspace_root)
        result = ctx.runners.execute_call(normalized_call)
        outcome: dict[str, Any] = {
            "index": spec.index,
            "tool_name": tool_name,
            "status": "completed",
            "result": result,
            "source": spec.source,
        }
        current_state, modified = capture_tool_outcome_artifacts(
            call=spec.call,
            normalized_call=normalized_call,
            result=result,
            state=current_state,
            outcome=outcome,
            workspace_root=ctx.workspace_root,
        )
    except Exception as exc:
        outcome = _record_call_exception(ctx, spec, tool_name, exc)
    if not is_tool_done_emitted():
        ok = outcome["status"] == "completed"
        status_raw = outcome.get("status")
        done_status = None if ok else (str(status_raw) if status_raw is not None else "error")
        emit_tool_done(
            operation=str(outcome.get("tool_name") or tool_name),
            ok=ok,
            status=done_status,
            index=spec.index + 1,
            total=spec.total,
        )
    outcome["operation_id"] = ctx.batch_hooks.state_batch_operation_id(spec.call)
    return outcome, current_state, modified


def _execute_pending_batch(ctx: StepContext, pending: dict[str, Any]) -> dict[str, Any]:
    transition_id = pending["transition_id"]
    if pending.get("status") == "running":
        append_state_step_records(
            ctx.path,
            [
                {
                    "kind": "state_transition",
                    "transition_id": transition_id,
                    "status": "indeterminate",
                }
            ],
        )
        return {
            "phase": "execute_batch",
            "transition_id": transition_id,
            "state": ctx.inputs.state,
            "outcomes": [],
            "status": "indeterminate",
        }
    append_state_step_records(
        ctx.path,
        [
            {
                "kind": "state_transition",
                "transition_id": transition_id,
                "status": "running",
                **(
                    {"message_id": ctx.inputs.state_message_id}
                    if ctx.inputs.state_message_id is not None
                    else {}
                ),
            }
        ],
    )
    calls = (
        ctx.batches.pending_tool_calls
        if ctx.batches.pending_tool_calls is not None
        else pending["tool_calls"]
    )
    cfg = _BatchLoopConfig(
        transition_id=transition_id,
        source=pending.get("source", "model"),
        batch_coe=bool(pending.get("continue_on_error", False) or ctx.batches.continue_on_error),
        run_one=_run_pending_call,
    )
    outcomes, current_state, state_modified = _run_call_loop(
        ctx, calls, copy.deepcopy(ctx.inputs.state), cfg
    )
    status = _batch_status(outcomes, len(calls))
    append_state_step_records(
        ctx.path, [{"kind": "state_transition", "transition_id": transition_id, "status": status}]
    )
    if state_modified:
        _append_state_update(ctx, transition_id, ctx.inputs.state, current_state)
    return {
        "phase": "execute_batch",
        "transition_id": transition_id,
        "state": current_state,
        "outcomes": outcomes,
        "status": status,
    }


def _apply_failed_user_payload(
    ctx: StepContext, spec: _BatchCallSpec, result: Any, outcome: dict[str, Any]
) -> bool:
    if not isinstance(result, list):
        return False
    failed_payload = next(
        (
            item["payload"]
            for item in result
            if isinstance(item, dict)
            and isinstance(item.get("payload"), dict)
            and item["payload"].get("ok") is False
        ),
        None,
    )
    if failed_payload is None:
        return False
    status = str(failed_payload.get("outcome", "failed"))
    outcome["status"] = status if status in {"failed", "cancelled", "indeterminate"} else "failed"
    outcome["error"] = str(failed_payload.get("summary", "tool call failed"))
    if failed_payload.get("tool_name"):
        outcome["tool_name"] = failed_payload["tool_name"]
    if failed_payload.get("traceback"):
        outcome["traceback"] = failed_payload["traceback"]
    ctx.batch_hooks.log_tool_failure(
        path=ctx.path,
        transition_id=spec.transition_id,
        index=spec.index,
        tool_name=outcome["tool_name"],
        call=spec.call,
        status=outcome["status"],
        error=outcome["error"],
        traceback=outcome.get("traceback"),
    )
    return True


def _run_user_call(
    ctx: StepContext, spec: _BatchCallSpec, accepted: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    tool_name = spec.call.get("tool_name") or spec.call.get("operation") or "unknown"
    modified = False
    try:
        if ctx.runners.execute_user_call is None:
            raise ValueError("user-intent tool execution is unavailable")
        _resolve_call_stdin(spec.call, ctx.workspace_root)
        result = ctx.runners.execute_user_call(spec.call)
        outcome: dict[str, Any] = {
            "index": spec.index,
            "tool_name": tool_name,
            "status": "completed",
            "result": result,
            "source": "user",
        }
        if not _apply_failed_user_payload(ctx, spec, result, outcome):
            accepted, modified = capture_tool_outcome_artifacts(
                call=spec.call,
                normalized_call=spec.call,
                result=result,
                state=accepted,
                outcome=outcome,
                workspace_root=ctx.workspace_root,
            )
    except Exception as exc:
        outcome = _record_call_exception(ctx, spec, tool_name, exc)
    return outcome, accepted, modified


def _consolidate_user_turn(ctx: StepContext, records: list[dict[str, Any]]) -> dict[str, Any]:
    calls = _normalize_calls(ctx.batches.user_tool_calls or [])
    snapshots = [rec for rec in records if rec.get("kind") == "state_snapshot"]
    before = (
        snapshots[-1].get("state", ctx.batch_hooks.initial_state())
        if snapshots
        else ctx.batch_hooks.initial_state()
    )
    patch = ctx.batch_hooks.state_delta(before, ctx.inputs.state)
    carried = ctx.batch_hooks.compound_observation(
        records, ctx.inputs.observation, session_text=ctx.inputs.session_text
    )
    transition_id = f"st_{uuid.uuid4().hex}"
    status = "running" if calls else "completed"
    append_state_step_records(
        ctx.path,
        [
            {
                "kind": "state_transition",
                "transition_id": transition_id,
                "source": "user",
                "user_turn_digest": ctx.inputs.user_turn_digest,
                "status": status,
                "state_before": before,
                "state_after": ctx.inputs.state,
                "state_patch": patch,
                "observation": carried,
                "tool_calls": calls,
            },
            {"kind": "state_diff", "transition_id": transition_id, "patch": patch},
            {"kind": "state_snapshot", "transition_id": transition_id, "state": ctx.inputs.state},
        ],
    )
    if calls:
        append_state_step_records(
            ctx.path,
            [
                {
                    "kind": "state_tool_request",
                    "transition_id": transition_id,
                    "source": "user",
                    "tool_calls": calls,
                }
            ],
        )
    cfg = _BatchLoopConfig(
        transition_id, "user", bool(ctx.batches.continue_on_error), _run_user_call
    )
    outcomes, accepted, state_modified = _run_call_loop(ctx, calls, ctx.inputs.state, cfg)
    if calls:
        status = _batch_status(outcomes, len(calls))
        append_state_step_records(
            ctx.path,
            [{"kind": "state_transition", "transition_id": transition_id, "status": status}],
        )
    if state_modified:
        _append_state_update(ctx, transition_id, before, accepted)
    compound: dict[str, Any] = {
        "kind": "toas.compound-observation/1",
        "operator_observation": ctx.batch_hooks.operator_observation(ctx.inputs.observation),
        "tool_outcomes": [*carried["tool_outcomes"], *outcomes],
    }
    user_inputs = ctx.batch_hooks.user_observation_inputs(ctx.inputs.observation)
    if user_inputs:
        compound["user_inputs"] = user_inputs
    append_state_step_records(
        ctx.path,
        [{"kind": "state_observation", "transition_id": transition_id, "observation": compound}],
    )
    return {
        "phase": "consolidate_user",
        "transition_id": transition_id,
        "state": accepted,
        "outcomes": outcomes,
        "observation": compound,
        "status": status,
    }


def run_state_step(ctx: StepContext) -> dict[str, Any]:
    """Dispatch one explicit state-step phase."""
    records = read_log(ctx.path)
    if ctx.inputs.user_turn_digest is not None:
        user_origin = next(
            (
                rec
                for rec in reversed(records)
                if rec.get("kind") == "state_transition"
                and rec.get("source") == "user"
                and rec.get("user_turn_digest") == ctx.inputs.user_turn_digest
            ),
            None,
        )
        if user_origin is not None:
            return _recover_user_origin_transition(ctx, records, user_origin)

    transitions = [rec for rec in records if rec.get("kind") == "state_transition"]
    terminal = _check_terminal_transition(ctx, records, transitions)
    if terminal is not None:
        return terminal

    pending = _prepare_pending_transition(ctx, records)
    if pending is not None:
        return _execute_pending_batch(ctx, pending)

    if ctx.inputs.user_turn_digest is not None:
        return _consolidate_user_turn(ctx, records)

    return run_inference_phase(ctx)
