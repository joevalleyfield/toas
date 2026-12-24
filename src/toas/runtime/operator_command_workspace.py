"""Operator commands for workspace navigation, working directories, and session transcripts."""

from __future__ import annotations

import re
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Protocol

from ..assets.presentation_loader import render_template
from ..graph import active_workspace_scope
from ..tools_cluster.rendering import render_fenced_output
from .operator_command_parse import split_operator_command
from .operator_command_registry import OperatorCommandDescriptor
from .platform_paths import msys_drive_to_windows

if TYPE_CHECKING:
    from .operator_command_context import OperatorCommandContext


def workspace_grant_commands(
    *, workdir: Path, events: list[dict], matched: list[dict]
) -> list[str]:
    """Transfer the selected handoff's scope as editable absolute declarations."""
    lineage_ids = {node["id"] for node in matched}
    linked = [
        event
        for event in events
        if event.get("kind") == "workspace_scope" and event.get("related_to") in lineage_ids
    ]
    if not linked:
        return []
    mode, roots = active_workspace_scope(linked, lineage_ids=lineage_ids)
    base = str(workdir.resolve())
    if mode == "strict" and roots == [base]:
        return []
    if any("\n" in root or "\r" in root for root in roots):
        raise RuntimeError(
            "workspace root contains a line break and cannot be carried in a transcript declaration"
        )
    commands = ["/workspace reset"]
    commands.extend(
        shlex.join(["/workspace", "add", Path(root).as_posix()]) for root in roots if root != base
    )
    if base not in roots:
        commands.append(shlex.join(["/workspace", "remove", workdir.as_posix()]))
    if mode != "strict":
        commands.append(f"/workspace mode {mode}")
    return commands


def reduce_workspace_scope(
    *,
    working: list[dict],
    baseline_mode: str,
    baseline_roots: list[str],
    events: list[dict] | None = None,
) -> tuple[str, list[str], bool]:
    """Reduce direct `/workspace` declarations before the current frontier."""
    mode = baseline_mode
    roots = list(baseline_roots)
    applied = False
    for node in working[:-1]:
        source_id = node.get("id")
        records = [
            event
            for event in events or []
            if source_id
            and event.get("kind") == "workspace_scope"
            and event.get("related_to") == source_id
        ]
        if records:
            mode, roots, applied = (
                records[-1]["payload"]["mode"],
                list(records[-1]["payload"]["roots"]),
                True,
            )
            continue
        if node.get("metadata", {}).get("execution_requires_evidence") is True or node.get(
            "role"
        ) not in {"user", "control"}:
            continue
        content = node.get("content")
        if not isinstance(content, str):
            continue
        for line in content.splitlines():
            if not line.startswith("/workspace "):
                continue
            try:
                args = split_operator_command(line[1:])
                mode, roots = _workspace_update(
                    args[1:],
                    context=SimpleNamespace(
                        command_cwd=str(Path.cwd().resolve()),
                        previous_command_cwd=None,
                        workspace_mode=mode,
                        workspace_roots=roots,
                    ),
                )
            except ValueError:
                continue
            applied = True
    return mode, roots, applied


def render_workspace_commands(workspace_mode: str, workspace_roots: Sequence[str]) -> str:
    """Render workspace commands overview."""
    tail_lines = [f"/workspace remove {root}" for root in workspace_roots]
    tail_lines.append(f"/workspace mode {workspace_mode}")
    return render_template("workspace", "workspace_overview", tail="\n".join(tail_lines))


def _render_workspace_paths(*paths: str) -> str:
    return render_fenced_output(
        content="\n".join(paths),
        kind="view",
        source="command.workspace",
    )


class _WorkspaceContext(Protocol):
    @property
    def command_cwd(self) -> str: ...

    @property
    def previous_command_cwd(self) -> str | None: ...

    @property
    def workspace_mode(self) -> str: ...

    @property
    def workspace_roots(self) -> list[str]: ...


_WINDOWS = sys.platform == "win32"


def _resolve_path_against_cwd(raw_path: str, *, command_cwd: str) -> Path:
    base = Path(command_cwd).expanduser().resolve()
    candidate = Path(msys_drive_to_windows(raw_path) if _WINDOWS else raw_path).expanduser()
    return candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()


def _resolve_cd_target(raw_target: str, *, context: _WorkspaceContext) -> Path:
    if raw_target == "-":
        if context.previous_command_cwd is None:
            raise ValueError("no previous command cwd")
        return Path(context.previous_command_cwd).expanduser().resolve()
    return _resolve_path_against_cwd(raw_target, command_cwd=context.command_cwd)


def _guard_workspace_target(target: Path, raw_target: str, *, context: _WorkspaceContext) -> None:
    if not target.is_dir():
        raise ValueError(f"not a directory: {raw_target}")
    if context.workspace_mode == "strict":
        allowed = any(
            target == Path(root) or Path(root) in target.parents for root in context.workspace_roots
        )
        if not allowed:
            raise ValueError("cwd outside allowed workspace roots")


def handle_pwd_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> str:
    """Execute /pwd operator command."""
    if args:
        raise ValueError("usage: /pwd")
    return _render_workspace_paths(str(Path(context.command_cwd).expanduser().resolve()))


def handle_cd_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> tuple[str, dict]:
    """Execute /cd operator command."""
    if len(args) != 1:
        raise ValueError("usage: /cd <path>|-")
    raw_target = args[0]
    target = _resolve_cd_target(raw_target, context=context)
    _guard_workspace_target(target, raw_target, context=context)
    return _render_workspace_paths(str(target)), {
        "context_update": {
            "cwd": str(target),
            "previous_cwd": str(Path(context.command_cwd).expanduser().resolve()),
        }
    }


def _resolve_workspace_arg(path_arg: str, *, context: _WorkspaceContext) -> Path:
    return _resolve_path_against_cwd(path_arg, command_cwd=context.command_cwd)


def _workspace_update(args: list[str], *, context: _WorkspaceContext) -> tuple[str, list[str]]:
    """Apply the same workspace controls during execution and transcript projection."""
    if not args or args[0] not in {"add", "remove", "reset", "mode"}:
        raise ValueError("usage: /workspace [add|remove|reset|mode]")
    action, *values = args
    if action == "reset":
        if values:
            raise ValueError("usage: /workspace reset")
        return "strict", [str(Path.cwd().resolve())]
    if action == "mode":
        if len(values) != 1 or values[0] not in {"strict", "unbounded"}:
            raise ValueError("usage: /workspace mode strict|unbounded")
        return values[0], list(context.workspace_roots)
    if len(values) != 1:
        raise ValueError(f"usage: /workspace {action} <path>")
    target = _resolve_workspace_arg(values[0], context=context)
    if action == "add":
        if not target.is_dir():
            raise ValueError(f"not a directory: {values[0]}")
        roots = list(dict.fromkeys([*context.workspace_roots, str(target)]))
    else:
        roots = [root for root in context.workspace_roots if root != str(target)] or [
            str(Path.cwd().resolve())
        ]
    return context.workspace_mode, sorted(roots)


def handle_workspace_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> Any:
    """Execute /workspace operator command."""
    if not args:
        renderer = getattr(step_mod, "_render_workspace_commands", render_workspace_commands)
        return renderer(context.workspace_mode, context.workspace_roots)
    mode, roots = _workspace_update(args, context=context)
    rendered = f"mode={mode}" if args[0] == "mode" else _render_workspace_paths(*roots)
    return rendered, {"workspace_update": {"mode": mode, "roots": roots}}


def _handle_session_show(args: list[str], *, step_mod: Any, context: OperatorCommandContext) -> str:
    if args:
        raise ValueError("usage: /session [show|slot <n>|name <id>|path <relative_path>]")
    return f"session transcript path: {context.config.session.transcript_path}"


def _handle_session_slot(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> tuple[str, dict]:
    if len(args) != 1:
        raise ValueError("usage: /session [show|slot <n>|name <id>|path <relative_path>]")
    try:
        slot = int(args[0])
    except ValueError as exc:
        raise ValueError("slot must be integer >= 1") from exc
    if slot < 1:
        raise ValueError("slot must be integer >= 1")
    path = f".toas/session{slot}.md"
    return f"session transcript path set: {path}", {
        "config_update": {"session": {"transcript_path": path}}
    }


def _handle_session_name(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> tuple[str, dict]:
    if len(args) != 1:
        raise ValueError("usage: /session [show|slot <n>|name <id>|path <relative_path>]")
    name = args[0].strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise ValueError("name must match [A-Za-z0-9._-]+")
    path = f".toas/session-{name}.md"
    return f"session transcript path set: {path}", {
        "config_update": {"session": {"transcript_path": path}}
    }


def _handle_session_path(
    args: list[str], *, step_mod: Any, context: OperatorCommandContext
) -> tuple[str, dict]:
    if len(args) != 1:
        raise ValueError("usage: /session [show|slot <n>|name <id>|path <relative_path>]")
    path = args[0].strip()
    if not path:
        raise ValueError("path must be non-empty")
    return f"session transcript path set: {path}", {
        "config_update": {"session": {"transcript_path": path}}
    }


_SESSION_HANDLERS = {
    "show": _handle_session_show,
    "slot": _handle_session_slot,
    "name": _handle_session_name,
    "path": _handle_session_path,
}


def handle_session_command(
    args: list[str],
    context: OperatorCommandContext,
    step_mod: Any,
) -> Any:
    """Execute /session operator command."""
    sub = args[0] if args else "show"
    handler = _SESSION_HANDLERS.get(sub)
    if handler is None:
        raise ValueError("usage: /session [show|slot <n>|name <id>|path <relative_path>]")
    return handler(args[1:] if args else [], step_mod=step_mod, context=context)


def get_workspace_command_descriptors() -> tuple[OperatorCommandDescriptor, ...]:
    """Return descriptors for workspace navigation and session commands."""
    return (
        OperatorCommandDescriptor(
            "pwd", "print current working directory", "usage: /pwd", "workspace", handle_pwd_command
        ),
        OperatorCommandDescriptor(
            "cd",
            "change working directory (- returns to previous)",
            "usage: /cd <path>|-",
            "workspace",
            handle_cd_command,
        ),
        OperatorCommandDescriptor(
            "workspace",
            "inspect or modify workspace roots and mode",
            "usage: /workspace [add|remove|reset|mode]",
            "workspace",
            handle_workspace_command,
        ),
        OperatorCommandDescriptor(
            "session",
            "inspect or set transcript working-file location",
            "usage: /session [show|slot <n>|name <id>|path <relative_path>]",
            "workspace",
            handle_session_command,
        ),
    )
