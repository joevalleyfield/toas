"""Resolve a compacted handoff from a transcript or an exact historical ID."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..graph import active_compaction_projection, message_lineage
from ..prompts import load_prompt_ref
from ..transcript import parse_transcript
from .lineage_alignment import aligned_prefix
from .session_file_edges import SavedTranscript
from .session_step_edges import extract_operator_command_tail
from .step_context_runtime import MatchedPredecessor, match_predecessor_for_handoff


def _command_is(
    node: dict, name: str, *, allowed_args: tuple[tuple[str, ...], ...] = ((),)
) -> bool:
    if node.get("role") != "user":
        return False
    command = extract_operator_command_tail(str(node.get("content", "")))
    return command is not None and command[0] == name and tuple(command[1]) in allowed_args


def _visible_prompt_is(node: dict, prompt_ref: str) -> bool:
    return node.get("role") == "user" and str(node.get("content", "")) == load_prompt_ref(
        prompt_ref
    )


def _visible_compaction_prompt_is(node: dict) -> bool:
    return any(
        _visible_prompt_is(node, prompt_ref)
        for prompt_ref in ("compaction/handoff_v1", "compaction/handoff_v2")
    )


def find_handoff(nodes: list[dict]) -> dict:
    for assistant_index in range(len(nodes) - 1, -1, -1):
        if nodes[assistant_index].get("role") != "assistant":
            continue
        compact_args = ((), ("--verbose",))
        if assistant_index >= 1 and _command_is(
            nodes[assistant_index - 1], "compact", allowed_args=compact_args
        ):
            return {
                "handoff": str(nodes[assistant_index].get("content", "")),
                "assistant_index": assistant_index,
                "command_index": assistant_index - 1,
            }
        if (
            assistant_index >= 2
            and _visible_compaction_prompt_is(nodes[assistant_index - 1])
            and _command_is(nodes[assistant_index - 2], "compact", allowed_args=compact_args)
        ):
            return {
                "handoff": str(nodes[assistant_index].get("content", "")),
                "assistant_index": assistant_index,
                "command_index": assistant_index - 2,
            }
    raise RuntimeError(
        "session continuation requires /compact followed by an assistant handoff at the end of the last user turn"
    )


def leading_graph_start(nodes: list[dict], *, command_index: int) -> int:
    if command_index >= 2 and _command_is(nodes[command_index - 2], "concept-graph"):
        graph_assistant = command_index - 1
        if nodes[graph_assistant].get("role") == "assistant":
            return command_index - 2
    if (
        command_index >= 3
        and _command_is(nodes[command_index - 3], "concept-graph")
        and _visible_prompt_is(nodes[command_index - 2], "concept-graph/projection_v1")
        and nodes[command_index - 1].get("role") == "assistant"
    ):
        return command_index - 3
    return command_index


def historical_handoff_lineage(events: list[dict], handoff_id: str) -> list[dict]:
    refusal = f"historical continuation requires an exact recorded handoff ID: {handoff_id}"
    if not any(
        event.get("id") == handoff_id and event.get("role") == "assistant" for event in events
    ):
        raise RuntimeError(refusal)
    nodes = message_lineage(events, head_id=handoff_id)
    projection = active_compaction_projection(events, head_id=handoff_id)
    if not projection or projection["payload"]["projection_message_id"] != handoff_id:
        raise RuntimeError(refusal)
    payload = projection["payload"]
    node_ids = [node["id"] for node in nodes[:-1]]
    source_ids = payload.get("source_message_ids", ())
    source_head = payload.get("source_head_id")
    if (
        (source_head is not None and source_head not in node_ids)
        or not isinstance(source_ids, list)
        or [node_id for node_id in node_ids if node_id in source_ids] != source_ids
    ):
        raise RuntimeError(f"historical handoff has inconsistent source lineage: {handoff_id}")
    # Historical successors attach after the selected handoff. Its ancestors
    # belong to the previous transcript, including its opening and grants.
    parents = {
        event["payload"]["continuation_parent_id"]
        for event in events
        if event.get("kind") == "session_successor" and event["payload"].get("historical_handoff")
    }
    start = max((i + 1 for i, node in enumerate(nodes[:-1]) if node["id"] in parents), default=0)
    return nodes[start:]


def recorded_predecessor(
    events: list[dict], nodes: list[dict], *, predecessor: Path, workdir: Path, index: int
) -> MatchedPredecessor:
    """Require an unambiguous transcript prefix through the selected handoff."""
    matched = aligned_prefix(events, nodes, session_path=predecessor, workdir=workdir)
    if index >= len(matched):
        raise RuntimeError(
            "rollover requires a matching recorded handoff. Step and save the transcript first"
        )
    historical_handoff_lineage(events, matched[index]["id"])
    return MatchedPredecessor(matched, matched[: index + 1])


@dataclass(frozen=True)
class HandoffSource:
    nodes: list[dict]
    info: dict
    matched: MatchedPredecessor
    parent: str | None
    handoff_id: str | None = None


def resolve_handoff(
    events: list[dict],
    *,
    workdir: Path,
    predecessor: Path,
    text: str,
    document: SavedTranscript | None,
    handoff_id: str | None,
) -> HandoffSource:
    if document is None and handoff_id is not None:
        nodes = historical_handoff_lineage(events, handoff_id)
        info = find_handoff(nodes)
        if info["assistant_index"] != len(nodes) - 1:
            raise RuntimeError(f"historical handoff lacks its compaction command: {handoff_id}")
        return HandoffSource(nodes, info, MatchedPredecessor(nodes, nodes), handoff_id, handoff_id)

    if document is not None and text.replace("\r\n", "\n") != document.text.replace("\r\n", "\n"):
        raise RuntimeError("save the live transcript before rollover")
    nodes = parse_transcript(text)
    info = find_handoff(nodes)
    index = info["assistant_index"]
    if document is not None:
        matched = recorded_predecessor(
            events, nodes, predecessor=predecessor, workdir=workdir, index=index
        )
        recorded = matched.handoff_scope[-1]["id"]
        if handoff_id is not None and recorded != handoff_id:
            raise RuntimeError(
                "recorded handoff changed. Retry rollover from the current transcript"
            )
        return HandoffSource(nodes, info, matched, recorded, recorded)

    matched = match_predecessor_for_handoff(
        events,
        workdir=workdir,
        predecessor=predecessor,
        text=text,
        nodes=nodes,
        handoff_index=index,
    )
    lineage = message_lineage(events)
    return HandoffSource(nodes, info, matched, lineage[-1].get("id") if lineage else None)
