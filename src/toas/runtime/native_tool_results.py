"""Project native tool results from the working transcript at the model boundary."""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from ..transcript import parse_transcript
from .frontier_resolution import (
    RETRY_HEADING,
    STAGED_HEADING,
    extract_operator_commands,
    extract_staged_plan,
    render_promoted_staged_plan,
)
from .markdown_fence import scan_markdown_fences
from .native_tool_ingress import normalize_native_tool_calls
from .operator_command_parse import split_operator_command
from .rendering_edges import render_transcript_blocks
from .source_reference_operations import (
    assistant_candidates,
    select_source_operations,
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


def _same_plan(left: list[dict], right: list[dict]) -> bool:
    # JSON values distinguish booleans from numbers, unlike Python equality.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _run_slots(source: str, plan: list[dict], args: list[str]) -> range:
    candidates = assistant_candidates(source)
    if not _same_plan([call for candidate in candidates for call in candidate["value"]], plan):
        raise ValueError("assistant plan differs from the native batch")
    selector, _ = split_run_flags(args, command="run")
    selections = select_source_operations(source, candidates, selector)
    first = selections[0]
    start = sum(len(c["value"]) for c in candidates[: first.source_plan_start - 1])
    start += first.source_operation_start - 1
    return range(start, start + sum(len(selection.plan) for selection in selections))


def _retry_plan(content: str, remaining: list[dict]) -> str | None:
    # Consuming a recovery turn removes it from text projection. Keep any
    # extra authored prose, commands or unrelated fences on the text path.
    prose = content
    for fence in reversed(scan_markdown_fences(content)):
        if not any(
            token in {"exec", "staged", "write", "replace"} or token.startswith("block_id=")
            for token in fence.info_tokens
        ):
            raise ValueError("extra retry content")
        prose = prose[: fence.opening_offset] + prose[fence.closing_line_end :]
    lines = [line for line in prose.splitlines() if line.strip()]
    if any(
        line
        not in {
            RETRY_HEADING,
            STAGED_HEADING,
            "Remaining referenced assistant source (bounded):",
            "Remaining referenced assistant source (user shell authority):",
        }
        and not line.startswith("/run ")
        for line in lines
    ):
        raise ValueError("extra retry content")
    candidates = assistant_candidates(content)
    if len(candidates) != 1 or not _same_plan(candidates[0]["value"], remaining[:1]):
        raise ValueError("edited retry")
    staged = extract_staged_plan(content)
    if not staged:
        return None
    if not _same_plan(staged, remaining[1:]):
        raise ValueError("edited remainder")
    return render_promoted_staged_plan(content, staged).strip()


@dataclass
class _Batch:
    """Track the current transcript attempt in original provider-call coordinates."""

    source: str
    plan: list[dict]
    active: range
    outputs: dict[int, str] = field(default_factory=dict)
    next_slot: int = 0
    promotion: str | None = None
    grant: bool = False
    tag_offset: int | None = None

    def record(self, result: tuple[int | None, str]) -> bool:
        op_index, body = result
        # A retry or /run has its own step-local operation numbers. Its first
        # tag can follow a grant acknowledgement in the same frontier.
        if self.tag_offset is None:
            self.tag_offset = self.next_slot - (op_index or 0)
        slot = self.next_slot if op_index is None else op_index + self.tag_offset
        if slot not in self.active or body.startswith("[ERROR] /"):
            return False
        self.outputs[slot] = body
        self.next_slot = slot + 1
        return True

    def select(self, active: range) -> None:
        self.active = active
        self.next_slot = active.start
        self.tag_offset = None
        self.promotion = None

    def retry(self, content: str) -> None:
        start = self.next_slot - 1
        promotion = _retry_plan(content, self.plan[start : self.active.stop])
        commands = extract_operator_commands(content)
        if commands:
            selected = [
                slot for _, args in commands for slot in _run_slots(self.source, self.plan, args)
            ]
            if selected != list(range(start + 1, self.active.stop)):
                raise ValueError("changed retry selection")
        self.select(range(start, self.active.stop if commands else start + 1))
        self.promotion = promotion

    def follow(self, content: str) -> bool:
        if self.grant and content.startswith("Shell policy: "):
            self.grant = False
            return True
        if self.promotion and content == self.promotion:
            self.select(range(self.next_slot, len(self.plan)))
            return True
        if content.startswith(RETRY_HEADING) and self.next_slot > self.active.start:
            self.retry(content)
            return True
        return self.reference(content)

    def reference(self, content: str) -> bool:
        lines = [line for line in content.splitlines() if line.strip()]
        if lines and lines[0].startswith("/shell add "):
            self.grant = True
            lines = lines[1:]
            if not lines:
                return True
        if len(lines) != 1 or lines[0].split()[:1] != ["/run"]:
            return False
        try:
            args = split_operator_command(lines[0][1:])[1:]
            self.select(_run_slots(self.source, self.plan, args))
        except ValueError:
            return False
        return True


def _collect_batch_outputs(
    working: list[dict], *, start_idx: int, plan: list[dict]
) -> tuple[list[str], int] | None:
    batch = _Batch(working[start_idx - 1]["content"], plan, range(len(plan)), tag_offset=0)
    consumed_end = start_idx
    for idx in range(start_idx, len(working)):
        role = working[idx]["role"]
        content = working[idx]["content"].strip()
        parsed = _parse_result_turn(content) if role == "user" else None
        if parsed is not None:
            if not batch.record(parsed):
                break
            consumed_end = idx + 1
        elif role not in {"user", "control"} or not batch.follow(content):
            break
    if not batch.outputs:
        return None
    return [
        batch.outputs.get(pos, UNRUN_NATIVE_TOOL_RESULT) for pos in range(len(plan))
    ], consumed_end


def _project_batch(
    working: list[dict],
    *,
    index: int,
    response: dict,
    advertised_names: set[str],
    provider: str,
) -> tuple[list[dict], int] | None:
    calls = response["tool_calls"]
    validated = _validated_batch(calls=calls, advertised_names=advertised_names)
    if validated is None:
        return None
    ids, plan = validated
    try:
        collected = _collect_batch_outputs(working, start_idx=index + 1, plan=plan)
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
