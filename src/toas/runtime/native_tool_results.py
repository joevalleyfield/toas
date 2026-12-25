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


def _validated_batch_plan(
    *,
    calls: list[dict],
    adopted: list[dict],
    advertised_names: set[str],
) -> tuple[list[str], list[dict], list[str]] | None:
    ids = [call.get("id") for call in calls]
    if any(not isinstance(call_id, str) or not call_id.strip() for call_id in ids) or len(
        set(ids)
    ) != len(ids):
        return None
    try:
        plan = normalize_native_tool_calls(calls)
    except (KeyError, TypeError, ValueError):
        return None
    if (
        len(adopted) != len(plan)
        or any(message["role"] != "user" for message in adopted)
        or not all(call["function"]["name"] in advertised_names for call in calls)
    ):
        return None
    return (
        [str(call_id) for call_id in ids],
        plan,
        [_block_digest(message["content"]) for message in adopted],
    )


def _execution_matches(
    *,
    exec_requests: list[dict],
    exec_results: list[dict],
    plan: list[dict],
    plan_json: str,
    adopted_digests: list[str],
) -> bool:
    if len(exec_requests) != 1 or len(exec_results) != len(plan):
        return False
    if json.dumps(_recorded_requests(exec_requests[0]["payload"]), sort_keys=True) != plan_json:
        return False
    for index, (record, expected_req, expected_digest) in enumerate(
        zip(exec_results, plan, adopted_digests, strict=True)
    ):
        metadata = record.get("metadata") or {}
        if (
            metadata.get("operation_index") != index
            or (record.get("payload") or {}).get("tool_name") != expected_req["tool_name"]
            or metadata.get("transcript_digest") != expected_digest
        ):
            return False
    return True


def _select_matching_execution(
    *,
    records: list[dict],
    plan: list[dict],
    adopted_digests: list[str],
) -> str | None:
    requests_by_exec: dict[str, list[dict]] = defaultdict(list)
    results_by_exec: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        execution_id = (record.get("metadata") or {}).get("execution_id")
        if not isinstance(execution_id, str) or not execution_id:
            continue
        target = requests_by_exec if record["kind"] == "tool_request" else results_by_exec
        target[execution_id].append(record)
    plan_json = json.dumps(plan, sort_keys=True)
    matches = [
        execution_id
        for execution_id, exec_requests in requests_by_exec.items()
        if _execution_matches(
            exec_requests=exec_requests,
            exec_results=results_by_exec.get(execution_id, []),
            plan=plan,
            plan_json=plan_json,
            adopted_digests=adopted_digests,
        )
    ]
    return matches[0] if len(matches) == 1 else None


def _correlate_batch(
    *,
    response: dict,
    records: list[dict],
    adopted: list[dict],
    advertised_names: set[str],
    provider: str = "openai",
) -> list[dict]:
    calls = response["tool_calls"]
    validated = _validated_batch_plan(
        calls=calls, adopted=adopted, advertised_names=advertised_names
    )
    if validated is None:
        return []
    ids, plan, adopted_digests = validated
    if (
        _select_matching_execution(
            records=records,
            plan=plan,
            adopted_digests=adopted_digests,
        )
        is None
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
