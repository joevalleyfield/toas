"""Project native tool results from the working transcript at the model boundary."""

import hashlib
import re
from collections.abc import Callable

from ..transcript import parse_transcript
from .native_tool_ingress import normalize_native_tool_calls
from .rendering_edges import render_transcript_blocks

UNRUN_NATIVE_TOOL_RESULT = "Not executed (stopped at earlier failure)."

_RESULT_HEADING_RE = re.compile(r"^#{2,3} RESULT(?:\s+(.*))?$")
_RESULT_OP_RE = re.compile(r"\.o(\d+)\b")
_RUN_LINE_RE = re.compile(r"^(?:Editing\s+)?/run(?:\s+(.*))?$", re.MULTILINE)
_SCAFFOLDING_PREFIXES = (
    "/run",
    "/shell",
    "/stage",
    "Shell policy: ",
    "Editing /run",
    "Retry failed operation",
)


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


def _validated_call_ids(*, calls: list[dict], advertised_names: set[str]) -> list[str] | None:
    ids = [call.get("id") for call in calls]
    if any(not isinstance(call_id, str) or not call_id.strip() for call_id in ids) or len(
        set(ids)
    ) != len(ids):
        return None
    try:
        normalize_native_tool_calls(calls)
    except (KeyError, TypeError, ValueError):
        return None
    if not all(call["function"]["name"] in advertised_names for call in calls):
        return None
    return [str(call_id) for call_id in ids]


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


def _scaffolding_next_slot(
    *,
    role: str,
    content: str,
    next_slot: int,
    last_failed: bool,
    call_count: int,
) -> int | None:
    stripped = content.lstrip()
    is_direct_retry = last_failed and stripped.startswith(("$ ", "```"))
    if role != "control" and not stripped.startswith(_SCAFFOLDING_PREFIXES) and not is_direct_retry:
        return None
    run_match = _RUN_LINE_RE.search(stripped)
    if run_match is not None:
        op_match = _RESULT_OP_RE.search(run_match.group(1) or "")
        if op_match is not None:
            op_index = int(op_match.group(1)) - 1
            if 0 <= op_index < call_count:
                return op_index
        return 0
    if last_failed and next_slot > 0:
        return next_slot - 1
    return next_slot


def _collect_batch_outputs(
    working: list[dict],
    *,
    start_idx: int,
    call_count: int,
) -> tuple[list[str], int] | None:
    slots: dict[int, str] = {}
    next_slot = 0
    consumed_end = start_idx
    idx = start_idx
    while idx < len(working):
        role = str(working[idx].get("role") or "")
        content = str(working[idx].get("content") or "")
        parsed = _parse_result_turn(content) if role == "user" else None
        if parsed is not None:
            op_index, body = parsed
            slot = next_slot if op_index is None else op_index
            if not (0 <= slot < call_count):
                break
            slots[slot] = body
            next_slot = slot + 1
            consumed_end = idx + 1
            idx += 1
            continue
        last_failed = next_slot > 0 and slots.get(next_slot - 1, "").lstrip().startswith("[ERROR]")
        updated = _scaffolding_next_slot(
            role=role,
            content=content,
            next_slot=next_slot,
            last_failed=last_failed,
            call_count=call_count,
        )
        if updated is None:
            break
        next_slot = updated
        idx += 1
    if not slots:
        return None
    return [slots.get(pos, UNRUN_NATIVE_TOOL_RESULT) for pos in range(call_count)], consumed_end


def _project_batch(
    working: list[dict],
    *,
    index: int,
    response: dict,
    advertised_names: set[str],
    provider: str,
) -> tuple[list[dict], int] | None:
    calls = response["tool_calls"]
    ids = _validated_call_ids(calls=calls, advertised_names=advertised_names)
    if ids is None:
        return None
    collected = _collect_batch_outputs(working, start_idx=index + 1, call_count=len(ids))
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
