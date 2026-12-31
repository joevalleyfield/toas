"""Value-free direct-command review and a private comparison of the prepared launch."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING
from uuid import uuid4

from .environment_policy import (
    EnvironmentPolicy,
    current_environment_overrides,
    current_environment_policy,
    current_provenance_env,
    is_windows_env,
)
from .tool_plan_normalization import recorded_command_decision

if TYPE_CHECKING:
    from .executable_grants import ExecutionRequest

# These identities change as the pause and approval become new message events.
_TURN_IDENTITIES = {"TOAS_HEAD_MESSAGE_ID", "TOAS_TURN_ID"}


_APPLIED: ContextVar[set[str] | None] = ContextVar("applied_decisions", default=None)


@contextmanager
def active_command_decisions():
    """Reserve decisions before side effects, while this frontier's journal writes are pending."""
    token = _APPLIED.set(set())
    try:
        yield
    finally:
        _APPLIED.reset(token)


def claim_decision(events: list[dict], decision_id: str) -> None:
    applied = _APPLIED.get()
    if (applied is not None and decision_id in applied) or any(
        record.get("kind") == "command_request"
        and record.get("payload", {}).get("command") == "decision"
        and record.get("payload", {}).get("args") == ["allow", decision_id]
        for record in events
    ):
        raise ValueError(f"command decision {decision_id} was already applied")
    if applied is not None:
        applied.add(decision_id)


def launch_evidence(request: ExecutionRequest, *, salt: str | None = None) -> dict:
    """Commit to the actual child environment and the deltas visible to policy."""
    policy = current_environment_policy() or EnvironmentPolicy()
    bindings = request.environment_bindings
    sources = set(policy.active) | {binding.profile for binding in bindings}
    session = current_environment_overrides() or {}
    authored = set(session) | set(request.call_env_keys)
    for profile in policy.profiles:
        if profile.name in sources:
            authored.update(key for key, _ in profile.variables)
    windows = is_windows_env()
    authored = {key.upper() if windows else key for key in authored}
    provenance = current_provenance_env() or {}
    env = dict(request.env or {})
    overrides = dict(request.env_overrides)
    for key in _TURN_IDENTITIES:
        if key not in authored and key in provenance and env.get(key) == provenance[key]:
            env.pop(key)
            overrides.pop(key, None)
    review = {
        "mode": policy.mode,
        "profiles": list(policy.active),
        "bindings": [f"{b.selector} -> {b.profile} ({b.mode})" for b in bindings],
        "session_keys": sorted(session),
        "set": sorted(key for key, value in overrides.items() if value is not None),
        "unset": sorted(key for key, value in overrides.items() if value is None),
    }
    salt = salt or uuid4().hex
    data = json.dumps([salt, request.launch_argv, env, overrides, review], sort_keys=True)
    return {"salt": salt, "digest": hashlib.sha256(data.encode()).hexdigest(), "review": review}


def review_operation(operation: dict) -> dict:
    """Keep authored values only in the original message and tool request."""
    args = dict(operation["args"])
    if isinstance(args.get("env"), dict):
        args["env"] = dict.fromkeys(args["env"], "[hidden]")
    return {**operation, "args": args}


def decision_record(events: list[dict], decision_id: str) -> dict:
    for record in events:
        metadata = record.get("metadata", {})
        if (
            record.get("kind") == "tool_result"
            and metadata.get("execution_id") == decision_id
            and isinstance(metadata.get("command_decision"), dict)
        ):
            return record
    raise ValueError(f"no recorded command decision: {decision_id}")


def decision_operation(events: list[dict], record: dict) -> dict:
    """Recover the selected call from its original request, never from the redacted review."""
    metadata = record["metadata"]
    for request in events:
        if (
            request.get("kind") == "tool_request"
            and request.get("related_to") == record["related_to"]
            and request.get("metadata", {}).get("execution_id") == metadata["execution_id"]
        ):
            operation = recorded_command_decision(
                request["payload"], record["payload"]["grant_denial"]
            )
            if operation and review_operation(operation) == metadata["command_decision"]:
                return operation
    raise ValueError(
        "missing or inconsistent command request. Submit the intended command for a fresh decision"
    )


def decision_review(record: dict) -> dict:
    payload = record["payload"]
    evidence = payload.get("grant_denial_environment")
    return {
        "operation": review_operation(record["metadata"]["command_decision"]),
        "cwd": payload.get("grant_denial_cwd"),
        "executable": payload.get("grant_denial_executable"),
        "environment": evidence.get("review") if isinstance(evidence, dict) else None,
    }


def decision_reply_bodies(decision_id: str) -> dict[str, str]:
    return {
        "deny": f"Operator decision for request {decision_id}: deny. Stop the current plan.",
        "allow": f"Operator decision for request {decision_id}: allow.\n/decision allow {decision_id}",
    }
