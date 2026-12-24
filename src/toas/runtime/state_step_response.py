"""Model response parsing for state-step JSON proposals and native tool calls."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


class StateProposalDecodeError(json.JSONDecodeError):
    """JSONDecodeError surfacing the inner proposal syntax error without bogus l1 c1 offsets."""

    def __init__(
        self, msg: str, doc: str = "", pos: int = 0, *, show_location: bool = True
    ) -> None:
        super().__init__(msg, doc, pos)
        if not show_location:
            self.args = (msg,)


class StateResponseError(ValueError):
    """A rejected proposal and the text that the operator can inspect."""

    def __init__(self, message: str, response_content: str | None) -> None:
        super().__init__(message)
        self.response_content = response_content


@dataclass
class _DecodeErrorTracker:
    """Track the highest-priority JSON decode error seen while scanning a response."""

    candidate: str
    best: tuple[int, int, json.JSONDecodeError] | None = None

    def note(self, exc: json.JSONDecodeError, *, base_offset: int, priority: int) -> None:
        if not exc.doc.lstrip().startswith("{"):
            return
        abs_pos = min(len(self.candidate), max(0, base_offset + exc.pos))
        key = (priority, abs_pos)
        if self.best is None or key > (self.best[0], self.best[1]):
            self.best = (priority, abs_pos, exc)


def _coerce_tool_param(raw_val: str) -> Any:
    stripped = raw_val.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return stripped


def _parse_native_tool_call_block(inner: str) -> dict[str, Any] | None:
    fn_match = re.fullmatch(r"<function=([^>\s]+)>([\s\S]*?)</function>", inner)
    if fn_match is not None:
        args = {
            pm.group(1): _coerce_tool_param(pm.group(2))
            for pm in re.finditer(r"<parameter=([^>\s]+)>([\s\S]*?)</parameter>", fn_match.group(2))
        }
        return {"tool_name": fn_match.group(1), "args": args}
    try:
        parsed = json.loads(inner)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    name = parsed.get("tool_name") or parsed.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    raw_args = parsed.get("args") if "args" in parsed else parsed.get("arguments")
    return {"tool_name": name.strip(), "args": raw_args if isinstance(raw_args, dict) else {}}


def _parse_native_tool_calls(candidate: str) -> tuple[list[dict[str, Any]], int, int] | None:
    """Extract `<tool_call>` blocks (`<function=...>` or JSON) from model text."""
    calls: list[dict[str, Any]] = []
    first_start: int | None = None
    last_end = 0
    for block in re.finditer(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", candidate):
        parsed_call = _parse_native_tool_call_block(block.group(1).strip())
        if parsed_call is None:
            continue
        calls.append(parsed_call)
        if first_start is None:
            first_start = block.start()
        last_end = block.end()
    if not calls or first_start is None:
        return None
    return calls, first_start, last_end


def _format_response_preview(content: str) -> str:
    if len(content) <= 240:
        return content.replace("\n", "\\n")
    head = content[:120].replace("\n", "\\n")
    tail = content[-120:].replace("\n", "\\n")
    marker = " [contains <tool_call>]" if "<tool_call" in content else ""
    return f"{head} ... {tail}{marker}"


def _decode_error_snippet(doc: str, pos: int) -> str:
    line_start = doc.rfind("\n", 0, pos) + 1
    line_end = doc.find("\n", pos)
    if line_end == -1:
        line_end = len(doc)
    line = doc[line_start:line_end].strip()
    if len(line) <= 120:
        return line
    rel = max(0, pos - line_start)
    start = max(0, rel - 60)
    return line[start : start + 120]


def _is_proposal_dict(parsed: Any) -> bool:
    return isinstance(parsed, dict) and (
        isinstance(parsed.get("state_patch"), dict) or isinstance(parsed.get("tool_calls"), list)
    )


def _try_direct_json(candidate: str, tracker: _DecodeErrorTracker) -> tuple[bool, Any]:
    lines = candidate.splitlines()
    if (
        len(lines) >= 3
        and lines[0].strip().lower() in {"```", "```json"}
        and lines[-1].strip() == "```"
    ):
        inner_raw = "\n".join(lines[1:-1])
        try:
            return True, json.loads(inner_raw.strip())
        except json.JSONDecodeError as exc:
            inner_offset = len(lines[0]) + 1 + (len(inner_raw) - len(inner_raw.lstrip()))
            tracker.note(exc, base_offset=inner_offset, priority=2)
    try:
        return True, json.loads(candidate)
    except json.JSONDecodeError as exc:
        tracker.note(exc, base_offset=0, priority=1)
    return False, None


def _scan_fenced_proposals(
    candidate: str,
    tracker: _DecodeErrorTracker,
) -> list[tuple[int, int, dict[str, Any]]]:
    fences: list[tuple[int, int, dict[str, Any]]] = []
    for match in re.finditer(r"```(?:[a-zA-Z0-9_-]+)?\s*([\s\S]*?)\s*```", candidate):
        raw_group = match.group(1)
        try:
            parsed = json.loads(raw_group.strip())
        except json.JSONDecodeError as exc:
            leading_ws = len(raw_group) - len(raw_group.lstrip())
            tracker.note(exc, base_offset=match.start(1) + leading_ws, priority=2)
            continue
        if _is_proposal_dict(parsed):
            fences.append((match.start(), match.end(), parsed))
    return fences


def _scan_raw_proposals(
    candidate: str,
    fences: list[tuple[int, int, dict[str, Any]]],
    tracker: _DecodeErrorTracker,
) -> list[tuple[int, int, dict[str, Any]]]:
    prose_text = candidate
    if fences:
        chars = list(candidate)
        for start, end, _ in fences:
            chars[start:end] = [" "] * (end - start)
        prose_text = "".join(chars)

    raw_proposals: list[tuple[int, int, dict[str, Any]]] = []
    decoder = json.JSONDecoder()
    idx = 0
    while idx < len(prose_text):
        brace_pos = prose_text.find("{", idx)
        if brace_pos == -1:
            break
        try:
            parsed, end_idx = decoder.raw_decode(prose_text[brace_pos:])
            if _is_proposal_dict(parsed):
                raw_proposals.append((brace_pos, brace_pos + end_idx, parsed))
            idx = brace_pos + max(end_idx, 1)
        except json.JSONDecodeError as exc:
            tracker.note(exc, base_offset=brace_pos, priority=0)
            idx = brace_pos + 1
    return raw_proposals


def _merge_native_calls(
    candidate: str,
    native_calls: tuple[list[dict[str, Any]], int, int],
    candidates: list[tuple[int, int, dict[str, Any]]],
) -> tuple[dict[str, Any], str, str]:
    extracted_calls, tc_start, tc_end = native_calls
    state_patch: dict[str, Any] = {}
    leading_end = tc_start
    if (
        len(candidates) == 1
        and "tool_calls" not in candidates[0][2]
        and isinstance(candidates[0][2].get("state_patch"), dict)
    ):
        c_start, _c_end, c_payload = candidates[0]
        state_patch = c_payload["state_patch"]
        leading_end = min(leading_end, c_start)
    return (
        {"state_patch": state_patch, "tool_calls": extracted_calls},
        candidate[:leading_end].strip(),
        candidate[tc_end:].strip(),
    )


def _parse_state_response_details(content: str) -> tuple[Any, str, str]:
    """Parse JSON proposal plus (leading_prose, trailing_text) from model response."""
    candidate = content.strip()
    tracker = _DecodeErrorTracker(candidate)

    ok, direct = _try_direct_json(candidate, tracker)
    if ok:
        return direct, "", ""

    fences = _scan_fenced_proposals(candidate, tracker)
    candidates = fences + _scan_raw_proposals(candidate, fences, tracker)
    native_calls = _parse_native_tool_calls(candidate)
    if native_calls is not None:
        return _merge_native_calls(candidate, native_calls, candidates)

    if len(candidates) == 1:
        start, end, parsed = candidates[0]
        return parsed, candidate[:start].strip(), candidate[end:].strip()
    if len(candidates) > 1:
        raise ValueError("multiple candidate state-step JSON proposals found in response")

    if tracker.best is not None:
        _priority, abs_pos, inner_exc = tracker.best
        snippet = _decode_error_snippet(candidate, abs_pos)
        raise StateProposalDecodeError(
            f"invalid JSON in state-step proposal ({inner_exc.msg}) near {snippet!r}",
            candidate,
            abs_pos,
        ) from inner_exc

    raise StateProposalDecodeError(
        "no valid state-step JSON proposal found in response",
        candidate,
        0,
        show_location=False,
    )


def _parse_state_response(content: str) -> Any:
    """Parse bare JSON or JSON inside conventional Markdown fences or following prose."""
    return _parse_state_response_details(content)[0]
