"""Wire conversion and metadata extraction helpers for Gemini REST."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

_NORMAL_FINISH_REASONS = frozenset({"STOP", "MAX_TOKENS"})
_TRANSIENT_FINISH_REASONS = frozenset({"MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"})
_ACTION_FENCE_VERBS = frozenset({"exec", "write", "replace"})
_RECOVERABLE_ACTION_FENCE_RE = re.compile(
    r"(?<!`)(`{3,})([A-Za-z0-9_.-]+(?:[ \t]+[^\r\n`]+)+)\r?\n(.*?)\r?\n\1(?=[ \t]*(?:\r?\n|$))",
    re.DOTALL,
)


def recover_malformed_function_call_fence(
    candidate: dict[str, Any], *, native_tools_advertised: bool,
) -> tuple[str, dict[str, Any]] | None:
    if native_tools_advertised or candidate.get("finishReason") != "MALFORMED_FUNCTION_CALL":
        return None
    finish_message = candidate.get("finishMessage")
    if not isinstance(finish_message, str) or not finish_message.strip():
        return None
    matches = list(_RECOVERABLE_ACTION_FENCE_RE.finditer(finish_message))
    if not matches:
        return None
    match = matches[-1]
    if finish_message[match.end() :].strip():
        return None
    fence, header, body = match.group(1), match.group(2).strip(), match.group(3)
    tokens = header.split()[1:]
    if not body.strip() or "inert" in tokens or not any(tok in _ACTION_FENCE_VERBS for tok in tokens):
        return None
    recovered = f"{fence}{header}\n{body}\n{fence}"
    provenance = {
        "kind": "malformed_function_call_fence",
        "finish_reason": "MALFORMED_FUNCTION_CALL",
        "raw_finish_message": finish_message,
    }
    return recovered, provenance


def classify_gemini_finish_error(candidate: dict[str, Any]) -> tuple[bool, str] | None:
    finish_reason = candidate.get("finishReason")
    if not finish_reason or finish_reason in _NORMAL_FINISH_REASONS:
        return None
    detail = f"Gemini generation stopped: {finish_reason}"
    finish_message = candidate.get("finishMessage")
    if isinstance(finish_message, str) and finish_message.strip():
        detail = f"{detail}: {finish_message.strip()}"
    return finish_reason in _TRANSIENT_FINISH_REASONS, detail


def apply_gemini_tool_config(payload: dict[str, Any], extra_body: dict[str, Any] | None) -> dict[str, Any] | None:
    if extra_body:
        payload.update({key: extra_body[key] for key in ("tools", "toolConfig") if key in extra_body})
        extra_body = {key: value for key, value in extra_body.items() if key not in ("tools", "toolConfig")}
    if "tools" not in payload and "toolConfig" not in payload:
        payload["toolConfig"] = {"functionCallingConfig": {"mode": "NONE"}}
    return extra_body


@dataclass(frozen=True)
class GeminiCompletionOutcome:
    content: str
    reasoning_content: str | None
    content_origin: str
    tool_calls: list[dict[str, Any]] | None
    recovery: dict[str, Any] | None = None


def resolve_gemini_completion(
    content_parts: list[str],
    reasoning_parts: list[str],
    tool_calls: list[dict[str, Any]],
    *,
    overrun_detected: bool = False,
    recovery: dict[str, Any] | None = None,
) -> GeminiCompletionOutcome | None:
    content = "".join(content_parts)
    reasoning_content = "".join(reasoning_parts) if reasoning_parts else None
    if content.strip() or tool_calls:
        origin = "assistant_turn_overrun" if overrun_detected else "answer"
        return GeminiCompletionOutcome(content, reasoning_content, origin, tool_calls or None, recovery)
    if reasoning_content and reasoning_content.strip():
        return GeminiCompletionOutcome(reasoning_content, reasoning_content, "reasoning_fallback", None, recovery)
    return None


def format_empty_gemini_completion_detail(
    finish_reason: str | None,
    usage: dict[str, Any] | None,
    *,
    stream: bool,
) -> str:
    bits = ["stream mode" if stream else "non-stream mode"]
    if finish_reason:
        bits.append(f"finishReason={finish_reason}")
    if usage:
        bits.extend(
            f"{key}={usage[key]}"
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if usage.get(key) is not None
        )
    return f"empty Gemini completion content ({', '.join(bits)})"


def extract_gemini_model_version(payload: dict[str, Any], fallback: str | None = None) -> str | None:
    raw = payload.get("modelVersion")
    return raw if isinstance(raw, str) and raw else fallback


def extract_gemini_usage(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    if not metadata:
        return None
    usage: dict[str, Any] = {
        "prompt_tokens": metadata.get("promptTokenCount"),
        "completion_tokens": metadata.get("candidatesTokenCount"),
        "total_tokens": metadata.get("totalTokenCount"),
    }
    cached = metadata.get("cachedContentTokenCount")
    if isinstance(cached, int):
        usage["cached_tokens"] = cached
    return usage


def extract_gemini_function_call(part: dict[str, Any], index: int) -> dict[str, Any]:
    fc = part["functionCall"]
    raw_id = fc.get("id")
    call_id = raw_id if isinstance(raw_id, str) and raw_id.strip() else f"call_{int(time.monotonic())}_{index}"
    call: dict[str, Any] = {
        "id": call_id,
        "type": "function",
        "function": {"name": fc.get("name"), "arguments": json.dumps(fc.get("args", {}))},
    }
    thought_sig = part.get("thoughtSignature")
    if isinstance(thought_sig, str) and thought_sig:
        call["thought_signature"] = thought_sig
    return call


def _append_parts(contents: list[dict[str, Any]], role: str, parts: list[dict[str, Any]]) -> None:
    if contents and contents[-1]["role"] == role:
        contents[-1]["parts"].extend(parts)
    else:
        contents.append({"role": role, "parts": parts})


def _function_call_part(call: dict[str, Any], call_names_by_id: dict[str, str]) -> dict[str, Any]:
    fn = call["function"]
    raw_args = fn.get("arguments", "{}")
    fc: dict[str, Any] = {
        "name": fn["name"],
        "args": json.loads(raw_args) if isinstance(raw_args, str) else raw_args,
    }
    if call_id := call.get("id"):
        fc["id"] = call_id
        call_names_by_id[call_id] = fn["name"]
    part: dict[str, Any] = {"functionCall": fc}
    if thought_sig := call.get("thought_signature"):
        part["thoughtSignature"] = thought_sig
    return part


def _function_response_part(msg: dict[str, Any], content: str, call_names_by_id: dict[str, str]) -> dict[str, Any]:
    call_id = msg.get("tool_call_id")
    fn_name = msg.get("name") or call_names_by_id.get(call_id or "", "")
    fr: dict[str, Any] = {"name": fn_name, "response": {"output": content}}
    if call_id:
        fr["id"] = call_id
    return {"functionResponse": fr}


def convert_openai_to_gemini(messages: list[dict], max_tokens: int | None = None) -> dict:
    system_parts: list[dict[str, Any]] = []
    contents: list[dict[str, Any]] = []
    call_names_by_id: dict[str, str] = {}

    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content") or ""
        if role == "system":
            if content:
                system_parts.append({"text": content})
            continue
        if role == "tool":
            _append_parts(contents, "user", [_function_response_part(msg, content, call_names_by_id)])
            continue
        parts: list[dict[str, Any]] = [{"text": content}] if content else []
        parts.extend(_function_call_part(call, call_names_by_id) for call in (msg.get("tool_calls") or ()))
        if parts:
            _append_parts(contents, "user" if role == "user" else "model", parts)

    payload: dict[str, Any] = {"contents": contents}
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}
    if max_tokens is not None:
        payload["generationConfig"] = {"maxOutputTokens": max_tokens}
    return payload
