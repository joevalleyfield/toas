"""CLI commands for harvesting commands and scaffolding executable policies."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .cli_usage import POLICY_USAGE
from .runtime.command_harvester import format_harvest_report, harvest_from_event_log
from .runtime.policy_scaffolder import scaffold_policy_from_report, write_scaffolded_policy

_PRESEED_POLICY = '''"""Workspace executable grant policy preseeded by `toas policy init`."""

from toas.runtime.executable_grants import ExecutableGrantPolicy
from toas.runtime.matchers import (
    ast_validate_python,
    base_read_only_policy,
    legacy_shell_grants,
    require_workspace_paths,
)


def _payload_hook(request):
    for check in (require_workspace_paths(respect_unbounded=True), ast_validate_python(), legacy_shell_grants()):
        decision = check(request)
        if decision is not None:
            return decision
    return None


policy = base_read_only_policy().merge(
    ExecutableGrantPolicy(default=False, payload_hook=_payload_hook)
)
'''


def _write_or_preview_policy(
    *,
    output_path: Path,
    code: str,
    force: bool,
    dry_run: bool,
    print_fn: Callable[..., None],
    label: str,
) -> None:
    if dry_run:
        print_fn(f"# [dry-run] {label} for {output_path}:\n{code}")
        return
    try:
        target = write_scaffolded_policy(output_path, code, force=force)
        print_fn(f"Executable policy written to {target}")
    except FileExistsError as exc:
        raise SystemExit(f"error: {exc} (use --force to overwrite)") from exc


def _parse_policy_write_args(
    args: list[str], *, usage: str, allow_events_path: bool
) -> tuple[Path, bool, bool, str | None]:
    output_path = Path(".toas/policy.py")
    force = False
    dry_run = False
    events_path_str = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--force":
            force = True
            i += 1
        elif arg == "--dry-run":
            dry_run = True
            i += 1
        elif arg == "--output":
            if i + 1 >= len(args):
                raise SystemExit(usage)
            output_path = Path(args[i + 1])
            i += 2
        elif allow_events_path and not arg.startswith("-") and events_path_str is None:
            events_path_str = arg
            i += 1
        else:
            raise SystemExit(f"unknown option: {arg}\n\n{POLICY_USAGE}")
    return output_path, force, dry_run, events_path_str


def run_cli_policy(
    args: list[str],
    *,
    default_events_path: Path | None = None,
    print_fn: Callable[..., None] = print,
) -> None:
    """Dispatch `toas policy init`, `harvest`, and `scaffold` commands."""
    if not args or args[0] in {"--help", "-h"}:
        print_fn(POLICY_USAGE)
        return

    sub = args[0]
    if sub == "init":
        output_path, force, dry_run, _ = _parse_policy_write_args(
            args[1:],
            usage="usage: toas policy init [--output <path>] [--force] [--dry-run]",
            allow_events_path=False,
        )
        _write_or_preview_policy(
            output_path=output_path,
            code=_PRESEED_POLICY,
            force=force,
            dry_run=dry_run,
            print_fn=print_fn,
            label="init",
        )
        return

    if sub == "harvest":
        events_path = (
            Path(args[1]) if len(args) > 1 else (default_events_path or Path(".toas/events.jsonl"))
        )
        report = harvest_from_event_log(events_path)
        print_fn(format_harvest_report(report))
        return

    if sub == "scaffold":
        output_path, force, dry_run, events_path_str = _parse_policy_write_args(
            args[1:],
            usage="usage: toas policy scaffold [events_path] [--output <path>] [--force] [--dry-run]",
            allow_events_path=True,
        )
        events_path = (
            Path(events_path_str)
            if events_path_str
            else (default_events_path or Path(".toas/events.jsonl"))
        )
        report = harvest_from_event_log(events_path)
        code = scaffold_policy_from_report(report)
        _write_or_preview_policy(
            output_path=output_path,
            code=code,
            force=force,
            dry_run=dry_run,
            print_fn=print_fn,
            label="scaffold",
        )
        return

    raise SystemExit(f"unknown policy command: {sub}\n\n{POLICY_USAGE}")
