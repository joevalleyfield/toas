"""Project native tool results from the working transcript at the model boundary."""

import hashlib
import re
from collections.abc import Callable

from ..config import SessionPolicy
from ..transcript import parse_transcript
from .native_tool_ingress import normalize_native_tool_calls
from .operator_command_parse import split_operator_command
from .rendering_edges import render_transcript_blocks
from .source_selection import (
    assistant_candidates,
    materialized_reference,
    resolve_reference,
    same_plan,
    split_run_flags,
)

UNRUN_NATIVE_TOOL_RESULT = "Not executed (stopped at earlier failure)."

_RESULT_HEADING_RE = re.compile(r"^#{2,3} RESULT(?:\s+(.*))?$")
_RESULT_OP_RE = re.compile(r"\.o(\d+)\b")


def _block_digest(content: str) -> str:
    return hashlib.sha256(content.strip().encode("utf-8")).hexdigest()


def rendered_result_digest(node: dict) -> str | None:
    output = render_transcript_blocks([node])
    try:
        (rendered,) = parse_transcript(output)
    except ValueError:
        # Unparseable result text cannot be adopted verbatim. Still journal the attempt.
        return None
    return _block_digest(rendered["content"])


def _render_correlated_batch(
    *,
    response: dict,
    calls: list[dict],
    ids: list[str],
    outputs: list[str],
    provider: str,
) -> list[dict]:
    if provider == "openai-responses":
        items: list[dict] = [
            dict(item)
            for item in (response.get("reasoning_items") or ())
            if isinstance(item, dict) and item.get("type") == "reasoning"
        ]
        if isinstance(content := response.get("content"), str) and content:
            items.append({"role": "assistant", "content": content})
        for call in calls:
            fc_item: dict[str, object] = {
                "type": "function_call",
                "call_id": call["id"],
                "name": call["function"]["name"],
                "arguments": call["function"]["arguments"],
            }
            if isinstance(item_id := call.get("item_id"), str) and item_id:
                fc_item["id"] = item_id
            items.append(fc_item)
        items.extend(
            {
                "type": "function_call_output",
                "call_id": call_id,
                "output": output,
            }
            for call_id, output in zip(ids, outputs, strict=True)
        )
        return items
    stripped_keys = {"item_id"} if provider == "gemini-rest" else {"thought_signature", "item_id"}
    return [
        {
            "role": "assistant",
            "content": response["content"] or None,
            "tool_calls": [
                {k: v for k, v in call.items() if k not in stripped_keys} for call in calls
            ],
        },
        *[
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": output,
            }
            for call_id, output in zip(ids, outputs, strict=True)
        ],
    ]


def _validated_batch(
    *, calls: list[dict], advertised_names: set[str]
) -> tuple[list[str], list[dict]] | None:
    ids = [call.get("id") for call in calls]
    if any(not isinstance(call_id, str) or not call_id.strip() for call_id in ids) or len(
        set(ids)
    ) != len(ids):
        return None
    try:
        plan = normalize_native_tool_calls(calls)
    except (KeyError, TypeError, ValueError):
        return None
    if not all(call["function"]["name"] in advertised_names for call in calls):
        return None
    return [str(call_id) for call_id in ids], plan


def _parse_result_turn(content: str) -> tuple[int | None, str] | None:
    stripped = content.lstrip("\n")
    first_line, _, rest = stripped.partition("\n")
    match = _RESULT_HEADING_RE.match(first_line.strip())
    if match is None:
        return None
    suffix = match.group(1) or ""
    op_match = _RESULT_OP_RE.search(suffix)
    op_index = int(op_match.group(1)) - 1 if op_match is not None else None
    _, has_blank, after_blank = stripped.partition("\n\n")
    return op_index, (after_blank if has_blank else rest)


def _run_slots(
    prefix: list[dict],
    plan: list[dict],
    args: list[str],
    session: SessionPolicy,
    *,
    source_index: int,
) -> range:
    selector, _ = split_run_flags(args, command="run")
    selections, reference = resolve_reference(prefix, selector, session=session)
    if reference["message_index"] != source_index:
        raise ValueError("run targets a different turn")
    candidates = assistant_candidates(prefix[source_index]["content"])
    if not same_plan([call for candidate in candidates for call in candidate["value"]], plan):
        raise ValueError("assistant plan differs from the native batch")
    first = selections[0]
    start = sum(len(c["value"]) for c in candidates[: first.source_plan_start - 1])
    start += first.source_operation_start - 1
    return range(start, start + sum(len(selection.plan) for selection in selections))


def _initial_run(
    working: list[dict], start_idx: int, plan: list[dict], session: SessionPolicy
) -> tuple[range, int]:
    """Resolve a source reference that starts the attempt, before any results."""
    index = start_idx
    grant = False
    while index < len(working) and working[index]["role"] in {"user", "control"}:
        lines = [line for line in working[index]["content"].splitlines() if line.strip()]
        if grant and lines and lines[0].startswith("Shell policy: "):
            grant = False
            index += 1
            continue
        if lines and lines[0].startswith("/shell add "):
            grant = True
            lines = lines[1:]
            if not lines:
                index += 1
                continue
        materialized = materialized_reference(working[index]["content"])
        if materialized:
            lines = [materialized[0]]
        if len(lines) != 1 or lines[0].split()[:1] != ["/run"]:
            break
        args = split_operator_command(lines[0][1:])[1:]
        slots = _run_slots(working[:index], plan, args, session, source_index=start_idx - 1)
        if materialized:
            edited = [
                call
                for candidate in assistant_candidates(working[index]["content"])
                for call in candidate["value"]
            ]
            if not same_plan(edited, plan[slots.start : slots.stop]):
                raise ValueError("edited run differs from native batch")
        return slots, index + 1
    return range(len(plan)), start_idx


def _collect_batch_outputs(
    working: list[dict], *, start_idx: int, plan: list[dict], session: SessionPolicy
) -> tuple[list[str], int] | None:
    # The provider envelope retains the original calls. Only their first
    # attempt belongs under those IDs. Leave later actions and results in
    # transcript order for ordinary projection, even for identical retries.
    active, first_result = _initial_run(working, start_idx, plan, session)
    outputs: dict[int, str] = {}
    next_slot = active.start
    tag_offset: int | None = 0 if first_result == start_idx else None
    consumed_end = first_result
    for idx in range(first_result, len(working)):
        if working[idx]["role"] != "user":
            break
        parsed = _parse_result_turn(working[idx]["content"])
        if parsed is None:
            break
        op_index, body = parsed
        if tag_offset is None:
            # A selected run numbers its own operations after any grant.
            tag_offset = next_slot - (op_index or 0)
        slot = next_slot if op_index is None else op_index + tag_offset
        if slot not in active or slot in outputs or body.startswith("[ERROR] /"):
            break
        outputs[slot] = body
        next_slot = slot + 1
        consumed_end = idx + 1
    if not outputs:
        return None
    return [outputs.get(pos, UNRUN_NATIVE_TOOL_RESULT) for pos in range(len(plan))], consumed_end


def _project_batch(
    working: list[dict],
    *,
    index: int,
    response: dict,
    advertised_names: set[str],
    provider: str,
    session: SessionPolicy,
) -> tuple[list[dict], int] | None:
    calls = response["tool_calls"]
    validated = _validated_batch(calls=calls, advertised_names=advertised_names)
    if validated is None:
        return None
    ids, plan = validated
    try:
        collected = _collect_batch_outputs(working, start_idx=index + 1, plan=plan, session=session)
    except ValueError:
        return None
    if collected is None:
        return None
    outputs, end = collected
    return (
        _render_correlated_batch(
            response=response,
            calls=calls,
            ids=ids,
            outputs=outputs,
            provider=provider,
        ),
        end,
    )


def project_native_tool_results(
    working: list[dict],
    *,
    events: list[dict],
    advertised_names: set[str],
    project_text: Callable[[list[dict]], list[dict]],
    provider: str = "openai",
    session: SessionPolicy | None = None,
) -> list[dict]:
    native_sources = {
        message["id"]
        for message in working
        if message.get("metadata", {}).get("native_tool_round_trip") and "id" in message
    }
    if not native_sources:
        return project_text(working)
    responses = {
        event["payload"]["message_id"]: event["payload"]["response"]
        for event in events
        if event.get("kind") == "llm_call" and event["payload"].get("message_id") in native_sources
    }

    projected = []
    start = 0
    index = 0
    while index < len(working):
        response = responses.get(working[index].get("id", ""))
        matched = (
            _project_batch(
                working,
                index=index,
                response=response,
                advertised_names=advertised_names,
                provider=provider,
                session=session or SessionPolicy(),
            )
            if response is not None
            else None
        )
        if matched is not None:
            batch, end = matched
            projected.extend(project_text(working[start:index]))
            projected.extend(batch)
            start = end
            index = end
            continue
        index += 1
    projected.extend(project_text(working[start:]))
    return projected
