"""Source-preserving retry and staged-remainder projections for mixed plans."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import yaml

from ..graph_message_edges import POLICY_OVERLAY_RE, POLICY_OVERLAY_START
from ..yaml_loader import safe_load_yaml
from .executable_fence_lanes import parse_fence_plan
from .fence_activation import FenceActivation, classify_fence_activation
from .markdown_fence import (
    MarkdownFence,
    scan_block_reference_fences,
    scan_markdown_fences,
    scan_visible_staged_fences,
    sized_backtick_fence,
)
from .toolset_fence_lanes import (
    _find_staged_python_toolset_fence,
    extract_staged_python_toolset_plan,
    is_toolset_fence,
    python_toolset_self_contained_fence,
    referenced_block_fences,
    render_python_toolset_calls,
    render_python_toolset_slice,
)


@dataclass(frozen=True)
class RecoveryRenderOptions:
    """Optional caller-supplied recovery overrides and provenance metadata."""

    materialize: Callable[[int], tuple[str | None, str | None, str | None]] | None = None
    remainder_reference: str | None = None
    recovery_provenance: dict[str, Any] | None = None


_PENDING_RETRY = "Next work (staged until the active retry succeeds):"
_PENDING_FENCE = "markdown staged inert"


def stage_pending_retry(content: str) -> str:
    """Keep the next editable operation and its tail inert, including slash commands."""
    ticks = sized_backtick_fence(content)
    return f"{_PENDING_RETRY}\n\n{ticks}{_PENDING_FENCE}\n{content}\n{ticks}"


def pending_retry(content: str) -> str | None:
    for fence in scan_visible_staged_fences(content):
        if fence.info_string == _PENDING_FENCE and content[
            : fence.opening_offset
        ].rstrip().endswith(_PENDING_RETRY):
            return fence.body.rstrip("\r\n")
    return None


@dataclass(frozen=True)
class RemainderSegment:
    """One remaining unexecuted plan slice and its authored position in the frontier."""

    plan: list[dict[str, Any]]
    start: int
    position: int | None


@dataclass(frozen=True)
class RecoveryPlanParts:
    """Resolved retry call, remaining plan, and their source-preserving renderings."""

    retry_call: dict[str, Any]
    remainder: list[dict[str, Any]]
    failed_source: str | None
    retry_content: str | None
    remainder_source: str | None


def authored_fence_with_context(
    fence: MarkdownFence,
    activation: FenceActivation,
    *,
    content: str,
    fences: list[MarkdownFence] | None = None,
) -> str:
    """Return *fence* with any referenced inert/search block in *content* prepended."""
    if is_toolset_fence(activation) and activation.language == "python":
        return python_toolset_self_contained_fence(fence, content)
    authored = content[fence.opening_offset : fence.closing_line_end].rstrip("\r\n")
    result = authored
    if activation.has_replace:
        if activation.search:
            ref_blocks = referenced_block_fences(
                content, [activation.search], exclude_offset=fence.opening_offset
            )
            if ref_blocks:
                result = "\n\n".join([*ref_blocks, authored])
        else:
            all_fences = scan_markdown_fences(content) if fences is None else fences
            prev = next(
                (
                    all_fences[i - 1]
                    for i, item in enumerate(all_fences)
                    if i > 0 and item.opening_offset == fence.opening_offset
                ),
                None,
            )
            if (
                prev is not None
                and classify_fence_activation(prev).status == "inert"
                and "search" in {tok.casefold() for tok in prev.info_tokens[1:] if "=" not in tok}
                and content[prev.closing_line_end : fence.opening_offset].strip() == ""
            ):
                prev_text = content[prev.opening_offset : prev.closing_line_end].rstrip("\r\n")
                result = f"{prev_text}\n\n{authored}"
    return result


def _fence_at_offset(
    content: str, offset: int | None
) -> tuple[MarkdownFence, FenceActivation] | None:
    if offset is None:
        return None
    fence = next(
        (item for item in scan_markdown_fences(content) if item.opening_offset == offset), None
    )
    return (fence, classify_fence_activation(fence)) if fence is not None else None


def _authored_fence_retry(
    fence: MarkdownFence,
    activation: FenceActivation,
    *,
    content: str,
    own_plan: list[dict[str, Any]],
) -> str | None:
    if not fence.body.strip() and activation.language not in {"json", "yaml"}:
        return None
    candidate_text = authored_fence_with_context(fence, activation, content=content)
    candidate_fence = scan_markdown_fences(candidate_text)[-1]
    return (
        candidate_text
        if parse_fence_plan(candidate_fence, content=candidate_text) == own_plan
        else None
    )


def _resolve_fence_retry_content(
    matched: tuple[MarkdownFence, FenceActivation] | None,
    *,
    frontier_content: str,
    own_plan: list[dict[str, Any]],
    failed_index: int,
    retry_call: dict[str, Any],
) -> str | None:
    if matched is None or matched[1].status != "active":
        return None
    fence, activation = matched
    if is_toolset_fence(activation) and activation.language == "python":
        return render_python_toolset_slice(
            fence, content=frontier_content, start=failed_index, end=failed_index + 1
        )
    if len(own_plan) == 1:
        authored = _authored_fence_retry(
            fence, activation, content=frontier_content, own_plan=own_plan
        )
        if authored is not None:
            return authored
    if activation.language in {"json", "yaml"}:
        # A structured fence can represent many calls. Reparse the isolated
        # operation with its original toolset before making it executable.
        dumped = (
            json.dumps([retry_call], indent=2)
            if activation.language == "json"
            else yaml.safe_dump([retry_call], sort_keys=False).rstrip()
        )
        ticks = sized_backtick_fence(dumped)
        rendered = f"{ticks}{fence.info_string}\n{dumped}\n{ticks}"
        if parse_fence_plan(scan_markdown_fences(rendered)[0], content=rendered) == [retry_call]:
            return rendered
    return None


def resolve_failed_candidate_retry(
    *,
    frontier_content: str,
    source: RemainderSegment,
    retry_call: dict[str, Any],
    partial_apply_patch: bool,
    isolate_flow: bool = True,
) -> tuple[str | None, str | None]:
    """Return ``(failed_yaml_source, retry_fence_content)`` for one failed candidate."""
    from .frontier_resolution import extract_plan_source

    matched = _fence_at_offset(frontier_content, source.position)
    failed_source: str | None = None
    retry_content: str | None = None
    if partial_apply_patch:
        if matched is not None and is_toolset_fence(matched[1]) and matched[1].language == "python":
            retry_content = render_python_toolset_calls(
                [retry_call], staged=False, extract_blocks=True
            )
        return failed_source, retry_content
    authored = extract_plan_source(
        frontier_content,
        plan=source.plan,
        source_position=source.position,
        isolate_flow=isolate_flow,
    )
    if authored is not None:
        from .tool_plan_normalization import normalize_tool_plan

        span = authored.operation_sources[source.start]
        try:
            if not isolate_flow or normalize_tool_plan(safe_load_yaml(span))[0] == [retry_call]:
                failed_source = span
        except yaml.YAMLError:
            pass
    else:
        retry_content = _resolve_fence_retry_content(
            matched,
            frontier_content=frontier_content,
            own_plan=source.plan,
            failed_index=source.start,
            retry_call=retry_call,
        )
    return failed_source, retry_content


def _block_ids_in_text(text: str | None) -> frozenset[str]:
    if not text:
        return frozenset()
    return frozenset(
        token.partition("=")[2]
        for fence in scan_block_reference_fences(text)
        for token in fence.info_tokens[1:]
        if token.startswith("block_id=") and token.partition("=")[2]
    )


def _segment_python_fence(frontier_content: str, seg: RemainderSegment) -> MarkdownFence | None:
    matched = _fence_at_offset(frontier_content, seg.position)
    if matched is not None and is_toolset_fence(matched[1]) and matched[1].language == "python":
        return matched[0]
    return None


def _render_yaml_remainder(
    frontier_content: str, segments: list[RemainderSegment], remainder: list[dict[str, Any]]
) -> str | None:
    from .frontier_resolution import extract_plan_source, extract_staged_plan

    yaml_spans: list[str] = []
    for seg in segments:
        source = extract_plan_source(
            frontier_content,
            plan=seg.plan,
            source_position=seg.position,
            isolate_flow=True,
        )
        if source is None:
            return None
        yaml_spans.extend(source.operation_sources[seg.start :])
    joined = "\n".join(span.rstrip("\r\n") for span in yaml_spans).strip()
    if joined and extract_staged_plan(f"```yaml staged\n{joined}\n```") == remainder:
        return joined
    return None


def resolve_remainder_source(
    frontier_content: str,
    *,
    segments: list[RemainderSegment],
    retry_text: str | None = None,
) -> str | None:
    """Render remaining operations as ``python staged`` or authored YAML when homogeneous."""
    remainder = [call for seg in segments for call in seg.plan[seg.start :]]
    python_fences = [_segment_python_fence(frontier_content, seg) for seg in segments]
    if all(fence is not None for fence in python_fences):
        skip_ids = _block_ids_in_text(retry_text)
        if len(segments) == 1 and python_fences[0] is not None:
            return render_python_toolset_slice(
                python_fences[0],
                content=frontier_content,
                start=segments[0].start,
                staged=True,
                skip_block_ids=skip_ids,
            )
        return render_python_toolset_calls(
            remainder, staged=True, extract_blocks=True, existing_block_ids=skip_ids
        )
    return _render_yaml_remainder(frontier_content, segments, remainder)


def _partial_patch_retry(
    retry_call: dict[str, Any], failed_result: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    payload = (
        failed_result.get("payload")
        if isinstance(failed_result.get("payload"), dict)
        else failed_result
    )
    if not (
        isinstance(payload, dict)
        and payload.get("tool_name") == "apply_patch"
        and bool(payload.get("applied_hunks"))
        and isinstance(payload.get("unapplied_patch"), str)
        and bool(payload["unapplied_patch"])
    ):
        return retry_call, False
    return {
        **retry_call,
        "args": {**(retry_call.get("args") or {}), "patch": payload["unapplied_patch"]},
    }, True


def resolve_recovery_plan_parts(
    *,
    frontier_content: str,
    own_plan: list[dict[str, Any]],
    failed_index: int,
    results: list[dict[str, Any]],
    plan_call: Any = None,
) -> RecoveryPlanParts:
    """Compute retry call, combined remainder, and source-preserving snippets for one failure."""
    candidate = plan_call.candidate if plan_call is not None else None
    position = candidate.get("position") if candidate is not None else None
    following = plan_call.following_candidates if plan_call is not None else None
    segments = (
        [RemainderSegment(own_plan, len(results), position)] if len(results) < len(own_plan) else []
    )
    segments.extend(
        RemainderSegment(cand["value"], 0, cand.get("position"))
        for cand in (following or ())
        if cand["value"]
    )
    remainder = [call for segment in segments for call in segment.plan[segment.start :]]
    retry_call, partial_patch = _partial_patch_retry(own_plan[failed_index], results[failed_index])
    failed_source, retry_content = resolve_failed_candidate_retry(
        frontier_content=frontier_content,
        retry_call=retry_call,
        source=RemainderSegment(own_plan, failed_index, position),
        partial_apply_patch=partial_patch,
    )
    return RecoveryPlanParts(
        retry_call,
        remainder,
        failed_source,
        retry_content,
        resolve_remainder_source(
            frontier_content,
            segments=segments,
            retry_text=retry_content or failed_source,
        )
        if remainder
        else None,
    )


def render_recovery(
    *,
    plan: list[dict],
    results: list[dict],
    frontier_content: str,
    retry_indices: list[int],
    plan_call: Any,
    options: RecoveryRenderOptions,
) -> str:
    """Render one active edit and defer the remaining failures before the untouched tail."""
    from .frontier_resolution import render_plan_recovery

    pending = ""
    for index in reversed(retry_indices):
        parts = resolve_recovery_plan_parts(
            frontier_content=frontier_content,
            own_plan=plan,
            failed_index=index,
            results=results,
            plan_call=plan_call,
        )
        source, content, reason = (
            options.materialize(index)
            if options.materialize is not None
            else (parts.failed_source, parts.retry_content, None)
        )
        note = (
            f"Timeout could not be safely materialized: {reason}. "
            "Copy only the failed operation into an executable block and set its timeout explicitly before stepping."
            if reason is not None
            else None
        )
        pending = render_plan_recovery(
            parts.retry_call,
            parts.remainder,
            retry_source=source,
            retry_content=content,
            retry_note=note,
            remainder_source=parts.remainder_source,
            remainder_reference=stage_pending_retry(pending)
            if pending
            else options.remainder_reference,
        )
    return pending


def _with_following_candidates(body: str, suffix: str) -> str:
    """Keep later authored candidates behind all outstanding operations in this plan."""
    from . import frontier_resolution

    if not suffix:
        return body
    if deferred := pending_retry(body):
        prefix = body[: body.index(_PENDING_RETRY)]
        return prefix + stage_pending_retry(_with_following_candidates(deferred, suffix))
    if staged := frontier_resolution.extract_staged_plan(body):
        prefix = body[: body.index(frontier_resolution.STAGED_HEADING)]
        promoted = frontier_resolution.render_promoted_staged_plan(body, staged)
        return prefix + stage_pending_retry(f"{promoted}\n\n{suffix}")
    return f"{body}\n\n{suffix}"


def render_mixed_turn_retry_content(
    *,
    content: str,
    candidate: dict[str, Any],
    failed_index: int,
    recovery_content: str | None = None,
    preserve_staged: bool = False,
) -> str:
    """Build the retry body for a failed mixed-turn candidate, preserving overlays and trailing ops."""
    pos = candidate["position"] or 0
    fence = next(
        (
            item
            for item in scan_markdown_fences(content)
            if item.opening_offset <= pos < item.closing_offset
        ),
        None,
    )
    start = fence.opening_offset if fence is not None else content.rfind("\n", 0, pos) + 1
    in_overlay = any(
        overlay.start() < start < overlay.end() for overlay in POLICY_OVERLAY_RE.finditer(content)
    )
    if fence is not None:
        suffix = content[fence.closing_line_end :].strip()
    elif recovery_content is not None and candidate["position"] is not None:
        suffix = content[pos:].partition("\n")[2].strip()
    else:
        suffix = ""

    if recovery_content is not None:
        body = _with_following_candidates(recovery_content.strip(), suffix)
    elif in_overlay or candidate["kind"] != "plan" or failed_index == 0:
        body = content[start:].strip()
    else:
        from .frontier_resolution import render_plan_as_yaml_preview

        plan = candidate["value"]
        authored = _render_yaml_remainder(
            content,
            [RemainderSegment(plan, failed_index, candidate["position"])],
            plan[failed_index:],
        )
        body = (
            f"```yaml\n{authored}\n```"
            if authored
            else render_plan_as_yaml_preview(plan[failed_index:], projection_shape="yaml")
        )
        body = _with_following_candidates(body, suffix)
    if preserve_staged:
        body = preserve_staged_retry_source(content, body)
    return f"{POLICY_OVERLAY_START}\n{body}" if in_overlay else body


def preserve_staged_retry_source(content: str, retry_body: str) -> str:
    """Keep the authored staged plan when slicing a USER retry past its source or operands."""
    from .frontier_resolution import extract_staged_plan

    if extract_staged_plan(retry_body) == extract_staged_plan(content):
        return retry_body
    python_stage = _find_staged_python_toolset_fence(content)
    if python_stage is not None and extract_staged_python_toolset_plan(content):
        fence = python_stage[0]
        authored = content[fence.opening_offset : fence.closing_line_end].rstrip("\r\n")
        recovered = python_toolset_self_contained_fence(
            fence, content, skip_ids=_block_ids_in_text(retry_body)
        )
        if authored in retry_body:
            recovered = recovered.removesuffix(authored).rstrip()
    else:
        fence = next(
            item
            for item in scan_visible_staged_fences(content)
            if item.info_string == "yaml staged"
        )
        recovered = content[fence.opening_offset : fence.closing_line_end].rstrip("\r\n")
    return f"{retry_body}\n\n{recovered}".rstrip()
