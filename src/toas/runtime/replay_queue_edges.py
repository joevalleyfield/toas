from __future__ import annotations

from pathlib import Path

import yaml

from .markdown_fence import sized_backtick_fence
from .operator_command_context import OperatorCommandContext

TERMINAL_QUEUE_STATUSES = {"completed", "cancelled", "failed"}


def derive_already_executed_indices(
    *,
    working: list[dict],
    events: list[dict],
    events_path: Path | None = None,
) -> set[int]:
    """Map aligned prefix messages with durable tool_request records to 1-based working indices."""
    executed_ids = {
        event["related_to"]
        for event in events
        if event.get("kind") == "tool_request" and isinstance(event.get("related_to"), str)
    }
    if (
        events_path is not None
        and events_path.exists()
        and (events_path.parent / "segments").exists()
    ):
        from ..graph import read_logical_history

        for event in read_logical_history(str(events_path)):
            if event.get("kind") == "tool_request" and isinstance(event.get("related_to"), str):
                executed_ids.add(event["related_to"])
    if not executed_ids:
        return set()
    return {
        idx
        for idx, message in enumerate(working[:-1], start=1)
        if isinstance(message.get("id"), str) and message["id"] in executed_ids
    }


def resolve_replay_target_id(execution: dict, lineage: list[dict]) -> str | None:
    """Resolve durable target message ID for extract/replay execution records."""
    request_plan = execution.get("request_plan")
    if not isinstance(request_plan, list):
        return None
    target_id = execution.get("target_message_id")
    if isinstance(target_id, str) and target_id:
        return target_id
    target_index = execution.get("target_message_index")
    if isinstance(target_index, int) and 1 <= target_index <= len(lineage):
        return lineage[target_index - 1]["id"]
    return None


def _summarize_replay_call(call: dict) -> str:
    tool = str(call.get("tool_name") or "unknown")
    raw_args = call.get("args")
    args: dict[str, object] = raw_args if isinstance(raw_args, dict) else {}
    if isinstance(path := args.get("path"), str) and path:
        return f"{tool}({path})"
    if isinstance(argv := args.get("argv"), list) and argv:
        head = " ".join(str(part) for part in argv[:3])
        suffix = " ..." if len(argv) > 3 else ""
        return f"{tool}({head}{suffix})"
    for key in ("command", "pattern", "query"):
        if isinstance(val := args.get(key), str) and val:
            return f"{tool}({val[:40]})"
    if args:
        keys = ", ".join(sorted(str(k) for k in args)[:3])
        return f"{tool}({keys})"
    return tool


def summarize_replay_plan(plan: list[dict]) -> str:
    """Return a concise one-line summary of normalized operations in a replay plan."""
    if not plan:
        return ""
    if len(plan) == 1:
        return _summarize_replay_call(plan[0])
    shown = ", ".join(_summarize_replay_call(call) for call in plan[:3])
    extra = f", +{len(plan) - 3} more" if len(plan) > 3 else ""
    return f"{len(plan)} ops: {shown}{extra}"


def render_replay_operations(plan: list[dict]) -> str:
    """Render normalized replay operations as a fenced YAML block."""
    dumped = yaml.safe_dump(plan, sort_keys=False).strip()
    fence = sized_backtick_fence(dumped)
    return f"{fence}yaml\n{dumped}\n{fence}"


def render_replay_candidates_list(items: list[tuple[int, str, str, str]]) -> str:
    """Render multiple replay candidates with header and usage footer."""
    has_executed = any(status == "already executed" for _, _, _, status in items)
    force_hint = " (add --force for already executed)" if has_executed else ""
    return "\n".join(
        [
            "replay candidates:",
            *[
                f"{n}. {preview} [#{intent_id}] [{status}]"
                for n, preview, intent_id, status in items
            ],
            f"execute with: /replay --index <n|rN>{force_hint}",
        ]
    )


def format_replay_candidates_view(
    replay_candidates: list[dict],
    *,
    dry_run: bool,
    executed_indices: set[int],
    render_template_fn,
) -> str:
    """Render candidate list or single-candidate confirmation or dry-run overview."""
    statuses = [
        ("already executed" if c["index"] in executed_indices else "not executed")
        for c in replay_candidates
    ]
    if dry_run:
        dry_items = [
            (n, candidate, f"r{n}", status)
            for n, (candidate, status) in enumerate(
                zip(replay_candidates, statuses, strict=True), start=1
            )
        ]
        return format_replay_dry_run_candidates(dry_items)
    if len(replay_candidates) == 1:
        only, status = replay_candidates[0], statuses[0]
        return render_template_fn(
            "replay",
            "replay_candidate_single",
            preview=only["preview"],
            intent_id="r1",
            status=status,
            confirm_flags=" --force" if status == "already executed" else "",
        )
    list_items = [
        (n, str(candidate["preview"]), f"r{n}", status)
        for n, (candidate, status) in enumerate(
            zip(replay_candidates, statuses, strict=True), start=1
        )
    ]
    return render_replay_candidates_list(list_items)


def format_replay_dry_run_candidates(items: list[tuple[int, dict, str, str]]) -> str:
    """Render /replay --dry-run preview across all replay candidates."""
    blocks = [f"replay dry-run: {len(items)} candidate(s) (no execution)"]
    for n, candidate, intent_id, status in items:
        status_note = (
            "already executed; rerun requires --force"
            if status == "already executed"
            else "not executed"
        )
        blocks.append(
            f"{n}. {candidate['preview']} [#{intent_id}] [{status_note}]\n"
            f"{render_replay_operations(candidate['plan'])}"
        )
    has_executed = any(status == "already executed" for _, _, _, status in items)
    target = "#r1" if len(items) == 1 else "<n|rN>"
    force_hint = (
        " --force" if has_executed and len(items) == 1 else (" [--force]" if has_executed else "")
    )
    blocks.append("execution context: current command cwd/workspace (not historical)")
    blocks.append(f"confirm with: /replay --index {target}{force_hint}")
    return "\n".join(blocks)


def is_shell_authorization_block(node: dict) -> bool:
    payload = node.get("payload")
    if isinstance(payload, dict):
        tool_name = payload.get("tool_name")
        if tool_name in {"exec", "shell", "shell_script"} and not bool(payload.get("ok", True)):
            error = str(payload.get("error", ""))
            return "disallows command" in error or "disallows cwd" in error
    content = str(node.get("content", ""))
    return (
        "tool exec disallows command" in content
        or "tool shell disallows command" in content
        or "tool shell_script disallows command" in content
        or "tool exec disallows cwd" in content
        or "tool shell disallows cwd" in content
        or "tool shell_script disallows cwd" in content
    )


def next_queue_id(*, context: OperatorCommandContext) -> str:
    max_seen = 0
    for event in context.events:
        if event.get("kind") != "execution_queue":
            continue
        payload = event.get("payload", {})
        if not isinstance(payload, dict):
            continue
        raw = payload.get("id")
        if not isinstance(raw, str) or not raw.startswith("q"):
            continue
        try:
            max_seen = max(max_seen, int(raw[1:]))
        except ValueError:
            continue
    return f"q{max_seen + 1}"


def iter_queue_payloads(*, context: OperatorCommandContext):
    for event in context.events:
        if event.get("kind") != "execution_queue":
            continue
        payload = event.get("payload")
        if isinstance(payload, dict):
            yield payload


def latest_queue_state(queue_id: str, *, context: OperatorCommandContext) -> dict | None:
    latest = None
    for payload in iter_queue_payloads(context=context):
        if payload.get("id") != queue_id:
            continue
        latest = payload
    return dict(latest) if isinstance(latest, dict) else None


def latest_queue_states_by_id(*, context: OperatorCommandContext) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for payload in iter_queue_payloads(context=context):
        queue_id = payload.get("id")
        if not isinstance(queue_id, str) or not queue_id:
            continue
        latest[queue_id] = dict(payload)
    return latest


def queue_summary(queue: dict) -> str:
    entries = queue.get("entries", [])
    if not isinstance(entries, list):
        entries = []
    by_status: dict[str, int] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        status = str(entry.get("status", "unknown"))
        by_status[status] = by_status.get(status, 0) + 1
    status_counts = ", ".join(f"{k}={v}" for k, v in sorted(by_status.items()))
    return (
        f"queue {queue.get('id')} status={queue.get('status')} "
        f"next_index={queue.get('next_index', 0)} {status_counts}".strip()
    )


def entry_for_call(index: int, call: dict, *, status: str, note: str | None = None) -> dict:
    out = {
        "index": index,
        "tool_name": str(call.get("tool_name", "")),
        "status": status,
    }
    if isinstance(note, str) and note:
        out["note"] = note
    return out
