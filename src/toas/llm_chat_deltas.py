"""OpenAI chat chunk metadata and diagnostics."""

from __future__ import annotations

from .llm_call import PromptProgress


def _coerce_int(value: object) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            try:
                return int(stripped)
            except Exception:
                return None
    return None


def _find_prompt_progress(value: object) -> dict[str, object] | None:
    if isinstance(value, dict):
        direct = value.get("prompt_progress")
        if isinstance(direct, dict):
            return direct
        for nested in value.values():
            found = _find_prompt_progress(nested)
            if found is not None:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _find_prompt_progress(nested)
            if found is not None:
                return found
    return None


def _extract_prompt_progress_from_chunk(chunk: object) -> PromptProgress | None:
    raw_progress_attr = (
        _find_prompt_progress(chunk)
        if isinstance(chunk, dict)
        else getattr(chunk, "prompt_progress", None)
    )
    if not isinstance(raw_progress_attr, dict):
        model_extra = getattr(chunk, "model_extra", None)
        raw_progress_attr = _find_prompt_progress(model_extra)
    if not isinstance(raw_progress_attr, dict):
        pydantic_extra = getattr(chunk, "__pydantic_extra__", None)
        raw_progress_attr = _find_prompt_progress(pydantic_extra)
    if not isinstance(raw_progress_attr, dict):
        raw_progress_attr = _find_prompt_progress(_model_dump(chunk))
    if not isinstance(raw_progress_attr, dict):
        return None

    total = _coerce_int(raw_progress_attr.get("total"))
    processed = _coerce_int(raw_progress_attr.get("processed"))
    if total is None or processed is None:
        return None

    cache = _coerce_int(raw_progress_attr.get("cache"))
    time_ms = _coerce_int(raw_progress_attr.get("time_ms"))
    return PromptProgress(total=total, processed=processed, cache=cache, time_ms=time_ms)


def _sdk_dump(chunk: object) -> str:
    dumped = None
    if hasattr(chunk, "model_dump_json"):
        try:
            dumped = chunk.model_dump_json()
        except Exception:
            dumped = None
    if dumped is None and hasattr(chunk, "model_dump"):
        try:
            dumped = str(chunk.model_dump())
        except Exception:
            dumped = None
    if dumped is None:
        dumped = repr(chunk)
    return dumped


def _serialize_raw_stream_chunk(chunk: object, *, index: int) -> str:
    return f"[raw] chunk[{index}] type={type(chunk).__name__} payload={_sdk_dump(chunk)}"


def _chunk_prompt_progress_debug_summary(chunk: object, *, index: int, progress_seen: bool) -> str:
    parts = [
        f"[diag] prompt_progress_chunk[{index}]: seen={progress_seen}",
        f"type={type(chunk).__name__}",
    ]
    prompt_progress_attr = getattr(chunk, "prompt_progress", None)
    if isinstance(prompt_progress_attr, dict):
        parts.append("attr.prompt_progress=dict")
    elif prompt_progress_attr is not None:
        parts.append(f"attr.prompt_progress={type(prompt_progress_attr).__name__}")
    model_extra = getattr(chunk, "model_extra", None)
    if isinstance(model_extra, dict):
        parts.append(f"model_extra.keys={sorted(model_extra.keys())[:8]}")
    pydantic_extra = getattr(chunk, "__pydantic_extra__", None)
    if isinstance(pydantic_extra, dict):
        parts.append(f"pydantic_extra.keys={sorted(pydantic_extra.keys())[:8]}")
    model_dump = getattr(chunk, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump()
            if isinstance(dumped, dict):
                parts.append(f"model_dump.keys={sorted(dumped.keys())[:8]}")
                if "prompt_progress" in dumped:
                    parts.append("model_dump.prompt_progress=present")
        except Exception as exc:
            parts.append(f"model_dump.error={exc.__class__.__name__}")
    return " | ".join(parts)


_REASONING_KEYS = frozenset(
    {
        "reasoning_content",
        "reasoning",
        "reasoning_text",
        "thinking",
        "thought",
        "thoughts",
    }
)


def _extract_text_fragments(value: object) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        list_fragments: list[str] = []
        for item in value:
            list_fragments.extend(_extract_text_fragments(item))
        return list_fragments
    if isinstance(value, dict):
        dict_fragments: list[str] = []
        for key in (
            "text",
            "content",
            "reasoning_content",
            "reasoning",
            "thinking",
            "reasoning_text",
        ):
            dict_fragments.extend(_extract_text_fragments(value.get(key)))
        return dict_fragments
    for key in ("text", "content"):
        attr = getattr(value, key, None)
        if isinstance(attr, str) and attr:
            return [attr]
    return []


def _collect_reasoning_candidates(value: object, *, out: list[object]) -> None:
    if value is None:
        return
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in _REASONING_KEYS:
                out.append(nested)
            _collect_reasoning_candidates(nested, out=out)
        return
    if isinstance(value, list):
        for nested in value:
            _collect_reasoning_candidates(nested, out=out)
        return
    for key in _REASONING_KEYS:
        nested = getattr(value, key, None)
        if nested is not None:
            out.append(nested)
    for key in ("model_extra", "__pydantic_extra__"):
        if (extra := getattr(value, key, None)) is not None:
            _collect_reasoning_candidates(extra, out=out)
    if (dumped := _model_dump(value)) is not None:
        _collect_reasoning_candidates(dumped, out=out)


def _model_dump(value: object) -> object:
    if callable(dump := getattr(value, "model_dump", None)):
        try:
            return dump()
        except Exception:
            return None
    return None


def _extract_reasoning_deltas(*values: object) -> list[str]:
    candidates: list[object] = []
    for value in values:
        _collect_reasoning_candidates(value, out=candidates)
    out: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        for text in _extract_text_fragments(candidate):
            if not text:  # pragma: no cover
                continue
            if text in seen:
                continue
            seen.add(text)
            out.append(text)
    return out


def _chunk_reasoning_debug_summary(chunk: object, *, index: int, found_count: int) -> str:
    parts = [
        f"[diag] reasoning_chunk[{index}]: found={found_count}",
        f"type={type(chunk).__name__}",
    ]
    choices = getattr(chunk, "choices", None)
    if isinstance(choices, list):
        parts.append(f"choices={len(choices)}")
        if choices and (delta := getattr(choices[0], "delta", None)) is not None:
            keys = ("content", "reasoning_content", "reasoning", "thinking", "reasoning_text")
            if delta_fields := [key for key in keys if getattr(delta, key, None) is not None]:
                parts.append(f"delta.fields={delta_fields}")
            if isinstance(extra := getattr(delta, "model_extra", None), dict):
                parts.append(f"delta.model_extra.keys={sorted(extra.keys())[:8]}")
    model_extra = getattr(chunk, "model_extra", None)
    if isinstance(model_extra, dict):
        parts.append(f"chunk.model_extra.keys={sorted(model_extra.keys())[:8]}")
    pydantic_extra = getattr(chunk, "__pydantic_extra__", None)
    if isinstance(pydantic_extra, dict):
        parts.append(f"chunk.pydantic_extra.keys={sorted(pydantic_extra.keys())[:8]}")
    model_dump = getattr(chunk, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump()
            if isinstance(dumped, dict):
                parts.append(f"chunk.model_dump.keys={sorted(dumped.keys())[:8]}")
        except Exception as exc:
            parts.append(f"chunk.model_dump.error={exc.__class__.__name__}")
    return " | ".join(parts)


def _usage_field(obj: object, key: str) -> object:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _extract_usage_dict(chunk_usage: object) -> dict | None:
    if chunk_usage is None:
        return None
    usage_dict = {
        out_key: value
        for out_key, in_key in (
            ("prompt_tokens", "input_tokens"),
            ("completion_tokens", "output_tokens"),
            ("total_tokens", "total_tokens"),
        )
        if isinstance((value := _usage_field(chunk_usage, out_key)), int)
        or (in_key != out_key and isinstance((value := _usage_field(chunk_usage, in_key)), int))
    }
    for container, key in (
        ("prompt_tokens_details", "cached_tokens"),
        ("input_tokens_details", "cached_tokens"),
        (None, "prompt_cache_hit_tokens"),
        (None, "cache_read_input_tokens"),
    ):
        source = _usage_field(chunk_usage, container) if container else chunk_usage
        if isinstance((cached := _usage_field(source, key)), int):
            usage_dict["cached_tokens"] = cached
            break
    return usage_dict or None
