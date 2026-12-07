from __future__ import annotations

import re

from .cli_usage import (
    EDIT_USAGE,
    GRAPH_USAGE,
    HEADS_USAGE,
    HISTORY_USAGE,
    LLM_INPUT_USAGE,
    SESSION_CONTINUE_USAGE,
    STEP_ASYNC_USAGE,
    STEP_HELP,
    STEP_USAGE,
    SURFACE_USAGE,
    TRANSCRIPT_USAGE,
)

SURFACE_BIND_USAGE = "usage: toas surface bind <surface_id> <transcript_path> [--reason <text>]"
SURFACE_SELECT_USAGE = "usage: toas surface select <surface_id>"
SURFACE_REBIND_USAGE = "usage: toas surface rebind <surface_id> --from-head <head_id> --to-head <head_id> --reason <text>"


def parse_step_options(argv: list[str]) -> tuple[bool, bool, bool, bool, str | None, str | None, str | None, str | None, int | None, bool]:
    stdin_mode = False
    offline = False
    preview_request = False
    preview_request_pretty = False
    preview_response = False
    control: str | None = None
    session_path: str | None = None
    surface_id: str | None = None
    infer_from: str | None = None
    max_turns: int | None = None
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg in {"--help", "-h"}:
            raise SystemExit(STEP_HELP)
        if arg in {"-n", "--count", "--max-turns"}:
            if i + 1 >= len(argv):
                raise SystemExit(STEP_USAGE)
            val = argv[i + 1]
            if not val.isdigit() or int(val) <= 0:
                raise SystemExit("step count must be a positive integer")
            max_turns = int(val)
            i += 2
            continue
        if arg == "--offline":
            offline = True
            i += 1
            continue
        if arg == "--stdin":
            stdin_mode = True
            i += 1
            continue
        if arg in {"--preview", "--preview-request"}:
            preview_request = True
            i += 1
            continue
        if arg == "--preview-request-pretty":
            preview_request = True
            preview_request_pretty = True
            i += 1
            continue
        if arg == "--preview-response":
            preview_response = True
            i += 1
            continue
        if arg == "--control":
            if i + 1 >= len(argv):
                raise SystemExit(STEP_USAGE)
            control = argv[i + 1]
            i += 2
            continue
        if arg == "--infer-from":
            if i + 1 >= len(argv):
                raise SystemExit(STEP_USAGE)
            infer_from = argv[i + 1]
            i += 2
            continue
        if arg == "--session":
            if i + 1 >= len(argv):
                raise SystemExit(STEP_USAGE)
            session_path = argv[i + 1]
            i += 2
            continue
        if arg == "--surface":
            if i + 1 >= len(argv):
                raise SystemExit(STEP_USAGE)
            surface_id = argv[i + 1]
            i += 2
            continue
        if not arg.startswith("-"):
            if max_turns is not None:
                raise SystemExit(STEP_USAGE)
            if not arg.isdigit() or int(arg) <= 0:
                raise SystemExit("step count must be a positive integer")
            max_turns = int(arg)
            i += 1
            continue
        raise SystemExit(f"unknown option: {arg}")
    return stdin_mode, preview_request, preview_request_pretty, preview_response, control, session_path, surface_id, infer_from, max_turns, offline


def parse_step_async_options(argv: list[str]) -> tuple[str | None, str | None, int | None]:
    session_path: str | None = None
    surface_id: str | None = None
    max_turns: int | None = None
    i = 2 if len(argv) > 1 and (argv[1] == "--async" or argv[0] == "step-async") else 1
    while i < len(argv):
        arg = argv[i]
        if arg == "--async":
            i += 1
            continue
        if arg in {"--help", "-h"}:
            raise SystemExit(STEP_HELP)
        if arg in {"-n", "--count", "--max-turns"}:
            if i + 1 >= len(argv):
                raise SystemExit(STEP_ASYNC_USAGE)
            val = argv[i + 1]
            if not val.isdigit() or int(val) <= 0:
                raise SystemExit("step count must be a positive integer")
            max_turns = int(val)
            i += 2
            continue
        if arg == "--session":
            if i + 1 >= len(argv):
                raise SystemExit(STEP_ASYNC_USAGE)
            session_path = argv[i + 1]
            i += 2
            continue
        if arg == "--surface":
            if i + 1 >= len(argv):
                raise SystemExit(STEP_ASYNC_USAGE)
            surface_id = argv[i + 1]
            i += 2
            continue
        if not arg.startswith("-"):
            if max_turns is not None:
                raise SystemExit(STEP_ASYNC_USAGE)
            if not arg.isdigit() or int(arg) <= 0:
                raise SystemExit("step count must be a positive integer")
            max_turns = int(arg)
            i += 1
            continue
        raise SystemExit(f"unknown option: {arg}")
    return session_path, surface_id, max_turns


def parse_session_continue_options(argv: list[str]) -> tuple[str | None, str | None, bool, bool]:
    if len(argv) < 2 or argv[1] != "continue":
        raise SystemExit(SESSION_CONTINUE_USAGE)
    predecessor_path: str | None = None
    accepted_name: str | None = None
    ignore_preceding_graph = False
    exclude_tail = False
    i = 2
    while i < len(argv):
        arg = argv[i]
        if arg in {"--help", "-h"}:
            raise SystemExit(SESSION_CONTINUE_USAGE)
        if arg == "--predecessor" and i + 1 < len(argv):
            predecessor_path = argv[i + 1]
            i += 2
            continue
        if arg == "--name" and i + 1 < len(argv):
            accepted_name = argv[i + 1]
            i += 2
            continue
        if arg == "--ignore-preceding-graph":
            ignore_preceding_graph = True
            i += 1
            continue
        if arg == "--exclude-tail":
            exclude_tail = True
            i += 1
            continue
        raise SystemExit(SESSION_CONTINUE_USAGE)
    return predecessor_path, accepted_name, ignore_preceding_graph, exclude_tail


def parse_surface_options(argv: list[str]) -> tuple[str, tuple[str, ...], str | None]:
    if len(argv) < 2:
        raise SystemExit(SURFACE_USAGE)
    sub = argv[1]
    if sub in {"--help", "-h"}:
        raise SystemExit(SURFACE_USAGE)
    if sub == "list":
        return "list", (), None
    if sub == "bind":
        if len(argv) < 4:
            raise SystemExit(SURFACE_BIND_USAGE)
        reason = None
        if len(argv) > 4:
            if len(argv) != 6 or argv[4] != "--reason":
                raise SystemExit(SURFACE_BIND_USAGE)
            reason = argv[5]
        return "bind", (argv[2], argv[3]), reason
    if sub == "select":
        if len(argv) < 3:
            raise SystemExit(SURFACE_SELECT_USAGE)
        return "select", (argv[2],), None
    if sub == "rebind":
        if len(argv) < 3:
            raise SystemExit(SURFACE_REBIND_USAGE)
        surface_id = argv[2]
        from_head_id = None
        to_head_id = None
        reason = None
        i = 3
        while i < len(argv):
            arg = argv[i]
            if arg == "--from-head" and i + 1 < len(argv):
                from_head_id = argv[i + 1]
                i += 2
                continue
            if arg == "--to-head" and i + 1 < len(argv):
                to_head_id = argv[i + 1]
                i += 2
                continue
            if arg == "--reason" and i + 1 < len(argv):
                reason = argv[i + 1]
                i += 2
                continue
            raise SystemExit(SURFACE_REBIND_USAGE)
        if not from_head_id or not to_head_id or not reason:
            raise SystemExit(SURFACE_REBIND_USAGE)
        return "rebind", (surface_id, from_head_id, to_head_id), reason
    raise SystemExit(f"unknown surface command: {sub}")


def parse_watch_options(argv: list[str]) -> tuple[int, bool]:
    offset = 0
    follow = False
    i = 2
    while i < len(argv):
        if argv[i] == "--offset":
            if i + 1 >= len(argv):
                raise SystemExit("usage: toas watch <run_id> [--offset <n>] [--follow]")
            try:
                offset = int(argv[i + 1])
            except ValueError as exc:
                raise SystemExit("--offset requires an integer") from exc
            i += 2
        elif argv[i] == "--follow":
            follow = True
            i += 1
        else:
            raise SystemExit(f"unknown option: {argv[i]}")
    return offset, follow


def parse_new_options(argv: list[str]) -> tuple[str | None, bool, bool]:
    slug: str | None = None
    edit = False
    lf = False
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == "--edit":
            edit = True
            i += 1
            continue
        if arg == "--lf":
            lf = True
            i += 1
            continue
        if not arg.startswith("-") and slug is None:
            slug = arg
            i += 1
            continue
        raise SystemExit(f"unknown option: {arg}")
    return slug, edit, lf


def parse_edit_options(argv: list[str]) -> str | None:
    if len(argv) > 2:
        raise SystemExit(EDIT_USAGE)
    return argv[1] if len(argv) > 1 else None


def parse_prompt_options(argv: list[str]) -> tuple[str, list[str] | None]:
    mode = "direct"
    constraints: list[str] = []
    i = 2
    while i < len(argv):
        token = argv[i]
        if token == "--mode":
            if i + 1 >= len(argv):
                raise SystemExit("usage: toas prompt <ref> [--mode <direct|mimic>] [--constraint <name> ...]")
            mode = argv[i + 1]
            i += 2
            continue
        if token == "--constraint":
            if i + 1 >= len(argv):
                raise SystemExit("usage: toas prompt <ref> [--mode <direct|mimic>] [--constraint <name> ...]")
            constraints.append(argv[i + 1])
            i += 2
            continue
        raise SystemExit(f"unknown option: {token}")
    return mode, constraints or None


def parse_heads_options(argv: list[str]) -> list[str] | None:
    source_tokens: list[str] | None = None
    i = 1
    while i < len(argv):
        token = argv[i]
        if token == "--sources":
            if i + 1 >= len(argv):
                raise SystemExit(HEADS_USAGE)
            source_tokens = []
            i += 1
            while i < len(argv) and not argv[i].startswith("--"):
                source_tokens.append(argv[i])
                i += 1
            if not source_tokens:
                raise SystemExit(HEADS_USAGE)
            continue
        raise SystemExit(f"unknown option: {token}")
    return source_tokens


def parse_history_options(argv: list[str]) -> tuple[int, list[str] | None, str | None]:
    positionals: list[str] = []
    source_tokens: list[str] | None = None
    i = 1
    while i < len(argv):
        token = argv[i]
        if token == "--sources":
            if i + 1 >= len(argv):
                raise SystemExit(HISTORY_USAGE)
            source_tokens = []
            i += 1
            while i < len(argv) and not argv[i].startswith("--"):
                source_tokens.append(argv[i])
                i += 1
            if not source_tokens:
                raise SystemExit(HISTORY_USAGE)
            continue
        if token.startswith("--"):
            raise SystemExit(f"unknown option: {token}")
        positionals.append(token)
        i += 1
    if len(positionals) > 2:
        raise SystemExit(HISTORY_USAGE)
    if not positionals:
        return 10, source_tokens, None
    if len(positionals) == 1:
        try:
            return int(positionals[0]), source_tokens, None
        except ValueError:
            return 10, source_tokens, positionals[0]
    try:
        limit = int(positionals[0])
    except ValueError as exc:
        raise SystemExit(HISTORY_USAGE) from exc
    return limit, source_tokens, positionals[1]


def parse_transcript_options(
    argv: list[str],
) -> tuple[str | None, list[str] | None, str | None, str | None, str | None, bool, str | None]:
    from .runtime.state_step import PROJECTION_ALIASES

    positionals: list[str] = []
    source_tokens: list[str] | None = None
    snapshots: str | None = None
    diffs: str | None = None
    projection: str | None = None
    record = False
    attempt: str | None = None
    i = 1
    while i < len(argv):
        token = argv[i]
        if token == "--sources":
            if i + 1 >= len(argv):
                raise SystemExit(TRANSCRIPT_USAGE)
            source_tokens = []
            i += 1
            while i < len(argv) and not argv[i].startswith("--"):
                source_tokens.append(argv[i])
                i += 1
            if not source_tokens:
                raise SystemExit(TRANSCRIPT_USAGE)
            continue
        if token == "--snapshots":
            if i + 1 >= len(argv):
                raise SystemExit(TRANSCRIPT_USAGE)
            snapshots = argv[i + 1]
            i += 2
            continue
        if token.startswith("--snapshots="):
            snapshots = token.split("=", 1)[1]
            i += 1
            continue
        if token == "--diffs":
            if i + 1 >= len(argv):
                raise SystemExit(TRANSCRIPT_USAGE)
            diffs = argv[i + 1]
            i += 2
            continue
        if token.startswith("--diffs="):
            diffs = token.split("=", 1)[1]
            i += 1
            continue
        if token == "--projection":
            if i + 1 >= len(argv):
                raise SystemExit(TRANSCRIPT_USAGE)
            projection = argv[i + 1]
            i += 2
            continue
        if token.startswith("--projection="):
            projection = token.split("=", 1)[1]
            i += 1
            continue
        if token == "--attempt":
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise SystemExit(TRANSCRIPT_USAGE)
            attempt = argv[i + 1]
            i += 2
            continue
        if token.startswith("--attempt="):
            attempt = token.split("=", 1)[1]
            i += 1
            continue
        if token == "--record":
            record = True
            i += 1
            continue
        if token.startswith("--"):
            raise SystemExit(f"unknown option: {token}")
        positionals.append(token)
        i += 1

    anchor_id: str | None = None
    if len(positionals) == 1:
        if positionals[0].lower() in PROJECTION_ALIASES and projection is None:
            projection = positionals[0].lower()
        else:
            anchor_id = positionals[0]
    elif len(positionals) == 2:
        if positionals[1].lower() in PROJECTION_ALIASES and projection is None:
            anchor_id = positionals[0]
            projection = positionals[1].lower()
        else:
            raise SystemExit(TRANSCRIPT_USAGE)
    elif len(positionals) > 2:
        raise SystemExit(TRANSCRIPT_USAGE)

    return anchor_id, source_tokens, snapshots, diffs, projection, record, attempt


def parse_llm_input_options(argv: list[str]) -> tuple[str | None, list[str] | None, bool]:
    return _parse_lineage_projection_options(argv, usage=LLM_INPUT_USAGE, allow_envelope=True)


def _parse_lineage_projection_options(
    argv: list[str],
    *,
    usage: str,
    allow_envelope: bool,
) -> tuple[str | None, list[str] | None, bool]:
    positionals: list[str] = []
    source_tokens: list[str] | None = None
    envelope = False
    i = 1
    while i < len(argv):
        token = argv[i]
        if token == "--sources":
            if i + 1 >= len(argv):
                raise SystemExit(usage)
            source_tokens = []
            i += 1
            while i < len(argv) and not argv[i].startswith("--"):
                source_tokens.append(argv[i])
                i += 1
            if not source_tokens:
                raise SystemExit(usage)
            continue
        if token == "--envelope" and allow_envelope:
            envelope = True
            i += 1
            continue
        if token.startswith("--"):
            raise SystemExit(f"unknown option: {token}")
        positionals.append(token)
        i += 1
    if len(positionals) > 1:
        raise SystemExit(usage)
    return (positionals[0] if positionals else None), source_tokens, envelope


def parse_graph_options(argv: list[str]) -> tuple[str, list[str] | None, bool, str | None, int | None, int | None]:
    projection = "temporal"
    source_tokens: list[str] | None = None
    stitch_diagnostics = False
    anchor_id: str | None = None
    before: int | None = None
    after: int | None = None
    i = 1
    while i < len(argv):
        token = argv[i]
        if token == "--projection":
            if i + 1 >= len(argv):
                raise SystemExit(GRAPH_USAGE)
            projection = argv[i + 1]
            i += 2
            continue
        if token == "--sources":
            if i + 1 >= len(argv):
                raise SystemExit(GRAPH_USAGE)
            source_tokens = []
            i += 1
            while i < len(argv) and not argv[i].startswith("--"):
                source_tokens.append(argv[i])
                i += 1
            if not source_tokens:
                raise SystemExit(GRAPH_USAGE)
            continue
        if token == "--stitch-diagnostics":
            stitch_diagnostics = True
            i += 1
            continue
        if re.fullmatch(r"-\d+", token):
            before = int(token[1:])
            i += 1
            continue
        if re.fullmatch(r"\+\d+", token):
            after = int(token[1:])
            i += 1
            continue
        if token.startswith("-"):
            raise SystemExit(f"unknown option: {token}")
        if anchor_id is not None:
            raise SystemExit(GRAPH_USAGE)
        anchor_id = token
        i += 1
    if projection not in {"temporal", "consequence"}:
        raise SystemExit(GRAPH_USAGE)
    if (before is not None or after is not None) and anchor_id is None:
        raise SystemExit(GRAPH_USAGE)
    return projection, source_tokens, stitch_diagnostics, anchor_id, before, after


def parse_ancestry_options(argv: list[str]) -> tuple[int | None, bool]:
    depth: int | None = None
    full = False
    i = 2
    while i < len(argv):
        if argv[i] == "--depth":
            if i + 1 >= len(argv):
                raise SystemExit("usage: toas ancestry <message_id> [--depth <n>] [--full]")
            try:
                depth = int(argv[i + 1])
            except ValueError as exc:
                raise SystemExit("--depth requires an integer") from exc
            i += 2
        elif argv[i] == "--full":
            full = True
            i += 1
        else:
            raise SystemExit(f"unknown option: {argv[i]}")
    return depth, full
