"""Inert block condensation, reference resolution, and report reference expansion."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..tools_cluster.search_paths import normalize_workspace_path
from .output_watch import output_watch

_FENCED_REF_PATTERN = re.compile(
    r'(?ms)^(`{3,})([^\n]*block_id="?([a-zA-Z0-9_-]+)"?[^\n]*)\n\(ref:\s*([^\s)]+)\)\n\1$'
)
_STANDALONE_REF_PATTERN = re.compile(
    r"^\s*(?:\(ref:\s*([^\s)]+)\)|ref:\s*([^\s)]+)|([a-zA-Z0-9_./@+-]+:\d+-\d+))\s*$"
)


def condense_inert_blocks(content: str) -> str:
    """Condense inert fenced output blocks that have a block_id to an unexpanded reference."""
    pattern = re.compile(r'(?ms)^(`{3,})([^\n]*block_id="?([a-zA-Z0-9_-]+)"?[^\n]*)\n(.*?)\n\1$')

    def repl(match: re.Match[str]) -> str:
        fence, header, block_id, body = (
            match.group(1),
            match.group(2),
            match.group(3),
            match.group(4),
        )
        stripped = body.strip()
        if stripped == f"(ref: {block_id})" or stripped.startswith(f"(ref: {block_id}:"):
            return match.group(0)
        if "lines=" in header or ".toas/scratch/" in header:
            return match.group(0)
        return f"{fence}{header}\n(ref: {block_id})\n{fence}"

    return pattern.sub(repl, content)


def _safe_existing_file(target: str, workspace_root: Path | None) -> Path | None:
    """Return existing file Path only when target is a plausible single-line path."""
    if "\n" in target or "\r" in target or "\x00" in target or len(target.encode("utf-8")) > 4096:
        return None
    target_path = (workspace_root / target) if workspace_root else Path(target)
    if any(len(part.encode("utf-8")) > 255 for part in target_path.parts):
        return None
    return target_path if target_path.is_file() else None


@dataclass(frozen=True)
class ReferenceSource:
    text: str
    path: str
    kind: str
    language: str | None = None


def _load_reference_source(
    target: str,
    block_id: str | None,
    bodies: dict[str, str],
    full_blocks: dict[str, str],
    *,
    workspace_root: Path | None,
    ranged: bool,
) -> ReferenceSource | None:
    from ..tools_cluster.rendering import infer_fence_language

    if block_id:
        if block_id in bodies:
            header = full_blocks.get(block_id, "").partition("\n")[0]
            language_match = re.match(r"^`+([a-zA-Z0-9_-]+)", header)
            kind_match = re.search(r'kind="?([a-zA-Z0-9_-]+)"?', header)
            return ReferenceSource(
                bodies[block_id],
                target,
                kind_match.group(1) if kind_match else "result",
                language_match.group(1) if language_match else None,
            )
        scratch_path = f".toas/scratch/{block_id}.txt"
        scratch_file = (workspace_root or Path()) / scratch_path
        if scratch_file.is_file():
            text = (
                scratch_file.read_bytes()
                .decode("utf-8", errors="replace")
                .replace("\r\r\n", "\n")
                .replace("\r\n", "\n")
                .replace("\r", "\n")
            )
            return ReferenceSource(text, target if ranged else scratch_path, "result")
        if ranged:
            return None

    file_path = _safe_existing_file(target, workspace_root)
    if file_path is None:
        return None
    path = normalize_workspace_path(target, resolved_path=file_path, workspace_root=workspace_root)
    return ReferenceSource(
        file_path.read_text(encoding="utf-8"),
        path,
        "file",
        infer_fence_language(path) if ranged else None,
    )


def _render_resolved_source(
    source: ReferenceSource,
    block_id: str | None,
    range_match: re.Match[str] | None,
) -> str:
    from ..tools_cluster.rendering import SpillRequest, get_active_spill_policy, render_import_block

    if not range_match:
        spill = SpillRequest(
            threshold_lines=get_active_spill_policy().resolve_profile("bounded").threshold_lines
        )
        return render_import_block(
            content=source.text,
            path=source.path,
            kind=source.kind,
            block_id=block_id if source.kind == "result" else None,
            spill=spill,
            single_turn_ephemeral=True,
        )

    start_line, end_line = int(range_match.group(2)), int(range_match.group(3))
    lines = source.text.splitlines(keepends=True)
    first, last = max(1, start_line), min(len(lines), end_line)
    sliced_content = "".join(lines[first - 1 : last]) if first <= last else ""
    return render_import_block(
        content=sliced_content,
        path=source.path,
        kind=source.kind,
        language=source.language,
        line_start=start_line,
        line_end=end_line,
        source="workspace",
        single_turn_ephemeral=True,
    )


def _resolve_reference_target(
    ref_str: str,
    blocks_by_id: dict[str, str],
    full_blocks_by_id: dict[str, str] | None = None,
    workspace_root: Path | None = None,
) -> str | None:
    clean_ref = ref_str.strip()
    if clean_ref.startswith("(ref:") and clean_ref.endswith(")"):
        clean_ref = clean_ref[5:-1].strip()
    range_match = re.match(r"^(.*?):(\d+)-(\d+)$", clean_ref)
    target = range_match.group(1).strip() if range_match else clean_ref
    scratch_m = re.match(r"^(?:\.toas/)?scratch/(ib_[a-zA-Z0-9_-]+)\.txt$", target)
    block_id = scratch_m.group(1) if scratch_m else (target if target.startswith("ib_") else None)
    full_blocks = full_blocks_by_id or {}

    if not range_match and block_id:
        existing = full_blocks.get(block_id, blocks_by_id.get(block_id))
        if existing is not None:
            return existing
    source = _load_reference_source(
        target,
        block_id,
        blocks_by_id,
        full_blocks,
        workspace_root=workspace_root,
        ranged=bool(range_match),
    )
    if source is None:
        return None
    # A workspace reference can reopen a raw explicit redirect. Protect the
    # whole source before slicing and never reuse the raw artifact's identity.
    protected, scan = output_watch().scan(source.text)
    if scan.blocked:
        return f"[ERROR] {scan.notice()}"
    if scan.labels:
        source = replace(source, text=protected)
        block_id = None
    rendered = _render_resolved_source(source, block_id, range_match)
    return f"{rendered}\n[WARN] {scan.notice()}" if scan.labels else rendered


@dataclass(frozen=True)
class _ExpandPassContext:
    blocks_by_id: dict[str, str]
    full_blocks_by_id: dict[str, str] | None
    workspace_root: Path | None
    seen_ids: set[str]


def _expand_fenced_refs(content: str, ctx: _ExpandPassContext) -> tuple[str, bool]:
    matched = False

    def repl_fenced(match: re.Match[str]) -> str:
        nonlocal matched
        fence, header, block_id, ref_target = (
            match.group(1),
            match.group(2),
            match.group(3),
            match.group(4),
        )
        if "lines=" in header or ".toas/scratch/" in header:
            return match.group(0)
        if block_id in ctx.seen_ids or ref_target in ctx.seen_ids:
            return match.group(0)
        if ":" in ref_target:
            resolved = _resolve_reference_target(
                ref_target, ctx.blocks_by_id, ctx.full_blocks_by_id, ctx.workspace_root
            )
            if resolved is not None:
                matched = True
                ctx.seen_ids.add(ref_target)
                return resolved
        body = ctx.blocks_by_id.get(block_id)
        if body is not None:
            matched = True
            ctx.seen_ids.add(block_id)
            return f"{fence}{header}\n{body}\n{fence}"
        resolved = _resolve_reference_target(
            ref_target, ctx.blocks_by_id, ctx.full_blocks_by_id, ctx.workspace_root
        )
        if resolved is not None:
            matched = True
            ctx.seen_ids.add(ref_target)
            return resolved
        return match.group(0)

    return _FENCED_REF_PATTERN.sub(repl_fenced, content), matched


def _expand_standalone_refs(content: str, ctx: _ExpandPassContext) -> tuple[str, bool]:
    matched = False

    def repl_standalone(match: re.Match[str]) -> str:
        nonlocal matched
        ref_target = match.group(1) or match.group(2) or match.group(3)
        if ref_target in ctx.seen_ids:
            return match.group(0)
        resolved = _resolve_reference_target(
            ref_target, ctx.blocks_by_id, ctx.full_blocks_by_id, ctx.workspace_root
        )
        if resolved is not None:
            matched = True
            ctx.seen_ids.add(ref_target)
            return resolved
        return match.group(0)

    return _STANDALONE_REF_PATTERN.sub(repl_standalone, content), matched


def expand_inert_blocks(
    content: str,
    blocks_by_id: dict[str, str],
    full_blocks_by_id: dict[str, str] | None = None,
    *,
    workspace_root: Path | None = None,
    max_depth: int = 5,
) -> str:
    """Expand unexpanded block references when the full block body or full block is available."""
    current = content
    ctx = _ExpandPassContext(blocks_by_id, full_blocks_by_id, workspace_root, set())
    has_standalone_sources = bool(full_blocks_by_id or blocks_by_id or workspace_root)

    for _ in range(max_depth):
        current, fenced_matched = _expand_fenced_refs(current, ctx)
        standalone_matched = False
        if has_standalone_sources:
            current, standalone_matched = _expand_standalone_refs(current, ctx)
        if not fenced_matched and not standalone_matched:
            break

    return current


def _expand_report_references(
    report_str: str,
    records: list[dict[str, Any]],
    events_path: Path,
) -> str:
    references = StateReferences.from_sources(events_path, records)
    expanded = references.expand(report_str)
    if expanded != report_str:
        return expanded

    out_lines: list[str] = []
    in_fence = False
    for line in report_str.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            out_lines.append(line)
        elif not in_fence and (match := _STANDALONE_REF_PATTERN.match(stripped)):
            target = match.group(1) or match.group(2) or match.group(3)
            resolved = references.resolve(target) if target else None
            if resolved is not None:
                out_lines.append(resolved + ("\n" if not resolved.endswith("\n") else ""))
            else:
                out_lines.append(line)
        else:
            out_lines.append(line)
    return "".join(out_lines)


def _index_inert_blocks(text_or_records: Any) -> dict[str, tuple[str, str]]:
    blocks: dict[str, tuple[str, str]] = {}
    pattern = re.compile(r'(?ms)^(`{3,})[^\n]*block_id="?([a-zA-Z0-9_-]+)"?[^\n]*\n(.*?)\n\1$')

    def scan(val: Any) -> None:
        if isinstance(val, str):
            for match in pattern.finditer(val):
                block_id, body = match.group(2), match.group(3)
                if not body.strip().startswith(f"(ref: {block_id})"):
                    blocks[block_id] = (body, match.group(0))
        elif isinstance(val, dict):
            for value in val.values():
                scan(value)
        elif isinstance(val, (list, tuple)):
            for item in val:
                scan(item)

    scan(text_or_records)
    return blocks


def extract_inert_blocks_by_id(
    text_or_records: Any, *, full_blocks: bool = False
) -> dict[str, str]:
    """Index non-reference inert block bodies (or full blocks) by block_id from text, records, or structures."""
    return {
        key: pair[int(full_blocks)] for key, pair in _index_inert_blocks(text_or_records).items()
    }


@dataclass(frozen=True)
class StateReferences:
    """Consistent reference contents and headers from the selected history and authored transcript."""

    bodies: dict[str, str]
    full_blocks: dict[str, str]
    workspace_root: Path

    @classmethod
    def from_sources(
        cls, events_path: str | Path, records: list[dict], session_text: str | None = None
    ) -> StateReferences:
        blocks = _index_inert_blocks([records, session_text])
        events_file = Path(events_path)
        workspace_root = (
            events_file.parent.parent if events_file.parent.name == ".toas" else events_file.parent
        )
        return cls(
            {key: body for key, (body, _) in blocks.items()},
            {key: full for key, (_, full) in blocks.items()},
            workspace_root,
        )

    def resolve(self, target: str) -> str | None:
        return _resolve_reference_target(target, self.bodies, self.full_blocks, self.workspace_root)

    def expand(self, value: Any) -> Any:
        if isinstance(value, dict):
            expanded = {}
            for key, item in value.items():
                if key == "ref" and isinstance(item, str):
                    resolved = self.resolve(item)
                    if resolved is not None and len(value) == 1:
                        return resolved
                    expanded[key] = resolved if resolved is not None else item
                else:
                    expanded[key] = self.expand(item)
            return expanded
        if isinstance(value, list):
            return [self.expand(item) for item in value]
        if isinstance(value, str):
            return expand_inert_blocks(
                value, self.bodies, self.full_blocks, workspace_root=self.workspace_root
            )
        return value
