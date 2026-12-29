"""Turn telemetry, ID allocation, and status decoration formatting for transcript projections."""

from __future__ import annotations

import re
from datetime import datetime, timezone

_TELEMETRY_COMMENT_RE = re.compile(r"^<!--\s*toas:\s*(.*?)\s*-->$")
_TIMESTAMP_TOKEN_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")
_DURATION_TOKEN_RE = re.compile(r"^(?:\d+h(?:[0-9]+m)?|\d+m(?:[0-9]+s)?|\d+(?:\.\d+)?s|\d+ms)$")
_TOKEN_MULTIPLIER_RE = re.compile(r"^\d+(?:\.\d+)?[kKM]$")
_TOKEN_SCALAR_RE = re.compile(r"^\d+tok$", re.IGNORECASE)
_STATUS_TOKENS = {"OK", "ERROR", "FAIL", "CANCELLED", "BLOCKED"}
_ACTIVE_STYLES = frozenset({"compact", "inline", "comment"})
_COMPACT_ORDER = ("id", "status", "target", "timestamp", "duration", "tokens", "hash")
_KV_ORDER = ("id", "target", "timestamp", "duration", "status", "tokens", "hash")
_STAMP_KEY_ALIASES: dict[str, str] = {
    alias: canonical
    for canonical, aliases in (
        ("id", ("id", "turn", "handle")),
        ("timestamp", ("t", "timestamp")),
        ("duration", ("duration", "dur")),
        ("status", ("status",)),
        ("target", ("target", "model", "tool")),
        ("tokens", ("tokens", "tok", "token_count")),
    )
    for alias in aliases
}
_COMPACT_TOKEN_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("timestamp", _TIMESTAMP_TOKEN_RE),
    ("duration", _DURATION_TOKEN_RE),
    ("tokens", _TOKEN_MULTIPLIER_RE),
    ("tokens", _TOKEN_SCALAR_RE),
)
_PROSE_REFERENCE_RE = re.compile(r"(?<!\\)\[\[([a-zA-Z0-9_-]+)(?:\|[^\]]+)?\]\]")
_RESULT_HEADER_RE = re.compile(r"^#{2,3} RESULT(?:[ \t]+[^\r\n]*)?$")
_RESULT_STATUS_RE = re.compile(r"^\[(OK|ERROR|FAIL|CANCELLED|BLOCKED)\](?:\s+.*)?$")
_RESULT_HARNESS_RES = (
    _RESULT_STATUS_RE,
    re.compile(r'^Script path \((?:scratch artifact|existing file|retained|temporary)\): ".*"$'),
    re.compile(r"^Output exceeded threshold(?:\s+.*)?$"),
    re.compile(r"^(?:stdout|stderr|preview|partial matches):\s*$"),
    re.compile(r"^\[(?:\d+\s+lines\s+remaining\.|Output\s+truncated|Exit\s+code:).*\]$"),
    re.compile(r"^next valid shape:\s*$"),
)
_CODE_FENCE_OPEN_RE = re.compile(r"^(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_CODE_FENCE_CLOSE_RE = re.compile(r"^(?P<fence>`{3,}|~{3,})[ \t]*$")

PHONETIC_ALPHABET = tuple(
    "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike "
    "november oscar papa quebec romeo sierra tango uniform victor whiskey xray yankee zulu".split()
)


def allocate_turn_handle(index: int, *, namespace: str = "nato", role: str | None = None) -> str:
    """Allocate a deterministic turn handle for a 0-based turn index."""
    idx = max(0, index)
    if isinstance(namespace, str) and namespace.lower().strip() == "numeric":
        prefix = "u" if role == "user" else ("a" if role == "assistant" else "t")
        return f"{prefix}{idx + 1}"
    count = len(PHONETIC_ALPHABET)
    base = PHONETIC_ALPHABET[idx % count]
    iteration = (idx // count) + 1
    return f"{base}-{iteration}" if iteration > 1 else base


def humanize_duration(ms: int | float | None) -> str | None:
    """Format duration in milliseconds to a compact readable string."""
    if ms is None or ms < 0:
        return None
    if ms < 1000:
        return f"{int(ms)}ms"
    if ms < 60000:
        return f"{ms / 1000:.1f}s"
    total_seconds = int(ms // 1000)
    minutes, seconds = divmod(total_seconds, 60)
    if minutes < 60:
        return f"{minutes}m{seconds}s" if seconds else f"{minutes}m"
    hours, rem_minutes = divmod(minutes, 60)
    return f"{hours}h{rem_minutes}m" if rem_minutes else f"{hours}h"


def format_timestamp(ts: datetime | str | None, *, compact: bool = True) -> str | None:
    """Format a timestamp into a display string."""
    if isinstance(ts, str):
        if not ts.strip():
            return None
        try:
            parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return ts.strip()
        return parsed.strftime("%H:%M:%S") if compact else parsed.isoformat()
    if isinstance(ts, datetime):
        utc_ts = ts.astimezone(timezone.utc) if ts.tzinfo else ts
        return utc_ts.strftime("%H:%M:%S") if compact else utc_ts.isoformat()
    return None


def humanize_token_count(tokens: int | None) -> str | None:
    """Format token count to a compact readable string."""
    if tokens is None or tokens < 0:
        return None
    if tokens < 1000:
        return f"{tokens} tok"
    scale, suffix = (1000, "k") if tokens < 1_000_000 else (1_000_000, "M")
    val = tokens / scale
    formatted = f"{val:.1f}{suffix}"
    return f"{int(round(val))}{suffix}" if formatted.endswith(f".0{suffix}") else formatted


def _extract_sigil_id(token: str) -> str | None:
    for prefix, suffix in (("**", "**"), ("[[", "]]")):
        if token.startswith(prefix) and token.endswith(suffix) and len(token) > 4:
            return token[2:-2]
    if token.startswith("@") and len(token) > 1:
        return token[1:]
    return None


def _classify_compact_token(token: str, result: dict[str, str], remaining: list[str]) -> bool:
    upper = token.upper()
    if upper in _STATUS_TOKENS:
        result["status"] = upper
        return True
    for field_name, pattern in _COMPACT_TOKEN_RULES:
        if pattern.match(token):
            result[field_name] = token
            return True
    if token.lower() == "tok":
        if "tokens" in result and result["tokens"].isdigit():
            result["tokens"] = f"{result['tokens']} tok"
            return True
        if remaining and remaining[-1].isdigit():
            result["tokens"] = f"{remaining.pop()} tok"
            return True
    return False


def parse_turn_stamp(raw: str) -> dict[str, str]:
    """Parse turn telemetry and ID from an inline bracket '[...]' or comment '<!-- toas: ... -->'."""
    text = raw.strip()
    if comment_match := _TELEMETRY_COMMENT_RE.search(text):
        text = comment_match.group(1).strip()
    else:
        first_b, last_b = text.find("["), text.rfind("]")
        if first_b != -1 and last_b > first_b:
            text = text[first_b + 1 : last_b].strip()

    result: dict[str, str] = {}
    remaining: list[str] = []
    for idx, token in enumerate(text.split()):
        if sigil_id := _extract_sigil_id(token):
            result["id"] = sigil_id
        elif "=" in token:
            key, val = token.split("=", 1)
            result[_STAMP_KEY_ALIASES.get(key.lower(), key.lower())] = val
        elif _classify_compact_token(token, result, remaining):
            continue
        elif idx == 0 and "id" not in result:
            result["id"] = token
        else:
            remaining.append(token)

    if remaining and "target" not in result:
        result["target"] = remaining[0]
        if len(remaining) > 1:
            result["extra"] = " ".join(remaining[1:])
    return result


def parse_telemetry_comment(line: str) -> dict[str, str] | None:
    """Parse a sub-heading comment line into key-value pairs if it matches."""
    return parse_turn_stamp(line) if _TELEMETRY_COMMENT_RE.match(line.strip()) else None


def extract_turn_id(*stamps: str | None) -> str | None:
    """Return the first turn ID found across one or more stamps or telemetry comments."""
    for stamp in stamps:
        if not isinstance(stamp, str) or not (clean := stamp.strip()):
            continue
        if clean.startswith("#") and "[" not in clean:
            continue
        if "id" in (parsed := parse_turn_stamp(clean)):
            return parsed["id"]
    return None


def format_turn_telemetry(
    *,
    turn_id: str | None = None,
    target: str | None = None,
    duration_ms: int | float | None = None,
    status: str | None = None,
    timestamp: datetime | str | None = None,
    tokens: int | str | None = None,
    node_hint: str | None = None,
    style: str = "compact",
) -> str | None:
    """Format turn telemetry into an inline decorator or comment block."""
    if style not in _ACTIVE_STYLES:
        return None
    formatted_tokens = (
        humanize_token_count(tokens)
        if isinstance(tokens, int)
        else (str(tokens).strip() if tokens else None)
    )
    raw_fields: tuple[tuple[str, str | None], ...] = (
        ("id", str(turn_id).strip() if turn_id else None),
        ("status", str(status).strip() if status else None),
        ("target", str(target).strip() if target else None),
        ("timestamp", format_timestamp(timestamp, compact=(style != "comment"))),
        ("duration", humanize_duration(duration_ms)),
        ("tokens", formatted_tokens),
        ("hash", str(node_hint).strip() if node_hint else None),
    )
    fields = {key: val for key, val in raw_fields if val}
    if not fields:
        return None
    if style == "compact":
        return f"[{' '.join(fields[k] for k in _COMPACT_ORDER if k in fields)}]"
    ts_key = "t" if style == "inline" else "timestamp"
    body = " ".join(
        f"{ts_key if k == 'timestamp' else k}={fields[k]}" for k in _KV_ORDER if k in fields
    )
    return f"[{body}]" if style == "inline" else f"<!-- toas: {body} -->"


def extract_subheading_telemetry(lines: list[str]) -> tuple[str | None, list[str]]:
    """Extract a leading telemetry comment from turn content lines if present."""
    if lines and _TELEMETRY_COMMENT_RE.match(lines[0].strip()):
        return lines[0], lines[1:]
    return None, lines


def extract_in_prose_references(text: str) -> list[str]:
    """Extract all unescaped [[handle]] turn references from text."""
    return _PROSE_REFERENCE_RE.findall(text) if text else []


def resolve_turn_selector(items: list[dict], selector: str) -> dict | None:
    """Resolve a turn or event from a list of messages or events by ID or handle."""
    clean = selector.strip()
    if not clean:
        return None
    for pred in (
        lambda item: item.get("turn_id") == clean or item.get("handle") == clean,
        lambda item: item.get("id") == clean,
        lambda item: bool(item.get("id")) and item["id"].startswith(clean),
    ):
        if match := next((item for item in items if pred(item)), None):
            return match
    return None


def resolve_node_handle(node: dict | None, default_index: int = 0) -> str:
    """Resolve turn handle from node turn_id, handle, marker, comment, or default index."""
    if isinstance(node, dict):
        for key in ("turn_id", "handle"):
            if node.get(key):
                return str(node[key]).strip()
        if tid := extract_turn_id(node.get("marker"), node.get("telemetry_comment")):
            return tid
    return allocate_turn_handle(default_index)


def format_result_hierarchical_id(
    parent_handle: str,
    *,
    plan_index: int = 1,
    op_index: int = 1,
) -> str:
    """Format hierarchical provenance ID: parent_handle.p#.o#."""
    clean_parent = parent_handle.strip() if parent_handle else "alpha"
    return f"{clean_parent}.p{max(1, plan_index)}.o{max(1, op_index)}"


def _parse_epoch_seconds(raw_ts: object) -> float | None:
    if isinstance(raw_ts, datetime):
        return raw_ts.timestamp()
    if isinstance(raw_ts, (int, float)):
        return float(raw_ts)
    if isinstance(raw_ts, str):
        try:
            return datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def compute_human_dwell_ms(
    prior_events: list[dict],
    current_time: datetime | float | None = None,
) -> int | None:
    """Calculate heuristic human dwell time in ms since previous turn completion."""
    last_ts = next(
        (
            ts
            for event in reversed(prior_events)
            if isinstance(event, dict)
            and (ts := _parse_epoch_seconds(event.get("timestamp"))) is not None
        ),
        None,
    )
    if last_ts is None:
        return None
    now = _parse_epoch_seconds(current_time)
    now_ts = now if now is not None else datetime.now(timezone.utc).timestamp()
    return int(max(0.0, now_ts - last_ts) * 1000)


def _result_line_consumed(stripped: str, has_fence: bool, seen_first: bool) -> tuple[bool, bool]:
    if any(pat.match(stripped) for pat in _RESULT_HARNESS_RES):
        return True, seen_first or (bool(_RESULT_STATUS_RE.match(stripped)) and not has_fence)
    if not has_fence and not seen_first:
        return True, True
    return False, seen_first


def extract_human_user_content(content: str) -> str:
    """Extract human-authored text from user turn content, filtering machine result blocks."""
    if not isinstance(content, str) or not content.strip():
        return ""

    human_lines: list[str] = []
    in_result, fence, result_has_fence, seen_first_line = False, None, False, False

    for line in content.splitlines():
        if fence is not None:
            if close_m := _CODE_FENCE_CLOSE_RE.fullmatch(line):
                f_str = close_m.group("fence")
                if f_str[0] == fence[0] and len(f_str) >= fence[1]:
                    fence = None
            continue
        stripped = line.strip()
        if _RESULT_HEADER_RE.match(stripped):
            in_result, result_has_fence, seen_first_line = True, False, False
            continue
        if in_result and (open_m := _CODE_FENCE_OPEN_RE.match(line)):
            f_str = open_m.group("fence")
            fence, result_has_fence = (f_str[0], len(f_str)), True
            continue
        if not stripped or _TELEMETRY_COMMENT_RE.match(stripped):
            continue
        if in_result:
            consumed, seen_first_line = _result_line_consumed(
                stripped, result_has_fence, seen_first_line
            )
            if consumed:
                continue
        human_lines.append(line)

    return "\n".join(human_lines).strip()


def is_human_user_turn(node: dict) -> bool:
    """Check if a node represents a human-authored user turn with substantive content."""
    return (
        isinstance(node, dict)
        and node.get("role") == "user"
        and (
            "content" not in node or bool(extract_human_user_content(str(node.get("content", ""))))
        )
    )


def is_actual_turn(node: dict) -> bool:
    """Check if a node represents an actual conversation turn (not a result or structural container)."""
    return isinstance(node, dict) and (
        node.get("role") in {"assistant", "state", "state-diff"} or is_human_user_turn(node)
    )


def count_actual_turns(
    history: list[dict],
    *,
    role: str | None = None,
    mode: str = "shared_dense",
) -> int:
    """Count the number of substantive actual turns in history."""
    norm_mode = mode.lower().strip() if isinstance(mode, str) else "shared_dense"
    if norm_mode in {"role_partitioned", "role"} and role is not None:
        target_role = role.lower().strip()
        return sum(
            1
            for node in history
            if is_actual_turn(node) and str(node.get("role", "")).lower().strip() == target_role
        )
    return sum(1 for node in history if is_actual_turn(node))


def apply_turn_stamp(
    node: dict,
    style: str,
    telemetry: str,
    *,
    marker_prefix: str,
    marker_key: str = "marker",
) -> None:
    """Attach a formatted telemetry stamp or comment to a turn node."""
    if style == "comment":
        node["telemetry_comment"] = telemetry
    else:
        node[marker_key] = f"{marker_prefix} {telemetry}"


def decorate_user_turn_node(
    node: dict,
    *,
    style: str = "compact",
    turn_id: str | None = None,
    duration_ms: int | float | None = None,
    timestamp: datetime | str | None = None,
    tokens: int | str | None = None,
    node_hint: str | None = None,
) -> dict:
    """Decorate a human user turn with turn handle, timestamp, dwell duration, and token count."""
    if style not in _ACTIVE_STYLES or not is_human_user_turn(node):
        return node
    tid = turn_id or extract_turn_id(node.get("marker")) or node.get("turn_id")
    telemetry = format_turn_telemetry(
        turn_id=tid,
        duration_ms=duration_ms,
        timestamp=timestamp or datetime.now(timezone.utc),
        tokens=tokens,
        node_hint=node_hint,
        style=style,
    )
    if telemetry:
        if tid:
            node["turn_id"] = tid
        apply_turn_stamp(node, style, telemetry, marker_prefix="## TOAS:USER")
        meta = node.setdefault("metadata", {})
        for key in ("marker", "telemetry_comment"):
            if node.get(key):
                meta[key] = node[key]
        if duration_ms is not None:
            node["duration_ms"] = meta["duration_ms"] = duration_ms
        if tokens is not None:
            node["tokens"] = meta["tokens"] = tokens
    return node


def _result_status_and_target(node: dict, payload: dict) -> tuple[str, str | None]:
    is_error = (
        payload.get("ok") is False
        or bool(payload.get("error"))
        or str(node.get("content", "")).startswith("[ERROR]")
    )
    status = "BLOCKED" if "grant_denial" in payload else ("ERROR" if is_error else "OK")
    tool_name = payload.get("tool_name") or node.get("origin_kind")
    return status, ("shell" if tool_name == "user_shell" else tool_name)


def decorate_result_node(
    node: dict,
    *,
    style: str = "compact",
    turn_id: str | None = None,
    duration_ms: int | float | None = None,
    timestamp: datetime | str | None = None,
    tokens: int | str | None = None,
) -> dict:
    """Decorate a result node with telemetry markers or comment lines."""
    if style not in _ACTIVE_STYLES:
        return node
    payload: dict = raw if isinstance((raw := node.get("payload")), dict) else {}
    status, tool_name = _result_status_and_target(node, payload)
    dur = duration_ms if duration_ms is not None else payload.get("duration_ms")
    ts = timestamp if timestamp is not None else payload.get("timestamp")
    tid = turn_id or node.get("turn_id")
    telemetry = format_turn_telemetry(
        turn_id=tid,
        target=tool_name,
        duration_ms=dur,
        status=status,
        timestamp=ts,
        tokens=tokens,
        style=style,
    )
    if telemetry:
        if tid:
            node["turn_id"] = tid
        if dur is not None:
            node["duration_ms"] = node.setdefault("metadata", {})["duration_ms"] = dur
        if ts is not None:
            node["timestamp"] = node.setdefault("metadata", {})["timestamp"] = ts
        if tokens is not None:
            node["tokens"] = tokens
        apply_turn_stamp(
            node, style, telemetry, marker_prefix="### RESULT", marker_key="result_marker"
        )
    return node
