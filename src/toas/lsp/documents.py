"""In-memory document shadow, incremental edits, RUN markers, and outline symbols."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..runtime.intention_outline import build_transcript_outline


@dataclass
class DocumentState:
    """Tracked LSP text document state."""

    uri: str
    text: str
    version: int
    last_change_ts: float = 0.0
    expected_self_text: str | None = None


def apply_incremental_change(text: str, change: dict[str, Any]) -> str:
    """Apply an LSP TextDocumentContentChangeEvent (incremental or full)."""
    change_range = change.get("range")
    if not isinstance(change_range, dict):
        return str(change["text"])
    lines = text.splitlines(keepends=True)
    start = _position_to_offset(lines, len(text), change_range["start"])
    end = _position_to_offset(lines, len(text), change_range["end"])
    return text[:start] + str(change["text"]) + text[end:]


def _position_to_offset(lines: list[str], total_len: int, pos: dict[str, int]) -> int:
    line_idx = int(pos["line"])
    char_idx = int(pos["character"])
    if line_idx >= len(lines):
        return total_len
    line = lines[line_idx]
    prefix = line.encode("utf-16-le")[: char_idx * 2].decode("utf-16-le", errors="ignore")
    return sum(len(line) for line in lines[:line_idx]) + len(prefix)


def find_run_region(text: str, run_id: str) -> tuple[int, int] | None:
    """Locate 0-based (start_line, end_line) of `## TOAS:RUN <run_id>`..`## /TOAS:RUN <run_id>`."""
    start_marker = f"## TOAS:RUN {run_id}"
    end_marker = f"## /TOAS:RUN {run_id}"
    start_idx: int | None = None
    for idx, line in enumerate(text.splitlines()):
        stripped = line.strip()
        if stripped == start_marker:
            start_idx = idx
        elif stripped == end_marker and start_idx is not None:
            return start_idx, idx
    return None


def make_recovery_edit(text: str, transcript: str) -> dict[str, Any]:
    """Replace an exact submitted document through its real UTF-16 EOF."""
    last_line = text.split("\n")[-1]
    return {
        "range": {
            "start": {"line": 0, "character": 0},
            "end": {"line": text.count("\n"), "character": len(last_line.encode("utf-16-le")) // 2},
        },
        "newText": transcript,
    }


def make_append_run_edit(
    text: str, run_id: str, *, after_line: int | None = None
) -> dict[str, Any]:
    """Build an LSP TextEdit inserting an empty RUN region at EOF or after `after_line` (0-based)."""
    lines = text.splitlines()
    if after_line is not None and after_line < len(lines) - 1:
        insert_line = max(0, after_line + 1)
        return {
            "range": {
                "start": {"line": insert_line, "character": 0},
                "end": {"line": insert_line, "character": 0},
            },
            "newText": f"\n## TOAS:RUN {run_id}\n## /TOAS:RUN {run_id}\n\n",
        }
    end_line = len(lines)
    prefix = ""
    if text and not text.endswith("\n"):
        prefix = "\n\n"
    elif text.endswith("\n") and not text.endswith("\n\n"):
        prefix = "\n"
    return {
        "range": {
            "start": {"line": end_line, "character": 0},
            "end": {"line": end_line, "character": 0},
        },
        "newText": f"{prefix}## TOAS:RUN {run_id}\n## /TOAS:RUN {run_id}\n",
    }


def make_replace_run_body_edit(text: str, run_id: str, body: str) -> dict[str, Any] | None:
    """Build an LSP TextEdit replacing lines strictly between RUN start and end markers."""
    region = find_run_region(text, run_id)
    if region is None:
        return None
    start_idx, end_idx = region
    normalized = body if (not body or body.endswith("\n")) else f"{body}\n"
    return {
        "range": {
            "start": {"line": start_idx + 1, "character": 0},
            "end": {"line": end_idx, "character": 0},
        },
        "newText": normalized,
    }


def make_finalize_run_edit(text: str, run_id: str, final_text: str) -> dict[str, Any] | None:
    """Build an LSP TextEdit replacing the entire RUN marker block with finalized transcript text."""
    region = find_run_region(text, run_id)
    if region is None:
        return None
    start_idx, end_idx = region
    lines = text.splitlines()
    end_line = end_idx + 1 if end_idx + 1 <= len(lines) else end_idx
    normalized = final_text if (not final_text or final_text.endswith("\n")) else f"{final_text}\n"
    return {
        "range": {
            "start": {"line": start_idx, "character": 0},
            "end": {"line": end_line, "character": 0},
        },
        "newText": normalized,
    }


def _mask_run_regions(text: str) -> str:
    """Blank out `## TOAS:RUN`..`## /TOAS:RUN` blocks while preserving line indices."""
    out: list[str] = []
    in_run = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("## TOAS:RUN "):
            in_run = True
        if in_run:
            out.append("\n" if line.endswith("\n") else "")
            if stripped.startswith("## /TOAS:RUN "):
                in_run = False
        else:
            out.append(line)
    return "".join(out)


def build_document_symbols(text: str) -> list[dict[str, Any]]:
    """Project TOAS's transcript outline into LSP DocumentSymbol objects."""
    lines = text.splitlines()
    if not lines:
        return []
    try:
        outline = build_transcript_outline(_mask_run_regions(text))
    except ValueError:
        return []
    items = outline.get("items")
    symbols: list[dict[str, Any]] = []
    for item in items if isinstance(items, list) else ():
        start_ln = max(0, min(len(lines) - 1, int(item["start_line"]) - 1))
        end_ln = max(start_ln, min(len(lines) - 1, int(item["end_line"]) - 1))
        symbols.append(
            {
                "name": str(item.get("display_line") or item.get("label") or "turn"),
                "detail": str(item.get("handle_span", "")),
                "kind": 12,
                "range": {
                    "start": {"line": start_ln, "character": 0},
                    "end": {"line": end_ln, "character": len(lines[end_ln])},
                },
                "selectionRange": {
                    "start": {"line": start_ln, "character": 0},
                    "end": {"line": start_ln, "character": len(lines[start_ln])},
                },
            }
        )
    return symbols
