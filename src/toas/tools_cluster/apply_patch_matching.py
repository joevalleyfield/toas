from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher, unified_diff


class PatchContextMismatch(RuntimeError):
    """Raised when an update chunk cannot be matched in the target file."""


@dataclass(frozen=True)
class _StrippedLineEntry:
    prefix: str
    text: str
    file_line: str | None
    delta: int | None
    non_empty: bool


def find_chunk_start(lines: list[str], chunk: list[str], start_at: int) -> int:
    """Return the first exact slice index for chunk at or after start_at, or -1."""
    if not chunk:
        return start_at
    max_start = len(lines) - len(chunk)
    for idx in range(max(start_at, 0), max_start + 1):
        if lines[idx : idx + len(chunk)] == chunk:
            return idx
    return -1


def _shift_indent(lines: list[str], delta: int) -> list[str]:
    shifted: list[str] = []
    for line in lines:
        if not line.strip():
            shifted.append(line)
        elif delta > 0:
            shifted.append(" " * delta + line)
        else:
            leading = len(line) - len(line.lstrip(" "))
            shifted.append(line[min(-delta, leading) :])
    return shifted


def _uniform_indent_delta(candidate: list[str], old_chunk: list[str]) -> int | None:
    deltas: list[int] = []
    for c_line, o_line in zip(candidate, old_chunk, strict=True):
        if not o_line.strip():
            if c_line.strip():
                return None
            continue
        if c_line.strip() != o_line.strip():
            return None
        c_indent = len(c_line) - len(c_line.lstrip(" "))
        o_indent = len(o_line) - len(o_line.lstrip(" "))
        deltas.append(c_indent - o_indent)
    if not deltas or not all(d == deltas[0] for d in deltas):
        return None
    return deltas[0]


def find_unique_indent_shifted_chunk(
    lines: list[str], old_chunk: list[str], new_chunk: list[str]
) -> tuple[int, list[str], list[str]] | None:
    """Find a unique window matching old_chunk up to a uniform leading-space shift."""
    if not old_chunk or not any(line.strip() for line in old_chunk):
        return None
    chunk_len = len(old_chunk)
    matches: list[tuple[int, int]] = []
    for start in range(0, len(lines) - chunk_len + 1):
        delta = _uniform_indent_delta(lines[start : start + chunk_len], old_chunk)
        if delta is not None:
            matches.append((start, delta))
    if len(matches) == 1:
        start_idx, delta = matches[0]
        return start_idx, _shift_indent(old_chunk, delta), _shift_indent(new_chunk, delta)
    return None


def _best_mismatch_window(original_lines: list[str], old_chunk: list[str]) -> list[str]:
    chunk_len = len(old_chunk)
    if len(original_lines) <= chunk_len:
        return original_lines
    search_lines = [line.strip() for line in old_chunk if line.strip()]
    max_start = len(original_lines) - chunk_len
    candidate_starts: set[int] = {0, max_start}
    for target in search_lines[:4]:
        for line_idx, file_line in enumerate(original_lines):
            if target in file_line:
                candidate_starts.add(max(0, min(line_idx, max_start)))
                candidate_starts.add(max(0, min(line_idx - chunk_len // 2, max_start)))
    stripped_old = [line.strip() for line in old_chunk]
    best_start = max(
        candidate_starts,
        key=lambda start: SequenceMatcher(
            None,
            stripped_old,
            [line.strip() for line in original_lines[start : start + chunk_len]],
        ).ratio(),
    )
    return original_lines[best_start : best_start + chunk_len]


def format_chunk_mismatch_diff(original_lines: list[str], old_chunk: list[str]) -> str:
    """Format a compact unified diff between the closest file window and old_chunk."""
    if not original_lines or not old_chunk:
        return ""
    best_window = _best_mismatch_window(original_lines, old_chunk)
    diff_lines = list(
        unified_diff(
            [line + "\n" for line in best_window],
            [line + "\n" for line in old_chunk],
            fromfile="actual",
            tofile="expected",
            n=2,
        )
    )
    return "".join(diff_lines).strip()


def split_old_new_chunk(change_lines: list[str]) -> tuple[list[str], list[str]]:
    """Split unified chunk lines into expected old lines and replacement new lines."""
    old_chunk: list[str] = []
    new_chunk: list[str] = []
    for raw in change_lines:
        prefix = raw[0] if raw else " "
        text = raw[1:] if raw else ""
        if prefix in {" ", "-"}:
            old_chunk.append(text)
        if prefix in {" ", "+"}:
            new_chunk.append(text)
    return old_chunk, new_chunk


def format_change_chunk_preview(
    change_lines: list[str], *, max_lines: int = 4, max_width: int = 80
) -> str:
    """Render a compact single-line preview of an update chunk for error messages."""
    if not change_lines:
        return "<empty>"
    rendered = [
        raw if len(raw) <= max_width else raw[: max_width - 3] + "..."
        for raw in change_lines[:max_lines]
    ]
    if len(change_lines) > max_lines:
        rendered.append("...")
    return " | ".join(rendered)


def _find_unique_stripped_start(original_lines: list[str], old_chunk: list[str]) -> int | None:
    if not old_chunk or not any(line.strip() for line in old_chunk):
        return None
    chunk_len = len(old_chunk)
    max_start = len(original_lines) - chunk_len
    if max_start < 0:
        return None
    stripped_old = [line.strip() for line in old_chunk]
    matches = [
        start
        for start in range(0, max_start + 1)
        if [line.strip() for line in original_lines[start : start + chunk_len]] == stripped_old
    ]
    return matches[0] if len(matches) == 1 else None


def _build_stripped_change_entries(
    change_lines: list[str], candidate: list[str]
) -> list[_StrippedLineEntry]:
    cand_idx = 0
    entries: list[_StrippedLineEntry] = []
    for raw in change_lines:
        prefix = raw[0] if raw else " "
        text = raw[1:] if raw else ""
        if prefix in {" ", "-"}:
            file_line = candidate[cand_idx]
            cand_idx += 1
            delta = (len(file_line) - len(file_line.lstrip(" "))) - (
                len(text) - len(text.lstrip(" "))
            )
            entries.append(_StrippedLineEntry(prefix, text, file_line, delta, bool(text.strip())))
        else:
            entries.append(_StrippedLineEntry(prefix, text, None, None, bool(text.strip())))
    return entries


def _anchor_indent_delta(entries: list[_StrippedLineEntry], idx: int) -> int:
    anchor = next(
        neighbor
        for neighbor in (*reversed(entries[:idx]), *entries[idx + 1 :])
        if neighbor.prefix in {" ", "-"} and neighbor.non_empty
    )
    return anchor.delta or 0


def _reconcile_stripped_new_lines(entries: list[_StrippedLineEntry]) -> list[str]:
    reconciled: list[str] = []
    for idx, entry in enumerate(entries):
        if entry.prefix == " ":
            reconciled.append(entry.file_line or "")
        elif entry.prefix == "+":
            if not entry.non_empty:
                reconciled.append(entry.text)
            else:
                added_indent = len(entry.text) - len(entry.text.lstrip(" "))
                new_indent = max(0, added_indent + _anchor_indent_delta(entries, idx))
                reconciled.append(" " * new_indent + entry.text.lstrip(" "))
    return reconciled


def find_unique_stripped_match(
    original_lines: list[str], change_lines: list[str]
) -> tuple[int, list[str], list[str]] | None:
    """Match change_lines by stripped text when unique and reconcile added indentation."""
    old_chunk, _ = split_old_new_chunk(change_lines)
    start_idx = _find_unique_stripped_start(original_lines, old_chunk)
    if start_idx is None:
        return None
    candidate = original_lines[start_idx : start_idx + len(old_chunk)]
    entries = _build_stripped_change_entries(change_lines, candidate)
    return start_idx, candidate, _reconcile_stripped_new_lines(entries)


def apply_update_change_lines(
    original_lines: list[str], change_lines: list[str], path_arg: str
) -> list[str]:
    """Apply a single update chunk against original_lines using exact or fuzzy matching."""
    if not change_lines:
        return list(original_lines)
    old_chunk, new_chunk = split_old_new_chunk(change_lines)
    preview = format_change_chunk_preview(change_lines)
    if not old_chunk:
        raise RuntimeError(
            "tool apply_patch failed to apply update chunk"
            f" (unsupported context-free insertion in {path_arg}; include at least one context or removal line; chunk: {preview})"
        )
    if old_chunk == new_chunk:
        return list(original_lines)
    start = find_chunk_start(original_lines, old_chunk, 0)
    if start >= 0:
        return original_lines[:start] + new_chunk + original_lines[start + len(old_chunk) :]
    matched = find_unique_indent_shifted_chunk(
        original_lines, old_chunk, new_chunk
    ) or find_unique_stripped_match(original_lines, change_lines)
    if matched is not None:
        start, old_chunk, new_chunk = matched
        return original_lines[:start] + new_chunk + original_lines[start + len(old_chunk) :]
    diff_text = format_chunk_mismatch_diff(original_lines, old_chunk)
    diff_msg = f"\n{diff_text}" if diff_text else ""
    raise PatchContextMismatch(
        "tool apply_patch failed to apply update chunk"
        f" (context mismatch in {path_arg}; expected chunk not found; chunk: {preview}){diff_msg}"
    )


def describe_patch_line_endings(text: str) -> str:
    """Summarize the line ending styles present in text."""
    endings = set(re.findall(r"\r\n|\r|\n", text))
    return (
        " + ".join(
            label
            for ending, label in (("\r\n", "CRLF"), ("\n", "LF"), ("\r", "CR"))
            if ending in endings
        )
        or "none"
    )


def apply_update_change_chunks(
    content: str, change_chunks: list[list[str]], path_arg: str, patch: str
) -> list[str]:
    """Apply all update chunks in order and enrich context-mismatch errors with EOL hints."""
    updated_lines = content.splitlines()
    try:
        for change_lines in change_chunks:
            updated_lines = apply_update_change_lines(updated_lines, change_lines, path_arg)
    except PatchContextMismatch as err:
        patch_endings = describe_patch_line_endings(patch)
        file_endings = describe_patch_line_endings(content)
        raise PatchContextMismatch(
            f"{err}\nLine endings: patch {patch_endings}, target {file_endings}. "
            "Matching compares line text after removing line endings. Check the diff for context changes."
        ) from None
    return updated_lines
