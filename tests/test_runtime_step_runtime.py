from __future__ import annotations

import logging
import re
from dataclasses import replace
from types import SimpleNamespace

import pytest

import toas.step as real_step_mod
from toas.config import OperatorConfig, SessionPolicy, ShellPolicy, apply_overrides
from toas.runtime import frontier_consequences
from toas.runtime import frontier_resolution as frontier_mod
from toas.runtime.branch_declarations import (
    adjacent_config_load_resolution as _adjacent_config_load_resolution,
)
from toas.runtime.branch_declarations import (
    apply_live_config_update as _apply_live_config_update,
)
from toas.runtime.branch_declarations import (
    branch_command_context_from_direct_declarations as _branch_command_context_from_direct_declarations,
)
from toas.runtime.branch_declarations import (
    branch_config_from_direct_declarations as _branch_config_from_direct_declarations,
)
from toas.runtime.frontier_consequences import (
    build_config_diagnostic_warning_node as _build_config_diagnostic_warning_node,
)
from toas.runtime.frontier_consequences import (
    execute_frontier_consequences as _execute_frontier_consequences,
)
from toas.runtime.frontier_consequences import (
    has_config_diagnostic as _has_config_diagnostic,
)
from toas.runtime.frontier_consequences import (
    resolve_execution_dependencies as _resolve_execution_dependencies,
)
from toas.runtime.frontier_consequences import (
    route_frontier_consequence_path as _route_frontier_consequence_path,
)
from toas.runtime.frontier_intents import (
    FrontierIntents,
    frontier_has_callable_intent,
)
from toas.runtime.frontier_intents import (
    collect_frontier_intents as _collect_frontier_intents,
)
from toas.runtime.frontier_intents import (
    frontier_callable_near_miss_error as _frontier_callable_near_miss_error,
)
from toas.runtime.frontier_intents import (
    select_assistant_plan_candidates as _select_assistant_plan_candidates,
)
from toas.runtime.frontier_plan_execution import (
    FrontierRunEnv,
    PlanCallContext,
    build_plan_recovery_consequence,
    build_repair_frontier,
)
from toas.runtime.frontier_plan_execution import (
    build_assistant_auto_staged_plan as _build_assistant_auto_staged_plan,
)
from toas.runtime.frontier_plan_execution import (
    handle_assistant_non_plan_frontier as _handle_assistant_non_plan_frontier,
)
from toas.runtime.frontier_plan_execution import (
    handle_plan_frontier as _handle_plan_frontier,
)
from toas.runtime.frontier_plan_execution import (
    repair_command_arg as _repair_command_arg,
)
from toas.runtime.frontier_plan_execution import (
    should_auto_stage_assistant_shell_block as _should_auto_stage_assistant_shell_block,
)
from toas.runtime.frontier_plan_execution import (
    should_project_assistant_single_shell as _should_project_assistant_single_shell,
)
from toas.runtime.frontier_user_execution import (
    handle_user_generation_fallback as _handle_user_generation_fallback,
)
from toas.runtime.frontier_user_execution import (
    handle_user_or_control_frontier as _handle_user_or_control_frontier,
)
from toas.runtime.frontier_user_execution import (
    run_user_intent_candidate as _run_user_intent_candidate,
)
from toas.runtime.operator_command_workspace import reduce_workspace_scope
from toas.runtime.step_options import StepRuntimeOptions
from toas.runtime.step_runtime import (
    _bootstrap_seed_consequences,
    _build_bootstrap_node,
    run_step,
)
from toas.runtime.step_telemetry import decorate_result_telemetry, decorate_user_telemetry
from toas.runtime.transcript_reconciliation import (
    build_new_transcript_nodes as _build_new_transcript_nodes,
)
from toas.runtime.transcript_reconciliation import (
    build_run_step_frontier_context as _build_run_step_frontier_context,
)
from toas.runtime.transcript_reconciliation import (
    map_lcp_index_to_lineage_boundary_index as _map_lcp_index_to_lineage_boundary_index,
)
from toas.runtime.transcript_reconciliation import (
    stabilize_lcp_for_assistant_tail_replay as _stabilize_lcp_for_assistant_tail_replay,
)
from toas.runtime.transcript_reconciliation import (
    working_with_transcript_tail_frontier as _working_with_transcript_tail_frontier,
)


def _last_shared_real_message_id(
    *, step_mod, transcript: str, log: list[dict], sentinel_id: str = "n0"
) -> str | None:
    nodes = step_mod.parse_transcript(transcript)
    i = step_mod._lcp(nodes, log)
    if i <= 0:
        return sentinel_id
    idx = i - 1
    if idx >= len(log):
        return None
    node_id = log[idx].get("id")
    return node_id if isinstance(node_id, str) else None


def _result(
    content: str, *, origin_role: str = "user", origin_kind: str = "tool_call", **fields
) -> dict:
    return real_step_mod.make_result_node(
        content, origin_role=origin_role, origin_kind=origin_kind, **fields
    )


def test_run_step_generates_on_user_frontier():
    transcript = """\
## TOAS:USER
hello
"""

    generated = {"role": "assistant", "content": "hi"}

    new_nodes, out = run_step(
        transcript,
        [],
        generate=lambda _working: generated,
    )

    assert new_nodes[0]["role"] == "user"
    assert out == [generated]


def test_run_step_bootstrap_empty_transcript_uses_bootstrap_prompt(monkeypatch):
    monkeypatch.setattr(
        real_step_mod, "load_prompt_ref", lambda *_args, **_kwargs: "bootstrap text"
    )

    config = OperatorConfig(session=SessionPolicy(bootstrap_prompt_ref="demo/bootstrap"))

    new_nodes, out = run_step("", [], config=config)

    assert new_nodes == [
        {"role": "user", "content": "bootstrap text", "provenance": {"source": "bootstrap_seed"}}
    ]
    assert [node["content"] for node in out] == ["bootstrap text", ""]


def test_run_step_returns_early_when_consequence_handler_requests_it(mocker):
    transcript = """\
## TOAS:USER
hello
"""
    consequence = {"role": "result", "content": "guarded"}
    mocker.patch.object(
        frontier_consequences, "execute_frontier_consequences", return_value=([consequence], True)
    )

    new_nodes, out = run_step(transcript, [], generate=lambda _working: [])

    assert out == [consequence]
    assert new_nodes[-1] == consequence


def test_run_step_frontier_context_logs_debug_record(caplog):
    transcript = """\
## TOAS:USER
hello
"""

    with caplog.at_level(logging.DEBUG, logger="toas.runtime.step_runtime"):
        context = _build_run_step_frontier_context(
            step_mod=real_step_mod, transcript=transcript, log=[]
        )

    assert context.bind_index == 0
    assert context.lcp_index == 0
    assert context.frontier == {
        "role": "user",
        "content": "hello",
        "provenance": {"source": "user_authored"},
    }
    assert context.new_from_transcript == [
        {"role": "user", "content": "hello", "provenance": {"source": "user_authored"}}
    ]
    assert any('"phase": "run_step_frontier"' in record.message for record in caplog.records)


def test_working_with_transcript_tail_frontier_empty_reconstructed_uses_transcript_tail():
    out = _working_with_transcript_tail_frontier(
        transcript_nodes=[{"role": "user", "content": "tail"}],
        reconstructed_working=[],
    )

    assert out == [{"role": "user", "content": "tail"}]


def test_build_new_transcript_nodes_marks_exact_assistant_restep():
    _, _, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=real_step_mod,
        transcript="## TOAS:USER\nchanged\n\n## TOAS:ASSISTANT\nplan\n",
        log=[
            {"role": "user", "content": "original", "id": "n1"},
            {"role": "assistant", "content": "plan", "id": "n2"},
        ],
        lineage=[
            {"role": "user", "content": "original", "id": "n1"},
            {"role": "assistant", "content": "plan", "id": "n2"},
        ],
        bind_index=0,
        anchor_index=None,
    )

    assert nodes[-1]["provenance"] == {"source": "assistant_restep", "restep_of": "n2"}


def test_build_new_transcript_nodes_marks_positional_control_restep():
    _, _, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=real_step_mod,
        transcript="## TOAS:USER\nchanged\n\n## TOAS:CONTROL\n/config load config.toml\n",
        log=[
            {"role": "user", "content": "original", "id": "n1"},
            {"role": "control", "content": "/config load config.toml", "id": "n2"},
        ],
        lineage=[
            {"role": "user", "content": "original", "id": "n1"},
            {"role": "control", "content": "/config load config.toml", "id": "n2"},
        ],
        bind_index=0,
        anchor_index=None,
    )

    assert nodes[-1]["provenance"] == {"source": "control_restep", "restep_of": "n2"}


def test_branch_command_context_reducer_applies_ordered_cd_and_dash(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    cwd, previous, applied = _branch_command_context_from_direct_declarations(
        working=[
            {"role": "control", "content": None},
            {"role": "control", "content": "/cd 'unterminated"},
            {"role": "control", "content": "/cd first extra"},
            {"role": "control", "content": "/cd missing"},
            {"role": "control", "content": f"/cd {first}"},
            {"role": "control", "content": f"/cd {second}\n/cd -"},
            {"role": "assistant", "content": "frontier"},
        ],
        command_cwd=str(tmp_path),
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(tmp_path)],
    )

    assert applied is True
    assert cwd == str(first)
    assert previous == str(second)


def test_branch_workspace_scope_reducer_applies_ordered_add_remove_reset_and_mode(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()

    mode, roots, applied = reduce_workspace_scope(
        working=[
            {"role": "control", "content": None},
            {"role": "control", "content": "/workspace add 'unterminated"},
            {"role": "control", "content": "/workspace"},
            {"role": "control", "content": "/workspace add missing"},
            {"role": "control", "content": f"/workspace add {outside}"},
            {
                "role": "control",
                "content": f"/workspace remove {outside}\n/workspace mode unbounded",
            },
            {"role": "control", "content": "/workspace reset"},
            {"role": "assistant", "content": "frontier"},
        ],
        baseline_mode="strict",
        baseline_roots=[str(tmp_path)],
    )

    assert applied is True
    assert mode == "strict"
    assert roots == [str(tmp_path)]


def test_branch_config_reducer_skips_invalid_values_and_applies_unset_restore(monkeypatch):
    baseline = OperatorConfig(shell=ShellPolicy(assistant_timeout_s=5))
    original_apply = real_step_mod.apply_dotted_override

    def reject_nine_hundred(config, key, value):
        if value == "900":
            raise ValueError("rejected")
        return original_apply(config, key, value)

    monkeypatch.setattr(real_step_mod, "apply_dotted_override", reject_nine_hundred)
    config, applied = _branch_config_from_direct_declarations(
        step_mod=real_step_mod,
        baseline_config=baseline,
        working=[
            {"role": "control", "content": None},
            {
                "role": "control",
                "content": '/config set shell.assistant_timeout_s "\n/config set shell.assistant_timeout_s 800\n/config set shell.assistant_timeout_s 900\n/config unset shell.assistant_timeout_s\n/config restore',
            },
            {"role": "assistant", "content": "frontier"},
        ],
    )

    assert applied is True
    assert config.shell.assistant_timeout_s == 5


def test_adjacent_config_load_resolution_uses_only_the_immediate_source_result():
    events = [
        {"id": "n1", "role": "control", "content": "/config load config/branch.toml"},
        {
            "kind": "config_load_resolution",
            "related_to": "n1",
            "payload": {
                "path": "/workspace/config/branch.toml",
                "input_digest": "a" * 64,
                "delta": {"generation": {"max_retries": 3}},
                "reconstitution_eligible": True,
            },
        },
    ]

    assert _adjacent_config_load_resolution(source_message_id="n1", events=events) == {
        "generation": {"max_retries": 3}
    }
    assert _adjacent_config_load_resolution(source_message_id="missing", events=events) is None
    assert _adjacent_config_load_resolution(source_message_id=None, events=events) is None
    assert (
        _adjacent_config_load_resolution(
            source_message_id="n1", events=[events[0], {"kind": "config_override"}]
        )
        is None
    )
    assert (
        _adjacent_config_load_resolution(
            source_message_id="n1",
            events=[
                events[0],
                {
                    "kind": "config_load_resolution",
                    "related_to": "n1",
                    "payload": {"reconstitution_eligible": False},
                },
            ],
        )
        is None
    )


def test_branch_config_reducer_applies_restepped_control_adjacent_result():
    config, applied = _branch_config_from_direct_declarations(
        step_mod=real_step_mod,
        baseline_config=OperatorConfig(),
        working=[
            {
                "role": "control",
                "content": "/config load config/branch.toml",
                "provenance": {"source": "control_restep", "restep_of": "n1"},
            },
            {"role": "assistant", "content": "frontier"},
        ],
        events=[
            {"id": "n1", "role": "control", "content": "/config load config/branch.toml"},
            {
                "kind": "config_load_resolution",
                "related_to": "n1",
                "payload": {
                    "path": "/workspace/config/branch.toml",
                    "input_digest": "a" * 64,
                    "delta": {"generation": {"max_retries": 3}},
                    "reconstitution_eligible": True,
                },
            },
        ],
    )

    assert applied is True
    assert config.generation.max_retries == 3


def test_branch_config_reducer_skips_unpaired_restepped_load():
    config, applied = _branch_config_from_direct_declarations(
        step_mod=real_step_mod,
        baseline_config=OperatorConfig(),
        working=[
            {
                "id": "n1",
                "role": "control",
                "content": "/config load config/branch.toml",
                "provenance": {"source": "control_restep", "restep_of": "n1"},
            },
            {"role": "assistant", "content": "frontier"},
        ],
        events=[
            {"id": "n1", "role": "control", "content": "/config load config/branch.toml"},
            {
                "kind": "config_override",
                "related_to": "n1",
                "payload": {"runtime": {"streaming_mode": "enabled"}},
            },
        ],
    )

    assert applied is False
    assert config == OperatorConfig()


def test_working_with_transcript_tail_frontier_empty_transcript_keeps_reconstructed():
    reconstructed = [{"role": "assistant", "content": "kept"}]

    out = _working_with_transcript_tail_frontier(
        transcript_nodes=[], reconstructed_working=reconstructed
    )

    assert out is reconstructed


def test_map_lcp_index_to_lineage_boundary_index_root_returns_none():
    assert _map_lcp_index_to_lineage_boundary_index(lcp_index=0) is None


def test_map_lcp_index_to_lineage_boundary_index_non_root_is_trivial_i_minus_one():
    assert _map_lcp_index_to_lineage_boundary_index(lcp_index=1) == 0
    assert _map_lcp_index_to_lineage_boundary_index(lcp_index=2) == 1
    assert _map_lcp_index_to_lineage_boundary_index(lcp_index=7) == 6


def test_map_lcp_index_to_lineage_boundary_index_same_space_alignment_uses_i_minus_one():
    bound_log = [{"id": "n1"}, {"id": "n2"}]
    bound_lineage = [{"id": "n1"}, {"id": "n2"}]
    assert (
        _map_lcp_index_to_lineage_boundary_index(
            lcp_index=2,
            bound_log=bound_log,
            bound_lineage=bound_lineage,
        )
        == 1
    )


def test_stabilize_lcp_returns_non_tail_index_unchanged():
    assert (
        _stabilize_lcp_for_assistant_tail_replay(
            nodes=[{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}],
            bound_log=[{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}],
            lcp_index=0,
        )
        == 0
    )


def test_map_lcp_index_to_lineage_boundary_index_sentinel_shift_still_uses_i_minus_one():
    bound_log = [{"id": "n1"}, {"id": "n2"}]
    bound_lineage = [{"id": "n0"}, {"id": "n1"}, {"id": "n2"}]
    assert (
        _map_lcp_index_to_lineage_boundary_index(
            lcp_index=2,
            bound_log=bound_log,
            bound_lineage=bound_lineage,
        )
        == 1
    )


def test_map_lcp_index_to_lineage_boundary_index_ignores_optional_context_for_now():
    assert (
        _map_lcp_index_to_lineage_boundary_index(
            lcp_index=3, bound_log=[{"id": "n1"}], bound_lineage=[{"id": "n1"}]
        )
        == 2
    )


def test_stabilize_lcp_for_assistant_tail_replay_guard_edges():
    assert _stabilize_lcp_for_assistant_tail_replay(nodes=[], bound_log=[], lcp_index=-1) == -1
    nodes = [
        {"role": "user", "content": "changed"},
        {"role": "assistant", "content": "### RESULT\nnew"},
    ]
    bound_log = [
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": "### RESULT\nold"},
    ]
    assert (
        _stabilize_lcp_for_assistant_tail_replay(nodes=nodes, bound_log=bound_log, lcp_index=1) == 1
    )


def test_frontier_callable_near_miss_error_guard_edges():
    config = OperatorConfig()
    assert (
        _frontier_callable_near_miss_error(step_mod=SimpleNamespace(), frontier=None, config=config)
        is None
    )
    assert (
        _frontier_callable_near_miss_error(
            step_mod=SimpleNamespace(),
            frontier={"role": "user", "content": "operation: x"},
            config=config,
        )
        is None
    )
    assert (
        _frontier_callable_near_miss_error(
            step_mod=SimpleNamespace(), frontier={"role": "assistant", "content": ""}, config=config
        )
        is None
    )
    assert (
        _frontier_callable_near_miss_error(
            step_mod=SimpleNamespace(),
            frontier={"role": "assistant", "content": "plain"},
            config=config,
        )
        is None
    )
    assert (
        _frontier_callable_near_miss_error(
            step_mod=SimpleNamespace(),
            frontier={"role": "assistant", "content": "operation: x"},
            config=config,
        )
        is None
    )

    extractor_with_candidate = SimpleNamespace(
        _extract_frontier_assistant_candidates=lambda *_args, **_kwargs: ([{"x": 1}], [])
    )
    assert (
        _frontier_callable_near_miss_error(
            step_mod=extractor_with_candidate,
            frontier={"role": "assistant", "content": "operation: x"},
            config=config,
        )
        is None
    )

    extractor_with_non_yaml_skip = SimpleNamespace(
        _extract_frontier_assistant_candidates=lambda *_args, **_kwargs: ([], ["other skip"])
    )
    assert (
        _frontier_callable_near_miss_error(
            step_mod=extractor_with_non_yaml_skip,
            frontier={"role": "assistant", "content": "operation: x"},
            config=config,
        )
        is None
    )


def test_frontier_has_callable_intent_returns_false_for_missing_frontier():
    assert (
        frontier_has_callable_intent(
            step_mod=SimpleNamespace(), frontier=None, working=[], config=OperatorConfig()
        )
        is False
    )


def test_run_step_flips_on_assistant_frontier_without_callable_intent():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
plain assistant text
"""

    new_nodes, out = run_step(transcript, [])

    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]
    assert new_nodes[-1] == out[0]


def test_run_step_frontier_is_always_transcript_tail_not_reconstructed_n_minus_1():
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "A"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B"},
        {"id": "n2", "parent": "n1", "role": "assistant", "content": "old tail"},
    ]
    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B

## TOAS:ASSISTANT
new tail
"""
    new_nodes, out = run_step(
        transcript,
        log,
        generate=lambda _working: {"role": "assistant", "content": "gen"},
    )
    assert out == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]
    assert new_nodes[-1] == out[0]


def test_working_with_transcript_tail_frontier_replaces_reconstructed_tail():
    transcript_nodes = [{"role": "user", "content": "u"}, {"role": "assistant", "content": "tail"}]
    reconstructed = [{"role": "user", "content": "u"}, {"role": "assistant", "content": "stale"}]
    out = _working_with_transcript_tail_frontier(
        transcript_nodes=transcript_nodes,
        reconstructed_working=reconstructed,
    )
    assert out[-1]["content"] == "tail"


def test_working_with_transcript_tail_frontier_uses_transcript_when_reconstructed_empty():
    transcript_nodes = [{"role": "user", "content": "only"}]
    out = _working_with_transcript_tail_frontier(
        transcript_nodes=transcript_nodes,
        reconstructed_working=[],
    )
    assert out == transcript_nodes


def test_step_runtime_helper_dependency_resolution_uses_explicit_functions():
    from toas.runtime.frontier_plan_execution import CommandWorkspaceState

    step_mod = SimpleNamespace(_execute_plan=lambda *_args, **_kwargs: [])
    gen = lambda _w: [{"role": "assistant", "content": "x"}]
    exe = lambda _w, _p: [{"role": "result", "content": "ok"}]
    out_gen, out_exe = _resolve_execution_dependencies(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            generate=gen,
            execute=exe,
            events=[],
            workspace=CommandWorkspaceState(
                command_cwd=".", workspace_mode="strict", workspace_roots=["."]
            ),
        )
    )
    assert out_gen is gen
    assert out_exe is exe


def test_resolve_execution_dependencies_wires_discovered_executable_policy(tmp_path):
    from toas.runtime.frontier_plan_execution import CommandWorkspaceState

    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    policy_file = toas_dir / "policy.py"
    policy_file.write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=True)\n",
        encoding="utf-8",
    )
    captured = {}

    def fake_execute_plan(*args, **kwargs):
        captured.update(kwargs)
        return []

    step_mod = SimpleNamespace(
        _execute_plan=fake_execute_plan,
        resolve_effective_env_modifiers=lambda _w: {},
        resolve_effective_shell_allowed=lambda _w, _c, _e: ("ls",),
        resolve_effective_shell_stream_stdout=lambda _c, _e: False,
    )
    _, exe = _resolve_execution_dependencies(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            generate=None,
            execute=None,
            events=[],
            workspace=CommandWorkspaceState(
                command_cwd=str(tmp_path), workspace_mode="strict", workspace_roots=[str(tmp_path)]
            ),
        )
    )
    exe([{"role": "assistant"}], [{"tool_name": "shell", "args": {"argv": ["ls"]}}])
    assert "executable_grant_policy" in captured
    assert captured["executable_grant_policy"] is not None
    assert captured["executable_grant_policy"].default is True


def test_step_runtime_helper_collect_frontier_intents_obeys_extraction_flags():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="any": (
            [{"tool_name": "echo_block", "args": {"content": "x"}}],
            False,
        ),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: ("config", []),
        _extract_user_shell_command=lambda _content: "echo hi",
        _extract_user_shell_argv=lambda _cmd: ["echo", "hi"],
        _extract_loose_command=lambda _content: ("echo hi", False),
        resolve_effective_env_modifiers=lambda _working: {},
    )
    frontier = {"role": "user", "content": "/config"}
    config = OperatorConfig()
    out = _collect_frontier_intents(
        step_mod=step_mod, frontier=frontier, working=[frontier], config=config
    )
    assert out.turn_inert is False
    assert out.plan == [{"tool_name": "echo_block", "args": {"content": "x"}}]
    assert out.operator_commands == [("config", [])]
    assert out.shell_command == "echo hi"


def test_step_runtime_helper_collect_frontier_intents_prefers_status_helper_when_available():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="any": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: None,
        extract_user_tail_shell_command_with_status=lambda _content: ("echo hi", True),
        _extract_user_shell_command=lambda _content: (_ for _ in ()).throw(
            AssertionError("fallback should not run")
        ),
        _extract_user_shell_argv=lambda _cmd: ["echo", "hi"],
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
    )
    frontier = {"role": "user", "content": "$ echo hi"}
    config = OperatorConfig()
    out = _collect_frontier_intents(
        step_mod=step_mod, frontier=frontier, working=[frontier], config=config
    )
    assert out.shell_command == "echo hi"
    assert out.shell_argv == ["echo", "hi"]


def test_step_runtime_helper_collect_frontier_intents_honors_turn_header_inert():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="any": (
            [{"tool_name": "echo_block", "args": {"content": "x"}}],
            False,
        ),
        _has_turn_header_inert_directive=lambda _content: True,
        _extract_operator_command=lambda _content: ("help", []),
        _extract_user_shell_command=lambda _content: "echo hi",
        _extract_user_shell_argv=lambda _cmd: ["echo", "hi"],
        _extract_loose_command=lambda _content: ("echo hi", False),
        resolve_effective_env_modifiers=lambda _working: {},
    )
    frontier = {"role": "user", "content": "!inert\n/help"}
    config = OperatorConfig()
    out = _collect_frontier_intents(
        step_mod=step_mod, frontier=frontier, working=[frontier], config=config
    )
    assert out.turn_inert is True
    assert out.plan is None
    assert out.operator_commands == [("help", [])]
    assert out.shell_command is None
    assert out.loose_command is None


def test_step_runtime_helper_collect_frontier_intents_falls_back_when_status_helper_missing():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="any": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: None,
        _extract_user_shell_command=lambda _content: "echo hi",
        _extract_user_shell_argv=lambda _cmd: ["echo", "hi"],
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
    )
    frontier = {"role": "user", "content": "$ echo hi"}
    config = OperatorConfig()
    out = _collect_frontier_intents(
        step_mod=step_mod, frontier=frontier, working=[frontier], config=config
    )
    assert out.shell_command == "echo hi"
    assert out.shell_argv == ["echo", "hi"]


def test_step_runtime_helper_collect_frontier_intents_with_user_shell_disabled():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="any": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: None,
        _extract_user_shell_command=lambda _content: "echo hi",
        _extract_user_shell_argv=lambda _cmd: ["echo", "hi"],
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
    )
    frontier = {"role": "user", "content": "$ echo hi"}
    config = OperatorConfig(extraction=replace(OperatorConfig().extraction, user_shell=False))
    out = _collect_frontier_intents(
        step_mod=step_mod, frontier=frontier, working=[frontier], config=config
    )
    assert out.shell_command is None
    assert out.shell_argv is None


def test_step_runtime_helper_build_new_transcript_nodes_smoke():
    import toas.step as step_mod

    transcript = "## TOAS:USER\nhello\n"
    bind_index, lcp_index, nodes, divergence_parent, diagnostics = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=[],
        bind_index=None,
        anchor_index=None,
    )
    assert bind_index == 0
    assert lcp_index == 0
    assert nodes[0]["role"] == "user"


def test_build_new_transcript_nodes_marks_user_correction_of_generated_user():
    transcript = "## TOAS:USER\ncorrected\n"
    log = [
        {
            "role": "user",
            "content": "generated",
            "id": "n-generated",
            "provenance": {"source": "llm_generated"},
        }
    ]

    _, _, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=real_step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert nodes[0]["provenance"] == {"source": "user_correction", "corrects": "n-generated"}


def test_build_new_transcript_nodes_sets_parent_to_divergence_boundary_not_tip():
    import toas.step as step_mod

    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
D

## TOAS:USER
C
"""
    log = [
        {"id": "n0", "role": "user", "content": "A"},
        {"id": "n1", "role": "assistant", "content": "B"},
        {"id": "n2", "role": "user", "content": "C"},
    ]
    bind_index, lcp_index, nodes, divergence_parent, diagnostics = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert bind_index == 0
    assert lcp_index == 1
    assert nodes[0]["role"] == "assistant"
    assert nodes[0]["content"] == "D"
    assert nodes[0]["parent"] == _last_shared_real_message_id(
        step_mod=step_mod, transcript=transcript, log=log
    )


def test_build_new_transcript_nodes_root_divergence_sets_root_parent():
    import toas.step as step_mod

    root_like = "You are a helpful assistant kind of thing."
    root_like_variant = "You are a big helpful assistant kind of thing."
    transcript = f"""\
## TOAS:USER
{root_like_variant}

## TOAS:ASSISTANT
next
"""
    log = [
        {"id": "n1", "parent": "n0", "role": "user", "content": root_like},
        {"id": "n2", "parent": "n1", "role": "assistant", "content": "setup"},
        {"id": "n3", "parent": "n2", "role": "user", "content": "work"},
    ]
    bind_index, lcp_index, nodes, divergence_parent, diagnostics = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert bind_index == 0
    assert lcp_index == 0
    assert nodes[0]["role"] == "user"
    assert nodes[0]["content"] == root_like_variant
    assert nodes[0].get("parent") == "n0"
    assert nodes[0].get("parent") != log[0]["id"]
    assert nodes[1]["role"] == "assistant"


@pytest.mark.parametrize(
    ("bind_parent", "storage_tip_parent"),
    [
        ("n3", "n3"),
        ("n9", "n9"),
        ("n1", "n3"),
    ],
)
def test_build_new_transcript_nodes_root_divergence_never_inherits_selected_tip_parent(
    bind_parent: str,
    storage_tip_parent: str,
):
    import toas.step as step_mod

    transcript = """\
## TOAS:USER
A revised
"""
    log = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "A"},
        {"id": "n2", "parent": "n1", "role": "assistant", "content": "B"},
        {"id": "n3", "parent": "n2", "role": "user", "content": "C"},
    ]
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert lcp_index == 0
    assert nodes[0]["role"] == "user"
    assert nodes[0]["content"] == "A revised"
    assert nodes[0].get("parent") == "n0"
    assert nodes[0].get("parent") != log[0]["id"]
    assert nodes[0].get("parent") != bind_parent


def test_root_divergence_restep_is_idempotent_after_sentinel_branch(tmp_path):
    import toas.step as step_mod
    from toas.graph import append_nodes, message_lineage, read_log, write_message_events

    path = tmp_path / "events.jsonl"
    transcript = """\
## TOAS:USER
new prompt

## TOAS:USER
real work
"""
    append_nodes(
        str(path),
        [
            {"id": "n1", "parent": "n0", "role": "user", "content": "old prompt", "metadata": {}},
            {"id": "n2", "parent": "n1", "role": "assistant", "content": "setup", "metadata": {}},
        ],
    )
    first_lineage = message_lineage(read_log(str(path)))
    _, first_lcp, first_nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=first_lineage,
        lineage=first_lineage,
        bind_index=None,
        anchor_index=None,
    )

    assert first_lcp == 0
    assert first_nodes[0]["parent"] == "n0"
    write_message_events(str(path), first_nodes)

    second_lineage = message_lineage(read_log(str(path)))
    assert [event["content"] for event in second_lineage] == ["new prompt", "real work"]

    _, second_lcp, second_nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=second_lineage,
        lineage=second_lineage,
        bind_index=None,
        anchor_index=None,
    )

    assert second_lcp == 2
    assert second_nodes == []


def test_build_new_transcript_nodes_non_root_whitespace_only_edit_stays_in_lineage():
    import toas.step as step_mod

    root = "Alpha beta"
    changed_ws = "Alpha beta"
    transcript = f"""\
## TOAS:USER
{changed_ws}
"""
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": root},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "branch"},
    ]
    _, _, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )
    assert nodes == []


def test_build_new_transcript_nodes_regenerated_assistant_reuses_same_boundary_parent():
    import toas.step as step_mod

    # Original lineage: A -> B -> C -> D
    # Transcript edit shape: keep A, replace B, delete C/D, regenerate B'
    # LCP boundary is after A, so regenerated assistant must parent to A (n0).
    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B-regenerated
"""
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "A"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B-old"},
        {"id": "n2", "parent": "n1", "role": "user", "content": "C-adopt"},
        {"id": "n3", "parent": "n2", "role": "assistant", "content": "D-old"},
    ]
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert lcp_index == 1
    assert nodes[0]["role"] == "assistant"
    assert nodes[0]["content"] == "B-regenerated"
    assert nodes[0].get("parent") == _last_shared_real_message_id(
        step_mod=step_mod, transcript=transcript, log=log
    )


def test_build_new_transcript_nodes_prefix_preservation_and_suffix_rebase_shape():
    import toas.step as step_mod

    # Existing: A -> B -> C -> D
    # Edited transcript: A -> B2 -> C2 -> D2
    # Prefix A preserved by LCP, suffix must be rebased from boundary parent A.
    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B2

## TOAS:USER
C2

## TOAS:ASSISTANT
D2
"""
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "A"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B"},
        {"id": "n2", "parent": "n1", "role": "user", "content": "C"},
        {"id": "n3", "parent": "n2", "role": "assistant", "content": "D"},
    ]
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert lcp_index == 1
    assert [n["role"] for n in nodes] == ["assistant", "user", "assistant"]
    assert [n["content"] for n in nodes] == ["B2", "C2", "D2"]
    assert nodes[0].get("parent") == "n0"
    assert "parent" not in nodes[1]
    assert "parent" not in nodes[2]


def test_build_new_transcript_nodes_branch_non_interference_original_lineage_unchanged():
    import toas.step as step_mod

    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B-alt
"""
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "A"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B"},
        {"id": "n2", "parent": "n1", "role": "user", "content": "C"},
    ]
    original_snapshot = [dict(node) for node in log]

    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert lcp_index == 1
    assert nodes[0]["content"] == "B-alt"
    assert nodes[0].get("parent") == "n0"
    # Non-interference: existing lineage input remains untouched.
    assert log == original_snapshot


def test_step_runtime_bootstrap_helpers_build_expected_shapes():
    seen = {}

    def _load_prompt_ref(ref, **kwargs):
        seen["ref"] = ref
        seen.update(kwargs)
        return "seed content"

    step_mod = SimpleNamespace(
        load_prompt_ref=_load_prompt_ref,
        generation_policy_from_config=lambda _cfg: "policy",
        resolve_effective_shell_allowed=real_step_mod.resolve_effective_shell_allowed,
    )
    cfg = OperatorConfig(
        session=SessionPolicy(bootstrap_prompt_ref="session-start"),
        shell=ShellPolicy(allowed_commands=("pwd",), assistant_sections="xtrace"),
    )
    node = _build_bootstrap_node(step_mod=step_mod, config=cfg)
    assert node == {
        "role": "user",
        "content": "seed content",
        "provenance": {"source": "bootstrap_seed"},
    }
    assert seen["ref"] == "session-start"
    assert seen["options"].shell_allowed_commands == ("pwd",)
    assert seen["options"].shell_assistant_sections == "xtrace"

    new_nodes, out = _bootstrap_seed_consequences(step_mod=step_mod, config=cfg)
    assert new_nodes == [node]
    assert out == [
        node,
        {"role": "user", "content": "", "provenance": {"source": "bootstrap_seed"}},
    ]


def test_build_new_transcript_nodes_idempotent_when_transcript_matches_log():
    import toas.step as step_mod

    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B
"""
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "A"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B"},
    ]
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert lcp_index == 2
    assert nodes == []


def test_build_new_transcript_nodes_result_marker_is_not_structural_boundary():
    import toas.step as step_mod

    transcript = """\
## TOAS:USER
work log

### RESULT

green
"""
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "work log\n\n### RESULT\n\ngreen"},
    ]
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert lcp_index == 1
    assert nodes == []


def test_build_new_transcript_nodes_result_text_edit_branches_as_user_content_sibling():
    import toas.step as step_mod

    transcript = """\
## TOAS:USER
work log

### RESULT

failure
"""
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "setup"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "ran command"},
        {
            "id": "n2",
            "parent": "n1",
            "role": "user",
            "content": "work log\n\n### RESULT\n\nsuccess",
        },
    ]
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert lcp_index == 0
    assert len(nodes) == 1
    assert nodes[0]["role"] == "user"
    assert nodes[0]["content"] == "work log\n\n### RESULT\n\nfailure"
    assert nodes[0].get("parent") == "n0"


def test_build_new_transcript_nodes_repeated_tail_rewrites_do_not_pin_old_boundary():
    import toas.step as step_mod

    # Step 1: initial history from transcript
    t1 = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B

## TOAS:USER
C
"""
    _, i1, n1, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=t1,
        log=[],
        lineage=[],
        bind_index=None,
        anchor_index=None,
    )
    assert i1 == 0
    assert [node["role"] for node in n1] == ["user", "assistant", "user"]
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "A"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B"},
        {"id": "n2", "parent": "n1", "role": "user", "content": "C"},
    ]

    # Step 2: append result-like content in user turn and adopt once
    t2 = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B

## TOAS:USER
C

### RESULT

ok
"""
    _, i2, n2, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=t2,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )
    assert i2 == 2
    assert len(n2) == 1
    assert n2[0]["role"] == "user"
    assert n2[0]["content"] == "C\n\n### RESULT\n\nok"
    assert n2[0].get("parent") == _last_shared_real_message_id(
        step_mod=step_mod, transcript=t2, log=log
    )
    log2 = log[:2] + [
        {"id": "n3", "parent": "n1", "role": "user", "content": "C\n\n### RESULT\n\nok"}
    ]

    # Step 3: rewrite tail and ensure divergence is from latest matching boundary.
    # Regression signal from field logs was pinning to stale older boundary.
    t3 = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B

## TOAS:USER
C

### RESULT

fail
"""
    _, i3, n3, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=t3,
        log=log2,
        lineage=log2,
        bind_index=None,
        anchor_index=None,
    )
    assert i3 == 2
    assert len(n3) == 1
    assert n3[0]["role"] == "user"
    assert n3[0]["content"] == "C\n\n### RESULT\n\nfail"
    # Must branch from the latest stable boundary ('B' / n1), not root/stale collapse.
    assert n3[0].get("parent") == _last_shared_real_message_id(
        step_mod=step_mod, transcript=t3, log=log2
    )


def test_build_new_transcript_nodes_truncate_rebuild_tail_keeps_latest_shared_boundary():
    import toas.step as step_mod

    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "A"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B"},
        {"id": "n2", "parent": "n1", "role": "user", "content": "C"},
        {"id": "n3", "parent": "n2", "role": "assistant", "content": "D"},
        {"id": "n4", "parent": "n3", "role": "user", "content": "E"},
    ]
    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B

## TOAS:USER
rebuild tail

## TOAS:USER
### RESULT

Z2
"""
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    # Shared prefix should keep A/B boundary (index 2) rather than collapsing
    # toward root-level mismatch under tail rewrite.
    assert lcp_index >= 2
    assert len(nodes) == 2
    assert nodes[0]["role"] == "user"
    assert nodes[0]["content"] == "rebuild tail"
    assert nodes[0].get("parent") == _last_shared_real_message_id(
        step_mod=step_mod, transcript=transcript, log=log
    )


def test_build_new_transcript_nodes_parent_selection_invariant_to_storage_tip_parent():
    import toas.step as step_mod

    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
D

## TOAS:USER
C
"""
    log = [
        {"id": "n0", "role": "user", "content": "A"},
        {"id": "n1", "role": "assistant", "content": "B"},
        {"id": "n2", "role": "user", "content": "C"},
    ]

    a = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )
    b = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    assert a[0] == b[0]  # bind_index
    assert a[1] == b[1]  # lcp_index
    assert a[2] == b[2]  # parentage/content of new nodes


@pytest.mark.parametrize(
    ("bind_parent", "storage_tip_parent"),
    [
        ("n4", "n4"),
        ("n4", "n7"),
        ("n7", "n4"),
        ("n7", "n7"),
    ],
)
def test_build_new_transcript_nodes_multistep_tail_rewrite_boundary_depends_on_shared_prefix_not_tip(
    bind_parent: str,
    storage_tip_parent: str,
):
    import toas.step as step_mod

    # Simulate a deeper replayed state where a stale/advanced tip exists beyond
    # transcript-shared prefix; boundary should remain transcript-driven.
    log = [
        {"id": "n0", "parent": None, "role": "user", "content": "A"},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B"},
        {"id": "n2", "parent": "n1", "role": "user", "content": "C"},
        {"id": "n3", "parent": "n2", "role": "assistant", "content": "D"},
        {"id": "n4", "parent": "n3", "role": "user", "content": "E"},
        {"id": "n5", "parent": "n4", "role": "assistant", "content": "T1"},
        {"id": "n6", "parent": "n5", "role": "user", "content": "T2"},
        {"id": "n7", "parent": "n6", "role": "assistant", "content": "T3"},
    ]
    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B

## TOAS:USER
rebuild tail

## TOAS:USER
### RESULT

Z2
"""
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    # Shared prefix is A/B => boundary id n1. Tail rewrite should branch there.
    assert lcp_index == 2
    assert len(nodes) == 2
    assert nodes[0]["role"] == "user"
    assert nodes[0]["content"] == "rebuild tail"
    assert nodes[0].get("parent") == _last_shared_real_message_id(
        step_mod=step_mod, transcript=transcript, log=log
    )


def test_build_new_transcript_nodes_s17_long_suffix_rewrite_branches_from_last_shared_prefix():
    import toas.step as step_mod

    # Build N1..N25 alternating roles, with deterministic ids n0..n24.
    log: list[dict] = []
    parent = None
    for i in range(1, 26):
        node_id = f"n{i - 1}"
        role = "user" if i % 2 == 1 else "assistant"
        log.append({"id": node_id, "parent": parent, "role": role, "content": f"N{i}"})
        parent = node_id

    # Transcript keeps N1..N7 and rewrites from N8 onward (N8'..N25').
    lines = []
    for i in range(1, 8):
        role = "USER" if i % 2 == 1 else "ASSISTANT"
        lines.append(f"## TOAS:{role}\n\nN{i}\n")
    for i in range(8, 26):
        role = "USER" if i % 2 == 1 else "ASSISTANT"
        lines.append(f"## TOAS:{role}\n\nN{i}_prime\n")
    transcript = "\n".join(lines)

    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=None,
    )

    # Shared prefix is exactly first seven turns.
    assert lcp_index == 7
    assert len(nodes) == 18
    assert nodes[0]["content"] == "N8_prime"
    # First rewritten node must branch from N7 (id n6), not an older/stale boundary.
    assert nodes[0].get("parent") == _last_shared_real_message_id(
        step_mod=step_mod, transcript=transcript, log=log
    )


def test_alignment_anchor_index_result_heavy_tail_variants_without_anchor_fall_back_to_zero():
    from toas.graph import alignment_anchor_index

    events = [
        {"id": "n0", "parent": None, "role": "user", "content": "A", "metadata": {}},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B", "metadata": {}},
        {"id": "n2", "parent": "n1", "role": "user", "content": "C", "metadata": {}},
        {"id": "n3", "parent": "n2", "role": "assistant", "content": "D", "metadata": {}},
        {"id": "n4", "parent": "n3", "role": "user", "content": "E", "metadata": {}},
    ]

    base = """\
## TOAS:USER

A

## TOAS:ASSISTANT

B

## TOAS:USER

rebuild tail
"""
    result_tail = """\
## TOAS:USER

A

## TOAS:ASSISTANT

B

## TOAS:USER

rebuild tail

## TOAS:USER

### RESULT

Z2
"""
    result_tail_edited = """\
## TOAS:USER

A

## TOAS:ASSISTANT

B

## TOAS:USER

rebuild tail

## TOAS:USER

### RESULT

Z2 edited
"""

    a0 = alignment_anchor_index(events, base)
    a1 = alignment_anchor_index(events, result_tail)
    a2 = alignment_anchor_index(events, result_tail_edited)

    # Current contract: without a matching durable anchor, alignment fallback is 0.
    assert a0 == 0
    assert a1 == 0
    assert a2 == 0


def test_build_new_transcript_nodes_with_result_heavy_tail_and_anchor_keeps_shared_prefix_parent():
    import toas.step as step_mod
    from toas.graph import alignment_anchor_index

    events = [
        {"id": "n0", "parent": None, "role": "user", "content": "A", "metadata": {}},
        {"id": "n1", "parent": "n0", "role": "assistant", "content": "B", "metadata": {}},
        {"id": "n2", "parent": "n1", "role": "user", "content": "C", "metadata": {}},
        {"id": "n3", "parent": "n2", "role": "assistant", "content": "D", "metadata": {}},
        {"id": "n4", "parent": "n3", "role": "user", "content": "E", "metadata": {}},
    ]
    log = [{"id": e["id"], "role": e["role"], "content": e["content"]} for e in events]
    transcript = """\
## TOAS:USER

A

## TOAS:ASSISTANT

B

## TOAS:USER

rebuild tail

## TOAS:USER

### RESULT

Z2 edited
"""

    anchor_index = alignment_anchor_index(events, transcript)
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=anchor_index,
    )

    # Anchor fallback remains 0; shared-prefix behavior is still protected by LCP.
    assert anchor_index == 0
    assert lcp_index == 2
    assert len(nodes) == 2
    assert nodes[0]["content"] == "rebuild tail"
    assert nodes[0].get("parent") == _last_shared_real_message_id(
        step_mod=step_mod, transcript=transcript, log=log
    )


def test_build_new_transcript_nodes_replay_captured_control_tail_rewrite_red_signature():
    import toas.step as step_mod

    transcript = """\
## TOAS:USER

A

## TOAS:ASSISTANT

B

## TOAS:CONTROL

/session show

## TOAS:USER

rebuild tail

## TOAS:USER

### RESULT

Z2
"""
    log = [
        {"role": "user", "content": "A", "id": "n0"},
        {"role": "assistant", "content": "B", "id": "n1"},
        {"role": "user", "content": "C", "id": "n2"},
        {"role": "assistant", "content": "GEN", "id": "n3"},
    ]
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=log,
        bind_index=None,
        anchor_index=0,
    )
    assert nodes
    first_parent = nodes[0].get("parent")
    assert first_parent == _last_shared_real_message_id(
        step_mod=step_mod, transcript=transcript, log=log
    )
    assert lcp_index == 2


def test_step_runtime_helper_execute_frontier_consequences_flip_assistant():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="tail": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: None,
        _extract_user_shell_command=lambda _content: None,
        _extract_user_shell_argv=lambda _cmd: None,
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
    )
    consequences, should_return_early = _execute_frontier_consequences(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "x"}],
            execute=lambda _working, _plan: [],
            generate=lambda _working: [],
        ),
    )
    assert should_return_early is False
    assert consequences == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_step_runtime_helper_run_user_intent_candidate_unknown_kind_raises():
    with pytest.raises(RuntimeError, match="unknown user intent candidate kind"):
        _run_user_intent_candidate(
            FrontierRunEnv(
                step_mod=SimpleNamespace(),
                config=OperatorConfig(),
                execute=lambda *_a, **_k: [],
            ),
            candidate={"kind": "unknown", "value": None, "total": 1, "intent_id": "x", "order": 1},
            frontier={"role": "user", "content": ""},
            consequences=[],
            intents=FrontierIntents(),
        )


def test_step_runtime_helper_run_user_intent_candidate_reports_unsupported_exec():
    consequences: list[dict] = []
    _run_user_intent_candidate(
        FrontierRunEnv(
            step_mod=SimpleNamespace(),
            config=OperatorConfig(),
            execute=lambda *_a, **_k: [],
        ),
        candidate={
            "kind": "unsupported_exec",
            "value": {"language": "python", "reason": "runtime unavailable"},
            "total": 1,
            "intent_id": "x",
            "order": 1,
        },
        frontier={"role": "user", "content": ""},
        consequences=consequences,
        intents=FrontierIntents(),
    )

    assert (
        "[ERROR] executable fence `python exec`: runtime unavailable" in consequences[0]["content"]
    )


def test_step_runtime_helper_run_user_intent_candidate_wraps_operator_errors():
    step_mod = SimpleNamespace(
        _execute_operator_command=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            ValueError("bad op")
        ),
    )
    consequences: list[dict] = []

    _run_user_intent_candidate(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            execute=lambda *_a, **_k: [],
            config_sources={},
        ),
        candidate={
            "kind": "operator",
            "value": ("demo", []),
            "total": 1,
            "intent_id": 1,
            "order": 1,
        },
        frontier={"role": "user", "content": ""},
        consequences=consequences,
        intents=FrontierIntents(),
    )

    assert consequences[0]["role"] == "result"
    assert "[ERROR] /demo: bad op" in consequences[0]["content"]


def test_step_runtime_helper_execute_frontier_consequences_empty_working():
    consequences, should_return_early = _execute_frontier_consequences(
        FrontierRunEnv(
            step_mod=SimpleNamespace(),
            config=OperatorConfig(),
            execute=lambda *_a, **_k: [],
            generate=lambda *_a, **_k: [],
        ),
    )
    assert consequences == []
    assert should_return_early is False


def test_step_runtime_helper_execute_frontier_consequences_user_respects_text_order():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="tail": (
            [{"tool_name": "echo", "args": {"text": "x"}}],
            False,
        ),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: ("help", []),
        _extract_user_shell_command=lambda _content: None,
        _extract_user_shell_argv=lambda _cmd: None,
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
        _execute_plan_for_frontier=lambda *_args, **_kwargs: [_result("plan-branch")],
        _plan_contains_shell=lambda _plan: False,
        _assistant_results_include_shell_block=lambda _results: False,
        _execute_operator_command=lambda *_args, **_kwargs: [
            _result("operator-branch", origin_kind="slash_command")
        ],
    )
    consequences, should_return_early = _execute_frontier_consequences(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[
                {
                    "role": "user",
                    "content": "```yaml\n- tool_name: echo\n  args:\n    text: x\n```\n/help",
                }
            ],
            execute=lambda _working, _plan: [],
            generate=lambda _working: [],
        ),
    )
    assert should_return_early is False
    assert [
        {key: value for key, value in node.items() if key != "_executed_intent"}
        for node in consequences
    ] == [
        {
            "role": "result",
            "content": "plan-branch",
            "origin_role": "user",
            "origin_kind": "tool_call",
            "projection_lane": "user",
            "intent_execution": {"id": "d1", "kind": "plan", "order": 1, "total": 2},
        },
        {
            "role": "result",
            "content": "operator-branch",
            "origin_role": "user",
            "origin_kind": "slash_command",
            "projection_lane": "user",
            "intent_execution": {"id": "d2", "kind": "operator", "order": 2, "total": 2},
        },
    ]


def test_source_reference_recovery_stops_later_in_order_commands():
    calls: list[str] = []

    def execute_operator(command, *_args, **_kwargs):
        calls.append(command)
        if command == "run":
            return [
                {
                    "role": "user",
                    "content": "retry",
                    "provenance": {"source": "adopted", "source_reference": {"selectors": ["p1"]}},
                    "recovery_transition": "frontier",
                }
            ]
        return [_result("must not run", origin_kind="slash_command")]

    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="tail": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: ("help", []),
        extract_operator_commands=lambda _content: [("run", []), ("help", [])],
        _extract_user_shell_command=lambda _content: None,
        _extract_user_shell_argv=lambda _cmd: None,
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
        _execute_operator_command=execute_operator,
    )
    consequences, _ = _execute_frontier_consequences(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "user", "content": "/run\n/help"}],
            execute=lambda _working, _plan: [],
            generate=lambda _working: [],
        ),
    )
    assert calls == ["run"]
    assert consequences[0]["recovery_transition"] == "frontier"


def test_user_dollar_command_sequence_continues_after_nonzero_result():
    calls: list[str] = []

    def execute_user_shell(shell, *, shell_script, **_kwargs):
        assert shell_script is True
        calls.append(shell["script"])
        if shell["script"] == "false":
            return [
                _result(
                    "exit=1",
                    origin_kind="user_shell",
                    payload={"tool_name": "shell", "ok": False, "exit_code": 1},
                )
            ]
        return [
            _result(
                "exit=0",
                origin_kind="user_shell",
                payload={"tool_name": "shell", "ok": True, "exit_code": 0},
            )
        ]

    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="tail": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: None,
        _extract_user_shell_command=lambda _content: "echo later",
        _extract_user_shell_argv=lambda command: [command],
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
        _execute_user_shell=execute_user_shell,
    )

    consequences, should_return_early = _execute_frontier_consequences(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "user", "content": "$ false\n$ echo later"}],
            execute=lambda _working, _plan: [],
            generate=lambda _working: [],
        ),
    )

    assert should_return_early is False
    assert calls == ["false", "echo later"]
    assert [node["payload"]["exit_code"] for node in consequences] == [1, 0]


def test_execute_frontier_consequences_control_operator_stamps_result_provenance():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="tail": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: ("help", []),
        extract_operator_commands=lambda _content: [("help", [])],
        _extract_user_shell_command=lambda _content: None,
        _extract_user_shell_argv=lambda _cmd: None,
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
        _execute_plan_for_frontier=lambda *_args, **_kwargs: [
            _result("plan-branch", origin_role="control")
        ],
        _execute_user_shell=lambda *_args, **_kwargs: [
            _result("shell-branch", origin_kind="user_shell")
        ],
        _execute_operator_command=lambda *_args, **_kwargs: [
            _result("operator-branch", origin_role="control", origin_kind="slash_command")
        ],
    )
    consequences, should_return_early = _execute_frontier_consequences(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "control", "content": "/help"}],
            execute=lambda _working, _plan: [],
            generate=lambda _working: [],
        ),
    )
    assert should_return_early is False
    assert consequences == [
        {
            "role": "result",
            "content": "operator-branch",
            "origin_role": "control",
            "origin_kind": "slash_command",
            "projection_lane": "control",
        }
    ]


def test_execute_frontier_consequences_user_shell_stamps_result_provenance():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="tail": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: None,
        extract_operator_commands=lambda _content: [],
        _extract_user_shell_command=lambda _content: "echo hi",
        _extract_user_shell_argv=lambda _cmd: ["echo", "hi"],
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
        _execute_plan_for_frontier=lambda *_args, **_kwargs: [_result("plan-branch")],
        _execute_user_shell=lambda *_args, **_kwargs: [
            _result("shell-branch", origin_kind="user_shell")
        ],
        _execute_operator_command=lambda *_args, **_kwargs: [
            _result("operator-branch", origin_kind="slash_command")
        ],
    )
    consequences, should_return_early = _execute_frontier_consequences(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "user", "content": "show cwd\n$ pwd"}],
            execute=lambda _working, _plan: [],
            generate=lambda _working: [],
        ),
    )
    assert should_return_early is False
    assert consequences == [
        {
            "role": "result",
            "content": "shell-branch",
            "origin_role": "user",
            "origin_kind": "user_shell",
            "projection_lane": "user",
        }
    ]


def test_execute_frontier_consequences_user_shell_runtime_error_becomes_projectable_result():
    step_mod = SimpleNamespace(
        extract_plan_with_status=lambda _content, yaml_position="tail": (None, False),
        _has_turn_header_inert_directive=lambda _content: False,
        _extract_operator_command=lambda _content: None,
        extract_operator_commands=lambda _content: [],
        _extract_user_shell_command=lambda _content: "sleep 99",
        _extract_user_shell_argv=lambda _cmd: ["sleep", "99"],
        _extract_loose_command=lambda _content: (None, False),
        resolve_effective_env_modifiers=lambda _working: {},
        _execute_plan_for_frontier=lambda *_args, **_kwargs: [],
        _execute_user_shell=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("tool shell timed out after 1s")
        ),
        _execute_operator_command=lambda *_args, **_kwargs: [],
    )

    consequences, should_return_early = _execute_frontier_consequences(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "user", "content": "$ sleep 99"}],
            execute=lambda _working, _plan: [],
            generate=lambda _working: [],
        ),
    )

    assert should_return_early is False
    assert consequences == [
        {
            "role": "result",
            "content": "[ERROR] exec: tool shell timed out after 1s",
            "origin_role": "user",
            "origin_kind": "user_shell",
            "projection_lane": "user",
            "payload": {
                "tool_name": "exec",
                "ok": False,
                "summary": "tool shell timed out after 1s",
                "error": "tool shell timed out after 1s",
            },
        }
    ]


def test_step_runtime_helper_user_generation_fallback_guard_and_generate_paths():
    step_mod = SimpleNamespace(
        _generation_guard_result=lambda **_kwargs: {"role": "result", "content": "guarded"},
        _as_nodes=lambda nodes: nodes,
    )
    consequences: list[dict] = []
    should_return_early = _handle_user_generation_fallback(
        FrontierRunEnv(
            step_mod=step_mod,
            working=[{"role": "user", "content": "prompt"}],
            config=OperatorConfig(),
            generate=lambda _working: [{"role": "assistant", "content": "x"}],
        ),
        frontier={"role": "user", "content": "prompt"},
        consequences=consequences,
        candidates=[],
    )
    assert should_return_early is True
    assert consequences == [{"role": "result", "content": "guarded"}]

    step_mod2 = SimpleNamespace(
        _generation_guard_result=lambda **_kwargs: None,
        _as_nodes=lambda nodes: nodes,
    )
    consequences2: list[dict] = []
    should_return_early2 = _handle_user_generation_fallback(
        FrontierRunEnv(
            step_mod=step_mod2,
            working=[{"role": "user", "content": "prompt"}],
            config=OperatorConfig(),
            generate=lambda _working: [{"role": "assistant", "content": "x"}],
        ),
        frontier={"role": "user", "content": "prompt"},
        consequences=consequences2,
        candidates=[],
    )
    assert should_return_early2 is False
    assert consequences2 == [{"role": "assistant", "content": "x"}]


def test_step_runtime_helper_plan_frontier_phase_helpers():
    step_mod = SimpleNamespace(
        _plan_contains_shell=lambda _plan: True,
        _assistant_results_include_shell_block=lambda _results: True,
    )
    results = [{"role": "result", "content": "ok"}]

    config = OperatorConfig()
    assert _should_auto_stage_assistant_shell_block(
        step_mod=step_mod,
        frontier_role="assistant",
        plan=[{"tool_name": "shell", "args": {"argv": ["echo", "hi"]}}],
        results=results,
        config=config,
    )


def test_collect_frontier_intents_stream_stdout_override_beats_ambient_env(monkeypatch):
    monkeypatch.setenv("TOAS_STREAM_STDOUT", "1")
    frontier = {"role": "user", "content": "$ echo hi"}
    collected = _collect_frontier_intents(
        step_mod=real_step_mod,
        frontier=frontier,
        working=[frontier],
        config=OperatorConfig(),
        stream_stdout_enabled=False,
    )

    assert collected.stream_stdout_enabled is False


def test_resolve_execution_dependencies_stream_stdout_override_beats_resolver():
    from toas.runtime.frontier_plan_execution import CommandWorkspaceState

    seen = {}
    step_mod = SimpleNamespace(
        resolve_effective_env_modifiers=lambda _working: {},
        resolve_effective_shell_allowed=lambda _working, _config, _events: ("echo",),
        resolve_effective_shell_stream_stdout=lambda _config, _env_modifiers: True,
        _execute_plan=lambda _plan, **kwargs: seen.update(kwargs) or [],
    )
    _generate, execute = _resolve_execution_dependencies(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(shell=ShellPolicy(assistant_timeout_s=900)),
            config_sources={"shell.assistant_timeout_s": "session_override"},
            generate=None,
            execute=None,
            events=[],
            workspace=CommandWorkspaceState(
                command_cwd=".", workspace_mode="strict", workspace_roots=["."]
            ),
        ),
        stream_stdout_enabled=False,
    )

    execute([{"role": "user", "content": "x"}], [{"tool_name": "shell"}])

    assert seen["stream_stdout_enabled"] is False
    assert seen["assistant_timeout_s"] == 900
    assert seen["assistant_timeout_source"] == "session_override"


def test_step_runtime_helper_route_frontier_consequence_path_assistant_shell_projection():
    step_mod = SimpleNamespace(
        _plan_is_single_shell=lambda _plan: True,
        _assistant_loose_command_projection=lambda cmd, recovered=False: {
            "role": "user",
            "content": cmd,
            "recovered": recovered,
        },
    )
    consequences: list[dict] = []
    should_return_early = _route_frontier_consequence_path(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "x"}],
            execute=lambda *_a, **_k: [],
            generate=lambda _working: [],
            config_sources={},
        ),
        frontier={"role": "assistant", "content": "x"},
        consequences=consequences,
        intents=FrontierIntents(
            plan=[{"tool_name": "shell", "args": {"argv": ["echo", "hi"]}}],
            loose_command="echo hi",
            loose_command_recovered=True,
        ),
    )
    assert should_return_early is False
    assert consequences == [{"role": "user", "content": "echo hi", "recovered": True}]


def test_step_runtime_helper_route_frontier_consequence_path_assistant_plan():
    step_mod = SimpleNamespace(
        _execute_plan_for_frontier=lambda *_args, **_kwargs: [{"role": "result", "content": "ok"}],
        _plan_contains_shell=lambda _plan: False,
        _assistant_results_include_shell_block=lambda _results: False,
    )
    consequences: list[dict] = []

    should_return_early = _route_frontier_consequence_path(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "x"}],
            execute=lambda *_a, **_k: [],
            generate=lambda *_a, **_k: [],
            config_sources={},
        ),
        frontier={"role": "assistant", "content": "x"},
        consequences=consequences,
        intents=FrontierIntents(plan=[{"tool_name": "echo"}]),
    )

    assert should_return_early is False
    assert consequences == [{"role": "result", "content": "ok"}]


def test_step_runtime_helper_assistant_unsupported_exec_does_not_fall_through():
    consequences: list[dict] = []

    should_return_early = _route_frontier_consequence_path(
        FrontierRunEnv(
            step_mod=SimpleNamespace(),
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "x"}],
            execute=lambda *_a, **_k: [],
            generate=lambda *_a, **_k: [],
        ),
        frontier={"role": "assistant", "content": "```ruby exec\nputs 'hi'\n```"},
        consequences=consequences,
        intents=FrontierIntents(),
    )

    assert should_return_early is False
    assert "[ERROR] executable fence `ruby exec`" in consequences[0]["content"]


def test_step_runtime_helper_assistant_frontier_resolves_multiple_yaml_plans_in_order():
    executed: list[list[dict]] = []

    def execute_plan(*_args, **kwargs):
        executed.append(kwargs.get("plan", _args[1]))
        return [{"role": "result", "content": "ok"}]

    step_mod = SimpleNamespace(
        _execute_plan_for_frontier=execute_plan,
        _plan_contains_shell=lambda _plan: False,
        _assistant_results_include_shell_block=lambda _results: False,
    )
    content = (
        "```yaml\n- operation: echo\n  arguments:\n    text: first\n```\n"
        "ordinary assistant prose\n"
        "```yaml\n- operation: echo\n  arguments:\n    text: second\n```"
    )
    consequences: list[dict] = []

    should_return_early = _route_frontier_consequence_path(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": content}],
            execute=lambda *_a, **_k: [],
            generate=lambda *_a, **_k: [],
            config_sources={},
        ),
        frontier={"role": "assistant", "content": content},
        consequences=consequences,
        intents=FrontierIntents(),
    )

    assert should_return_early is False
    assert [plan[0]["args"]["text"] for plan in executed] == ["first", "second"]
    assert consequences == [
        {"role": "result", "content": "ok"},
        {"role": "result", "content": "ok"},
    ]


def test_step_runtime_helper_assistant_frontier_turn_inert_uses_legacy_plan_branch():
    executed: list[list[dict]] = []

    def execute_plan(*_args, **_kwargs):
        executed.append(_args[1])
        return [{"role": "result", "content": "ok"}]

    step_mod = SimpleNamespace(
        _execute_plan_for_frontier=execute_plan,
        _plan_contains_shell=lambda _plan: False,
        _assistant_results_include_shell_block=lambda _results: False,
    )
    consequences: list[dict] = []

    _route_frontier_consequence_path(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "inert"}],
            execute=lambda *_a, **_k: [],
            generate=lambda *_a, **_k: [],
            config_sources={},
        ),
        frontier={"role": "assistant", "content": "inert"},
        consequences=consequences,
        intents=FrontierIntents(
            plan=[{"tool_name": "echo", "args": {"text": "fallback"}}],
            turn_inert=True,
        ),
    )

    assert executed == [[{"tool_name": "echo", "args": {"text": "fallback"}}]]
    assert consequences == [{"role": "result", "content": "ok"}]


def test_repair_command_arg_reads_frontier_repair_from_payload():
    result = {
        "payload": {
            "repair_suggestion": {
                "type": "frontier_repair",
                "tool_name": "replace_block",
                "args_patch": {"search_indent": 2},
            }
        }
    }

    assert _repair_command_arg(result=result) == "search_indent=2"


def test_handle_user_frontier_keeps_step_snapshot_for_later_operator():
    seen_configs = []

    def execute_operator(*_args, **kwargs):
        seen_configs.append(kwargs["config"])
        if len(seen_configs) == 1:
            return [
                real_step_mod.make_result_node(
                    "updated",
                    origin_role="user",
                    origin_kind="slash_command",
                    config_update={"extraction": {"yaml_position": "any"}},
                )
            ]
        return [
            real_step_mod.make_result_node("shown", origin_role="user", origin_kind="slash_command")
        ]

    step_mod = SimpleNamespace(_execute_operator_command=execute_operator)
    config = OperatorConfig()

    def execute(*_args, **_kwargs):
        return []

    _handle_user_or_control_frontier(
        FrontierRunEnv(
            step_mod=step_mod,
            config=config,
            working=[{"role": "user", "content": "frontier"}],
            execute=execute,
            generate=lambda *_a, **_k: [],
            config_sources={},
        ),
        frontier={
            "role": "user",
            "content": "/config set extraction.yaml_position any\n/config show",
        },
        consequences=[],
        intents=FrontierIntents(
            operator_commands=[
                ("config", ["set", "extraction.yaml_position", "any"]),
                ("config", ["show"]),
            ],
        ),
    )

    assert len(seen_configs) == 2
    assert seen_configs[0].extraction.yaml_position == "tail"
    assert seen_configs[1].extraction.yaml_position == "tail"


def test_apply_live_config_update_merges_nested_overrides_and_keeps_sibling():
    baseline = OperatorConfig()
    config, overrides = _apply_live_config_update(
        config=baseline,
        baseline_config=baseline,
        overrides={"llm": {"model": "m", "base_url": "u"}},
        update={"llm": {"model": "new"}},
    )

    assert config.llm.model == "new"
    assert overrides == {"llm": {"model": "new", "base_url": "u"}}


def test_apply_live_config_update_unset_keeps_nested_sibling_override():
    baseline = OperatorConfig()
    config, overrides = _apply_live_config_update(
        config=apply_overrides(baseline, {"llm": {"model": "m", "base_url": "u"}}),
        baseline_config=baseline,
        overrides={"llm": {"model": "m", "base_url": "u"}},
        update={"__op__": "unset", "key": "llm.model"},
    )

    assert config.llm.model == baseline.llm.model
    assert config.llm.base_url == "u"
    assert overrides == {"llm": {"base_url": "u"}}


def test_apply_live_config_update_ignores_malformed_unset_operation():
    baseline = OperatorConfig()

    config, overrides = _apply_live_config_update(
        config=baseline,
        baseline_config=baseline,
        overrides={},
        update={"__op__": "unset", "key": None},
    )

    assert config == baseline
    assert overrides == {}


def test_step_runtime_helper_route_frontier_consequence_path_control_without_candidates():
    step_mod = SimpleNamespace(
        _generation_guard_result=lambda **_kwargs: None,
    )
    consequences: list[dict] = []

    should_return_early = _route_frontier_consequence_path(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "control", "content": ""}],
            execute=lambda *_a, **_k: [],
            generate=lambda *_a, **_k: [],
            config_sources={},
        ),
        frontier={"role": "control", "content": ""},
        consequences=consequences,
        intents=FrontierIntents(),
    )

    assert should_return_early is False
    assert consequences == [
        {"role": "user", "content": "", "metadata": {"transient_projection": "frontier_flip"}}
    ]


def test_should_project_assistant_single_shell_helper():
    step_mod = SimpleNamespace(_plan_is_single_shell=lambda _plan: True)
    assert _should_project_assistant_single_shell(
        step_mod=step_mod,
        frontier={"role": "assistant"},
        loose_command="echo hi",
        plan=[{"tool_name": "shell", "args": {"argv": ["echo", "hi"]}}],
    )
    assert not _should_project_assistant_single_shell(
        step_mod=step_mod,
        frontier={"role": "user"},
        loose_command="echo hi",
        plan=[{"tool_name": "shell", "args": {"argv": ["echo", "hi"]}}],
    )


def test_append_plan_recovery_consequence_splits_failed_call_from_forward_plan():
    plan = [
        {"tool_name": "echo", "args": {"text": "done"}},
        {"tool_name": "echo", "args": {"text": "retry"}},
        {"tool_name": "echo", "args": {"text": "later"}},
    ]
    results = [
        _result("done", payload={"tool_name": "echo", "ok": True}),
        _result("failed", payload={"tool_name": "echo", "ok": False}),
    ]
    consequences = list(results)

    recovery = build_plan_recovery_consequence(
        plan=plan,
        results=results,
        frontier_content="",
    )

    assert recovery is not None
    consequences.append(recovery)
    assert real_step_mod.extract_plan_with_status(recovery["content"], yaml_position="tail")[0] == [
        plan[1]
    ]
    assert real_step_mod._extract_staged_plan(recovery["content"]) == [plan[2]]


def test_append_plan_recovery_consequence_apply_patch_prunes_applied_hunks():
    original_patch = (
        "*** Begin Patch\n"
        "*** Update File: f1.txt\n"
        "@@\n"
        "-a\n"
        "+b\n"
        "*** Update File: f2.txt\n"
        "@@\n"
        "-c\n"
        "+d\n"
        "*** End Patch\n"
    )
    unapplied_patch = "*** Begin Patch\n*** Update File: f2.txt\n@@\n-c\n+d\n*** End Patch\n"
    plan = [
        {"tool_name": "apply_patch", "args": {"patch": original_patch}},
    ]
    results = [
        _result(
            "failed",
            payload={
                "tool_name": "apply_patch",
                "ok": False,
                "unapplied_patch": unapplied_patch,
                "applied_hunks": [{"kind": "update", "path": "f1.txt"}],
            },
        ),
    ]
    consequences = list(results)
    frontier_content = (
        f"```yaml\n- tool_name: apply_patch\n  args:\n    patch: |\n      {original_patch}\n```"
    )

    recovery = build_plan_recovery_consequence(
        plan=plan,
        results=results,
        frontier_content=frontier_content,
    )

    assert recovery is not None
    consequences.append(recovery)
    extracted_plan, _ = real_step_mod.extract_plan_with_status(
        recovery["content"], yaml_position="tail"
    )
    assert len(extracted_plan) == 1
    assert extracted_plan[0]["tool_name"] == "apply_patch"
    assert "f1.txt" not in extracted_plan[0]["args"]["patch"]
    assert "f2.txt" in extracted_plan[0]["args"]["patch"]


def test_append_plan_recovery_consequence_can_disable_failure_recovery():
    result = _result("failed", payload={"tool_name": "echo", "ok": False})
    consequences = [result]

    assert (
        build_plan_recovery_consequence(
            plan=[{"tool_name": "echo", "args": {"text": "retry"}}],
            results=[result],
            frontier_content="",
            allow_failure_recovery=False,
        )
        is None
    )
    assert consequences == [result]


@pytest.mark.parametrize("failed_index", [0, 1, 2])
def test_append_plan_recovery_preserves_original_source_for_each_failure_position(failed_index):
    content = """```yaml
- tool_name: echo # A comment
  args:
    text: "A"

- tool_name: echo
  args:
    text: |
      B line

- tool_name: shell
  args:
    command: "rg --glob '[' src"
```"""
    plan = real_step_mod.extract_plan_with_status(content, yaml_position="tail")[0]
    assert plan is not None
    results = [
        _result(str(index), payload={"tool_name": call["tool_name"], "ok": index != failed_index})
        for index, call in enumerate(plan[: failed_index + 1])
    ]
    consequences = list(results)

    node = build_plan_recovery_consequence(
        plan=plan,
        results=results,
        frontier_content=content,
    )
    assert node is not None
    consequences.append(node)

    recovery = consequences[-1]["content"]
    source = frontier_mod.extract_plan_source(content, plan=plan)
    assert source is not None
    assert source.operation_sources[failed_index].strip() in recovery
    for tail_source in source.operation_sources[failed_index + 1 :]:
        assert tail_source.strip() in recovery
    assert (
        "```yaml staged" in recovery
        if failed_index < len(plan) - 1
        else "```yaml staged" not in recovery
    )


def test_assistant_failure_retries_active_call_without_promoting_staged_yaml():
    retry = {"tool_name": "echo", "args": {"text": "retry"}}
    frontier_content = """Retry failed operation (edit directly, then step):

```yaml
- tool_name: echo # preserve retry
  args:
    text: "retry"
```

Remaining forward plan (staged; not yet executable):

```yaml staged
- tool_name: echo # preserve tail
  args:
    text: |
      later
```"""
    results = [_result("failed", payload={"tool_name": "echo", "ok": False})]
    consequences = list(results)

    node = build_plan_recovery_consequence(
        plan=[retry],
        results=results,
        frontier_content=frontier_content,
    )
    assert node is not None
    consequences.append(node)
    recovery = consequences[-1]["content"]
    assert "# preserve retry" in recovery
    assert "# preserve tail" not in recovery
    assert "text: |" not in recovery


def test_append_plan_recovery_consequence_leaves_completed_nonzero_shell_result_final():
    completed = {"tool_name": "echo", "args": {"text": "done"}}
    shell = {"tool_name": "shell", "args": {"argv": ["pytest", "-q"]}}
    later = {"tool_name": "echo", "args": {"text": "must be reconstructed"}}
    completed_result = _result("done", payload={"tool_name": "echo", "ok": True})
    result = _result(
        "exit=1",
        payload={"tool_name": "shell", "ok": False, "exit_code": 1, "stdout": "failed"},
    )
    consequences = [completed_result, result]

    recovery = build_plan_recovery_consequence(
        plan=[completed, shell, later],
        results=[completed_result, result],
        frontier_content="",
    )

    assert recovery is None
    assert consequences == [completed_result, result]


def test_append_plan_recovery_consequence_discards_staged_suffix_after_nonzero_shell_retry():
    shell = {"tool_name": "shell", "args": {"argv": ["pytest", "-q"]}}
    remainder = [{"tool_name": "echo", "args": {"text": "do not promote"}}]
    result = _result(
        "exit=1",
        payload={"tool_name": "shell", "ok": False, "exit_code": 1, "stderr": "failed"},
    )
    consequences = [result]

    recovery = build_plan_recovery_consequence(
        plan=[shell],
        results=[result],
        frontier_content=real_step_mod._render_plan_recovery(shell, remainder),
    )

    assert recovery is None
    assert consequences == [result]


def test_append_plan_recovery_consequence_retries_shell_failure_without_completed_exit():
    shell = {"tool_name": "exec", "args": {"argv": ["missing-command"]}}
    result = _result(
        "launch failed",
        payload={
            "tool_name": "exec",
            "ok": False,
            "exit_code": None,
            "error": "launch failed",
            "failure_kind": "execution",
            "outcome": "failed",
        },
    )
    consequences = [result]

    recovery = build_plan_recovery_consequence(
        plan=[shell],
        results=[result],
        frontier_content="",
    )

    assert recovery is not None
    consequences.append(recovery)
    assert real_step_mod.extract_plan_with_status(
        consequences[-1]["content"], yaml_position="tail"
    )[0] == [shell]


def test_handle_assistant_non_plan_frontier_helper():
    step_mod = SimpleNamespace(
        _assistant_loose_command_projection=lambda cmd, recovered=False: {
            "role": "user",
            "content": cmd,
        }
    )
    loose = _handle_assistant_non_plan_frontier(
        step_mod=step_mod, loose_command="echo hi", loose_command_recovered=False
    )
    assert loose == {"role": "user", "content": "echo hi"}
    flip = _handle_assistant_non_plan_frontier(
        step_mod=step_mod, loose_command=None, loose_command_recovered=False
    )
    assert flip["metadata"]["transient_projection"] == "frontier_flip"


def test_build_assistant_auto_staged_plan_helper_fallback_verbose():
    step_mod = SimpleNamespace(
        _render_plan_as_yaml_preview=lambda _plan, projection_shape="auto", verbose=False: (
            "compact" if not verbose else "verbose"
        ),
        extract_plan_with_status=lambda _content, yaml_position="tail": (None, False),
        _extract_user_shell_command=lambda _content: None,
    )
    config = OperatorConfig()
    node = _build_assistant_auto_staged_plan(
        step_mod=step_mod, plan=[{"tool_name": "shell_script"}], config=config
    )
    assert node["role"] == "user"
    assert node["content"] == "verbose"
    assert node["provenance"]["source"] == "adopted"


def test_handle_plan_frontier_helper_auto_stages_assistant_shell_block():
    step_mod = SimpleNamespace(
        _execute_plan_for_frontier=lambda *_args, **_kwargs: [
            {"role": "result", "content": "blocked"}
        ],
        _plan_contains_shell=lambda _plan: True,
        _assistant_results_include_shell_block=lambda _results: True,
        _render_plan_as_yaml_preview=lambda _plan, projection_shape="auto", verbose=False: (
            "rendered"
        ),
        extract_plan_with_status=lambda _content, yaml_position="tail": (
            [{"tool_name": "shell"}],
            False,
        ),
        _extract_user_shell_command=lambda _content: "echo hi",
    )
    config = OperatorConfig()
    consequences: list[dict] = []
    _handle_plan_frontier(
        FrontierRunEnv(
            step_mod=step_mod,
            config=config,
            working=[{"role": "assistant", "content": "x"}],
            execute=lambda *_a, **_k: [],
        ),
        frontier={"role": "assistant", "content": "x"},
        consequences=consequences,
        intents=FrontierIntents(),
        plan_call=PlanCallContext(plan=[{"tool_name": "shell", "args": {"argv": ["echo", "hi"]}}]),
    )
    assert consequences[0]["role"] == "result"
    assert consequences[1]["role"] == "user"
    assert consequences[1]["provenance"]["source"] == "adopted"


def test_handle_plan_frontier_prefers_direct_retry_over_heal_reference():
    step_mod = SimpleNamespace(
        _execute_plan_for_frontier=lambda *_args, **_kwargs: [
            {
                "role": "result",
                "content": "[ERROR] replace_block: tool replace_block found no matches",
                "payload": {
                    "tool_name": "replace_block",
                    "ok": False,
                    "error": "tool replace_block found no matches",
                    "summary": "tool replace_block found no matches",
                    "repair_suggestion": {
                        "type": "frontier_repair",
                        "tool_name": "replace_block",
                        "args_patch": {"search_indent": 4},
                    },
                },
            }
        ],
        _plan_contains_shell=lambda _plan: False,
        _assistant_results_include_shell_block=lambda _results: False,
    )
    consequences: list[dict] = []
    _handle_plan_frontier(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "x"}],
            execute=lambda *_a, **_k: [],
        ),
        frontier={"role": "assistant", "content": "x"},
        consequences=consequences,
        intents=FrontierIntents(),
        plan_call=PlanCallContext(
            plan=[
                {
                    "tool_name": "replace_block",
                    "args": {"path": "x", "search_block": "a", "replacement_block": "b"},
                }
            ],
        ),
    )
    retry = consequences[-1]
    assert retry["role"] == "user"
    assert retry["provenance"] == {"source": "adopted"}
    assert "tool_name: replace_block" in retry["content"]
    assert "/heal" not in retry["content"]


def test_handle_plan_frontier_stages_suffix_without_accepting_later_results():
    def result(tool_name, *, indent=None):
        payload = {"tool_name": tool_name, "ok": indent is None}
        if indent is not None:
            payload["repair_suggestion"] = {
                "type": "frontier_repair",
                "tool_name": "replace_block",
                "args_patch": {"search_indent": indent},
            }
        return {"role": "result", "content": tool_name, "payload": payload}

    results = [
        result("read_file"),
        result("replace_block", indent=4),
    ]
    plan = [
        {"tool_name": "read_file", "args": {"path": "x"}},
        {
            "tool_name": "replace_block",
            "args": {"path": "a", "search_block": "a", "replacement_block": "A"},
        },
        {"tool_name": "search", "args": {"path": ".", "query": "x"}},
        {
            "tool_name": "replace_block",
            "args": {"path": "b", "search_block": "b", "replacement_block": "B"},
        },
    ]
    step_mod = SimpleNamespace(
        _execute_plan_for_frontier=lambda *_args, **_kwargs: results,
        _plan_contains_shell=lambda _plan: False,
        _assistant_results_include_shell_block=lambda _results: False,
    )
    consequences = []

    _handle_plan_frontier(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "x"}],
            execute=lambda *_a, **_k: [],
        ),
        frontier={"role": "assistant", "content": "x"},
        consequences=consequences,
        intents=FrontierIntents(),
        plan_call=PlanCallContext(plan=plan),
    )

    recovery = [node for node in consequences if node.get("role") == "user"]
    assert len(recovery) == 1
    assert real_step_mod.extract_plan_with_status(recovery[0]["content"], yaml_position="tail")[
        0
    ] == [plan[1]]
    assert real_step_mod._extract_staged_plan(recovery[0]["content"]) == plan[2:]


def test_handle_plan_frontier_keeps_legacy_heal_fallback_for_unclassified_result():
    result = {
        "role": "result",
        "content": "mismatch",
        "repair_suggestion": {
            "type": "frontier_repair",
            "tool_name": "replace_block",
            "args_patch": {"search_indent": 4},
        },
    }
    step_mod = SimpleNamespace(
        _execute_plan_for_frontier=lambda *_args, **_kwargs: [result],
        _plan_contains_shell=lambda _plan: False,
        _assistant_results_include_shell_block=lambda _results: False,
    )
    consequences = []

    _handle_plan_frontier(
        FrontierRunEnv(
            step_mod=step_mod,
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "x"}],
            execute=lambda *_a, **_k: [],
        ),
        frontier={"role": "assistant", "content": "x"},
        consequences=consequences,
        intents=FrontierIntents(),
        plan_call=PlanCallContext(plan=[{"tool_name": "replace_block", "args": {}}]),
    )

    assert consequences[-1]["content"] == "/heal search_indent=4"


@pytest.mark.parametrize(
    "suggestion",
    [
        {"type": "other", "tool_name": "replace_block", "args_patch": {"search_indent": 4}},
        {"type": "frontier_repair", "tool_name": "search", "args_patch": {"search_indent": 4}},
        {
            "type": "frontier_repair",
            "tool_name": "replace_block",
            "args_patch": {"search_indent": -1},
        },
    ],
)
def test_build_repair_frontier_rejects_unsupported_repairs(suggestion):
    assert build_repair_frontier(results=[{"repair_suggestion": suggestion}]) is None


def test_build_repair_frontier_renders_supported_single_repair():
    result = {
        "repair_suggestion": {
            "type": "frontier_repair",
            "tool_name": "replace_block",
            "args_patch": {"search_indent": 4},
        }
    }

    assert build_repair_frontier(results=[result])["content"] == "/heal search_indent=4"


def test_stabilize_lcp_for_assistant_tail_replay_promotes_n_minus_1_to_full_match():
    nodes = [
        {"role": "user", "content": "Look around."},
        {
            "role": "assistant",
            "content": '```yaml\noperation: shell\narguments:\n  argv: ["pwd"]\n```\n\n/Users/tim/Documents/Projects/toas\n### RESULT\n...',
        },
    ]
    bound_log = [
        {"role": "user", "content": "Look around."},
        {
            "role": "assistant",
            "content": '```yaml\noperation: shell\narguments:\n  argv: ["pwd"]\n```',
        },
    ]
    assert (
        _stabilize_lcp_for_assistant_tail_replay(nodes=nodes, bound_log=bound_log, lcp_index=1) == 2
    )


def test_stabilize_lcp_for_assistant_tail_replay_keeps_lcp_when_prefix_differs():
    nodes = [
        {"role": "user", "content": "Look around changed"},
        {"role": "assistant", "content": "assistant drift"},
    ]
    bound_log = [
        {"role": "user", "content": "Look around."},
        {"role": "assistant", "content": "assistant"},
    ]
    assert (
        _stabilize_lcp_for_assistant_tail_replay(nodes=nodes, bound_log=bound_log, lcp_index=1) == 1
    )


def test_stabilize_lcp_for_assistant_tail_replay_does_not_apply_for_user_tail():
    nodes = [
        {"role": "assistant", "content": "A"},
        {"role": "user", "content": "B updated"},
    ]
    bound_log = [
        {"role": "assistant", "content": "A"},
        {"role": "user", "content": "B"},
    ]
    assert (
        _stabilize_lcp_for_assistant_tail_replay(nodes=nodes, bound_log=bound_log, lcp_index=1) == 1
    )


def test_stabilize_lcp_for_assistant_tail_replay_does_not_apply_without_result_marker():
    nodes = [
        {"role": "user", "content": "A"},
        {"role": "assistant", "content": "D"},
    ]
    bound_log = [
        {"role": "user", "content": "A"},
        {"role": "assistant", "content": "B"},
    ]
    assert (
        _stabilize_lcp_for_assistant_tail_replay(nodes=nodes, bound_log=bound_log, lcp_index=1) == 1
    )


def test_build_new_transcript_nodes_boundary_idx_out_of_range():
    import toas.step as step_mod

    log = [
        {"id": "n0", "role": "user", "content": "A"},
    ]
    transcript = """\
## TOAS:USER
A

## TOAS:ASSISTANT
B
"""
    _, lcp_index, nodes, _, _ = _build_new_transcript_nodes(
        step_mod=step_mod,
        transcript=transcript,
        log=log,
        lineage=[],
        bind_index=None,
        anchor_index=None,
    )
    assert lcp_index == 1
    assert nodes[0].get("parent") is None


def test_step_runtime_callable_near_miss_error():
    from toas.runtime.step_runtime import run_step

    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
```yaml
operation:
  invalid: [
```
"""
    log = [
        {"role": "user", "content": "hello", "id": "n0"},
        {"role": "assistant", "content": "```yaml\noperation:\n  invalid: [\n```", "id": "n1"},
    ]
    results, consequences = run_step(transcript=transcript, log=log)
    assert len(consequences) == 1
    assert consequences[0]["role"] == "result"
    assert "callable-looking assistant block is not valid YAML" in consequences[0]["content"]


def test_step_runtime_callable_frontier_no_consequences_raises(mocker):
    mocker.patch.object(
        frontier_consequences, "execute_frontier_consequences", return_value=([], False)
    )
    transcript = """\
## TOAS:USER
$ echo hi
"""
    log = [
        {"role": "user", "content": "$ echo hi", "id": "n0"},
    ]
    with pytest.raises(RuntimeError, match="callable frontier produced no consequences"):
        run_step(transcript=transcript, log=log)


def test_decorate_step_telemetry_disabled():
    new_nodes = [{"role": "user", "content": "hi"}]
    consequences = [{"role": "result", "content": "ok"}]
    config = OperatorConfig(session=SessionPolicy(telemetry_decorations="off"))
    res_nodes = decorate_user_telemetry(
        new_from_transcript=new_nodes, working=[], events=[], config=config
    )
    res_cons = decorate_result_telemetry(
        new_from_transcript=res_nodes,
        consequences=consequences,
        frontier=None,
        working=[],
        events=[],
        config=config,
    )
    assert res_nodes == new_nodes
    assert res_cons == consequences


def test_decorate_step_telemetry_human_user_and_results():
    new_nodes = [
        {"role": "user", "content": "hello world"},
        {"role": "user", "content": "### RESULT [bravo.p1.o1]\noutput"},  # structural
    ]
    consequences = [
        {
            "role": "result",
            "content": "[OK] shell: echo 1",
            "payload": {"tool_name": "shell", "ok": True, "duration_ms": 15},
        },
        {
            "role": "result",
            "content": "[ERROR] read_file: missing",
            "payload": {"tool_name": "read_file", "ok": False, "duration_ms": 2},
        },
    ]
    frontier = {"role": "assistant", "turn_id": "bravo", "content": "some plan"}
    working = [{"role": "user", "content": "first"}, frontier]
    events = [
        {"role": "user", "timestamp": 1000},
        {"role": "assistant", "timestamp": 1005},
    ]
    config = OperatorConfig(session=SessionPolicy(telemetry_decorations="compact"))

    res_nodes = decorate_user_telemetry(
        new_from_transcript=new_nodes, working=working, events=events, config=config
    )
    res_cons = decorate_result_telemetry(
        new_from_transcript=res_nodes,
        consequences=consequences,
        frontier=frontier,
        working=working,
        events=events,
        config=config,
    )
    # Human user turn gets decorated
    assert res_nodes[0]["turn_id"] == "charlie"
    assert "## TOAS:USER [charlie" in res_nodes[0]["marker"]
    assert "duration_ms" in res_nodes[0]
    assert res_nodes[0]["tokens"] == 3
    assert "3 tok" in res_nodes[0]["marker"]

    # Structural container remains bare
    assert "marker" not in res_nodes[1]

    # Results get hierarchical IDs and telemetry
    assert res_cons[0]["turn_id"] == "bravo.p1.o1"
    assert "### RESULT [bravo.p1.o1 OK shell" in res_cons[0]["result_marker"]
    assert "15ms" in res_cons[0]["result_marker"]
    assert res_cons[0]["tokens"] == 15
    assert "15 tok" in res_cons[0]["result_marker"]

    assert res_cons[1]["turn_id"] == "bravo.p1.o2"
    assert "### RESULT [bravo.p1.o2 ERROR read_file" in res_cons[1]["result_marker"]
    assert "2ms" in res_cons[1]["result_marker"]
    assert res_cons[1]["tokens"] == 21
    assert "21 tok" in res_cons[1]["result_marker"]


def test_run_step_end_to_end_with_compact_telemetry(python_command):
    command = python_command("print('hello')")
    transcript = f"## TOAS:USER\n$ {command}\n"
    log: list[dict] = []
    config = OperatorConfig(session=SessionPolicy(telemetry_decorations="compact"))
    appended, consequences = run_step(
        transcript=transcript,
        log=log,
        config=config,
    )
    # User turn in appended should be decorated as alpha with duration omitted (first turn)
    user_node = appended[0]
    assert user_node["role"] == "user"
    assert user_node["turn_id"] == "alpha"
    assert user_node["marker"].startswith("## TOAS:USER [alpha ")
    # First turn has no prior events, so no duration token
    assert re.search(r"\b\d+(?:\.\d+)?m?s\b", user_node["marker"]) is None

    # Result consequence should be decorated with hierarchical ID alpha.p1.o1
    result_node = consequences[0]
    assert result_node["role"] == "result"
    assert result_node["turn_id"] == "alpha.p1.o1"
    assert "### RESULT [alpha.p1.o1 OK exec" in result_node["result_marker"]


def test_run_step_callable_near_miss_with_compact_telemetry():
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
```yaml
operation:
  invalid: [
```
"""
    frontier = {
        "role": "assistant",
        "turn_id": "bravo",
        "content": "```yaml\noperation:\n  invalid: [\n```",
        "id": "n1",
    }
    log = [{"role": "user", "content": "hello", "turn_id": "alpha", "id": "n0"}, frontier]
    config = OperatorConfig(session=SessionPolicy(telemetry_decorations="compact"))
    appended, consequences = run_step(
        transcript=transcript,
        log=log,
        config=config,
    )
    assert len(consequences) == 1
    near_miss_res = consequences[0]
    assert near_miss_res["role"] == "result"
    assert near_miss_res["turn_id"] == "bravo.p1.o1"
    assert "### RESULT [bravo.p1.o1 ERROR tool_call" in near_miss_res["result_marker"]


def test_run_step_multi_turn_telemetry_progression_with_generation(tmp_path):
    from toas.llm import Settings
    from toas.runtime.step_generation_runtime import GenerationRunner, build_step_cli_deps

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    config = OperatorConfig(session=SessionPolicy(telemetry_decorations="compact"))
    deps = build_step_cli_deps()
    runner = GenerationRunner(
        deps=deps,
        operator_config=config,
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="test-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=events_path,
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    runner.invocation_port = type(
        "Port",
        (),
        {
            "generate": staticmethod(
                lambda *args, **kwargs: {
                    "role": "assistant",
                    "content": "mock reply",
                    "response": {"model": "test-model", "duration_ms": 200},
                }
            ),
            "classify_error": staticmethod(lambda exc: exc),
            "model_name": staticmethod(lambda s: "test-model"),
            "transient_error": Exception,
            "permanent_error": Exception,
            "stream_presenter": type("SP", (), {}),
            "write_audit": staticmethod(lambda *a, **k: None),
        },
    )()

    # Turn 1: user initiates with hello
    t1 = "## TOAS:USER\n\nhello\n"
    new_nodes_1, _ = run_step(
        transcript=t1,
        log=[],
        generate=runner.generate,
        config=config,
        events=[],
    )
    assert len(new_nodes_1) == 2
    u1, a1 = new_nodes_1[0], new_nodes_1[1]
    assert u1["role"] == "user" and u1["turn_id"] == "alpha"
    assert u1["marker"].startswith("## TOAS:USER [alpha ")
    assert a1["role"] == "assistant" and a1["turn_id"] == "bravo"
    assert a1["marker"].startswith("## TOAS:ASSISTANT [bravo test-model ")

    # Turn 2: user responds with second turn
    events = [
        {
            "role": "user",
            "content": "hello",
            "turn_id": u1["turn_id"],
            "id": "m1",
            "marker": u1["marker"],
        },
        {
            "role": "assistant",
            "content": "mock reply",
            "turn_id": a1["turn_id"],
            "id": "m2",
            "marker": a1["marker"],
        },
    ]
    t2 = f"{u1['marker']}\n\nhello\n\n{a1['marker']}\n\nmock reply\n\n## TOAS:USER\n\nhow are you\n"
    new_nodes_2, _ = run_step(
        transcript=t2,
        log=list(events),
        generate=runner.generate,
        config=config,
        events=events,
    )
    assert len(new_nodes_2) == 2
    u2, a2 = new_nodes_2[0], new_nodes_2[1]
    assert u2["role"] == "user" and u2["turn_id"] == "charlie"
    assert u2["marker"].startswith("## TOAS:USER [charlie ")
    assert a2["role"] == "assistant" and a2["turn_id"] == "delta"
    assert a2["marker"].startswith("## TOAS:ASSISTANT [delta test-model ")

    # Turn 3: user follows up
    events.extend(
        [
            {
                "role": "user",
                "content": "how are you",
                "turn_id": u2["turn_id"],
                "id": "m3",
                "marker": u2["marker"],
            },
            {
                "role": "assistant",
                "content": "mock reply",
                "turn_id": a2["turn_id"],
                "id": "m4",
                "marker": a2["marker"],
            },
        ]
    )
    t3 = f"{t2}{a2['marker']}\n\nmock reply\n\n## TOAS:USER\n\nthird turn\n"
    new_nodes_3, _ = run_step(
        transcript=t3,
        log=list(events),
        generate=runner.generate,
        config=config,
        events=events,
    )
    assert len(new_nodes_3) == 2
    u3, a3 = new_nodes_3[0], new_nodes_3[1]
    assert u3["role"] == "user" and u3["turn_id"] == "echo"
    assert u3["marker"].startswith("## TOAS:USER [echo ")
    assert a3["role"] == "assistant" and a3["turn_id"] == "foxtrot"
    assert a3["marker"].startswith("## TOAS:ASSISTANT [foxtrot test-model ")

    # Cumulative tokens accumulate monotonically across the turns
    assert u1["tokens"] < a1["tokens"] < u2["tokens"] < a2["tokens"] < u3["tokens"] < a3["tokens"]


def test_run_step_multi_turn_dense_shared_with_tool_results_not_sparse(tmp_path):
    from toas.llm import Settings
    from toas.runtime.step_generation_runtime import GenerationRunner, build_step_cli_deps

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    config = OperatorConfig(
        session=SessionPolicy(telemetry_decorations="compact", turn_namespace_mode="shared_dense")
    )
    deps = build_step_cli_deps()
    runner = GenerationRunner(
        deps=deps,
        operator_config=config,
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="test-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=events_path,
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )

    call_count = 0

    def mock_generate(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return {
                "role": "assistant",
                "content": "```yaml\n- tool_name: read_file\n  args:\n    path: secret.txt\n```",
                "response": {"model": "test-model", "duration_ms": 100},
            }
        elif call_count == 2:
            return {
                "role": "assistant",
                "content": "The answer is 42.",
                "response": {"model": "test-model", "duration_ms": 120},
            }
        else:
            return {
                "role": "assistant",
                "content": "You are welcome!",
                "response": {"model": "test-model", "duration_ms": 90},
            }

    runner.invocation_port = type(
        "Port",
        (),
        {
            "generate": staticmethod(mock_generate),
            "classify_error": staticmethod(lambda exc: exc),
            "model_name": staticmethod(lambda s: "test-model"),
            "transient_error": Exception,
            "permanent_error": Exception,
            "stream_presenter": type("SP", (), {}),
            "write_audit": staticmethod(lambda *a, **k: None),
        },
    )()

    # Turn 1: user initiates with question, generation produces assistant turn bravo
    t1 = "## TOAS:USER\n\nWhat is the secret?\n"
    new_nodes_1, cons_1 = run_step(
        transcript=t1,
        log=[],
        generate=runner.generate,
        config=config,
        events=[],
    )
    assert len(new_nodes_1) == 2
    u1, a1 = new_nodes_1[0], new_nodes_1[1]
    assert u1["turn_id"] == "alpha"
    assert a1["turn_id"] == "bravo"

    # Step 2: Assistant turn bravo is now at the frontier and executes the read_file tool,
    # producing tool result bravo.p1.o1
    events = [
        {
            "role": "user",
            "content": "What is the secret?",
            "turn_id": "alpha",
            "id": "m1",
            "marker": u1["marker"],
        },
        {
            "role": "assistant",
            "content": a1["content"],
            "turn_id": "bravo",
            "id": "m2",
            "marker": a1["marker"],
        },
    ]
    t2 = f"{u1['marker']}\n\nWhat is the secret?\n\n{a1['marker']}\n\n{a1['content']}\n"
    exe = lambda _w, _p: [
        {
            "role": "result",
            "content": "42",
            "payload": {"tool_name": "read_file", "ok": True, "duration_ms": 10},
        }
    ]
    new_nodes_2, cons_2 = run_step(
        transcript=t2,
        log=list(events),
        execute=exe,
        config=config,
        events=events,
    )
    assert len(cons_2) == 1
    res_1 = cons_2[0]
    assert res_1["role"] == "result"
    assert res_1["turn_id"] == "bravo.p1.o1"

    # Step 3: Tool result is in transcript. Assistant continues after tool result.
    # Result turn is logged as user role with ### RESULT container.
    res_content = f"{res_1['result_marker']}\n```text\n42\n```"
    events.append({"role": "user", "content": res_content, "id": "m3"})
    t3 = f"{t2}\n\n## TOAS:USER\n\n{res_content}\n"
    new_nodes_3, cons_3 = run_step(
        transcript=t3,
        log=list(events),
        generate=runner.generate,
        config=config,
        events=events,
    )
    # The assistant turn MUST be charlie (dense shared progression; result turn m3 does NOT consume a turn name)
    assert len(new_nodes_3) == 1
    a2 = new_nodes_3[0]
    assert a2["role"] == "assistant"
    assert a2["turn_id"] == "charlie"
    assert a2["marker"].startswith("## TOAS:ASSISTANT [charlie test-model ")

    # Step 4: User follows up. User turn MUST be delta; assistant turn MUST be echo!
    events.append(
        {
            "role": "assistant",
            "content": a2["content"],
            "turn_id": "charlie",
            "id": "m4",
            "marker": a2["marker"],
        }
    )
    t4 = f"{t3}\n\n{a2['marker']}\n\n{a2['content']}\n\n## TOAS:USER\n\nThank you!\n"
    new_nodes_4, cons_4 = run_step(
        transcript=t4,
        log=list(events),
        generate=runner.generate,
        config=config,
        events=events,
    )
    assert len(new_nodes_4) == 2
    u3, a3 = new_nodes_4[0], new_nodes_4[1]
    assert u3["role"] == "user" and u3["turn_id"] == "delta"
    assert u3["marker"].startswith("## TOAS:USER [delta ")
    assert a3["role"] == "assistant" and a3["turn_id"] == "echo"
    assert a3["marker"].startswith("## TOAS:ASSISTANT [echo test-model ")


def test_run_step_role_partitioned_namespaces(tmp_path):
    from toas.llm import Settings
    from toas.runtime.step_generation_runtime import GenerationRunner, build_step_cli_deps

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    config = OperatorConfig(
        session=SessionPolicy(
            telemetry_decorations="compact",
            turn_namespace_mode="role_partitioned",
            turn_user_namespace="numeric",
            turn_assistant_namespace="nato",
        )
    )
    deps = build_step_cli_deps()
    runner = GenerationRunner(
        deps=deps,
        operator_config=config,
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="test-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=events_path,
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )
    runner.invocation_port = type(
        "Port",
        (),
        {
            "generate": staticmethod(
                lambda *args, **kwargs: {
                    "role": "assistant",
                    "content": "mock reply",
                    "response": {"model": "test-model", "duration_ms": 200},
                }
            ),
            "classify_error": staticmethod(lambda exc: exc),
            "model_name": staticmethod(lambda s: "test-model"),
            "transient_error": Exception,
            "permanent_error": Exception,
            "stream_presenter": type("SP", (), {}),
            "write_audit": staticmethod(lambda *a, **k: None),
        },
    )()

    # Turn 1: user initiates with hello
    t1 = "## TOAS:USER\n\nhello\n"
    new_nodes_1, _ = run_step(
        transcript=t1,
        log=[],
        generate=runner.generate,
        config=config,
        events=[],
    )
    assert len(new_nodes_1) == 2
    u1, a1 = new_nodes_1[0], new_nodes_1[1]
    # User gets numeric u1; Assistant gets NATO alpha
    assert u1["role"] == "user" and u1["turn_id"] == "u1"
    assert u1["marker"].startswith("## TOAS:USER [u1 ")
    assert a1["role"] == "assistant" and a1["turn_id"] == "alpha"
    assert a1["marker"].startswith("## TOAS:ASSISTANT [alpha test-model ")

    # Turn 2: user responds with second turn
    events = [
        {
            "role": "user",
            "content": "hello",
            "turn_id": u1["turn_id"],
            "id": "m1",
            "marker": u1["marker"],
        },
        {
            "role": "assistant",
            "content": "mock reply",
            "turn_id": a1["turn_id"],
            "id": "m2",
            "marker": a1["marker"],
        },
    ]
    t2 = f"{u1['marker']}\n\nhello\n\n{a1['marker']}\n\nmock reply\n\n## TOAS:USER\n\nhow are you\n"
    new_nodes_2, _ = run_step(
        transcript=t2,
        log=list(events),
        generate=runner.generate,
        config=config,
        events=events,
    )
    assert len(new_nodes_2) == 2
    u2, a2 = new_nodes_2[0], new_nodes_2[1]
    # User gets numeric u2; Assistant gets NATO bravo
    assert u2["role"] == "user" and u2["turn_id"] == "u2"
    assert u2["marker"].startswith("## TOAS:USER [u2 ")
    assert a2["role"] == "assistant" and a2["turn_id"] == "bravo"
    assert a2["marker"].startswith("## TOAS:ASSISTANT [bravo test-model ")


def test_run_step_user_turn_with_result_and_commentary_gets_handle():
    new_nodes = [
        {
            "role": "user",
            "content": (
                "### RESULT [bravo.p1.o1 OK shell 12ms]\n"
                "```text\n"
                "command output\n"
                "```\n\n"
                "Notice that the test failed above. Please fix it."
            ),
        },
    ]
    events = [
        {"role": "user", "content": "hello", "turn_id": "alpha"},
        {"role": "assistant", "content": "running command", "turn_id": "bravo"},
    ]
    config = OperatorConfig(session=SessionPolicy(telemetry_decorations="compact"))
    res_nodes = decorate_user_telemetry(
        new_from_transcript=new_nodes,
        working=[*events, *new_nodes],
        events=events,
        config=config,
    )
    assert len(res_nodes) == 1
    # Because user provided commentary outside the fence, it is treated as an actual human turn!
    assert res_nodes[0]["turn_id"] == "charlie"
    assert "## TOAS:USER [charlie" in res_nodes[0]["marker"]


def test_run_step_edits_result_turn_as_fresh_branch_and_attributes_result_to_it(tmp_path):
    result_content = (
        "### RESULT [romeo-2.p1.o1 OK write_file 38.5k]\n[OK] write_file (x): wrote 3660 bytes"
    )
    log = [
        {
            "id": "p0",
            "parent": None,
            "role": "user",
            "content": "earlier request",
            "turn_id": "alpha",
        },
        {
            "id": "n0",
            "parent": "p0",
            "role": "user",
            "content": result_content,
            "turn_id": "romeo-2",
            "marker": "## TOAS:USER [romeo-2]",
        },
    ]
    original_log = [dict(node) for node in log]
    transcript = f"## TOAS:USER\nearlier request\n\n## TOAS:USER\n{result_content}\n\n$ pwd"
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas" / "config.toml").write_text(
        "[session]\ntelemetry_decorations = 'compact'\n", encoding="utf-8"
    )
    config = OperatorConfig(session=SessionPolicy(telemetry_decorations="compact"))

    new_nodes, consequences = run_step(
        transcript, log, config=config, events=log, command_cwd=str(tmp_path)
    )

    edited_user, shell_result = new_nodes[0], consequences[0]
    assert edited_user["content"].endswith("$ pwd")
    assert edited_user["parent"] == "p0"
    assert edited_user["turn_id"] != "romeo-2"
    assert "### RESULT [romeo-2.p1.o1 OK write_file" in edited_user["content"]
    assert shell_result["turn_id"] == f"{edited_user['turn_id']}.p1.o1"
    assert shell_result["result_marker"].startswith(
        f"### RESULT [{edited_user['turn_id']}.p1.o1 OK exec "
    )
    assert log == original_log


def test_run_step_appends_config_diagnostic_warning_node_to_consequences():
    transcript = """\
## TOAS:USER
hello
"""
    generated = {"role": "assistant", "content": "hi"}
    new_nodes, out = run_step(
        transcript,
        [],
        generate=lambda _working: generated,
        config_sources={"__diagnostics__": "toas.toml:2:Invalid value"},
    )
    assert len(out) == 2
    assert out[0] == generated
    diag_node = out[1]
    assert diag_node["role"] == "result"
    assert "source=config.diagnostic" in diag_node["content"]
    assert "potency=inert" in diag_node["content"]
    assert "toas.toml:2:Invalid value" in diag_node["content"]
    assert "[!] Config Warning:" in diag_node["content"]
    assert new_nodes[-1] == diag_node


def test_run_step_suppresses_config_diagnostic_when_already_in_working():
    diag_body = (
        "```toas-output kind=warning source=config.diagnostic potency=inert\n"
        "[!] Config Warning: toas.toml:2:Invalid value\n"
        "File was ignored; using defaults. Run /config show for details.\n"
        "```"
    )
    working_diag = _result(diag_body, origin_role="user", origin_kind="slash_command")
    working = [
        {"role": "user", "content": "hello", "id": "msg-1"},
        {"role": "assistant", "content": "hi", "id": "msg-2"},
        working_diag,
    ]
    transcript = """\
## TOAS:USER
hello

## TOAS:ASSISTANT
hi

### RESULT
```toas-output kind=warning source=config.diagnostic potency=inert
[!] Config Warning: toas.toml:2:Invalid value
File was ignored; using defaults. Run /config show for details.
```

## TOAS:USER
second step
"""
    generated = {"role": "assistant", "content": "second response"}
    new_nodes, out = run_step(
        transcript,
        working,
        generate=lambda _working: generated,
        config_sources={"__diagnostics__": "toas.toml:2:Invalid value"},
    )
    assert out == [generated]
    assert len(out) == 1


def test_build_config_diagnostic_warning_node_role_assignment():
    node_control = _build_config_diagnostic_warning_node(
        "test notice", frontier={"role": "control"}
    )
    assert node_control["role"] == "result"
    assert node_control["origin_role"] == "control"
    assert "test notice" in node_control["content"]

    node_asst = _build_config_diagnostic_warning_node("test notice", frontier={"role": "assistant"})
    assert node_asst["role"] == "result"
    assert node_asst["origin_role"] == "user"
    assert "test notice" in node_asst["content"]

    node_user = _build_config_diagnostic_warning_node("test notice", frontier={})
    assert node_user["role"] == "result"
    assert node_user["origin_role"] == "user"


def test_has_config_diagnostic_helper():
    consequences = [{"content": "```toas-output source=config.diagnostic\nwarning\n```"}]
    assert (
        _has_config_diagnostic(working=[], consequences=consequences, signature="warning") is True
    )
    assert _has_config_diagnostic(working=[], consequences=[], signature="warning") is False


def test_run_step_new_session_starts_phonetic_sequence_at_alpha_despite_prior_events(tmp_path):
    from toas.llm import Settings
    from toas.runtime.step_generation_runtime import GenerationRunner, build_step_cli_deps

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    config = OperatorConfig(
        session=SessionPolicy(telemetry_decorations="compact", turn_namespace_mode="shared_dense")
    )
    deps = build_step_cli_deps()
    runner = GenerationRunner(
        deps=deps,
        operator_config=config,
        base_settings=Settings(
            llm_base_url="http://localhost:8080/v1",
            llm_api_key="k",
            llm_model="test-model",
            llm_trace=False,
            llm_transport_mode="chat_messages",
            llm_stream_mode=True,
        ),
        settings_sources={"model": "env", "endpoint": "env", "api_key": "env", "transport": "env"},
        policy=type("P", (), {"extra_body": {}})(),
        events_path=events_path,
        stream_state={"enabled": False, "emitted": False, "ends_with_newline": True},
    )

    replies = iter(["First reply.", "Second reply."])
    runner.invocation_port = type(
        "Port",
        (),
        {
            "generate": staticmethod(
                lambda *a, **k: {
                    "role": "assistant",
                    "content": next(replies),
                    "response": {"model": "test-model", "duration_ms": 50},
                }
            ),
            "classify_error": staticmethod(lambda exc: exc),
            "model_name": staticmethod(lambda s: "test-model"),
            "transient_error": Exception,
            "permanent_error": Exception,
            "stream_presenter": type("SP", (), {}),
            "write_audit": staticmethod(lambda *a, **k: None),
        },
    )()

    # Simulate 10 prior turns in events.jsonl from an earlier unrelated session
    prior_session_events = [
        {
            "id": f"old_{i}",
            "role": "user" if i % 2 == 0 else "assistant",
            "content": f"old turn {i} " + ("word " * 40),
            "timestamp": 1000 + i,
        }
        for i in range(10)
    ]

    # New session starts with no LCP against old session (log=[], or old session log with 0 LCP)
    t1 = "## TOAS:USER\n\nhello new session\n"
    new_nodes_1, _ = run_step(
        transcript=t1,
        log=[],
        generate=runner.generate,
        config=config,
        events=prior_session_events,
    )
    u1, a1 = new_nodes_1[0], new_nodes_1[1]
    assert u1["turn_id"] == "alpha"
    assert a1["turn_id"] == "bravo"
    assert "duration_ms" not in u1
    assert u1["tokens"] < 20

    # Turn 2 of the new session continues cleanly at charlie -> delta
    u1_event = {"id": "new_0", "role": "user", "content": "hello new session", "timestamp": 2000}
    a1_event = {"id": "new_1", "role": "assistant", "content": "First reply.", "timestamp": 2005}
    session_log = [
        {"id": "new_0", "role": "user", "content": "hello new session"},
        {"id": "new_1", "role": "assistant", "content": "First reply."},
    ]
    all_events = [*prior_session_events, u1_event, a1_event]
    t2 = (
        f"{u1['marker']}\n\nhello new session\n\n"
        f"{a1['marker']}\n\nFirst reply.\n\n"
        "## TOAS:USER\n\nsecond turn\n"
    )
    new_nodes_2, _ = run_step(
        transcript=t2,
        log=session_log,
        generate=runner.generate,
        config=config,
        events=all_events,
    )
    u2, a2 = new_nodes_2[0], new_nodes_2[1]
    assert u2["turn_id"] == "charlie"
    assert a2["turn_id"] == "delta"
    assert "duration_ms" in u2
    assert u2["tokens"] < 30


def test_run_step_emits_user_marker_decorations_before_generation(tmp_path):
    from toas.config import OperatorConfig, SessionPolicy

    events_seen: list[str] = []
    decorated_batches: list[list[dict]] = []

    def _on_markers(markers: list[dict]) -> None:
        events_seen.append("markers")
        decorated_batches.append(markers)

    def _generate(_messages):
        events_seen.append("generate")
        return {"role": "assistant", "content": "Done."}

    config = OperatorConfig(session=SessionPolicy(telemetry_decorations="compact"))
    new_nodes, _ = run_step(
        transcript="## TOAS:USER\n\nhello early\n",
        log=[],
        generate=_generate,
        config=config,
        on_marker_decorations=_on_markers,
    )
    assert events_seen == ["markers", "generate"]
    assert len(decorated_batches) == 1
    assert decorated_batches[0][0]["marker"].startswith("## TOAS:USER [alpha ")
    assert "*" in decorated_batches[0][0]["marker"]
    assert new_nodes[0]["marker"] == decorated_batches[0][0]["marker"]


def test_step_runtime_xml_fence_near_miss_emits_diagnostic_instead_of_blank_user():
    from toas.runtime.step_runtime import run_step

    raw_xml = "<tool_call>\n<function=bash exec sections=xtrace\nhead -50 README.md\n```\n```"
    transcript = f"## TOAS:USER\n\nInspect README\n\n## TOAS:ASSISTANT\n\n{raw_xml}\n"
    log = [
        {"role": "user", "content": "Inspect README", "id": "n0"},
        {"role": "assistant", "content": raw_xml, "id": "n1"},
    ]
    results, consequences = run_step(transcript=transcript, log=log)
    assert len(results) == 1
    assert len(consequences) == 1
    assert consequences[0]["role"] == "result"
    assert "malformed XML <tool_call> fence-verb misfire" in consequences[0]["content"]
    assert "/extract" in consequences[0]["content"]
    assert "```bash exec sections=xtrace" in consequences[0]["content"]


def test_mixed_assistant_python_toolset_with_ref_failure_stops_and_recovers_yaml_remainder(
    tmp_path, monkeypatch
):
    from toas.runtime.frontier_resolution import extract_staged_plan, render_promoted_staged_plan
    from toas.runtime.step_runtime import run_step

    monkeypatch.chdir(tmp_path)
    target = tmp_path / "target.py"
    target.write_text("old = 1\n", encoding="utf-8")
    assistant = (
        "```python inert block_id=b1\n"
        "missing_line = 1\n"
        "```\n\n"
        "```python exec toolset=toas\n"
        "toas.replace_block(path='target.py', search_block=ref('b1'), replacement_block='new = 2\\n')\n"
        "```\n\n"
        "```yaml\n"
        "- tool_name: echo # keep-yaml-comment\n"
        "  args:\n"
        "    text: after-python\n"
        "```\n"
    )
    transcript = f"## TOAS:USER\n\nApply both.\n\n## TOAS:ASSISTANT\n\n{assistant}\n"
    log = [
        {"role": "user", "content": "Apply both.", "id": "n0"},
        {"role": "assistant", "content": assistant, "id": "n1"},
    ]

    _, out = run_step(transcript=transcript, log=log)
    rendered = "\n".join(node["content"] for node in out)
    assert "[OK] echo: after-python" not in rendered
    retry_turn = out[-1]["content"]
    assert "```python inert block_id=b1\nmissing_line = 1\n```" in retry_turn
    assert "toas.replace_block(path='target.py', search_block=ref('b1')" in retry_turn
    assert "```yaml staged\n- tool_name: echo # keep-yaml-comment" in retry_turn
    assert extract_staged_plan(retry_turn) == [
        {"tool_name": "echo", "args": {"text": "after-python"}}
    ]

    # The USER retry fails again without promoting the authored staged remainder.
    _, again_out = run_step(transcript=f"{transcript}\n## TOAS:USER\n\n{retry_turn}\n", log=log)
    assert len(again_out) == 1
    assert again_out[0]["payload"]["ok"] is False
    assert target.read_text(encoding="utf-8") == "old = 1\n"

    # Fixing the referenced block and stepping executes the retry and promotes the YAML remainder cleanly.
    fixed_retry = retry_turn.replace("missing_line = 1", "old = 1")
    _, fixed_out = run_step(transcript=f"{transcript}\n## TOAS:USER\n\n{fixed_retry}\n", log=log)
    assert target.read_text(encoding="utf-8") == "new = 2\n"
    promoted = fixed_out[-1]["content"]
    assert promoted.startswith("```yaml\n- tool_name: echo # keep-yaml-comment")
    assert "```python" not in promoted

    # Invalid python staged block falls back to yaml staged promotion cleanly.
    bad_py_staged = "```python staged toolset=toas\ntoas.read_file(\n```\n"
    assert "```yaml\n" in render_promoted_staged_plan(
        bad_py_staged, [{"tool_name": "echo", "args": {"text": "ok"}}]
    )


def test_mixed_assistant_fence_failure_preserves_fence_and_stages_multiple_yaml_or_python_remainders(
    tmp_path, monkeypatch
):
    from toas.runtime.frontier_resolution import extract_staged_plan
    from toas.runtime.step_runtime import run_step

    monkeypatch.chdir(tmp_path)
    (tmp_path / "existing.txt").write_text("keep\n", encoding="utf-8")
    assistant_multi_yaml = (
        "```text write path=existing.txt\nnew body\n```\n\n"
        "```yaml\n- tool_name: echo # first-tail\n  args:\n    text: one\n```\n\n"
        "```yaml\n- tool_name: echo # second-tail\n  args:\n    text: two\n```\n"
    )
    t1 = f"## TOAS:USER\n\nWrite and echo.\n\n## TOAS:ASSISTANT\n\n{assistant_multi_yaml}\n"
    log1 = [
        {"role": "user", "content": "Write and echo.", "id": "n0"},
        {"role": "assistant", "content": assistant_multi_yaml, "id": "n1"},
    ]
    _, out1 = run_step(transcript=t1, log=log1)
    assert "[OK] echo:" not in "\n".join(node["content"] for node in out1)
    retry1 = out1[-1]["content"]
    assert "```text write path=existing.txt\nnew body\n```" in retry1
    assert "# first-tail" in retry1
    assert "# second-tail" in retry1
    assert extract_staged_plan(retry1) == [
        {"tool_name": "echo", "args": {"text": "one"}},
        {"tool_name": "echo", "args": {"text": "two"}},
    ]

    # Leading replace failure preserves search context and stages following python toolset remainder cleanly.
    (tmp_path / "code.py").write_text("x = 1\n", encoding="utf-8")
    assistant_replace_then_py = (
        "```python search\nmissing_anchor = 9\n```\n"
        "```python replace path=code.py\nx = 2\n```\n\n"
        "```python inert block_id=b_py\nhello\n```\n\n"
        "```python exec toolset=toas\n"
        "toas.echo(text=ref('b_py'))\n"
        "```\n"
    )
    t2 = f"## TOAS:USER\n\nReplace then echo.\n\n## TOAS:ASSISTANT\n\n{assistant_replace_then_py}\n"
    log2 = [
        {"role": "user", "content": "Replace then echo.", "id": "n0"},
        {"role": "assistant", "content": assistant_replace_then_py, "id": "n1"},
    ]
    _, out2 = run_step(transcript=t2, log=log2)
    retry2 = out2[-1]["content"]
    assert (
        "```python search\nmissing_anchor = 9\n```\n\n```python replace path=code.py\nx = 2\n```"
        in retry2
    )
    assert "```python staged toolset=toas\ntoas.echo(text=ref('b_py'))\n```" in retry2
    assert "```python inert block_id=b_py\nhello\n```" in retry2

    fixed2 = retry2.replace("missing_anchor = 9", "x = 1")
    _, promoted2 = run_step(transcript=f"{t2}\n## TOAS:USER\n\n{fixed2}\n", log=log2)
    assert (tmp_path / "code.py").read_text(encoding="utf-8") == "x = 2\n"
    promoted_turn = promoted2[-1]["content"]
    assert "```python inert block_id=b_py\nhello\n```" in promoted_turn
    assert "```python exec toolset=toas\ntoas.echo(text=ref('b_py'))\n```" in promoted_turn


def test_mixed_assistant_auth_denial_partial_patch_and_multiop_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # 1. Leading python exec toolset=toas authorization denial stops later candidate and stages it.
    assistant_auth = (
        "```python exec toolset=toas\n"
        "toas.shell(argv=['rm', '-rf', 'tmp'])\n"
        "```\n\n"
        "```json exec\n"
        '{"tool_name": "echo", "args": {"text": "must-stay-staged"}}\n'
        "```\n"
    )
    t_auth = f"## TOAS:USER\n\nRun.\n\n## TOAS:ASSISTANT\n\n{assistant_auth}\n"
    log_auth = [
        {"role": "user", "content": "Run.", "id": "n0"},
        {"role": "assistant", "content": assistant_auth, "id": "n1"},
    ]
    _, out_auth = run_step(transcript=t_auth, log=log_auth)
    rendered_auth = "\n".join(node["content"] for node in out_auth)
    assert "[OK] echo: must-stay-staged" not in rendered_auth
    assert (
        "```python exec toolset=toas\ntoas.shell(argv=['rm', '-rf', 'tmp'])\n```"
        in out_auth[-1]["content"]
    )
    assert "must-stay-staged" in out_auth[-1]["content"]

    # 2. Multi-op json exec failure preserves json exec retry and stages remainder.
    assistant_json = (
        "```json exec\n"
        '[{"tool_name": "read_file", "args": {"path": "absent.txt"}}, {"tool_name": "echo", "args": {"text": "json-tail"}}]\n'
        "```\n"
    )
    t_json = f"## TOAS:USER\n\nJson.\n\n## TOAS:ASSISTANT\n\n{assistant_json}\n"
    log_json = [
        {"role": "user", "content": "Json.", "id": "n0"},
        {"role": "assistant", "content": assistant_json, "id": "n1"},
    ]
    _, out_json = run_step(transcript=t_json, log=log_json)
    assert "```json exec\n" in out_json[-1]["content"]
    assert '"path": "absent.txt"' in out_json[-1]["content"]
    assert "json-tail" in out_json[-1]["content"]

    # 3. Partial apply_patch in multi-python-toolset candidate uses non-colliding staged remainder.
    py_content = (
        "```python exec toolset=toas\n"
        "toas.apply_patch(path='a.py', patch='full patch')\n"
        "```\n\n"
        "```python exec toolset=toas\n"
        "toas.write_file(path='b.py', content='line1\\nline2\\n')\n"
        "```\n\n"
        "```python exec toolset=toas\n"
        "toas.echo(text='third')\n"
        "```\n"
    )
    cands = _select_assistant_plan_candidates(content=py_content, plan=None, yaml_position="any")
    consequences: list[dict] = []
    partial_result = {
        "role": "result",
        "content": "[ERROR] apply_patch",
        "payload": {
            "tool_name": "apply_patch",
            "ok": False,
            "applied_hunks": 1,
            "unapplied_patch": "rest-patch",
        },
    }
    recovery_node = build_plan_recovery_consequence(
        plan=cands[0]["value"],
        results=[partial_result],
        frontier_content=py_content,
        plan_call=PlanCallContext(
            plan=cands[0]["value"], candidate=cands[0], following_candidates=cands[1:]
        ),
    )
    assert recovery_node is not None
    consequences.append(recovery_node)
    assert "patch='rest-patch'" in consequences[-1]["content"]
    assert "```python staged toolset=toas" in consequences[-1]["content"]
    assert "block_id=b1" in consequences[-1]["content"]

    # 3b. Existing block_id=b1 in retry_content bumps extracted remainder block_id to b2, and
    #     incompatible pending_tools + top-level YAML remainder falls back cleanly to normalized yaml staged.
    from toas.runtime.plan_recovery_projection import RemainderSegment, resolve_remainder_source

    bumped = resolve_remainder_source(
        py_content,
        segments=[
            RemainderSegment(cands[1]["value"], 0, cands[1]["position"]),
            RemainderSegment(cands[2]["value"], 0, cands[2]["position"]),
        ],
        retry_text="```text inert block_id=b1\nkeep\n```",
    )
    assert bumped is not None and "block_id=b2" in bumped
    assert (
        resolve_remainder_source(
            py_content,
            segments=[RemainderSegment(cands[1]["value"], 0, cands[1]["position"])],
            retry_text=None,
        )
        is not None
    )
    mixed_yaml = (
        "```yaml\npending_tools:\n  - tool_name: echo\n    args: {text: one}\n```\n\n"
        "```yaml\n- tool_name: echo\n  args: {text: two}\n```\n"
    )
    ycands = _select_assistant_plan_candidates(content=mixed_yaml, plan=None, yaml_position="any")
    assert (
        resolve_remainder_source(
            mixed_yaml,
            segments=[
                RemainderSegment(ycands[0]["value"], 0, ycands[0]["position"]),
                RemainderSegment(ycands[1]["value"], 0, ycands[1]["position"]),
            ],
        )
        is None
    )

    # 4. Leading python exec toolset=toas with continue_on_error=True stops after interactive non-shell failure.
    stopped = _handle_plan_frontier(
        FrontierRunEnv(
            step_mod=SimpleNamespace(
                _execute_plan_for_frontier=lambda *_a, **_k: [
                    {
                        "role": "result",
                        "content": "err",
                        "payload": {"tool_name": "read_file", "ok": False},
                    }
                ],
                _plan_contains_shell=lambda _p: False,
                _assistant_results_include_shell_block=lambda _r: False,
            ),
            config=OperatorConfig(),
            working=[{"role": "assistant", "content": "x"}],
        ),
        frontier={
            "role": "assistant",
            "content": "```python exec toolset=toas\ntoas.read_file(path='x', continue_on_error=True)\n```",
        },
        consequences=[],
        intents=FrontierIntents(),
        plan_call=PlanCallContext(
            plan=[{"tool_name": "read_file", "args": {"path": "x"}, "continue_on_error": True}],
            following_candidates=[
                {
                    "kind": "plan",
                    "value": [{"tool_name": "echo", "args": {"text": "skip"}}],
                    "position": 100,
                }
            ],
        ),
    )
    assert stopped is True


def test_mixed_user_and_control_run_failure_preserves_trailing_ops_and_overlays(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ok1.txt").write_text("one\n", encoding="utf-8")
    (tmp_path / "ok2.txt").write_text("two\n", encoding="utf-8")
    assistant = (
        "```yaml\n"
        "- tool_name: echo # prefix-ref\n"
        "  args:\n"
        "    text: ref-ok\n"
        "- tool_name: read_file # first-fail\n"
        "  args:\n"
        "    path: miss1.txt\n"
        "- tool_name: read_file # second-fail\n"
        "  args:\n"
        "    path: miss2.txt\n"
        "```\n"
    )
    user_turn = (
        "<!-- TOAS:POLICY -->\n"
        "/shell add ruby\n"
        "/run p1\n"
        "<!-- /TOAS:POLICY -->\n"
        "/shell remove ruby\n"
        "$ echo trailing-shell\n"
    )
    log = [
        {"role": "user", "content": "propose", "id": "u0"},
        {"role": "assistant", "content": assistant, "id": "a1"},
    ]
    base_transcript = "## TOAS:USER\n\npropose\n\n## TOAS:ASSISTANT\n\n" + assistant + "\n"
    new_nodes, consequences = run_step(
        transcript=base_transcript + f"## TOAS:USER\n\n{user_turn}\n",
        log=log,
    )
    assert new_nodes[0]["metadata"]["execution_requires_evidence"] is True
    retry_node = consequences[-1]
    assert retry_node["role"] == "user"
    assert retry_node["metadata"] == {"transient_projection": "mixed_turn_retry"}
    assert retry_node["provenance"] == {"source": "adopted", "mixed_turn_retry": True}
    assert retry_node["recovery_transition"] == "frontier"
    retry_content = retry_node["content"]
    assert retry_content.startswith(
        "<!-- TOAS:POLICY -->\nRetry failed operation (edit directly, then step):"
    )
    assert "/shell add ruby" not in retry_content
    assert "text: ref-ok" not in retry_content
    assert "path: miss1.txt" in retry_content
    assert (
        "Remaining referenced assistant source (user shell authority):\n\n/run p1.o3\n"
        in retry_content
    )
    assert "<!-- /TOAS:POLICY -->\n/shell remove ruby\n$ echo trailing-shell" in retry_content

    # Edit first failed operation and step; second operation in /run fails and still preserves trailing ops.
    fixed_step1 = retry_content.replace("miss1.txt", "ok1.txt")
    step2_log = [
        *log,
        {
            "role": "user",
            "content": user_turn,
            "id": "u1",
            "metadata": {"execution_requires_evidence": True},
        },
    ]
    _, step2_out = run_step(
        transcript=base_transcript
        + f"## TOAS:USER\n\n{user_turn}\n\n## TOAS:USER\n\n{fixed_step1}\n",
        log=step2_log,
    )
    retry_node_2 = step2_out[-1]
    assert retry_node_2["metadata"] == {"transient_projection": "mixed_turn_retry"}
    assert "path: miss2.txt" in retry_node_2["content"]
    assert "ok1.txt" not in retry_node_2["content"]
    assert (
        "<!-- /TOAS:POLICY -->\n/shell remove ruby\n$ echo trailing-shell"
        in retry_node_2["content"]
    )

    # Control turn preserves control role and trailing ops.
    ctrl_turn = "/config set spill.threshold_lines 90\n/run p1.o2..\n/config show spill.threshold_lines --flat\n"
    _, ctrl_out = run_step(
        transcript=base_transcript + f"## TOAS:CONTROL\n\n{ctrl_turn}\n",
        log=log,
    )
    ctrl_retry = ctrl_out[-1]
    assert ctrl_retry["role"] == "control"
    assert ctrl_retry["metadata"] == {"transient_projection": "mixed_turn_retry"}
    assert "/config set spill.threshold_lines 90" not in ctrl_retry["content"]
    assert "/run p1.o3.." in ctrl_retry["content"]
    assert ctrl_retry["content"].endswith("/config show spill.threshold_lines --flat")

    # Standalone /run keeps its non-transient adopted recovery node.
    _, standalone_out = run_step(
        transcript=base_transcript + "## TOAS:USER\n\n/run p1.o2..\n",
        log=log,
    )
    standalone_retry = standalone_out[-1]
    assert standalone_retry["role"] == "user"
    assert "metadata" not in standalone_retry
    assert standalone_retry["provenance"]["source"] == "adopted"
    assert "mixed_turn_retry" not in standalone_retry["provenance"]
    assert "source_reference" in standalone_retry["provenance"]


def test_mixed_run_unmaterializable_timeout_keeps_trailing_ops_outside_inert_fence(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    assistant = (
        "```json exec\n"
        '[{"tool_name": "find", "args": {"path": "missing_dir"}}, {"tool_name": "echo", "args": {"text": "tail"}}]\n'
        "```\n"
    )
    user_turn = "/shell add ruby\n/run p1\n/shell remove ruby\n$ echo after-inert\n"
    log = [
        {"role": "user", "content": "propose", "id": "u0"},
        {"role": "assistant", "content": assistant, "id": "a1"},
    ]
    _, out = run_step(
        transcript=f"## TOAS:USER\n\npropose\n\n## TOAS:ASSISTANT\n\n{assistant}\n\n## TOAS:USER\n\n{user_turn}\n",
        log=log,
    )
    retry = out[-1]
    assert retry["metadata"] == {"transient_projection": "mixed_turn_retry"}
    content = retry["content"]
    assert "Timeout could not be safely materialized:" in content
    assert "````text toas-output potency=inert" in content
    assert content.rstrip().endswith("````\n\n/shell remove ruby\n$ echo after-inert")


def test_user_staged_yaml_survives_reference_retry_and_earlier_stage(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assistant = "```yaml\n- tool_name: read_file\n  args: {path: missing.txt}\n```"
    stage = "```yaml staged\n- tool_name: echo # keep staged\n  args: {text: final}\n```"
    base = "## TOAS:ASSISTANT\n\n" + assistant + "\n\n## TOAS:USER\n\n"
    for turn in ("/run p1\n\n" + stage, stage + "\n\n/run p1"):
        _, result = run_step(base + turn + "\n", [])
        assert result[-1]["role"] == "user"
        retry = result[-1]["content"]
        assert stage in retry
        assert "missing.txt" in retry
        assert "```yaml\n- tool_name: echo" not in retry


@pytest.mark.parametrize("stage_before_failure", [False, True])
def test_mixed_user_retry_retains_python_staged_operands(
    tmp_path, monkeypatch, stage_before_failure
):
    monkeypatch.chdir(tmp_path)
    block = "```text inert block_id=b1 trailing_newline=false\nexact text\n```"
    stage = (
        "```python staged toolset=toas\ntoas.write_file(path='marker.txt', content=ref('b1'))\n```"
    )
    active = "```yaml\n- tool_name: echo\n  args: {text: preceding}\n```"
    failed = "$ exit 7"
    parts = (
        [block, active, stage, failed] if stage_before_failure else [block, active, failed, stage]
    )
    transcript = "## TOAS:USER\n\n" + "\n\n".join(parts) + "\n"
    _, result = run_step(transcript, [])
    retry = result[-1]["content"]
    assert retry.count(stage) == retry.count(block) == 1
    assert "preceding" not in retry
    repaired = retry.replace(failed, "$ echo fixed")
    _, promoted = run_step(transcript + "\n## TOAS:USER\n\n" + repaired + "\n", [])
    assert promoted[-1]["content"].count(block) == 1
    assert "```python exec toolset=toas" in promoted[-1]["content"]
    assert not (tmp_path / "marker.txt").exists()
    _, executed = run_step("## TOAS:USER\n\n" + promoted[-1]["content"] + "\n", [])
    assert executed[-1]["payload"]["ok"] is True
    assert (tmp_path / "marker.txt").read_bytes() == b"exact text"


def test_run_step_evaluates_frontier_intents_single_pass(monkeypatch):
    from toas.runtime import frontier_intents as fi

    calls = 0
    real_collect = fi._collect_intents_with_tail_operator

    def counted_collect(**kwargs):
        nonlocal calls
        calls += 1
        return real_collect(**kwargs)

    monkeypatch.setattr(fi, "_collect_intents_with_tail_operator", counted_collect)
    transcript = "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: echo\n  args: {text: once}\n```\n"
    _, out = run_step(transcript, [])
    assert len(out) == 1
    assert out[0]["payload"]["ok"] is True
    assert calls == 1


def test_run_step_options_rejects_unknown_kwargs_and_accepts_typed_options():
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        run_step("## TOAS:USER\n\nhi\n", [], bogus_runtime_flag=True)

    with pytest.raises(TypeError, match="unexpected keyword argument"):
        real_step_mod.step("## TOAS:USER\n\nhi\n", [], bogus_step_flag=True)

    _, out = run_step(
        "## TOAS:USER\n\nhi\n",
        [],
        options=StepRuntimeOptions(
            generate=lambda _working: {"role": "assistant", "content": "ok"}
        ),
    )
    assert out == [{"role": "assistant", "content": "ok"}]

    cfg, applied = _branch_config_from_direct_declarations(
        step_mod=real_step_mod,
        working=[
            {"role": "control", "content": "/config unset unknown.key\n/config load a b c"},
            {"role": "user", "content": "next"},
        ],
        baseline_config=OperatorConfig(),
        events=[],
    )
    assert applied is False
    assert cfg == OperatorConfig()


@pytest.mark.parametrize(
    ("assistant_fence", "user_turn", "expected_exit"),
    [
        (
            "```bash exec\nexit 1\n```\n",
            "/shell add exit\n/run\n/shell remove exit\n",
            1,
        ),
        (
            "```python exec\nimport sys\nsys.exit(2)\n```\n",
            "/config set spill.threshold_lines 90\n/run\n",
            2,
        ),
    ],
)
def test_mixed_user_run_nonzero_exit_does_not_restage_run(
    tmp_path, monkeypatch, assistant_fence, user_turn, expected_exit
):
    monkeypatch.chdir(tmp_path)
    log = [
        {"role": "user", "content": "propose", "id": "u0"},
        {"role": "assistant", "content": assistant_fence, "id": "a1"},
    ]
    transcript = (
        f"## TOAS:USER\n\npropose\n\n## TOAS:ASSISTANT\n\n{assistant_fence}\n"
        f"## TOAS:USER\n\n{user_turn}"
    )
    _, consequences = run_step(transcript=transcript, log=log)
    assert all(node.get("role") == "result" for node in consequences)
    assert all(node.get("recovery_transition") != "frontier" for node in consequences)
    assert consequences[-1]["payload"]["ok"] is False
    assert consequences[-1]["payload"]["exit_code"] == expected_exit
    assert not any("/shell remove" in node.get("content", "") for node in consequences)
