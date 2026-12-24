from __future__ import annotations

from dataclasses import dataclass

DEFAULT_ERROR_ANCHORS: tuple[str, ...] = (
    "Traceback (most recent call last):",
    "panic:",
    "fatal:",
    "FAILED",
    "FAIL:",
    "AssertionError",
    "ERROR",
)


@dataclass(frozen=True)
class LineMeta:
    text: str
    orig_start: int
    orig_end: int


@dataclass(frozen=True)
class PreviewExtractionResult:
    lines: list[str]
    range_summary: str
    omitted_lines: int


def truncate_line(line: str, max_width: int) -> str:
    """Clamp a single line to max_width with an explicit truncation indicator.

    If max_width <= 0 or len(line) <= max_width, returns line unchanged.
    For lines exceeding max_width, appends a marker indicating how many characters
    were truncated: '<prefix>... [N chars truncated]' such that the total length
    does not exceed max_width (where possible).
    """
    if max_width <= 0 or len(line) <= max_width:
        return line

    min_marker_len = len("... [1 chars truncated]")  # 23
    if max_width <= min_marker_len:
        if max_width >= 3:
            return line[: max_width - 3] + "..."
        return line[:max_width]

    omitted = len(line) - max_width + 25
    for _ in range(5):
        marker = f"... [{omitted} chars truncated]"
        target_prefix_len = max(0, max_width - len(marker))
        new_omitted = len(line) - target_prefix_len
        if new_omitted == omitted:
            break
        omitted = new_omitted

    marker = f"... [{omitted} chars truncated]"
    prefix_len = max(0, max_width - len(marker))
    return line[:prefix_len] + marker


def elide_duplicate_lines(items: list[LineMeta], min_repeat: int = 3) -> list[LineMeta]:
    """Collapse consecutive duplicate or near-identical lines."""
    if not items:
        return []

    result: list[LineMeta] = []
    current_text = items[0].text
    current_start = items[0].orig_start
    current_end = items[0].orig_end
    count = 1

    for item in items[1:]:
        if item.text.strip() == current_text.strip():
            count += 1
            current_end = item.orig_end
        else:
            if count >= min_repeat:
                rep_marker = (
                    f"{current_text} [repeated {count} times]"
                    if current_text
                    else f"[repeated {count} times]"
                )
                result.append(
                    LineMeta(
                        text=rep_marker,
                        orig_start=current_start,
                        orig_end=current_end,
                    )
                )
            else:
                for k in range(count):
                    line_no = current_start + k
                    result.append(LineMeta(text=current_text, orig_start=line_no, orig_end=line_no))
            current_text = item.text
            current_start = item.orig_start
            current_end = item.orig_end
            count = 1

    if count >= min_repeat:
        rep_marker = (
            f"{current_text} [repeated {count} times]"
            if current_text
            else f"[repeated {count} times]"
        )
        result.append(
            LineMeta(
                text=rep_marker,
                orig_start=current_start,
                orig_end=current_end,
            )
        )
    else:
        for k in range(count):
            line_no = current_start + k
            result.append(LineMeta(text=current_text, orig_start=line_no, orig_end=line_no))

    return result


def find_error_anchor_index(
    items: list[LineMeta], anchors: tuple[str, ...] = DEFAULT_ERROR_ANCHORS
) -> int | None:
    """Find the index of the first matching diagnostic anchor in priority order."""
    for anchor in anchors:
        for idx, item in enumerate(items):
            if anchor in item.text:
                return idx
    return None


def _omission_divider(
    start_line: int, end_line: int, *, scratch_rel_path: str | None = None
) -> str:
    count = end_line - start_line + 1
    unit = "line" if count == 1 else "lines"
    span = f"lines {start_line}..{end_line} omitted: {count} {unit}"
    return (
        f"--- [{span}; full output: {scratch_rel_path}] ---"
        if scratch_rel_path
        else f"--- [{span}] ---"
    )


def _extract_head(
    items: list[LineMeta], total_lines: int, preview_lines: int
) -> PreviewExtractionResult:
    slice_items = items[:preview_lines]
    if not slice_items:
        return PreviewExtractionResult(
            lines=[], range_summary="lines=0..0 of 0", omitted_lines=total_lines
        )
    last_end = slice_items[-1].orig_end
    omitted = max(0, total_lines - last_end)
    out_lines = [item.text for item in slice_items]
    return PreviewExtractionResult(
        lines=out_lines,
        range_summary=f"lines=1..{last_end} of {total_lines}",
        omitted_lines=omitted,
    )


def _extract_tail(
    items: list[LineMeta],
    total_lines: int,
    preview_lines: int,
    *,
    scratch_rel_path: str | None = None,
) -> PreviewExtractionResult:
    slice_items = items[-preview_lines:]
    if not slice_items:
        return PreviewExtractionResult(
            lines=[], range_summary="lines=0..0 of 0", omitted_lines=total_lines
        )
    first_start = slice_items[0].orig_start
    omitted = max(0, first_start - 1)
    out_lines: list[str] = []
    if omitted > 0:
        out_lines.append(_omission_divider(1, first_start - 1, scratch_rel_path=scratch_rel_path))
    out_lines.extend(item.text for item in slice_items)
    return PreviewExtractionResult(
        lines=out_lines,
        range_summary=f"lines={first_start}..{total_lines} of {total_lines}",
        omitted_lines=omitted,
    )


def _extract_head_tail(
    items: list[LineMeta],
    total_lines: int,
    preview_lines: int,
    head_lines: int,
    tail_lines: int,
    *,
    scratch_rel_path: str | None = None,
) -> PreviewExtractionResult:
    effective_head = min(head_lines, preview_lines)
    effective_tail = min(tail_lines, max(0, preview_lines - effective_head))

    if effective_tail == 0:
        return _extract_head(items, total_lines, preview_lines)
    if effective_head == 0:
        return _extract_tail(items, total_lines, effective_tail, scratch_rel_path=scratch_rel_path)

    head_items = items[:effective_head]
    tail_items = items[-effective_tail:]
    head_end = head_items[-1].orig_end
    tail_start = tail_items[0].orig_start
    omitted = max(0, tail_start - head_end - 1)

    out_lines = [item.text for item in head_items]
    if omitted > 0:
        out_lines.append(
            _omission_divider(head_end + 1, tail_start - 1, scratch_rel_path=scratch_rel_path)
        )
    out_lines.extend(item.text for item in tail_items)

    range_summary = (
        f"lines=1..{head_end},{tail_start}..{total_lines} of {total_lines}"
        if omitted > 0
        else f"lines=1..{total_lines} of {total_lines}"
    )
    return PreviewExtractionResult(
        lines=out_lines,
        range_summary=range_summary,
        omitted_lines=omitted,
    )


def _extract_error_focus(
    items: list[LineMeta],
    total_lines: int,
    preview_lines: int,
    head_lines: int,
    tail_lines: int,
    *,
    scratch_rel_path: str | None = None,
) -> PreviewExtractionResult:
    anchor_idx = find_error_anchor_index(items)
    if anchor_idx is None:
        return _extract_head_tail(
            items,
            total_lines,
            preview_lines,
            head_lines,
            tail_lines,
            scratch_rel_path=scratch_rel_path,
        )

    lead_lines = 5
    start_idx = max(0, anchor_idx - lead_lines)
    end_idx = min(len(items), start_idx + preview_lines)
    if (end_idx - start_idx) < preview_lines and start_idx > 0:
        start_idx = max(0, end_idx - preview_lines)

    slice_items = items[start_idx:end_idx]
    slice_start = slice_items[0].orig_start
    slice_end = slice_items[-1].orig_end

    out_lines: list[str] = []
    omitted_before = max(0, slice_start - 1)
    if omitted_before > 0:
        out_lines.append(_omission_divider(1, slice_start - 1, scratch_rel_path=scratch_rel_path))
    out_lines.extend(item.text for item in slice_items)
    omitted_after = max(0, total_lines - slice_end)
    if omitted_after > 0:
        out_lines.append(
            _omission_divider(slice_end + 1, total_lines, scratch_rel_path=scratch_rel_path)
        )

    return PreviewExtractionResult(
        lines=out_lines,
        range_summary=f"lines={slice_start}..{slice_end} of {total_lines}",
        omitted_lines=omitted_before + omitted_after,
    )


def _extract_head_shuf_tail(
    items: list[LineMeta],
    total_lines: int,
    preview_lines: int,
    *,
    scratch_rel_path: str | None = None,
) -> PreviewExtractionResult:
    n_items = len(items)
    head_budget = min(5, preview_lines // 3)
    tail_budget = min(5, preview_lines // 3)
    mid_budget = max(0, preview_lines - head_budget - tail_budget)

    chosen_indices: set[int] = set(range(min(head_budget, n_items)))
    chosen_indices.update(range(max(0, n_items - tail_budget), n_items))

    mid_start = head_budget
    mid_end = max(mid_start, n_items - tail_budget)
    mid_total = mid_end - mid_start

    if mid_total > 0 and mid_budget > 0:
        step = mid_total / mid_budget
        for step_i in range(mid_budget):
            chosen_indices.add(mid_start + int(step_i * step))

    sorted_indices = sorted(chosen_indices)
    if not sorted_indices:
        return _extract_head(items, total_lines, preview_lines)

    # Group into contiguous segments
    segments: list[list[LineMeta]] = []
    current_segment: list[LineMeta] = [items[sorted_indices[0]]]
    prev_idx = sorted_indices[0]

    for idx in sorted_indices[1:]:
        if idx == prev_idx + 1:
            current_segment.append(items[idx])
        else:
            segments.append(current_segment)
            current_segment = [items[idx]]
        prev_idx = idx
    segments.append(current_segment)

    out_lines: list[str] = []
    range_parts: list[str] = []
    total_omitted = 0

    first_start = segments[0][0].orig_start
    if first_start > 1:
        out_lines.append(_omission_divider(1, first_start - 1, scratch_rel_path=scratch_rel_path))
        total_omitted += first_start - 1

    for i, seg in enumerate(segments):
        seg_start = seg[0].orig_start
        seg_end = seg[-1].orig_end
        range_parts.append(f"{seg_start}..{seg_end}" if seg_start != seg_end else str(seg_start))
        out_lines.extend(item.text for item in seg)

        if i < len(segments) - 1:
            next_start = segments[i + 1][0].orig_start
            gap = next_start - seg_end - 1
            if gap > 0:
                out_lines.append(
                    _omission_divider(
                        seg_end + 1, next_start - 1, scratch_rel_path=scratch_rel_path
                    )
                )
                total_omitted += gap

    last_end = segments[-1][-1].orig_end
    if last_end < total_lines:
        out_lines.append(
            _omission_divider(last_end + 1, total_lines, scratch_rel_path=scratch_rel_path)
        )
        total_omitted += total_lines - last_end

    range_summary = f"lines={','.join(range_parts)} of {total_lines}"
    return PreviewExtractionResult(
        lines=out_lines,
        range_summary=range_summary,
        omitted_lines=total_omitted,
    )


def _apply_preview_caps(
    res: PreviewExtractionResult,
    *,
    max_line_width: int,
    max_preview_bytes: int,
) -> PreviewExtractionResult:
    if not res.lines:
        return res

    truncated_lines: list[str] = []
    for line in res.lines:
        if line.startswith("--- [") and line.endswith("] ---"):
            truncated_lines.append(line)
        else:
            truncated_lines.append(truncate_line(line, max_line_width))

    if max_preview_bytes <= 0:
        return PreviewExtractionResult(
            lines=truncated_lines,
            range_summary=res.range_summary,
            omitted_lines=res.omitted_lines,
        )

    total_bytes = sum(len(l.encode("utf-8")) for l in truncated_lines) + len(truncated_lines)
    if total_bytes <= max_preview_bytes:
        return PreviewExtractionResult(
            lines=truncated_lines,
            range_summary=res.range_summary,
            omitted_lines=res.omitted_lines,
        )

    divider = f"--- [preview capped at {max_preview_bytes} bytes] ---"
    divider_bytes = len(divider.encode("utf-8")) + 1
    budget = max(0, max_preview_bytes - divider_bytes)

    capped_lines: list[str] = []
    current_bytes = 0
    omitted_from_preview = 0

    for idx, line in enumerate(truncated_lines):
        line_bytes = len(line.encode("utf-8")) + 1
        if current_bytes + line_bytes > budget:
            if not capped_lines:
                first_budget = max(10, budget - 1)
                capped_lines.append(truncate_line(line, first_budget))
                omitted_from_preview = len(truncated_lines) - (idx + 1)
            else:
                omitted_from_preview = len(truncated_lines) - idx
            break
        capped_lines.append(line)
        current_bytes += line_bytes

    capped_lines.append(divider)
    new_omitted_lines = res.omitted_lines + omitted_from_preview

    return PreviewExtractionResult(
        lines=capped_lines,
        range_summary=res.range_summary,
        omitted_lines=new_omitted_lines,
    )


def extract_spill_preview(
    raw_lines: list[str],
    *,
    mode: str = "head_tail",
    preview_lines: int = 30,
    head_lines: int = 10,
    tail_lines: int = 20,
    elide_duplicates: bool = True,
    max_line_width: int = 0,
    max_preview_bytes: int = 4000,
    scratch_rel_path: str | None = None,
) -> PreviewExtractionResult:
    """Extract an in-transcript preview according to the requested strategy."""
    total_lines = len(raw_lines)
    if total_lines == 0:
        return _apply_preview_caps(
            PreviewExtractionResult(lines=[], range_summary="lines=0..0 of 0", omitted_lines=0),
            max_line_width=max_line_width,
            max_preview_bytes=max_preview_bytes,
        )

    items = [
        LineMeta(text=line, orig_start=i + 1, orig_end=i + 1) for i, line in enumerate(raw_lines)
    ]

    if elide_duplicates:
        items = elide_duplicate_lines(items)

    if len(items) <= preview_lines:
        out_lines = [item.text for item in items]
        omitted = max(0, total_lines - len(raw_lines))
        base_res = PreviewExtractionResult(
            lines=out_lines,
            range_summary=f"lines=1..{total_lines} of {total_lines}",
            omitted_lines=omitted,
        )
    else:
        mode_normalized = mode.lower().strip()
        if mode_normalized == "head":
            base_res = _extract_head(items, total_lines, preview_lines)
        elif mode_normalized == "tail":
            base_res = _extract_tail(
                items, total_lines, preview_lines, scratch_rel_path=scratch_rel_path
            )
        elif mode_normalized == "error_focus":
            base_res = _extract_error_focus(
                items,
                total_lines,
                preview_lines,
                head_lines,
                tail_lines,
                scratch_rel_path=scratch_rel_path,
            )
        elif mode_normalized == "head_shuf_tail":
            base_res = _extract_head_shuf_tail(
                items, total_lines, preview_lines, scratch_rel_path=scratch_rel_path
            )
        else:
            base_res = _extract_head_tail(
                items,
                total_lines,
                preview_lines,
                head_lines,
                tail_lines,
                scratch_rel_path=scratch_rel_path,
            )

    return _apply_preview_caps(
        base_res,
        max_line_width=max_line_width,
        max_preview_bytes=max_preview_bytes,
    )


def parse_spill_spec(
    spill: object = None,
    *,
    threshold_lines: object = None,
    spill_mode: object = None,
    tool_name: str = "tool",
) -> tuple[int | None, str | None]:
    """Parse call-time spillage options into (threshold_lines, spill_mode)."""
    parsed_threshold: int | None = None
    parsed_mode: str | None = None

    if threshold_lines is not None:
        if (
            isinstance(threshold_lines, bool)
            or not isinstance(threshold_lines, int)
            or threshold_lines <= 0
        ):
            raise RuntimeError(
                f"invalid arguments for tool {tool_name}: threshold_lines must be a positive int"
            )
        parsed_threshold = threshold_lines

    if spill_mode is not None:
        if not isinstance(spill_mode, str) or not spill_mode.strip():
            raise RuntimeError(
                f"invalid arguments for tool {tool_name}: spill_mode must be a non-empty string"
            )
        parsed_mode = spill_mode.strip()

    if spill is not None:
        if not isinstance(spill, str) or not spill.strip():
            raise RuntimeError(
                f"invalid arguments for tool {tool_name}: spill must be a non-empty string"
            )
        raw = spill.strip()
        if raw.startswith(">"):
            num_part = raw[1:].strip()
            if not num_part.isdigit() or int(num_part) <= 0:
                raise RuntimeError(
                    f"invalid arguments for tool {tool_name}: spill threshold must be a positive int"
                )
            if parsed_threshold is None:
                parsed_threshold = int(num_part)
        elif "@" in raw:
            mode_part, thresh_part = raw.split("@", 1)
            mode_part = mode_part.strip()
            thresh_part = thresh_part.strip()
            if not mode_part:
                raise RuntimeError(
                    f"invalid arguments for tool {tool_name}: spill mode must be non-empty"
                )
            if not thresh_part.isdigit() or int(thresh_part) <= 0:
                raise RuntimeError(
                    f"invalid arguments for tool {tool_name}: spill threshold must be a positive int"
                )
            if parsed_mode is None:
                parsed_mode = mode_part
            if parsed_threshold is None:
                parsed_threshold = int(thresh_part)
        elif raw.isdigit():
            val = int(raw)
            if val <= 0:
                raise RuntimeError(
                    f"invalid arguments for tool {tool_name}: spill threshold must be a positive int"
                )
            if parsed_threshold is None:
                parsed_threshold = val
        else:
            if parsed_mode is None:
                parsed_mode = raw

    return parsed_threshold, parsed_mode
