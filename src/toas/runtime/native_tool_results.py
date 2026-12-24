"""Project one adopted execution per native call batch at the model boundary."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable

from ..transcript import parse_transcript
from .native_tool_ingress import normalize_native_tool_calls
from .rendering_edges import render_transcript_blocks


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
    adopted: list[dict],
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
                "output": message["content"].partition("\n\n")[2],
            }
            for call_id, message in zip(ids, adopted, strict=True)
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
                "content": message["content"].partition("\n\n")[2],
            }
            for call_id, message in zip(ids, adopted, strict=True)
        ],
    ]


def _recorded_requests(payload: list[dict] | dict) -> list[dict]:
    """Flatten the ordered request groups recorded for a multi-fence execution."""
    if isinstance(payload, list):
        return payload
    try:
        return [call for entry in payload["plans"] for call in entry["requests"]]
    except (KeyError, TypeError):
        return []


def _correlate_batch(
    *,
    response: dict,
    records: list[dict],
    adopted: list[dict],
    advertised_names: set[str],
    provider: str = "openai",
) -> list[dict]:
    calls = response["tool_calls"]
    ids = [call.get("id") for call in calls]
    if any(not isinstance(call_id, str) or not call_id.strip() for call_id in ids) or len(
        set(ids)
    ) != len(ids):
        return []
    try:
        plan = normalize_native_tool_calls(calls)
    except (KeyError, TypeError, ValueError):
        return []
    if not all(call["function"]["name"] in advertised_names for call in calls):
        return []
    requests = [record for record in records if record["kind"] == "tool_request"]
    results = [record for record in records if record["kind"] == "tool_result"]
    if len(requests) != 1 or len(results) != len(plan) or len(adopted) != len(plan):
        return []
    execution_id = requests[0].get("metadata", {}).get("execution_id")
    # The serialized form preserves scalar types that compare equal in Python.
    if not execution_id or json.dumps(plan, sort_keys=True) != json.dumps(
        _recorded_requests(requests[0]["payload"]), sort_keys=True
    ):
        return []
    for index, (record, message) in enumerate(zip(results, adopted, strict=True)):
        metadata = record.get("metadata", {})
        if (
            metadata.get("execution_id") != execution_id
            or metadata.get("operation_index") != index
            or record["payload"].get("tool_name") != plan[index]["tool_name"]
            or message["role"] != "user"
            or metadata.get("transcript_digest") != _block_digest(message["content"])
        ):
            return []
    return _render_correlated_batch(
        response=response,
        calls=calls,
        ids=ids,
        adopted=adopted,
        provider=provider,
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
    by_source: dict[str, list[dict]] = defaultdict(list)
    responses: dict[str, dict] = {}
    for event in events:
        if (
            event.get("kind") in {"tool_request", "tool_result"}
            and event["related_to"] in native_sources
        ):
            by_source[event["related_to"]].append(event)
        elif (
            event.get("kind") == "llm_call" and event["payload"].get("message_id") in native_sources
        ):
            responses[event["payload"]["message_id"]] = event["payload"]["response"]

    projected = []
    start = 0
    for index, message in enumerate(working):
        if response := responses.get(message.get("id", "")):
            end = index + 1 + len(response["tool_calls"])
            batch = _correlate_batch(
                response=response,
                records=by_source[message["id"]],
                adopted=working[index + 1 : end],
                advertised_names=advertised_names,
                provider=provider,
            )
            if batch:
                projected.extend(project_text(working[start:index]))
                projected.extend(batch)
                start = end
    projected.extend(project_text(working[start:]))
    return projected
