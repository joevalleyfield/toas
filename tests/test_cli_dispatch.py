from __future__ import annotations

from dataclasses import replace

import pytest

from toas.cli_dispatch import _COMMANDS, DispatchDeps, dispatch_main


def _deps(calls: list[tuple[str, tuple, dict]]):
    def _rec(name):
        return lambda *args, **kwargs: calls.append((name, args, kwargs))

    return DispatchDeps(
        run_help=_rec("help"),
        run_step=_rec("step"),
        run_step_async=_rec("step_async"),
        run_watch=_rec("watch"),
        run_cancel=_rec("cancel"),
        run_backend=_rec("backend"),
        run_heads=_rec("heads"),
        run_graph=_rec("graph"),
        run_transcript=_rec("transcript"),
        run_llm_input=_rec("llm_input"),
        run_prompt=_rec("prompt"),
        run_prompts=_rec("prompts"),
        run_history=_rec("history"),
        run_session_path=_rec("session_path"),
        run_session_continue=_rec("session_continue"),
        run_surface=_rec("surface"),
        run_ancestry=_rec("ancestry"),
        run_diff=_rec("diff"),
        run_index_rebuild=_rec("index_rebuild"),
        run_daemon=_rec("daemon"),
        run_host=_rec("host"),
        run_replay_script=_rec("replay_script"),
        run_debug_cancel_latency=_rec("debug_cancel_latency"),
        run_spill=_rec("spill"),
        run_new=_rec("new"),
        run_edit=_rec("edit"),
    )


def test_dispatch_defaults_to_step():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main([], deps=_deps(calls))
    assert calls == [("step", (), {})]


def test_dispatch_spill_telemetry_command():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["spill", "telemetry", "--json"], deps=_deps(calls))
    assert calls == [("spill", (["telemetry", "--json"],), {})]
    with pytest.raises(SystemExit, match="spill telemetry command is not configured"):
        dispatch_main(["spill", "telemetry"], deps=replace(_deps([]), run_spill=None))


def test_dispatch_state_seed_is_retired():
    with pytest.raises(SystemExit, match="unknown command: state-seed"):
        dispatch_main(["state-seed"], deps=_deps([]))


def test_dispatch_new_parses_slug_and_edit_flag():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["new", "add-task"], deps=_deps(calls))
    assert calls == [("new", ("add-task",), {"edit": False, "lf": False})]
    calls.clear()
    dispatch_main(["new"], deps=_deps(calls))
    assert calls == [("new", (None,), {"edit": False, "lf": False})]
    calls.clear()
    dispatch_main(["new", "add-task", "--edit"], deps=_deps(calls))
    assert calls == [("new", ("add-task",), {"edit": True, "lf": False})]
    calls.clear()
    dispatch_main(["new", "--edit"], deps=_deps(calls))
    assert calls == [("new", (None,), {"edit": True, "lf": False})]
    calls.clear()
    dispatch_main(["new", "--lf", "add-task", "--edit"], deps=_deps(calls))
    assert calls == [("new", ("add-task",), {"edit": True, "lf": True})]


def test_dispatch_edit_parses_optional_path():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["edit"], deps=_deps(calls))
    assert calls == [("edit", (None,), {})]
    calls.clear()
    dispatch_main(["edit", ".toas/session-261111-0900-x.md"], deps=_deps(calls))
    assert calls == [("edit", (".toas/session-261111-0900-x.md",), {})]


def test_dispatch_edit_rejects_extra_positional_args():
    with pytest.raises(SystemExit, match="usage: toas edit"):
        dispatch_main(["edit", "a.md", "b.md"], deps=_deps([]))


def test_dispatch_new_rejects_unknown_flag():
    with pytest.raises(SystemExit, match="unknown option: --bogus"):
        dispatch_main(["new", "x", "--bogus"], deps=_deps([]))


def test_dispatch_new_edit_unavailable_when_not_configured():
    deps = replace(_deps([]), run_new=None, run_edit=None)
    with pytest.raises(SystemExit, match="new command is not configured"):
        dispatch_main(["new", "x"], deps=deps)
    with pytest.raises(SystemExit, match="edit command is not configured"):
        dispatch_main(["edit", "x"], deps=deps)


def test_dispatch_watch_parses_flags():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["watch", "r1", "--offset", "5", "--follow"], deps=_deps(calls))
    assert calls == [("watch", ("r1",), {"offset": 5, "follow": True})]


def test_dispatch_prompt_parses_mode_and_constraints():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(
        ["prompt", "p/base", "--mode", "mimic", "--constraint", "a", "--constraint", "b"],
        deps=_deps(calls),
    )
    assert calls == [("prompt", ("p/base",), {"mode": "mimic", "constraints": ["a", "b"]})]


def test_dispatch_session_continue_parses_options():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(
        [
            "session",
            "continue",
            "--predecessor",
            ".toas/session.md",
            "--name",
            "next",
            "--ignore-preceding-graph",
            "--exclude-tail",
        ],
        deps=_deps(calls),
    )
    assert calls == [
        (
            "session_continue",
            (),
            {
                "predecessor_path": ".toas/session.md",
                "accepted_name": "next",
                "ignore_preceding_graph": True,
                "exclude_tail": True,
            },
        )
    ]


def test_dispatch_session_continue_usage_and_unavailable_paths():
    with pytest.raises(SystemExit, match="usage: toas session continue"):
        dispatch_main(["session"], deps=_deps([]))
    with pytest.raises(SystemExit, match="usage: toas session continue"):
        dispatch_main(["session", "continue", "--bad"], deps=_deps([]))
    with pytest.raises(SystemExit, match="session continuation is unavailable"):
        dispatch_main(["session", "continue"], deps=replace(_deps([]), run_session_continue=None))


def test_dispatch_ancestry_parses_depth_and_full():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["ancestry", "n1", "--depth", "3", "--full"], deps=_deps(calls))
    assert calls == [("ancestry", ("n1",), {"depth": 3, "full": True})]


def test_dispatch_unknown_command_raises():
    with pytest.raises(SystemExit, match="unknown command: nope"):
        dispatch_main(["nope"], deps=_deps([]))


def test_dispatch_help_and_step_async_and_step_unknown_option():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["help"], deps=_deps(calls))
    dispatch_main(["step", "--async"], deps=_deps(calls))
    assert calls == [("help", (), {}), ("step_async", (), {})]
    with pytest.raises(SystemExit, match="unknown option: --bad"):
        dispatch_main(["step", "--bad"], deps=_deps([]))


def test_dispatch_step_async_parses_session_override():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(
        ["step", "--async", "--session", ".toas/session-docs-keeper.md"], deps=_deps(calls)
    )
    assert calls == [("step_async", (), {"session_path": ".toas/session-docs-keeper.md"})]


def test_dispatch_step_async_parses_surface_override():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["step", "--async", "--surface", "docs"], deps=_deps(calls))
    assert calls == [("step_async", (), {"surface_id": "docs"})]


def test_dispatch_step_async_parses_max_turns():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["step", "--async", "4"], deps=_deps(calls))
    dispatch_main(["step", "3", "--async"], deps=_deps(calls))
    dispatch_main(["step", "--async", "-n", "5", "--session", "s.md"], deps=_deps(calls))
    assert calls == [
        ("step_async", (), {"max_turns": 4}),
        ("step_async", (), {"max_turns": 3}),
        ("step_async", (), {"session_path": "s.md", "max_turns": 5}),
    ]


def test_dispatch_step_parses_stdin_and_control():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["step", "--stdin", "--control", "/session show"], deps=_deps(calls))
    assert calls == [
        (
            "step",
            (),
            {
                "stdin_mode": True,
                "control": "/session show",
                "session_path": None,
                "surface_id": None,
            },
        )
    ]


def test_dispatch_step_parses_session_override():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["step", "--session", ".toas/session-roadmap.md"], deps=_deps(calls))
    assert calls == [
        (
            "step",
            (),
            {
                "stdin_mode": False,
                "control": None,
                "session_path": ".toas/session-roadmap.md",
                "surface_id": None,
            },
        )
    ]


def test_dispatch_step_parses_surface_override():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["step", "--surface", "docs"], deps=_deps(calls))
    assert calls == [("step", (), {"surface_id": "docs"})]


def test_dispatch_step_parses_infer_from_override():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["step", "--infer-from", "STATE/1"], deps=_deps(calls))
    assert calls == [
        (
            "step",
            (),
            {
                "stdin_mode": False,
                "control": None,
                "session_path": None,
                "surface_id": None,
                "infer_from": "STATE/1",
            },
        )
    ]


def test_dispatch_step_parses_count_arguments():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["step", "5"], deps=_deps(calls))
    dispatch_main(["step", "-n", "3"], deps=_deps(calls))
    assert calls == [
        (
            "step",
            (),
            {
                "stdin_mode": False,
                "control": None,
                "session_path": None,
                "surface_id": None,
                "max_turns": 5,
            },
        ),
        (
            "step",
            (),
            {
                "stdin_mode": False,
                "control": None,
                "session_path": None,
                "surface_id": None,
                "max_turns": 3,
            },
        ),
    ]


def test_dispatch_step_control_requires_value():
    with pytest.raises(SystemExit, match=r"usage: toas step.*--control"):
        dispatch_main(["step", "--control"], deps=_deps([]))


def test_dispatch_watch_usage_and_validation_errors():
    with pytest.raises(SystemExit, match="usage: toas watch <run_id>"):
        dispatch_main(["watch"], deps=_deps([]))
    with pytest.raises(SystemExit, match="usage: toas watch <run_id>"):
        dispatch_main(["watch", "r1", "--offset"], deps=_deps([]))
    with pytest.raises(SystemExit, match="--offset requires an integer"):
        dispatch_main(["watch", "r1", "--offset", "x"], deps=_deps([]))
    with pytest.raises(SystemExit, match="unknown option: --bad"):
        dispatch_main(["watch", "r1", "--bad"], deps=_deps([]))


def test_dispatch_basic_commands_and_defaults():
    calls: list[tuple[str, tuple, dict]] = []
    deps = _deps(calls)
    dispatch_main(["cancel", "r1"], deps=deps)
    dispatch_main(["backend"], deps=deps)
    dispatch_main(["heads"], deps=deps)
    dispatch_main(["transcript"], deps=deps)
    dispatch_main(["llm-input", "n2"], deps=deps)
    dispatch_main(["prompts"], deps=deps)
    dispatch_main(["history"], deps=deps)
    dispatch_main(["session-path"], deps=deps)
    dispatch_main(["daemon"], deps=deps)
    dispatch_main(["surface", "list"], deps=deps)
    dispatch_main(["host", "serve", "--owner-pid", "1"], deps=deps)
    assert calls == [
        ("cancel", ("r1",), {}),
        ("backend", ("status",), {}),
        ("heads", (), {}),
        ("transcript", (None,), {}),
        ("llm_input", ("n2",), {"envelope": False}),
        ("prompts", (None,), {}),
        ("history", (10,), {}),
        ("session_path", (), {}),
        ("daemon", ("status",), {}),
        ("surface", ("list",), {}),
        ("host", (["serve", "--owner-pid", "1"],), {}),
    ]


def test_dispatch_llm_input_envelope_flag():
    calls: list[tuple[str, tuple, dict]] = []
    deps = _deps(calls)
    dispatch_main(["llm-input", "--envelope"], deps=deps)
    dispatch_main(["llm-input", "n2", "--envelope"], deps=deps)
    assert calls == [
        ("llm_input", (None,), {"envelope": True}),
        ("llm_input", ("n2",), {"envelope": True}),
    ]


def test_dispatch_transcript_and_llm_input_parse_sources():
    calls: list[tuple[str, tuple, dict]] = []
    deps = _deps(calls)
    dispatch_main(["transcript", "hot:n2", "--sources", "segments", "hot"], deps=deps)
    dispatch_main(
        [
            "transcript",
            "hot:n2",
            "--snapshots",
            "key",
            "--diffs",
            "step",
            "--projection",
            "milestones",
            "--record",
        ],
        deps=deps,
    )
    dispatch_main(["llm-input", "hot:n2", "--sources", "segments", "hot", "--envelope"], deps=deps)
    assert calls == [
        ("transcript", ("hot:n2",), {"source_tokens": ["segments", "hot"]}),
        (
            "transcript",
            ("hot:n2",),
            {"snapshots": "key", "diffs": "step", "projection": "milestones", "record": True},
        ),
        ("llm_input", ("hot:n2",), {"envelope": True, "source_tokens": ["segments", "hot"]}),
    ]


def test_dispatch_transcript_and_llm_input_help_raises_usage():
    with pytest.raises(SystemExit, match="usage: toas transcript"):
        dispatch_main(["transcript", "--help"], deps=_deps([]))
    with pytest.raises(SystemExit, match="usage: toas llm-input"):
        dispatch_main(["llm-input", "--help"], deps=_deps([]))


def test_dispatch_heads_help_raises_usage():
    with pytest.raises(
        SystemExit,
        match="usage: toas heads[\\s\\S]*selected history graph leaf set[\\s\\S]*compact branch-tip view",
    ):
        dispatch_main(["heads", "--help"], deps=_deps([]))


def test_dispatch_heads_parses_sources():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["heads", "--sources", "segments", "hot"], deps=_deps(calls))
    assert calls == [("heads", (), {"source_tokens": ["segments", "hot"]})]


def test_dispatch_history_help_and_invalid_limit_raise_usage():
    with pytest.raises(
        SystemExit,
        match="usage: toas history \\[limit\\] \\[anchor\\][\\s\\S]*show the current root-to-head lineage as a bounded readable window",
    ):
        dispatch_main(["history", "--help"], deps=_deps([]))
    with pytest.raises(
        SystemExit,
        match="usage: toas history \\[limit\\] \\[anchor\\][\\s\\S]*show the current root-to-head lineage as a bounded readable window",
    ):
        dispatch_main(["history", "bogus", "n2"], deps=_deps([]))


def test_dispatch_history_parses_sources():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["history", "n2"], deps=_deps(calls))
    dispatch_main(["history", "5", "hot:n2", "--sources", "segments", "hot"], deps=_deps(calls))
    assert calls == [
        ("history", (10,), {"anchor_id": "n2"}),
        ("history", (5,), {"source_tokens": ["segments", "hot"], "anchor_id": "hot:n2"}),
    ]


def test_dispatch_graph_help_raises_usage():
    with pytest.raises(
        SystemExit,
        match="usage: toas graph \\[anchor\\] \\[-N\\] \\[\\+N\\] \\[--projection temporal\\|consequence\\][\\s\\S]*hot history by default",
    ):
        dispatch_main(["graph", "--help"], deps=_deps([]))


def test_dispatch_graph_parses_sources_and_stitch_diagnostics():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(
        ["graph", "--sources", "segments", "hot", "--stitch-diagnostics"],
        deps=_deps(calls),
    )
    assert calls == [
        (
            "graph",
            ("temporal",),
            {"source_tokens": ["segments", "hot"], "stitch_diagnostics": True},
        )
    ]


def test_dispatch_graph_parses_local_neighborhood():
    calls: list[tuple[str, tuple, dict]] = []
    dispatch_main(["graph", "n42", "-3", "+2"], deps=_deps(calls))
    assert calls == [
        (
            "graph",
            ("temporal",),
            {"anchor_id": "n42", "before": 3, "after": 2},
        )
    ]


def test_dispatch_debug_cancel_latency():
    calls: list[tuple[str, tuple, dict]] = []
    deps = _deps(calls)
    dispatch_main(["debug", "cancel-latency", ".toas/host-stream-debug.jsonl"], deps=deps)
    assert calls == [("debug_cancel_latency", (".toas/host-stream-debug.jsonl",), {})]


def test_dispatch_surface_bind_and_select_variants():
    calls: list[tuple[str, tuple, dict]] = []
    deps = _deps(calls)
    dispatch_main(["surface", "bind", "docs", ".toas/session-docs.md"], deps=deps)
    dispatch_main(
        ["surface", "bind", "docs", ".toas/session-docs.md", "--reason", "seed"], deps=deps
    )
    dispatch_main(["surface", "select", "docs"], deps=deps)
    dispatch_main(
        [
            "surface",
            "rebind",
            "docs",
            "--from-head",
            "n1",
            "--to-head",
            "n9",
            "--reason",
            "manual repair",
        ],
        deps=deps,
    )
    assert calls == [
        ("surface", ("bind", "docs", ".toas/session-docs.md"), {"reason": None}),
        ("surface", ("bind", "docs", ".toas/session-docs.md"), {"reason": "seed"}),
        ("surface", ("select", "docs"), {}),
        ("surface", ("rebind", "docs", "n1", "n9"), {"reason": "manual repair"}),
    ]


def test_dispatch_prompt_and_ancestry_usage_errors():
    with pytest.raises(SystemExit, match="usage: toas prompt <ref>"):
        dispatch_main(["prompt"], deps=_deps([]))
    with pytest.raises(SystemExit, match="usage: toas prompt <ref>"):
        dispatch_main(["prompt", "p/base", "--mode"], deps=_deps([]))
    with pytest.raises(SystemExit, match="usage: toas prompt <ref>"):
        dispatch_main(["prompt", "p/base", "--constraint"], deps=_deps([]))
    with pytest.raises(SystemExit, match="usage: toas ancestry <message_id>"):
        dispatch_main(["ancestry"], deps=_deps([]))
    with pytest.raises(SystemExit, match="usage: toas ancestry <message_id>"):
        dispatch_main(["ancestry", "n1", "--depth"], deps=_deps([]))
    with pytest.raises(SystemExit, match="--depth requires an integer"):
        dispatch_main(["ancestry", "n1", "--depth", "x"], deps=_deps([]))
    with pytest.raises(SystemExit, match="unknown option: --bad"):
        dispatch_main(["ancestry", "n1", "--bad"], deps=_deps([]))


def test_dispatch_diff_and_index_variants():
    calls: list[tuple[str, tuple, dict]] = []
    deps = _deps(calls)
    dispatch_main(["diff", "a", "b"], deps=deps)
    dispatch_main(["diff", "a", "b", "--full"], deps=deps)
    dispatch_main(["index"], deps=deps)
    assert calls == [
        ("diff", ("a", "b"), {"full": False}),
        ("diff", ("a", "b"), {"full": True}),
        ("index_rebuild", (), {}),
    ]
    with pytest.raises(SystemExit, match="usage: toas diff <head_a> <head_b>"):
        dispatch_main(["diff", "a"], deps=_deps([]))
    with pytest.raises(SystemExit, match="unknown index command: bad"):
        dispatch_main(["index", "bad"], deps=_deps([]))


def test_dispatch_replay_script_variants():
    calls: list[tuple[str, tuple, dict]] = []
    deps = _deps(calls)
    dispatch_main(["replay-script", "fixtures/replay.yaml"], deps=deps)
    dispatch_main(
        ["replay-script", "fixtures/replay.yaml", "--output", "out.json", "--dry-run"], deps=deps
    )
    assert calls == [
        ("replay_script", ("fixtures/replay.yaml",), {"output_path": None, "dry_run": False}),
        ("replay_script", ("fixtures/replay.yaml",), {"output_path": "out.json", "dry_run": True}),
    ]
    with pytest.raises(SystemExit, match="usage: toas replay-script"):
        dispatch_main(["replay-script"], deps=_deps([]))
    with pytest.raises(SystemExit, match="usage: toas replay-script"):
        dispatch_main(["replay-script", "fixtures/replay.yaml", "--output"], deps=_deps([]))
    with pytest.raises(SystemExit, match="unknown option: --bad"):
        dispatch_main(["replay-script", "fixtures/replay.yaml", "--bad"], deps=_deps([]))


def test_dispatch_step_async_rejects_both_session_and_surface():
    with pytest.raises(SystemExit, match="step --async accepts only one"):
        dispatch_main(["step", "--async", "--session", "x.md", "--surface", "s1"], deps=_deps([]))


def test_dispatch_step_rejects_both_session_and_surface():
    with pytest.raises(SystemExit, match="step accepts only one"):
        dispatch_main(["step", "--session", "x.md", "--surface", "s1"], deps=_deps([]))


def test_dispatch_step_forwards_each_preview_mode():
    calls = []
    deps = _deps(calls)
    dispatch_main(["step", "--preview-request"], deps=deps)
    dispatch_main(["step", "--preview-request-pretty"], deps=deps)
    dispatch_main(["step", "--preview-response"], deps=deps)
    assert calls[0] == (
        "step",
        (),
        {
            "stdin_mode": False,
            "control": None,
            "session_path": None,
            "surface_id": None,
            "preview_request": True,
        },
    )
    assert calls[1][-1]["preview_request"] is True
    assert calls[1][-1]["preview_request_pretty"] is True
    assert calls[2][-1]["preview_response"] is True


def test_dispatch_debug_unknown_subcommand():
    with pytest.raises(SystemExit, match="unknown debug command"):
        dispatch_main(["debug", "unknown", "path.jsonl"], deps=_deps([]))


def test_dispatch_surface_with_reason_non_bind(monkeypatch):
    calls = []
    deps = _deps(calls)
    # Force a reason to be returned for a non-bind/rebind subcommand to exercise line 122
    monkeypatch.setattr(
        "toas.cli_dispatch.parse_surface_options",
        lambda argv: ("select", ("s1",), "forced-reason"),
    )
    dispatch_main(["surface", "select", "s1"], deps=deps)
    assert calls == [("surface", ("select", "s1"), {"reason": "forced-reason"})]


def test_dispatch_step_help_forms_raise_structured_help():
    from toas.cli_usage import STEP_HELP

    for cmd in [
        ["step", "--help"],
        ["step", "-h"],
        ["help", "step"],
        ["--help", "step"],
        ["-h", "step"],
    ]:
        with pytest.raises(SystemExit) as exc_info:
            dispatch_main(cmd, deps=_deps([]))
        assert exc_info.value.code == STEP_HELP

    assert "Input & Ingress:" in STEP_HELP
    assert "--session <path>" in STEP_HELP
    assert "--stdin" in STEP_HELP
    assert "--control <slash_command>" in STEP_HELP
    assert "Seeding a Conversation:" in STEP_HELP
    assert "## TOAS:SYSTEM" in STEP_HELP
    assert "bootstrap_prompt_ref" in STEP_HELP
    assert "Inspection & Previews:" in STEP_HELP
    assert "--preview-request" in STEP_HELP
    assert "--preview-response" in STEP_HELP
    assert "Trajectory Steering:" in STEP_HELP
    assert "--infer-from <label>" in STEP_HELP
    assert "Deprecated:" in STEP_HELP
    assert "--async" in STEP_HELP
    assert "--surface <surface_id>" in STEP_HELP
    assert "Notes:" in STEP_HELP
    assert "Examples:" in STEP_HELP


def test_dispatch_subcommand_help_routing():
    subcommands = [
        ("heads", "usage: toas heads"),
        ("graph", "usage: toas graph"),
        ("transcript", "usage: toas transcript"),
        ("llm-input", "usage: toas llm-input"),
        ("history", "usage: toas history"),
        ("watch", "usage: toas watch"),
        ("cancel", "usage: toas cancel"),
        ("backend", "usage: toas backend"),
        ("prompt", "usage: toas prompt"),
        ("prompts", "usage: toas prompts"),
        ("session-path", "usage: toas session-path"),
        ("session", "usage: toas session continue"),
        ("surface", "usage: toas surface"),
        ("ancestry", "usage: toas ancestry"),
        ("diff", "usage: toas diff"),
        ("index", "usage: toas index"),
        ("daemon", "usage: toas daemon"),
        ("service", "usage: toas daemon"),
        ("host", "usage: toas host"),
        ("transport", "usage: toas host"),
        ("replay-script", "usage: toas replay-script"),
        ("debug", "usage: toas debug"),
        ("new", "usage: toas new"),
        ("edit", "usage: toas edit"),
    ]

    for subcmd, expected in subcommands:
        with pytest.raises(SystemExit, match=expected):
            dispatch_main([subcmd, "--help"], deps=_deps([]))
        with pytest.raises(SystemExit, match=expected):
            dispatch_main([subcmd, "-h"], deps=_deps([]))
        with pytest.raises(SystemExit, match=expected):
            dispatch_main(["help", subcmd], deps=_deps([]))
        with pytest.raises(SystemExit, match=expected):
            dispatch_main(["--help", subcmd], deps=_deps([]))


def test_dispatch_unspecialized_and_unknown_help_fallbacks():
    calls: list[tuple[str, tuple, dict]] = []
    deps = _deps(calls)

    dispatch_main(["help", "nonesuch"], deps=deps)
    dispatch_main(["--help", "nonesuch"], deps=deps)
    assert calls == [("help", (), {}), ("help", (), {})]

    with pytest.raises(SystemExit, match="unknown command: nonesuch"):
        dispatch_main(["nonesuch", "--help"], deps=deps)


def test_dispatch_is_a_command_table():
    """The seam is a lookup table: a registered command dispatches, an
    unregistered one raises the exact unknown-command error, and alias
    keys are first-class entries that resolve to the same handler."""
    assert isinstance(_COMMANDS, dict)
    # Aliases are registry entries sharing handlers with their primary.
    assert _COMMANDS["service"] is _COMMANDS["daemon"]
    assert _COMMANDS["transport"] is _COMMANDS["host"]
    # A registered command dispatches through the table.
    calls: list[tuple[str, tuple, dict]] = []
    _COMMANDS["heads"](["heads"], _deps(calls))
    assert calls == [("heads", (), {})]
    # An unregistered command is rejected by the dispatcher, not a branch.
    with pytest.raises(SystemExit, match="unknown command: not-in-table"):
        dispatch_main(["not-in-table"], deps=_deps([]))
