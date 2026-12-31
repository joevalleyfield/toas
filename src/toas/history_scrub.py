from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from .graph_journal_lock_edges import journal_write_lock
from .graph_message_edges import message_channel
from .history_scrub_io import (
    HistoryScrubResult,
    MalformedLine,
    NeedleInputSpec,
    ScrubCleanDescendantSummary,
    ScrubDropSummary,
    ScrubFileOutcome,
    ScrubMessageRef,
    ScrubOptions,
    SealedSegmentHit,
    contains_needle,
    load_needles,
    read_jsonl_strict,
    redact_needles,
    render_restep_export,
    safe_message_ref,
    scan_sealed_segments,
    strip_bracketed_paste,
    validate_write_preconditions,
    verify_candidate_output,
)
from .history_stitch import (
    create_backup,
    is_message_event,
    rebuild_index_if_present,
    record_referenced_message_ids,
    write_jsonl_events_atomic,
)

__all__ = [
    "HistoryScrubResult",
    "MalformedLine",
    "NeedleInputSpec",
    "ScrubCleanDescendantSummary",
    "ScrubDropSummary",
    "ScrubFileOutcome",
    "ScrubMessageRef",
    "ScrubOptions",
    "SealedSegmentHit",
    "contains_needle",
    "load_needles",
    "read_jsonl_strict",
    "redact_needles",
    "render_restep_export",
    "scan_sealed_segments",
    "scrub_events",
    "scrub_events_file",
    "strip_bracketed_paste",
]


@dataclass(frozen=True)
class _PruneGraphState:
    msg_by_id: dict[str, dict]
    directly_tainted_ids: set[str]
    directly_tainted_list: list[dict]
    pruned_ids: set[str]


def _prune_message_subtrees(events: list[dict], needles: tuple[str, ...]) -> _PruneGraphState:
    msg_by_id: dict[str, dict] = {}
    children_by_parent: dict[str, list[str]] = {}
    directly_tainted_ids: set[str] = set()
    directly_tainted_list: list[dict] = []

    for event in events:
        if not is_message_event(event):
            continue
        msg_id = event.get("id")
        if isinstance(msg_id, str) and msg_id:
            msg_by_id[msg_id] = event
            parent_id = event.get("parent")
            if isinstance(parent_id, str) and parent_id:
                children_by_parent.setdefault(parent_id, []).append(msg_id)
        if contains_needle(event, needles):
            directly_tainted_list.append(event)
            if isinstance(msg_id, str) and msg_id:
                directly_tainted_ids.add(msg_id)

    pruned_ids = set(directly_tainted_ids)
    stack = list(directly_tainted_ids)
    while stack:
        for child_id in children_by_parent.get(stack.pop(), ()):
            if child_id not in pruned_ids:
                pruned_ids.add(child_id)
                stack.append(child_id)

    return _PruneGraphState(msg_by_id, directly_tainted_ids, directly_tainted_list, pruned_ids)


def _is_orphaned_non_message(
    event: dict,
    pruned_msg_ids: set[str],
    dropped_cmd_ids: set[str],
    dropped_transition_ids: set[str],
) -> bool:
    if record_referenced_message_ids(event) & pruned_msg_ids:
        return True
    if event.get("kind") == "command_result" and event.get("related_to") in dropped_cmd_ids:
        return True
    payload = event.get("payload")
    trans_id = event.get("transition_id") or (
        payload.get("transition_id") if isinstance(payload, dict) else None
    )
    return isinstance(trans_id, str) and trans_id in dropped_transition_ids


def _drop_non_message_records(
    events: list[dict], pruned_msg_ids: set[str], needles: tuple[str, ...]
) -> tuple[set[int], Counter[str]]:
    dropped_indices: set[int] = set()
    dropped_cmd_ids: set[str] = set()
    dropped_transition_ids: set[str] = set()
    counts: Counter[str] = Counter()

    changed = True
    while changed:
        changed = False
        for idx, event in enumerate(events):
            if idx in dropped_indices or is_message_event(event):
                continue
            orphaned = _is_orphaned_non_message(
                event, pruned_msg_ids, dropped_cmd_ids, dropped_transition_ids
            )
            if not orphaned and not contains_needle(event, needles):
                continue
            dropped_indices.add(idx)
            kind = event.get("kind")
            counts[
                redact_needles(kind, needles) if isinstance(kind, str) and kind else "unknown"
            ] += 1
            payload = event.get("payload")
            if kind == "command_request" and isinstance(payload, dict):
                if isinstance(req_id := payload.get("id"), str) and req_id:
                    dropped_cmd_ids.add(req_id)
            elif (
                kind == "state_transition"
                and isinstance(trans_id := event.get("transition_id"), str)
                and trans_id
            ):
                dropped_transition_ids.add(trans_id)
            changed = True

    return dropped_indices, counts


def _resolve_focus_lineage(
    events: list[dict], focus_head: str | None
) -> tuple[str | None, list[dict]]:
    from .graph_message_edges import message_lineage

    if focus_head is not None:
        lineage = message_lineage(events, head_id=focus_head)
        if not lineage:
            raise ValueError(f"focus head not found: {focus_head}")
        return lineage[-1]["id"], lineage

    target = next(
        (
            event
            for event in reversed(events)
            if is_message_event(event)
            and isinstance(event.get("id"), str)
            and event["id"]
            and message_channel(event) is None
        ),
        None,
    )
    if target is None:
        target = next(
            (
                event
                for event in reversed(events)
                if is_message_event(event) and isinstance(event.get("id"), str) and event["id"]
            ),
            None,
        )
    if target is None:
        return None, []
    return target["id"], message_lineage(events, head_id=target["id"])


def _ancestor_ids_above_root(
    msg_id: str, msg_by_id: dict[str, dict], pruned_ids: set[str]
) -> set[str]:
    cursor = msg_id
    seen: set[str] = set()
    while cursor in pruned_ids and cursor not in seen:
        seen.add(cursor)
        parent = msg_by_id.get(cursor, {}).get("parent")
        if not isinstance(parent, str) or not parent:
            return set()
        cursor = parent

    ancestors: set[str] = set()
    while isinstance(cursor, str) and cursor in msg_by_id and cursor not in ancestors:
        ancestors.add(cursor)
        parent = msg_by_id[cursor].get("parent")
        cursor = parent if isinstance(parent, str) else ""
    return ancestors


def _is_restepped(
    event: dict,
    *,
    state: _PruneGraphState,
    kept_messages: list[dict],
) -> bool:
    ancestors = _ancestor_ids_above_root(event["id"], state.msg_by_id, state.pruned_ids)
    key = (message_channel(event), event.get("role"), event.get("content"))
    return any(
        (message_channel(kept), kept.get("role"), kept.get("content")) == key
        for kept in kept_messages
        if kept["id"] not in ancestors
    )


def _collect_abandoned_descendants(
    events: list[dict],
    *,
    state: _PruneGraphState,
    kept_messages: list[dict],
    focus_ids: set[str],
    needles: tuple[str, ...],
) -> tuple[list[ScrubMessageRef], list[dict]]:
    abandoned: list[ScrubMessageRef] = []
    fallback_export: list[dict] = []
    for event in events:
        if not is_message_event(event):
            continue
        msg_id = event.get("id")
        if (
            not isinstance(msg_id, str)
            or msg_id not in state.pruned_ids
            or msg_id in state.directly_tainted_ids
            or msg_id in focus_ids
        ):
            continue
        abandoned.append(safe_message_ref(event, needles))
        if not _is_restepped(event, state=state, kept_messages=kept_messages):
            fallback_export.append(event)
    return abandoned, fallback_export


def _focus_head_status(focus_head_id: str | None, state: _PruneGraphState) -> str:
    if focus_head_id is None:
        return "none"
    if focus_head_id in state.directly_tainted_ids:
        return "pruned_tainted"
    if focus_head_id in state.pruned_ids:
        return "pruned_descendant"
    return "preserved"


def _summarize_descendants(
    events: list[dict],
    *,
    state: _PruneGraphState,
    focus_head: str | None,
    needles: tuple[str, ...],
) -> ScrubCleanDescendantSummary:
    focus_head_id, focus_lineage = _resolve_focus_lineage(events, focus_head)
    kept_messages = [
        event
        for event in events
        if is_message_event(event)
        and isinstance(event.get("id"), str)
        and event["id"] not in state.pruned_ids
    ]
    at_risk: list[ScrubMessageRef] = []
    restepped: list[ScrubMessageRef] = []
    focus_export: list[dict] = []

    for event in focus_lineage:
        if (
            not isinstance(msg_id := event.get("id"), str)
            or msg_id not in state.pruned_ids
            or msg_id in state.directly_tainted_ids
        ):
            continue
        if _is_restepped(event, state=state, kept_messages=kept_messages):
            restepped.append(safe_message_ref(event, needles))
        else:
            at_risk.append(safe_message_ref(event, needles))
            focus_export.append(event)

    abandoned, fallback_export = _collect_abandoned_descendants(
        events,
        state=state,
        kept_messages=kept_messages,
        focus_ids={event["id"] for event in focus_lineage if isinstance(event.get("id"), str)},
        needles=needles,
    )
    return ScrubCleanDescendantSummary(
        focus_head_id=redact_needles(focus_head_id, needles) if focus_head_id else None,
        focus_head_status=_focus_head_status(focus_head_id, state),
        at_risk=tuple(at_risk),
        already_restepped=tuple(restepped),
        abandoned=tuple(abandoned),
        export_messages=tuple(focus_export if focus_export else fallback_export),
    )


def _partition_events(
    events: list[dict],
    *,
    state: _PruneGraphState,
    dropped_non_msg_indices: set[int],
    needles: tuple[str, ...],
) -> tuple[tuple[dict, ...], tuple[ScrubMessageRef, ...], tuple[ScrubMessageRef, ...]]:
    kept: list[dict] = []
    pruned_roots: list[ScrubMessageRef] = []
    pruned_msgs: list[ScrubMessageRef] = []
    for idx, event in enumerate(events):
        if is_message_event(event):
            msg_id = event.get("id")
            if (
                isinstance(msg_id, str) and msg_id in state.pruned_ids
            ) or event in state.directly_tainted_list:
                ref = safe_message_ref(event, needles)
                pruned_msgs.append(ref)
                parent = event.get("parent")
                if not isinstance(parent, str) or parent not in state.pruned_ids:
                    pruned_roots.append(ref)
                continue
            kept.append(event)
        elif idx not in dropped_non_msg_indices:
            kept.append(event)
    return tuple(kept), tuple(pruned_roots), tuple(pruned_msgs)


def scrub_events(
    events: list[dict],
    *,
    needles: tuple[str, ...],
    focus_head: str | None = None,
    malformed_lines: tuple[MalformedLine, ...] = (),
    drop_malformed: bool = False,
    sealed_segment_hits: tuple[SealedSegmentHit, ...] = (),
) -> HistoryScrubResult:
    state = _prune_message_subtrees(events, needles)
    descendants = _summarize_descendants(
        events, state=state, focus_head=focus_head, needles=needles
    )
    dropped_non_msg_indices, non_msg_counts = _drop_non_message_records(
        events, state.pruned_ids, needles
    )
    kept_events, pruned_roots, pruned_msgs = _partition_events(
        events, state=state, dropped_non_msg_indices=dropped_non_msg_indices, needles=needles
    )
    drops = ScrubDropSummary(
        directly_tainted_messages=tuple(
            safe_message_ref(event, needles) for event in state.directly_tainted_list
        ),
        pruned_subtree_roots=pruned_roots,
        pruned_messages=pruned_msgs,
        non_message_counts=tuple(sorted(non_msg_counts.items())),
        non_message_total=sum(non_msg_counts.values()),
        malformed_lines=malformed_lines,
        dropped_malformed_count=len(malformed_lines) if drop_malformed else 0,
    )
    return HistoryScrubResult(
        status="dirty"
        if (pruned_msgs or drops.non_message_total or drops.dropped_malformed_count)
        else "clean",
        kept_events=kept_events,
        needle_lengths=tuple(len(n) for n in needles),
        drops=drops,
        descendants=descendants,
        sealed_segment_hits=sealed_segment_hits,
    )


def scrub_events_file(
    events_path: Path,
    *,
    needles: tuple[str, ...],
    options: ScrubOptions | None = None,
) -> ScrubFileOutcome:
    opts = options or ScrubOptions()
    if opts.apply and opts.output_path is not None:
        raise ValueError("scrub accepts only one of --apply or --output")
    if not needles:
        raise ValueError("no secret needles provided")
    if not events_path.exists():
        raise FileNotFoundError(f"events file not found: {events_path}")

    events, malformed = read_jsonl_strict(events_path, needles=needles)
    result = scrub_events(
        events,
        needles=needles,
        focus_head=opts.focus_head,
        malformed_lines=malformed,
        drop_malformed=opts.drop_malformed,
        sealed_segment_hits=scan_sealed_segments(events_path, needles),
    )

    if opts.apply or opts.output_path is not None:
        validate_write_preconditions(result, opts=opts)

    written_restep: Path | None = None
    if opts.export_restep_path is not None:
        restep_text = render_restep_export(
            result.descendants.export_messages,
            focus_head_id=result.descendants.focus_head_id,
            needles=needles,
        )
        opts.export_restep_path.parent.mkdir(parents=True, exist_ok=True)
        opts.export_restep_path.write_text(restep_text, encoding="utf-8", newline="\n")
        written_restep = opts.export_restep_path

    if opts.output_path is not None:
        verify_candidate_output(result.kept_events, needles, str(events_path))
        write_jsonl_events_atomic(opts.output_path, result.kept_events)
        return ScrubFileOutcome(
            result=result,
            source_path=events_path,
            output_path=opts.output_path,
            restep_export_path=written_restep,
        )

    if not opts.apply or result.status == "clean":
        return ScrubFileOutcome(
            result=result,
            source_path=events_path,
            restep_export_path=written_restep,
        )

    verify_candidate_output(result.kept_events, needles, str(events_path))
    with journal_write_lock(events_path):
        backup_path = create_backup(events_path) if opts.backup else None
        write_jsonl_events_atomic(events_path, result.kept_events)
        index_rebuilt = rebuild_index_if_present(events_path)

    return ScrubFileOutcome(
        result=replace(result, status="scrubbed"),
        source_path=events_path,
        output_path=events_path,
        backup_path=backup_path,
        restep_export_path=written_restep,
        index_rebuilt=index_rebuilt,
    )
