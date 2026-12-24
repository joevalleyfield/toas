from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from ..graph import coordination_state_records, latest_coordination_states
from .operator_command_registry import OperatorCommandDescriptor

if TYPE_CHECKING:
    from .operator_commands import OperatorCommandContext

_COORDINATION_FLAG_APPLIERS = {
    "--evidence": lambda upd, val: cast(list[str], upd.setdefault("evidence_refs", [])).append(val),
    "--cohort": lambda upd, val: upd.__setitem__("cohort_key", val),
    "--needs": lambda upd, val: upd.__setitem__("needs", [val]),
    "--blocked-by": lambda upd, val: upd.__setitem__("blocked_by", [val]),
    "--exception": lambda upd, val: upd.__setitem__("exception_reason", val),
}

_COORDINATION_DETAILS = (
    ("needs", "needs"),
    ("blocked_by", "blocked by"),
    ("evidence_refs", "evidence"),
)


def handle_coordination_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> Any:
    """Execute /coordination operator command."""
    usage = "usage: /coordination declare <procedure> <step> <surface> <status> <summary> [--evidence <ref>] [--cohort <key>] [--needs <text>] [--blocked-by <text>] [--exception <text>] | show [procedure]"
    if not args or args[0] == "show":
        if len(args) > 2:
            raise ValueError(usage)
        procedure = args[1] if len(args) == 2 else None
        rows = latest_coordination_states(context.events)
        if procedure:
            rows = [row for row in rows if row["payload"]["procedure_id"] == procedure]
        if not rows:
            return "coordination: (none)"
        lines = ["coordination:"]
        for row in sorted(
            rows,
            key=lambda row: tuple(
                row["payload"][key]
                for key in ("procedure_id", "step_id", "status", "subject_surface_id")
            ),
        ):
            payload = row["payload"]
            suffix = (
                f" cohort={payload['cohort_key']}"
                if payload.get("cohort_key")
                else " exception"
                if payload["status"] in {"blocked", "off_track"}
                else ""
            )
            lines.append(
                f"- {payload['procedure_id']}/{payload['step_id']} {payload['subject_surface_id']} [{payload['status']}]{suffix}: {payload['summary']}"
            )
            for field, label in _COORDINATION_DETAILS:
                details = payload.get(field)
                if isinstance(details, list):
                    lines.extend(
                        f"  {label}: {detail}"
                        for detail in details
                        if isinstance(detail, str) and detail.strip()
                    )
        return "\n".join(lines)
    if args[0] != "declare" or len(args) < 6:
        raise ValueError(usage)
    procedure_id, step_id, surface_id, status, summary = args[1:6]
    if not all(item.strip() for item in (procedure_id, step_id, surface_id, status, summary)):
        raise ValueError(usage)
    update: dict[str, object] = {
        "id": f"cs-{len(coordination_state_records(context.events)) + 1}",
        "procedure_id": procedure_id,
        "step_id": step_id,
        "subject_surface_id": surface_id,
        "status": status,
        "summary": summary,
    }
    i = 6
    while i < len(args):
        if i + 1 >= len(args) or args[i] not in _COORDINATION_FLAG_APPLIERS:
            raise ValueError(usage)
        flag, value = args[i], args[i + 1]
        if not value.strip():
            raise ValueError(usage)
        _COORDINATION_FLAG_APPLIERS[flag](update, value)
        i += 2
    for row in reversed(latest_coordination_states(context.events)):
        payload = row["payload"]
        if (payload["procedure_id"], payload["step_id"], payload["subject_surface_id"]) == (
            procedure_id,
            step_id,
            surface_id,
        ):
            update["supersedes"] = payload["id"]
            break
    if not coordination_state_records([{"kind": "coordination_state", "payload": update}]):
        raise ValueError(usage)
    return (
        f"coordination declared: {update['id']} {procedure_id}/{step_id} {surface_id} [{status}]",
        {"coordination_state_update": update},
    )


def get_coordination_command_descriptors() -> tuple[OperatorCommandDescriptor, ...]:
    """Return descriptors for multi-turn coordination."""
    return (
        OperatorCommandDescriptor(
            "coordination",
            "declare or inspect multi-turn coordination states",
            "usage: /coordination declare <procedure> <step> <surface> <status> <summary> [--evidence <ref>] [--cohort <key>] [--needs <text>] [--blocked-by <text>] [--exception <text>] | show [procedure]",
            "transcript",
            handle_coordination_command,
        ),
    )
