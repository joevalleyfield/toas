"""Model inference, proposal validation, and commit phase for state-step execution."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..graph import append_state_step_records, write_llm_call_record
from .state_step_response import (
    StateResponseError,
    _format_response_preview,
    _parse_state_response_details,
)
from .tool_plan_normalization import normalize_tool_plan


@dataclass(frozen=True)
class StepInputs:
    events_path: str | Path
    state: dict[str, Any]
    observation: Any
    instructions: str | None
    protocol: dict[str, Any] | str | None
    session_text: str | None
    user_turn_digest: str | None
    state_message_id: str | None
    infer_from: str | None
    transcript_turns: list[dict[str, Any]] | None


@dataclass(frozen=True)
class StepBatches:
    user_tool_calls: list[dict[str, Any]] | None
    pending_tool_calls: list[dict[str, Any]] | None
    continue_on_error: bool
    reopen_terminal: bool
    message_id: str | None


@dataclass(frozen=True)
class StepRunners:
    generate: Callable[[dict], Any]
    execute_call: Callable[[dict], Any]
    execute_user_call: Callable[[dict], Any] | None
    resolve_infer_message_id: Callable[[dict[str, Any]], str | None] | None
    on_delta: Callable[[str], None] | None
    on_reasoning_delta: Callable[[str], None] | None
    on_prompt_progress: Callable[[object], None] | None


@dataclass(frozen=True)
class BatchHooks:
    expand_report_references: Callable[[str, list[dict[str, Any]], Path], str]
    latest_pending: Callable[[list[dict[str, Any]]], dict[str, Any] | None]
    is_stale_pending: Callable[..., bool]
    state_batch_operation_id: Callable[[dict[str, Any]], str]
    state_delta: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
    initial_state: Callable[[], dict[str, Any]]
    compound_observation: Callable[..., dict[str, Any]]
    operator_observation: Callable[[Any], Any]
    user_observation_inputs: Callable[[Any], list[dict[str, Any]]]
    log_tool_failure: Callable[..., None]


@dataclass(frozen=True)
class InferenceHooks:
    find_state_turn_index_by_label: Callable[[list[dict[str, Any]], str], int]
    build_multi_state_sequence_packet: Callable[..., dict[str, Any]]
    build_state_step_packet: Callable[..., dict[str, Any]]
    merge_patch: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class StepContext:
    path: str
    workspace_root: Path
    inputs: StepInputs
    batches: StepBatches
    runners: StepRunners
    batch_hooks: BatchHooks
    infer_hooks: InferenceHooks


@dataclass(frozen=True)
class _ValidatedProposal:
    patch: dict[str, Any]
    calls: list[dict[str, Any]]
    outcome: str
    report: str | None
    continue_on_error: bool
    leading_prose: str


@dataclass(frozen=True)
class _InvalidResponseBundle:
    path: str
    transition_id: str
    state: dict[str, Any]
    observation: Any
    packet: dict[str, Any]
    answer: Any
    message_id: str | None


def _record_invalid_response(bundle: _InvalidResponseBundle, error: str) -> StateResponseError:
    """Keep enough request and response evidence to diagnose rejected generations."""
    record: dict[str, Any] = {
        "kind": "state_transition",
        "transition_id": bundle.transition_id,
        "status": "failed",
        "failure_phase": "response_validation",
        "error": error,
        "state_before": bundle.state,
        "observation": bundle.observation,
        "request_packet": bundle.packet,
    }
    if bundle.message_id is not None:
        record["message_id"] = bundle.message_id
    content = bundle.answer.get("content") if isinstance(bundle.answer, dict) else bundle.answer
    response_content = content if isinstance(content, str) else None
    if response_content is not None:
        record["response_content"] = response_content
    if isinstance(bundle.answer, dict):
        model_call = bundle.answer.get("_llm_call")
        if isinstance(model_call, dict):
            record["model_call"] = model_call
    append_state_step_records(bundle.path, [record])
    return StateResponseError(error, response_content)


def _build_inference_packet(ctx: StepContext) -> tuple[dict[str, Any], Any]:
    inp = ctx.inputs
    hooks = ctx.infer_hooks
    if inp.infer_from is not None and inp.transcript_turns:
        start_idx = hooks.find_state_turn_index_by_label(inp.transcript_turns, inp.infer_from)
        packet = hooks.build_multi_state_sequence_packet(
            events_path=inp.events_path,
            state=inp.state,
            turns=inp.transcript_turns,
            start_index=start_idx,
            instructions=inp.instructions,
            protocol=inp.protocol,
            session_text=inp.session_text,
        )
        return packet, {"kind": "multi_state_sequence", "start_index": start_idx}
    packet = hooks.build_state_step_packet(
        events_path=inp.events_path,
        state=inp.state,
        observation=inp.observation,
        instructions=inp.instructions,
        protocol=inp.protocol,
        session_text=inp.session_text,
        state_message_id=inp.state_message_id,
    )
    return packet, packet["observation"]


def _invoke_generator(runners: StepRunners, packet: dict[str, Any]) -> Any:
    gen_kwargs: dict[str, Any] = {}
    if runners.on_delta is not None:
        gen_kwargs["on_delta"] = runners.on_delta
    if runners.on_reasoning_delta is not None:
        gen_kwargs["on_reasoning_delta"] = runners.on_reasoning_delta
    if runners.on_prompt_progress is not None:
        gen_kwargs["on_prompt_progress"] = runners.on_prompt_progress
    if not gen_kwargs:
        return runners.generate(packet)
    try:
        return runners.generate(packet, **gen_kwargs)
    except TypeError:
        return runners.generate(packet)


def _record_llm_call(path: str, transition_id: str, packet: dict[str, Any], answer: Any) -> None:
    if not (isinstance(answer, dict) and isinstance(answer.get("_llm_call"), dict)):
        return
    call_kwargs = dict(answer["_llm_call"])
    call_kwargs.setdefault(
        "request_messages",
        packet.get("request_messages", [{"role": "user", "content": json.dumps(packet)}]),
    )
    call_kwargs.setdefault("requested_model", "model")
    res_content = answer.get("content")
    if isinstance(res_content, str) and "response_content" not in call_kwargs:
        call_kwargs["response_content"] = res_content
    write_llm_call_record(path, transition_id=transition_id, **call_kwargs)


def _validate_proposal_fields(
    response: dict[str, Any],
    trailing_text: str,
    bundle: _InvalidResponseBundle,
) -> tuple[dict[str, Any], list[dict[str, Any]], str, str | None, bool]:
    continue_val = response.get("continue_on_error")
    if continue_val is not None and not isinstance(continue_val, bool):
        raise _record_invalid_response(
            bundle, "state-step response continue_on_error must be a boolean if provided"
        )
    raw_patch = response.get("state_patch")
    raw_calls = response.get("tool_calls")
    report = response.get("report")
    if report is not None and not isinstance(report, str):
        raise _record_invalid_response(
            bundle, "state-step response report must be a string if provided"
        )
    if (
        not isinstance(raw_patch, dict)
        or not isinstance(raw_calls, list)
        or not all(isinstance(c, dict) for c in raw_calls)
    ):
        keys = sorted(str(k) for k in response.keys())
        suffix = f"; trailing={trailing_text[:120]!r}" if trailing_text else ""
        error = f"state-step response requires an object state_patch and an array of tool_calls (parsed keys={keys}{suffix})"
        raise _record_invalid_response(bundle, error)
    outcome = response.get("outcome", "continue")
    if outcome not in {"continue", "complete"}:
        raise _record_invalid_response(
            bundle, "state-step outcome must be 'continue' or 'complete'"
        )
    if outcome == "complete" and raw_calls:
        raise _record_invalid_response(
            bundle, "terminal state-step response cannot request tool calls"
        )
    return raw_patch, raw_calls, outcome, report, bool(continue_val)


def _parse_and_validate_answer(bundle: _InvalidResponseBundle) -> _ValidatedProposal:
    content = bundle.answer.get("content") if isinstance(bundle.answer, dict) else bundle.answer
    if not isinstance(content, str):
        raise _record_invalid_response(bundle, "state-step model response must contain JSON text")
    try:
        response, leading_prose, trailing_text = _parse_state_response_details(content)
    except (json.JSONDecodeError, ValueError) as exc:
        preview = _format_response_preview(content)
        error = f"invalid state-step JSON response: {exc}; response preview={preview!r}"
        raise _record_invalid_response(bundle, error) from exc
    if not isinstance(response, dict):
        raise _record_invalid_response(bundle, "state-step response must be a JSON object")
    patch, raw_calls, outcome, report, continue_on_error = _validate_proposal_fields(
        response, trailing_text, bundle
    )
    normalized, norm_error = normalize_tool_plan(raw_calls)
    if normalized is None:
        raise _record_invalid_response(bundle, norm_error or "invalid state-step tool call")
    return _ValidatedProposal(
        patch=patch,
        calls=normalized,
        outcome=outcome,
        report=report,
        continue_on_error=continue_on_error,
        leading_prose=leading_prose,
    )


def _commit_inference_records(
    ctx: StepContext,
    *,
    transition_id: str,
    proposal: _ValidatedProposal,
    accepted: dict[str, Any],
    compound_observation: Any,
    answer: Any,
) -> dict[str, Any]:
    status = "pending" if proposal.calls else "completed"
    effective_message_id = ctx.batches.message_id
    if effective_message_id is None and ctx.runners.resolve_infer_message_id is not None:
        effective_message_id = ctx.runners.resolve_infer_message_id(
            {
                "state": accepted,
                "tool_calls": proposal.calls,
                "outcome": proposal.outcome,
                "report": proposal.report,
                "continue_on_error": True if proposal.continue_on_error else None,
                "prose": proposal.leading_prose,
            }
        )
    transition: dict[str, Any] = {
        "kind": "state_transition",
        "transition_id": transition_id,
        "source": "model",
        "status": status,
        "state_before": ctx.inputs.state,
        "state_after": accepted,
        "state_patch": proposal.patch,
        "observation": compound_observation,
        "tool_calls": proposal.calls,
        "outcome": proposal.outcome,
    }
    if proposal.continue_on_error:
        transition["continue_on_error"] = True
    if proposal.report is not None:
        transition["report"] = proposal.report
    if effective_message_id is not None:
        transition["message_id"] = effective_message_id
    if isinstance(answer, dict) and isinstance(answer.get("_llm_call"), dict):
        transition["model_call"] = answer["_llm_call"]
    append_state_step_records(ctx.path, [transition])
    append_state_step_records(
        ctx.path, [{"kind": "state_diff", "transition_id": transition_id, "patch": proposal.patch}]
    )
    snapshot: dict[str, Any] = {
        "kind": "state_snapshot",
        "transition_id": transition_id,
        "state": accepted,
    }
    if effective_message_id is not None:
        snapshot["message_id"] = effective_message_id
    append_state_step_records(ctx.path, [snapshot])
    append_state_step_records(
        ctx.path,
        [
            {
                "kind": "state_observation",
                "transition_id": transition_id,
                "observation": compound_observation,
            }
        ],
    )
    if proposal.calls:
        append_state_step_records(
            ctx.path,
            [
                {
                    "kind": "state_tool_request",
                    "transition_id": transition_id,
                    "source": "model",
                    "tool_calls": proposal.calls,
                }
            ],
        )
    result: dict[str, Any] = {
        "phase": "infer",
        "transition_id": transition_id,
        "state": accepted,
        "tool_calls": proposal.calls,
        "status": status,
        "outcome": proposal.outcome,
        "report": proposal.report,
    }
    if proposal.continue_on_error:
        result["continue_on_error"] = True
    if proposal.leading_prose:
        result["prose"] = proposal.leading_prose
    return result


def run_inference_phase(ctx: StepContext) -> dict[str, Any]:
    """Build packet, invoke model, validate proposal, and commit transition."""
    transition_id = f"st_{uuid.uuid4().hex}"
    packet, compound_observation = _build_inference_packet(ctx)
    answer = _invoke_generator(ctx.runners, packet)
    _record_llm_call(ctx.path, transition_id, packet, answer)
    bundle = _InvalidResponseBundle(
        path=ctx.path,
        transition_id=transition_id,
        state=ctx.inputs.state,
        observation=compound_observation,
        packet=packet,
        answer=answer,
        message_id=ctx.inputs.state_message_id,
    )
    proposal = _parse_and_validate_answer(bundle)
    accepted = ctx.infer_hooks.merge_patch(ctx.inputs.state, proposal.patch)
    return _commit_inference_records(
        ctx,
        transition_id=transition_id,
        proposal=proposal,
        accepted=accepted,
        compound_observation=compound_observation,
        answer=answer,
    )
