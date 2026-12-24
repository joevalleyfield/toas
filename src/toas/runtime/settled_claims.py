"""Branch claims (operator-confirmed and model-proposed) and their projection."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from ..graph import append_nodes
from ..tools_cluster.rendering import render_fenced_output
from .operator_command_context import OperatorCommandContext

CLAIM_USAGE = 'usage: /claim set <id> "<text>" | /claim retire <id> | /claim promote <id>'
_CLAIM_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")


@dataclass(frozen=True)
class SettledClaim:
    text: str
    authority: str


@dataclass(frozen=True)
class ClaimBranchState:
    working: tuple[dict, ...]
    events: tuple[dict, ...]
    pending_deltas: list[dict] = field(default_factory=list)


_CLAIM_BRANCH_STATE: ContextVar[ClaimBranchState | None] = ContextVar(
    "toas_claim_branch_state", default=None
)


@contextmanager
def active_claim_branch(
    *,
    working: Iterable[dict] | None,
    events: Iterable[dict] | None,
) -> Iterator[None]:
    state = ClaimBranchState(
        working=tuple(working or ()),
        events=tuple(events or ()),
    )
    token = _CLAIM_BRANCH_STATE.set(state)
    try:
        yield
    finally:
        _CLAIM_BRANCH_STATE.reset(token)


def fold_settled_claims(
    working: Sequence[dict],
    events: Sequence[dict],
    *,
    pending_deltas: Sequence[dict] = (),
) -> dict[str, SettledClaim]:
    positions = {
        node["id"]: index for index, node in enumerate(working) if isinstance(node.get("id"), str)
    }
    deltas = sorted(
        (
            event
            for event in events
            if event.get("kind") == "claim_delta" and event.get("related_to") in positions
        ),
        key=lambda event: positions[event["related_to"]],
    )
    active: dict[str, SettledClaim] = {}
    for delta in (*(event["payload"] for event in deltas), *pending_deltas):
        authority = delta["authority"]
        claim_id = delta["claim_id"]
        action = delta["action"]
        existing = active.get(claim_id)
        if authority == "model" and existing is not None and existing.authority == "operator":
            continue
        if action == "retire":
            active.pop(claim_id, None)
        else:
            active[claim_id] = SettledClaim(text=delta["text"], authority=authority)
    return active


_CLAIM_ACTIONS = {"set", "retire", "promote"}
CLAIM_TOOL_ACTIONS: tuple[str, ...] = ("set", "retire")


def _valid_claim_command(action: str, claim_id: str, text: str, words: list[str]) -> bool:
    if action not in _CLAIM_ACTIONS or not _CLAIM_ID_RE.fullmatch(claim_id):
        return False
    return bool(text) if action == "set" else not words


def handle_claim_command(
    args: list[str],
    context: OperatorCommandContext,
    _step_mod: object,
) -> str | tuple[str, dict]:
    if context.frontier_role != "control":
        return "[ERROR] /claim requires a TOAS:CONTROL turn"
    if len(args) < 2:
        return f"[ERROR] {CLAIM_USAGE}"
    action, claim_id, *words = args
    text = " ".join(words).strip()
    if not _valid_claim_command(action, claim_id, text, words):
        return f"[ERROR] {CLAIM_USAGE}"

    state = _CLAIM_BRANCH_STATE.get()
    pending = state.pending_deltas if state is not None else ()
    existing = fold_settled_claims(context.working, context.events, pending_deltas=pending).get(
        claim_id
    )
    if action in {"retire", "promote"} and existing is None:
        return f"[ERROR] no active claim: {claim_id}"
    if action == "promote":
        assert existing is not None
        if existing.authority == "operator":
            return f"Settled claim already operator-confirmed: {claim_id}"
        text = existing.text

    payload = {
        "action": action,
        "claim_id": claim_id,
        "text": text or None,
        "authority": "operator",
    }
    if state is not None:
        state.pending_deltas.append(payload)
    outcomes = {"set": "pinned", "retire": "retired", "promote": "promoted"}
    return f"Settled claim {outcomes[action]}: {claim_id}", {"claim_delta": payload}


def _validate_claim_tool_args(args: dict) -> tuple[str, str, str | None]:
    if "authority" in args:
        raise RuntimeError(
            "invalid arguments for tool claim: authority is fixed to model and cannot be set"
        )
    action = args.get("action")
    if not isinstance(action, str) or action.strip().lower() not in CLAIM_TOOL_ACTIONS:
        raise RuntimeError(
            f"invalid arguments for tool claim: action must be {' or '.join(repr(item) for item in CLAIM_TOOL_ACTIONS)}"
        )
    normalized_action = action.strip().lower()
    raw_id = args.get("claim_id")
    claim_id = raw_id.strip() if isinstance(raw_id, str) else ""
    if not _CLAIM_ID_RE.fullmatch(claim_id):
        raise RuntimeError("invalid arguments for tool claim: invalid claim_id")
    raw_text = args.get("text")
    text = raw_text.strip() if isinstance(raw_text, str) else ""
    if normalized_action == "set" and not text:
        raise RuntimeError(
            "invalid arguments for tool claim: text must be a non-empty string for action 'set'"
        )
    if normalized_action == "retire" and raw_text is not None and text:
        raise RuntimeError(
            "invalid arguments for tool claim: text is not allowed for action 'retire'"
        )
    return normalized_action, claim_id, text or None


def run_claim_tool(args: dict) -> dict:
    action, claim_id, text = _validate_claim_tool_args(args)
    state = _CLAIM_BRANCH_STATE.get()
    active = (
        fold_settled_claims(state.working, state.events, pending_deltas=state.pending_deltas)
        if state is not None
        else {}
    )
    existing = active.get(claim_id)
    if existing is not None and existing.authority == "operator":
        verb = "overwrite" if action == "set" else "retire"
        msg = f"cannot {verb} operator-confirmed claim: {claim_id}"
        return {"tool_name": "claim", "ok": False, "summary": msg, "error": msg}
    if action == "retire" and existing is None:
        msg = f"no active model claim: {claim_id}"
        return {"tool_name": "claim", "ok": False, "summary": msg, "error": msg}

    payload = {"action": action, "claim_id": claim_id, "text": text, "authority": "model"}
    if state is not None:
        state.pending_deltas.append(payload)
    outcome = "recorded" if action == "set" else "retired"
    return {
        "tool_name": "claim",
        "ok": True,
        "summary": f"Model claim {outcome}: {claim_id} (authority=model)",
        "claim_delta": payload,
    }


def _result_claim_delta(node: dict) -> dict | None:
    if isinstance(node.get("claim_delta"), dict):
        return node["claim_delta"]
    payload = node.get("payload")
    if (
        isinstance(payload, dict)
        and payload.get("ok") is not False
        and isinstance(payload.get("claim_delta"), dict)
    ):
        return payload["claim_delta"]
    return None


def append_claim_deltas(
    *, events_path: Path, source_message_id: str | None, result_nodes: Sequence[dict]
) -> None:
    records = [
        {"kind": "claim_delta", "related_to": source_message_id, "payload": delta}
        for node in result_nodes
        if (delta := _result_claim_delta(node)) is not None
    ]
    if records:
        append_nodes(str(events_path), records)


def project_settled_claims(
    messages: list[dict],
    *,
    working: list[dict],
    events: list[dict],
    mode: str = "operator",
) -> list[dict]:
    if mode == "off" or not messages:
        return messages
    frontier = messages[-1]
    if (
        frontier.get("role") not in {"user", "tool"}
        and frontier.get("type") != "function_call_output"
    ):
        return messages
    claims = fold_settled_claims(working, events)
    operator_claims = {
        cid: claim.text for cid, claim in claims.items() if claim.authority == "operator"
    }
    model_claims = (
        {cid: claim.text for cid, claim in claims.items() if claim.authority == "model"}
        if mode == "all"
        else {}
    )
    sections: list[str] = []
    if operator_claims:
        op_block = render_fenced_output(
            content=json.dumps(operator_claims, ensure_ascii=False),
            kind="view",
            source="projection.settled_claims",
        )
        sections.append(f"Operator-confirmed claims for this branch\n{op_block}")
    if model_claims:
        model_block = render_fenced_output(
            content=json.dumps(model_claims, ensure_ascii=False),
            kind="view",
            source="projection.model_claims",
        )
        sections.append(f"Model-proposed claims for this branch (unconfirmed)\n{model_block}")
    if not sections:
        return messages
    block = "\n\n".join(sections)
    frontier = messages[-1]
    if frontier.get("role") == "tool" or frontier.get("type") == "function_call_output":
        return [*messages, {"role": "user", "content": block}]
    return [
        *messages[:-1],
        {**frontier, "content": f"{frontier['content']}\n\n{block}"},
    ]
