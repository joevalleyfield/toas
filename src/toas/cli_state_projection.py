"""Transcript rendering and projection emission for CLI state-step outcomes."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .graph import write_llm_call_record
from .operator_api import StepOutcome
from .runtime.rendering_edges import render_transcript_blocks
from .runtime.result_nodes import make_result_node
from .runtime.state_step import (
    StateResponseError,
    render_state_turn,
    state_batch_result_nodes,
)
from .runtime.step_options import StreamCallbacks
from .tools_cluster.rendering import render_fenced_output
from .transcript import parse_transcript


def render_inferred_state(parsed_turn: dict, infer_payload: dict[str, Any]) -> str:
    prior_state_number = parsed_turn.get("state_number", 1)
    prior_handle = parsed_turn.get("handle") or str(prior_state_number)
    ref_handle = (
        prior_handle
        if prior_handle
        and not prior_handle.isdigit()
        and not prior_handle.upper().startswith("STATE/")
        else f"STATE/{prior_state_number}"
    )
    return render_state_turn(
        infer_payload["state"],
        observation=None,
        format=parsed_turn.get("format", "markdown"),
        protocol={"ref": ref_handle},
        pending_tools=infer_payload.get("tool_calls") or None,
        continue_on_error=infer_payload.get("continue_on_error"),
        state_number=prior_state_number + 1,
        outcome=infer_payload.get("outcome")
        if infer_payload.get("outcome") == "complete"
        else None,
        report=infer_payload.get("report"),
    )


def emit_projection_chunk(
    transcript: str,
    body: str,
    on_projection_delta: Callable[[str], None] | None,
    *,
    trailing_newline: bool = True,
) -> tuple[str, str]:
    prefix = ""
    if transcript and not transcript.endswith(("\n", "\r")):
        prefix += "\n"
    if transcript and not (transcript + prefix).endswith("\n\n"):
        prefix += "\n"
    suffix = "\n" if trailing_newline else ""
    output_chunk = prefix + body + suffix
    if on_projection_delta is not None:
        on_projection_delta(output_chunk)
    else:
        print(output_chunk, end="")
        sys.stdout.flush()
    return output_chunk, transcript + output_chunk


def emit_state_error(transcript: str, exc: ValueError, callbacks: StreamCallbacks) -> None:
    diagnostic = f"[ERROR] {exc}"
    if isinstance(exc, StateResponseError) and exc.response_content:
        rejected = render_fenced_output(
            content=exc.response_content,
            kind="rejected_response",
            source="model.state",
        )
        diagnostic += f"\n\nRejected model response\n\n{rejected}"
        if callbacks.on_projection_nodes is not None:
            callbacks.on_projection_nodes(
                [
                    {
                        "role": "user",
                        "content": f"### RESULT\n\n{diagnostic}",
                        "projection_replaces_answer": True,
                    }
                ]
            )
    emit_projection_chunk(
        transcript, f"## TOAS:USER\n\n### RESULT\n\n{diagnostic}", callbacks.on_projection_delta
    )


def emit_inferred_state(
    transcript: str,
    parsed_turn: dict,
    result: dict[str, Any],
    callbacks: StreamCallbacks,
) -> StepOutcome:
    rendered = render_inferred_state(parsed_turn, result)
    if prose := result.get("prose"):
        rendered = f"## TOAS:ASSISTANT\n\n{prose}\n\n{rendered}"
    if callbacks.on_projection_nodes is not None:
        projected_turns = parse_transcript(rendered)
        projected_turns[-1]["projection_replaces_answer"] = True
        callbacks.on_projection_nodes(projected_turns)
    output_chunk, updated_transcript = emit_projection_chunk(
        transcript,
        rendered,
        callbacks.on_projection_delta,
        trailing_newline=False,
    )
    has_executable = bool(result.get("tool_calls"))
    quiescent = not has_executable and (
        result.get("outcome") == "complete" or result.get("status") == "completed"
    )
    return StepOutcome(
        completed=True,
        quiescent=quiescent,
        has_executable_content=has_executable,
        stop_reason="quiescent" if quiescent else None,
        turns_executed=1,
        rendered_text=output_chunk,
        transcript=updated_transcript,
    )


def emit_batch_or_terminal(
    transcript: str,
    result: dict[str, Any],
    approval_grants: Any,
    callbacks: StreamCallbacks,
) -> StepOutcome:
    approval_receipt = ""
    if approval_grants:
        receipt = make_result_node(
            f"[OK] Added session shell grants: {json.dumps(approval_grants)}",
            origin_role="control",
            origin_kind="slash_command",
            transcript_inert=False,
        )
        approval_receipt = render_transcript_blocks([receipt]).rstrip()
        if callbacks.on_projection_nodes is not None:
            callbacks.on_projection_nodes([receipt])

    if result.get("phase") == "terminal":
        msg = f"[{result.get('status', 'completed').upper()}] state goal completed"
        if report_text := result.get("report"):
            msg += f"\n\n{report_text}"
        rendered_results = "## TOAS:USER\n\n### RESULT\n\n" + msg
    else:
        outcomes = result["outcomes"]
        result_nodes = (
            state_batch_result_nodes(result["transition_id"], outcomes) if outcomes else []
        )
        if result_nodes:
            rendered_results = render_transcript_blocks(result_nodes).strip()
            if callbacks.on_projection_nodes is not None:
                callbacks.on_projection_nodes(result_nodes)
        else:
            outcome_line = (
                f"[{result.get('status', 'completed').upper()}] batch execution completed"
            )
            rendered_results = "## TOAS:USER\n\n### RESULT\n\n" + outcome_line

    if approval_receipt:
        rendered_results = approval_receipt + "\n\n" + rendered_results
    output_chunk, updated_transcript = emit_projection_chunk(
        transcript,
        rendered_results,
        callbacks.on_projection_delta,
    )
    is_terminal = result.get("phase") == "terminal" or result.get("status") == "completed"
    return StepOutcome(
        completed=True,
        quiescent=is_terminal,
        has_executable_content=False,
        stop_reason="quiescent" if is_terminal else None,
        turns_executed=1,
        rendered_text=output_chunk,
        transcript=updated_transcript,
    )


def emit_preview_response(
    events_path: Path,
    request: dict[str, Any],
    callbacks: StreamCallbacks,
    generate_fn: Callable[..., dict],
) -> StepOutcome:
    packet = json.loads(request["request_messages"][0]["content"])
    answer = generate_fn(
        packet,
        on_delta=callbacks.on_llm_answer_delta,
        on_reasoning_delta=callbacks.on_llm_reasoning_delta,
        on_prompt_progress=callbacks.on_llm_prompt_progress,
    )
    if isinstance(model_call := answer.get("_llm_call"), dict):
        write_llm_call_record(str(events_path), **model_call)
    content = answer.get("content")
    if isinstance(content, str):
        print(content, end="")
        sys.stdout.flush()
    return StepOutcome(
        completed=True,
        quiescent=True,
        turns_executed=1,
        rendered_text=content if isinstance(content, str) else None,
    )
