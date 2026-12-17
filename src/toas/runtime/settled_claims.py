"""Operator-confirmed branch claims and their model-input projection."""
from __future__ import annotations

import json
import re

from ..tools_cluster.rendering import render_fenced_output
from .operator_command_context import OperatorCommandContext

CLAIM_USAGE = 'usage: /claim set <id> "<text>" | /claim retire <id>'


def handle_claim_command(
    args: list[str], context: OperatorCommandContext, _step_mod: object,
) -> str | tuple[str, dict]:
    if context.frontier_role != "control":
        return "[ERROR] /claim requires a TOAS:CONTROL turn"
    if len(args) < 2:
        return f"[ERROR] {CLAIM_USAGE}"
    action, claim_id, *words = args
    text = " ".join(words).strip()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", claim_id) or not (
        action == "set" and text or action == "retire" and not words
    ):
        return f"[ERROR] {CLAIM_USAGE}"
    payload = {"action": action, "claim_id": claim_id, "text": text or None, "authority": "operator"}
    outcome = "pinned" if action == "set" else "retired"
    return f"Settled claim {outcome}: {claim_id}", {"claim_delta": payload}


def _fold_settled_claims(working: list[dict], events: list[dict]) -> dict[str, str]:
    positions = {
        node["id"]: index
        for index, node in enumerate(working)
        if node["role"] == "control" and "id" in node
    }
    deltas = (
        event for event in events
        if event.get("kind") == "claim_delta"
        and event.get("related_to") in positions
        and event["payload"]["authority"] == "operator"
    )
    active: dict[str, str] = {}
    for event in sorted(deltas, key=lambda event: positions[event["related_to"]]):
        delta = event["payload"]
        claim_id = delta["claim_id"]
        if delta["action"] == "retire":
            active.pop(claim_id, None)
        else:
            active[claim_id] = delta["text"]
    return active


def project_settled_claims(messages: list[dict], *, working: list[dict], events: list[dict]) -> list[dict]:
    if not messages or messages[-1]["role"] not in {"user", "tool"}:
        return messages
    claims = _fold_settled_claims(working, events)
    if not claims:
        return messages
    block = render_fenced_output(
        content=json.dumps(claims, ensure_ascii=False),
        kind="view", source="projection.settled_claims",
    )
    block = f"Operator-confirmed claims for this branch\n{block}"
    frontier = messages[-1]
    if frontier["role"] == "tool":
        return [*messages, {"role": "user", "content": block}]
    return [
        *messages[:-1],
        {**frontier, "content": f"{frontier['content']}\n\n{block}"},
    ]
