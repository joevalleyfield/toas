"""Token ratio calibration, text estimation, and cumulative history token counting."""

from __future__ import annotations

_CALIBRATION_BOUNDS: dict[str, tuple[float, float, float]] = {
    "words": (0.75, 0.3, 1.5),
    "chars": (4.0, 1.5, 6.0),
}
_CALIBRATION_ROLES = frozenset({"user", "assistant", "system", "result"})
_NON_TURN_ROLES = frozenset({"llm_call", "tool_request", "jump", "head", "anchor", "run"})


def _item_usage_source(item: dict) -> tuple[dict, str] | None:
    for key in ("_llm_call", "payload"):
        container = item.get(key)
        if isinstance(container, dict) and isinstance(container.get("usage"), dict):
            return container, key
    return None


def _join_message_contents(messages: object) -> str:
    if not isinstance(messages, list):
        return ""
    return " ".join(
        str(msg["content"]) for msg in messages if isinstance(msg, dict) and msg.get("content")
    )


def _positive_usage_tokens(usage: dict) -> int:
    total = usage.get("total_tokens")
    if isinstance(total, int) and total > 0:
        return total
    prompt_toks = usage.get("prompt_tokens") or 0
    comp_toks = usage.get("completion_tokens") or 0
    return prompt_toks + comp_toks


def _resolve_payload_completion(items: list[dict], idx: int, payload: dict) -> tuple[str, int]:
    resp = payload.get("response")
    if isinstance(resp, dict) and resp.get("content"):
        return str(resp["content"]).strip(), idx
    if mid := payload.get("message_id"):
        for prev_i, prev in enumerate(items):
            if isinstance(prev, dict) and prev.get("id") == mid:
                return str(prev.get("content", "")).strip(), prev_i
        return "", idx
    if idx > 0 and isinstance(items[idx - 1], dict) and items[idx - 1].get("role") == "assistant":
        return str(items[idx - 1].get("content", "")).strip(), idx - 1
    return "", idx


def _extract_call_sample(items: list[dict], idx: int) -> tuple[str, str, int] | None:
    item = items[idx]
    if not isinstance(item, dict):
        return None
    src = _item_usage_source(item)
    if src is None:
        return None
    container, source_key = src
    total_toks = _positive_usage_tokens(container["usage"])
    if total_toks <= 0:
        return None
    if source_key == "_llm_call":
        comp_text = str(item.get("content", "")).strip()
        prompt_cutoff = idx
        prompt_text = _join_message_contents(container.get("request_messages"))
    else:
        comp_text, prompt_cutoff = _resolve_payload_completion(items, idx, container)
        prompt_text = _join_message_contents(container.get("messages"))
    if not prompt_text:
        prompt_text = " ".join(
            str(prev["content"])
            for prev in items[:prompt_cutoff]
            if isinstance(prev, dict)
            and prev.get("role") in _CALIBRATION_ROLES
            and prev.get("content")
        )
    return prompt_text, comp_text, total_toks


def _sample_units(items: list[dict], idx: int, is_words: bool) -> tuple[int, int] | None:
    sample = _extract_call_sample(items, idx)
    if sample is None:
        return None
    prompt_text, comp_text, total_toks = sample
    units = sum(
        len(part.split()) if is_words else len(part) for part in (prompt_text, comp_text) if part
    )
    return (units, total_toks) if units > 0 else None


def calibrate_token_estimator_ratio(
    items: list[dict],
    mode: str = "chars",
    *,
    default_rate: float | None = None,
    max_calls: int = 3,
    min_tokens: int = 50,
) -> float:
    """Derive an empirical character-to-token or word-to-token ratio from recent LLM calls.

    Scans backward through history items to find up to `max_calls` LLM interactions with
    provider usage, accumulating character/word counts and token counts until `min_tokens`
    threshold is met, and computes the ratio clamped to safe bounds.
    """
    is_words = mode.lower().strip() == "words"
    default_fallback, min_clamp, max_clamp = _CALIBRATION_BOUNDS["words" if is_words else "chars"]
    fallback = default_rate if (default_rate is not None and default_rate > 0) else default_fallback
    if not items:
        return fallback

    acc_units = 0
    acc_tokens = 0
    calls_found = 0
    for idx in range(len(items) - 1, -1, -1):
        if (sample := _sample_units(items, idx, is_words)) is None:
            continue
        acc_units += sample[0]
        acc_tokens += sample[1]
        calls_found += 1
        if calls_found >= max_calls or acc_tokens >= min_tokens:
            break

    if acc_tokens > 0 and acc_units > 0:
        return round(max(min_clamp, min(max_clamp, acc_units / acc_tokens)), 2)
    return fallback


def _parse_rate(raw: str, default: float) -> float:
    try:
        rate = float(raw.strip())
    except ValueError:
        return default
    return rate if rate > 0 else default


def estimate_tokens(
    text: str | None,
    heuristic: str = "adaptive",
    items: list[dict] | None = None,
) -> int:
    """Estimate token count for a text string using a configurable heuristic."""
    if not text:
        return 0
    clean_h = heuristic.strip().lower()
    if clean_h in {"adaptive:words", "auto:words"}:
        is_words, rate = True, calibrate_token_estimator_ratio(items or [], mode="words")
    elif clean_h in {"adaptive", "adaptive:chars", "auto", "auto:chars"}:
        is_words, rate = False, calibrate_token_estimator_ratio(items or [], mode="chars")
    elif clean_h.startswith("words:"):
        is_words, rate = True, _parse_rate(clean_h[len("words:") :], 0.75)
    elif clean_h.startswith("chars:"):
        is_words, rate = False, _parse_rate(clean_h[len("chars:") :], 4.0)
    else:
        is_words, rate = False, 4.0
    units = len(text.split()) if is_words else len(text)
    return max(1, int(round(units / rate))) if units else 0


def _usage_total_tokens(item: dict) -> int | None:
    src = _item_usage_source(item)
    if src is None:
        return None
    total = src[0]["usage"].get("total_tokens")
    return total if isinstance(total, int) else None


def _anchor_tokens(item: dict) -> int | None:
    if (total := _usage_total_tokens(item)) is not None:
        return total
    meta = item.get("metadata")
    if isinstance(meta, dict) and isinstance((tokens := meta.get("tokens")), int):
        return tokens
    tokens = item.get("tokens")
    return tokens if isinstance(tokens, int) else None


def compute_cumulative_tokens(
    items: list[dict],
    current_node: dict | None = None,
    *,
    heuristic: str = "adaptive",
    current_usage: dict | None = None,
) -> int:
    """Calculate the cumulative token count up to the current turn.

    Uses a hybrid approach:
    - If current_usage is given and has 'total_tokens', returns that exact anchor.
    - Otherwise, scans backward to find the most recent node/event with provider usage
      to anchor the baseline, and adds estimated tokens for subsequent turns.
    - If no provider usage exists, sums estimated tokens across all turns.
    """
    if isinstance(current_usage, dict):
        total = current_usage.get("total_tokens")
        if isinstance(total, int) and total >= 0:
            return total

    if (
        isinstance(current_node, dict)
        and (node_total := _usage_total_tokens(current_node)) is not None
    ):
        return node_total

    all_items = list(items)
    if current_node is not None and (not all_items or all_items[-1] is not current_node):
        all_items.append(current_node)

    anchor_idx = -1
    anchor_tokens = 0
    for idx in range(len(all_items) - 1, -1, -1):
        item = all_items[idx]
        if isinstance(item, dict) and (tokens := _anchor_tokens(item)) is not None:
            anchor_idx = idx
            anchor_tokens = tokens
            break

    total = anchor_tokens
    for item in all_items[anchor_idx + 1 :]:
        if not isinstance(item, dict):
            continue
        if item.get("kind") or item.get("role") in _NON_TURN_ROLES:
            continue
        total += estimate_tokens(str(item.get("content", "")), heuristic, items=all_items)
    return total
