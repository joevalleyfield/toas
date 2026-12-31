from __future__ import annotations

_ADD_MARKERS = frozenset({"+"})
_CHUNK_ALLOWED_MARKERS = frozenset({" ", "+", "-"})
_CHUNK_DIFF_MARKERS = frozenset({"+", "-"})


def _render_hunk_lines(hunk: dict) -> list[str]:
    kind = hunk.get("kind")
    path = hunk.get("path", "")
    if kind == "add":
        return [f"*** Add File: {path}", *(f"+{line}" for line in hunk.get("lines", []))]
    if kind == "delete":
        return [f"*** Delete File: {path}"]
    if kind == "update":
        lines = [f"*** Update File: {path}"]
        if move_to := hunk.get("move_to"):
            lines.append(f"*** Move to: {move_to}")
        for chunk in hunk.get("change_chunks", []):
            lines.extend(["@@", *chunk])
        return lines
    raise RuntimeError(f"invalid apply_patch hunk kind: {kind}")


def render_apply_patch_hunks(hunks: list[dict]) -> str:
    """Render structured apply_patch hunks back into patch text."""
    lines = ["*** Begin Patch"]
    for hunk in hunks:
        lines.extend(_render_hunk_lines(hunk))
    lines.append("*** End Patch")
    return "\n".join(lines) + "\n"


def _strip_shifted_marker_indent(
    lines: list[str],
    *,
    allowed_markers: frozenset[str],
    diff_markers: frozenset[str],
) -> list[str]:
    if not lines or any(line and line[0] in diff_markers for line in lines):
        return lines
    non_empty = [line for line in lines if line.strip()]
    if not non_empty:
        return lines
    first_indent = len(non_empty[0]) - len(non_empty[0].lstrip(" "))
    for k in range(1, first_indent + 1):
        prefix = " " * k
        if all(
            len(line) > k and line[:k] == prefix and line[k] in allowed_markers
            for line in non_empty
        ) and any(line[k] in diff_markers for line in non_empty):
            return [line[k:] if len(line) >= k else "" for line in lines]
    return lines


def _strip_patch_envelope(patch: str) -> list[str]:
    raw_lines = patch.splitlines()
    while raw_lines and not raw_lines[0].strip():
        raw_lines.pop(0)
    while raw_lines and not raw_lines[-1].strip():
        raw_lines.pop()

    if not raw_lines or raw_lines[0].lstrip() != "*** Begin Patch":
        raise RuntimeError(
            "invalid arguments for tool apply_patch: patch must start with '*** Begin Patch'"
        )
    if raw_lines[-1].lstrip() != "*** End Patch":
        raise RuntimeError(
            "invalid arguments for tool apply_patch: patch must end with '*** End Patch'"
        )

    non_blank = [line for line in raw_lines if line.strip()]
    common_indent = min(len(line) - len(line.lstrip(" ")) for line in non_blank)
    if common_indent > 0:
        return [line[common_indent:] if len(line) >= common_indent else "" for line in raw_lines]
    return raw_lines


def _finalize_update_chunk(raw_lines: list[str]) -> list[str]:
    norm_chunk = _strip_shifted_marker_indent(
        raw_lines,
        allowed_markers=_CHUNK_ALLOWED_MARKERS,
        diff_markers=_CHUNK_DIFF_MARKERS,
    )
    for line in norm_chunk:
        if line and line[0] not in _CHUNK_ALLOWED_MARKERS:
            raise RuntimeError("invalid apply_patch update hunk: expected context/add/remove lines")
    return norm_chunk


def _parse_add_hunk(lines: list[str], start: int, end: int, filename: str) -> tuple[dict, int]:
    idx = start
    raw_add_lines: list[str] = []
    while idx < end and not lines[idx].lstrip().startswith("*** "):
        raw_add_lines.append(lines[idx])
        idx += 1
    norm_lines = _strip_shifted_marker_indent(
        raw_add_lines,
        allowed_markers=_ADD_MARKERS,
        diff_markers=_ADD_MARKERS,
    )
    add_lines: list[str] = []
    for cur in norm_lines:
        if not cur.startswith("+"):
            raise RuntimeError("invalid apply_patch add hunk: expected '+' lines only")
        add_lines.append(cur[1:])
    return {"kind": "add", "path": filename, "lines": add_lines}, idx


def _parse_update_hunk(lines: list[str], start: int, end: int, filename: str) -> tuple[dict, int]:
    idx = start
    move_to: str | None = None
    if idx < end and lines[idx].lstrip().startswith("*** Move to: "):
        move_to = lines[idx].lstrip()[len("*** Move to: ") :].strip()
        idx += 1
    change_chunks: list[list[str]] = []
    current_chunk_raw: list[str] = []
    while idx < end and not lines[idx].lstrip().startswith("*** "):
        cur = lines[idx]
        if cur.lstrip().startswith("@@"):
            if current_chunk_raw:
                change_chunks.append(_finalize_update_chunk(current_chunk_raw))
                current_chunk_raw = []
        else:
            current_chunk_raw.append(cur)
        idx += 1
    if current_chunk_raw:
        change_chunks.append(_finalize_update_chunk(current_chunk_raw))
    return {
        "kind": "update",
        "path": filename,
        "move_to": move_to,
        "change_chunks": change_chunks,
    }, idx


def parse_apply_patch_hunks(patch: str) -> list[dict]:
    """Parse an apply_patch envelope into structured hunk dicts."""
    lines = _strip_patch_envelope(patch)
    hunks: list[dict] = []
    idx = 1
    end = len(lines) - 1
    while idx < end:
        line = lines[idx]
        line_lstrip = line.lstrip()
        if line_lstrip.startswith("*** Add File: "):
            hunk, idx = _parse_add_hunk(
                lines, idx + 1, end, line_lstrip[len("*** Add File: ") :].strip()
            )
        elif line_lstrip.startswith("*** Delete File: "):
            hunk = {"kind": "delete", "path": line_lstrip[len("*** Delete File: ") :].strip()}
            idx += 1
        elif line_lstrip.startswith("*** Update File: "):
            hunk, idx = _parse_update_hunk(
                lines, idx + 1, end, line_lstrip[len("*** Update File: ") :].strip()
            )
        else:
            raise RuntimeError(f"invalid apply_patch hunk header: {line}")
        hunks.append(hunk)

    if not hunks:
        raise RuntimeError(
            "invalid arguments for tool apply_patch: patch must include at least one hunk"
        )
    return hunks
