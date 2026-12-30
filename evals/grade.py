"""Deterministic, non-executing checks on one TOAS generation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from toas import step, tools
from toas.config import default_operator_config
from toas.runtime.fence_activation import classify_fence_activation
from toas.runtime.frontier_intents import (
    analyze_frontier_intents,
    frontier_callable_near_miss_error,
)
from toas.runtime.markdown_fence import scan_markdown_fences
from toas.runtime.native_tool_ingress import normalize_native_tool_calls


@dataclass(frozen=True)
class Trial:
    status: str
    reason: str
    requested: str = ""
    served: str = ""
    lane: str = ""
    effort: str = ""
    tokens: int | None = None
    duration: int | None = None


def advertised_lane(advertisement: dict) -> str:
    if advertisement.get("request_fields", {}).get("tools"):
        return "native"
    return advertisement.get("lane") or advertisement.get("text_lane") or "unknown"


def advertised_tools(advertisement: dict) -> set[str]:
    """Read chat completions, Responses and Gemini declarations from the actual request."""
    entries = advertisement["request_fields"].get("tools", [])
    return {
        declaration["name"]
        for entry in entries
        for declaration in entry.get("functionDeclarations", [entry.get("function", entry)])
    }


def actions(content: str) -> list[dict]:
    """Use the same candidate extraction as the next assistant step, without executing it."""
    activations = [classify_fence_activation(fence) for fence in scan_markdown_fences(content)]
    if any(a.stdin or a.ref or a.search for a in activations):
        raise ValueError("workspace-dependent fence")
    turn = {"role": "assistant", "content": content}
    config = default_operator_config()
    analysis = analyze_frontier_intents(step_mod=step, frontier=turn, working=[turn], config=config)
    if (
        analysis.intents.loose_command
        or frontier_callable_near_miss_error(step_mod=step, frontier=turn, config=config)
        or any(candidate["kind"] != "plan" for candidate in analysis.assistant_candidates)
    ):
        raise ValueError("unsupported action")
    plan = [call for candidate in analysis.assistant_candidates for call in candidate["value"]]
    for call in plan:
        tools.validate_call(call)
    if not plan and any(a.status != "inert" for a in activations):
        raise ValueError("unparsed executable fence")
    return plan


def check_response(expect: dict, call: dict, projected: str, lane: str) -> tuple[str, str]:
    response = call["response"]
    body = response.get("content", "")
    native = response.get("tool_calls") or []
    try:
        raw = actions(body)
        staged = actions(projected)
        if native and raw:
            return "ingress", "mixed native and text actions"
        if native:
            if normalize_native_tool_calls(native) != staged:
                return "ingress", "native call not staged faithfully"
        elif raw and raw != staged:
            return "ingress", "text action not staged faithfully"
    except (KeyError, TypeError, ValueError, RuntimeError):
        return "ingress", "invalid callable"
    if native:
        available = advertised_tools(call["native_tool_advertisement"])
        if any(item["function"]["name"] not in available for item in native):
            return "ingress", "unadvertised native tool"
    if staged and (lane == "none" or (lane == "native") != bool(native)):
        return "ingress", "wrong action lane"
    if not body.strip() and not native:
        return "invalid", "empty response"
    if "tool" in expect:
        if len(staged) != 1 or staged[0]["tool_name"] != expect["tool"]:
            return "fail", "expected one matching tool"
        if "args" in expect and staged[0]["args"] != expect["args"]:
            return "fail", "tool arguments differ"
    elif staged:
        return "fail", "unexpected action"
    if "exact" in expect and body.strip() != expect["exact"]:
        return "fail", "exact answer differs"
    if any(token not in body for token in expect.get("contains", [])):
        return "fail", "missing required text"
    if any(token in body for token in expect.get("forbid", [])):
        return "fail", "forbidden text"
    return "pass", "matched"


def grade(expect: dict, records: list[dict], returncode: int) -> Trial:
    """Only records appended in this step are eligible, including the linked assistant."""
    calls = [rec["payload"] for rec in records if rec.get("kind") == "llm_call"]
    if not calls:
        return Trial("invalid", "no new generation")
    call = calls[-1]
    advertisement = call.get("native_tool_advertisement") or {}
    lane = advertised_lane(advertisement)
    usage = call.get("usage") or {}
    tokens = usage.get("total_tokens")
    duration = call.get("duration_ms")
    evidence: dict[str, Any] = {
        "requested": call.get("requested_model") or "",
        "served": call.get("response_model") or "",
        "effort": call.get("effort") or "unset",
        "lane": lane,
        "tokens": tokens if type(tokens) is int else None,
        "duration": duration if type(duration) is int else None,
    }
    if any(rec.get("kind") in {"tool_request", "command_request"} for rec in records):
        return Trial("invalid", "unexpected execution", **evidence)
    if returncode or call.get("error"):
        return Trial("invalid", "generation error", **evidence)
    if len(calls) != 1 or lane == "unknown" or not evidence["requested"]:
        return Trial("invalid", "ambiguous generation", **evidence)
    messages = [
        rec
        for rec in records
        if rec.get("role") == "assistant" and rec.get("id") == call.get("message_id")
    ]
    if len(messages) != 1 or not call.get("message_id") or not call.get("response"):
        return Trial("invalid", "missing linked answer", **evidence)
    status, reason = check_response(expect, call, messages[0]["content"], lane)
    return Trial(status, reason, **evidence)
