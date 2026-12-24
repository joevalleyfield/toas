"""Wire conversion and metadata extraction helpers for Gemini REST."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

_NORMAL_FINISH_REASONS = frozenset({"STOP", "MAX_TOKENS"})
_TRANSIENT_FINISH_REASONS = frozenset({"MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"})
_ACTION_FENCE_VERBS = frozenset({"exec", "write", "replace"})
_GEN_CONFIG_KEY_MAP: dict[str, str] = {
    "temperature": "temperature",
    "top_p": "topP",
    "max_tokens": "maxOutputTokens",
    "max_completion_tokens": "maxOutputTokens",
}
_IGNORED_EXTRA_BODY_KEYS = frozenset(
    {"chat_template_kwargs", "thinking", "id_slot", "cache_prompt"}
)
_RECOVERABLE_ACTION_FENCE_RE = re.compile(
    r"(?<!`)(`{3,})([A-Za-z0-9_.-]+(?:[ \t]+[^\r\n`]+)+)\r?\n(.*?)\r?\n\1(?=[ \t]*(?:\r?\n|$))",
    re.DOTALL,
)


def recover_malformed_function_call_fence(
    candidate: dict[str, Any],
    *,
    native_tools_advertised: bool,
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
    if (
        not body.strip()
        or "inert" in tokens
        or not any(tok in _ACTION_FENCE_VERBS for tok in tokens)
    ):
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


def normalize_gemini_base_url(raw_base_url: str) -> str:
    base_url = raw_base_url.rstrip("/")
    if base_url == "http://localhost:8080/v1" or not base_url:
        return "https://generativelanguage.googleapis.com"
    for suffix in ("/v1", "/v1beta"):
        if base_url.endswith(suffix):
            return base_url.removesuffix(suffix)
    return base_url


def gemini_tool_fields(extra_body: dict[str, Any] | None) -> dict[str, Any]:
    fields = {
        key: value for key, value in (extra_body or {}).items() if key in ("tools", "toolConfig")
    }
    return fields or {"toolConfig": {"functionCallingConfig": {"mode": "NONE"}}}


def apply_gemini_tool_config(
    payload: dict[str, Any], extra_body: dict[str, Any] | None
) -> dict[str, Any] | None:
    payload.update(gemini_tool_fields(extra_body))
    if extra_body:
        return {
            key: value for key, value in extra_body.items() if key not in ("tools", "toolConfig")
        }
    return extra_body


def apply_gemini_generation_config(
    payload: dict[str, Any], extra_body: dict[str, Any] | None
) -> None:
    if not extra_body:
        return
    gen_config: dict[str, Any] = payload.setdefault("generationConfig", {})
    chat_kwargs = extra_body.get("chat_template_kwargs")
    if isinstance(chat_kwargs, dict) and chat_kwargs.get("enable_thinking") is False:
        gen_config["thinkingConfig"] = {"thinkingBudget": 0}
    thinking_opt = extra_body.get("thinking")
    if isinstance(thinking_opt, dict) and (budget := thinking_opt.get("budget_tokens")) is not None:
        gen_config["thinkingConfig"] = {"thinkingBudget": budget}
    for key, value in extra_body.items():
        if mapped := _GEN_CONFIG_KEY_MAP.get(key):
            gen_config[mapped] = value
        elif key not in _IGNORED_EXTRA_BODY_KEYS:
            gen_config[key] = value


class GeminiWireError(RuntimeError):
    def __init__(self, message: str, *, transient: bool) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class GeminiRequestSpec:
    url: str
    body: bytes
    model: str
    stream: bool
    native_tools_advertised: bool


@dataclass(frozen=True)
class GeminiCallbacks:
    on_delta: Callable[[str], None] | None = None
    on_reasoning_delta: Callable[[str], None] | None = None


@dataclass
class GeminiResponseState:
    content_parts: list[str] = field(default_factory=list)
    reasoning_parts: list[str] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    model: str | None = None
    finish_reason: str | None = None
    recovery: dict[str, Any] | None = None
    pending_content: str = ""
    overrun_detected: bool = False


def prepare_gemini_request(
    messages: list[dict],
    *,
    base_url: str,
    model: str,
    max_tokens: int | None = None,
    extra_body: dict[str, Any] | None = None,
    stream: bool = False,
) -> GeminiRequestSpec:
    clean_base = normalize_gemini_base_url(base_url)
    payload = convert_openai_to_gemini(messages, max_tokens=max_tokens)
    remaining_extra = apply_gemini_tool_config(payload, extra_body)
    apply_gemini_generation_config(payload, remaining_extra)
    action = "streamGenerateContent?alt=sse" if stream else "generateContent"
    return GeminiRequestSpec(
        url=f"{clean_base}/v1beta/models/{model}:{action}",
        body=json.dumps(payload).encode("utf-8"),
        model=model,
        stream=stream,
        native_tools_advertised="tools" in payload,
    )


def iter_gemini_sse_data(lines: Iterable[bytes]) -> Iterator[str]:
    for line_bytes in lines:
        line = line_bytes.decode("utf-8").strip()
        if line.startswith("data:"):
            if data_content := line[5:].strip():
                yield data_content


def parse_gemini_http_error(exc: Any) -> GeminiWireError:
    try:
        err_data = json.loads(exc.read().decode("utf-8"))
        msg = err_data.get("error", {}).get("message", exc.reason)
    except Exception:
        msg = exc.reason
    if exc.code in {400, 401, 403, 404, 422}:
        return GeminiWireError(f"Gemini API error status {exc.code}: {msg}", transient=False)
    return GeminiWireError(f"Gemini API transient error status {exc.code}: {msg}", transient=True)


def _handle_gemini_finish_reason(
    candidate: dict[str, Any],
    state: GeminiResponseState,
    *,
    native_tools_advertised: bool,
    on_delta: Callable[[str], None] | None,
) -> None:
    if hit := recover_malformed_function_call_fence(
        candidate, native_tools_advertised=native_tools_advertised
    ):
        recovered, provenance = hit
        state.content_parts.append(recovered)
        if on_delta:
            on_delta(recovered)
        state.recovery = provenance
        return
    if failure := classify_gemini_finish_error(candidate):
        is_transient, detail = failure
        raise GeminiWireError(detail, transient=is_transient)


def _collect_candidate_parts(
    candidate: dict[str, Any],
    state: GeminiResponseState,
    *,
    callbacks: GeminiCallbacks,
    on_stream_text: Callable[[GeminiResponseState, str], bool] | None,
) -> None:
    for part in candidate.get("content", {}).get("parts", []):
        if "text" in part and part.get("thought") is not True:
            text = part["text"]
            if on_stream_text is not None:
                if on_stream_text(state, text):
                    break
            else:
                state.content_parts.append(text)
        elif isinstance(reasoning := part.get("text", part.get("thought")), str):
            state.reasoning_parts.append(reasoning)
            if callbacks.on_reasoning_delta is not None:
                callbacks.on_reasoning_delta(reasoning)
        elif "functionCall" in part:
            state.tool_calls.append(extract_gemini_function_call(part, len(state.tool_calls)))


def apply_gemini_payload(
    payload: dict[str, Any],
    state: GeminiResponseState,
    *,
    spec: GeminiRequestSpec,
    callbacks: GeminiCallbacks,
    on_stream_text: Callable[[GeminiResponseState, str], bool] | None = None,
) -> None:
    if "error" in payload:
        err = payload["error"]
        raise GeminiWireError(
            f"Gemini error: {err.get('message', 'Unknown error')}", transient=False
        )

    state.model = extract_gemini_model_version(payload, state.model)
    candidates = payload.get("candidates", [])
    if not candidates:
        if not spec.stream:
            raise GeminiWireError("Gemini response has no candidates", transient=False)
        if usage := extract_gemini_usage(payload.get("usageMetadata")):
            state.usage = usage
        return

    candidate = candidates[0]
    _handle_gemini_finish_reason(
        candidate,
        state,
        native_tools_advertised=spec.native_tools_advertised,
        on_delta=callbacks.on_delta,
    )
    state.finish_reason = candidate.get("finishReason") or state.finish_reason
    _collect_candidate_parts(candidate, state, callbacks=callbacks, on_stream_text=on_stream_text)
    if not state.overrun_detected:
        if usage := extract_gemini_usage(payload.get("usageMetadata")):
            state.usage = usage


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
        return GeminiCompletionOutcome(
            content, reasoning_content, origin, tool_calls or None, recovery
        )
    if reasoning_content and reasoning_content.strip():
        return GeminiCompletionOutcome(
            reasoning_content, reasoning_content, "reasoning_fallback", None, recovery
        )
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


def extract_gemini_model_version(
    payload: dict[str, Any], fallback: str | None = None
) -> str | None:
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
    call_id = (
        raw_id
        if isinstance(raw_id, str) and raw_id.strip()
        else f"call_{int(time.monotonic())}_{index}"
    )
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


def _function_response_part(
    msg: dict[str, Any], content: str, call_names_by_id: dict[str, str]
) -> dict[str, Any]:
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
            _append_parts(
                contents, "user", [_function_response_part(msg, content, call_names_by_id)]
            )
            continue
        parts: list[dict[str, Any]] = [{"text": content}] if content else []
        parts.extend(
            _function_call_part(call, call_names_by_id) for call in (msg.get("tool_calls") or ())
        )
        if parts:
            _append_parts(contents, "user" if role == "user" else "model", parts)

    payload: dict[str, Any] = {"contents": contents}
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}
    if max_tokens is not None:
        payload["generationConfig"] = {"maxOutputTokens": max_tokens}
    return payload
