from __future__ import annotations

from pathlib import Path

import pytest

from toas.config import OperatorConfig
from toas.runtime import source_reference_operations
from toas.runtime.intent_arbitration_edges import select_user_intent_candidates
from toas.runtime.operator_command_context import OperatorCommandContext
from toas.runtime.operator_commands import execute_operator_command
from toas.runtime.retry_materialization import RetryMaterialization
from toas.runtime.source_reference_operations import (
    SourceSelection,
    handle_source_reference_commands,
    operation_source,
    resolve_source_selections,
    tail_selectors,
)
from toas.shell_intent import strip_inert_regions


def _ctx(working):
    return OperatorCommandContext(
        execute=lambda _working, _plan: [],
        events=[],
        working=working,
        frontier_role="user",
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(Path(".").resolve())],
        config=OperatorConfig(),
        config_sources=None,
        already_executed_indices=None,
    )


class _Step:
    @staticmethod
    def _select_assistant_plan_candidates(*, content, plan, yaml_position):
        assert plan is None
        return [
            {"kind": "plan", "value": [{"tool_name": "echo", "args": {"text": "one"}}]},
            {
                "kind": "plan",
                "value": [
                    {"tool_name": "echo", "args": {"text": "two"}},
                    {"tool_name": "echo", "args": {"text": "three"}},
                ],
            },
        ]

    @staticmethod
    def resolve_effective_env_modifiers(_working):
        return {}

    @staticmethod
    def resolve_effective_shell_allowed(_working, _config, _events):
        return ("echo",)

    @staticmethod
    def resolve_effective_shell_stream_stdout(_config, _env):
        return False

    @staticmethod
    def _execute_plan(plan, **_kwargs):
        return [{"role": "result", "content": "ran", "payload": {"ok": True}, "plan": plan}]


def test_stage_is_quiet_reference_with_source_provenance():
    out = handle_source_reference_commands(
        "stage",
        ["p-1.o-1.."],
        step_mod=_Step,
        context=_ctx(
            [
                {"role": "assistant", "id": "a1", "content": "source"},
                {"role": "user", "content": "/stage"},
            ]
        ),
    )

    assert out == [
        {
            "role": "user",
            "content": "/run p2.o2..",
            "provenance": {
                "source": "assistant_reference",
                "mode": "quiet_stage",
                "reference": {
                    "message_index": 0,
                    "message_id": "a1",
                    "candidate_count": 2,
                    "operation": "stage",
                    "selectors": ["p2.o2.."],
                },
            },
        }
    ]


@pytest.mark.parametrize(
    ("selector", "expected"),
    [
        ("bravo", ["one", "two", "three"]),
        ("bravo.p1", ["one"]),
        ("bravo.p1..", ["one", "two", "three"]),
        ("bravo.p2.o1", ["two"]),
        ("bravo.p2.o1..", ["two", "three"]),
        ("bravo.o1", ["one"]),
        ("bravo.o1..", ["one", "two", "three"]),
        ("bravo.p-1.o-1", ["three"]),
    ],
)
def test_named_selection_and_stage_preserve_exact_reference(selector, expected):
    context = _ctx(
        [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "original", "id": "original"},
            {"role": "user", "content": "### RESULT [bravo.p1.o1 OK echo]\n\n[OK] echo: one"},
            {"role": "assistant", "content": "newer", "id": "newer"},
            {"role": "control", "content": "/stage " + selector},
        ]
    )
    staged = handle_source_reference_commands("stage", [selector], step_mod=_Step, context=context)
    assert staged[0]["content"] == f"/run {selector}"
    assert staged[0]["provenance"]["reference"]["message_id"] == "original"
    result = handle_source_reference_commands("run", [selector], step_mod=_Step, context=context)
    assert [call["args"]["text"] for call in result[0]["plan"]] == expected
    assert result[0]["source_reference"]["message_id"] == "original"


@pytest.mark.parametrize(
    ("selector", "error"),
    [
        ("a1.p1", "unknown turn handle: a1"),
        ("alpha", "turn alpha has no callable plans"),
        ("bravo", "turn bravo has no callable plans"),
        ("custom", "ambiguous turn handle: custom"),
        ("custom.p0", "usage"),
        ("custom.", "usage"),
    ],
)
def test_named_errors_do_not_fall_through_to_latest_plan(selector, error):
    context = _ctx(
        [
            {"role": "user", "content": "request"},
            {"role": "assistant", "content": "prose"},
            {"role": "assistant", "turn_id": "custom", "content": "first"},
            {"role": "assistant", "turn_id": "custom", "content": "second"},
            {"role": "user", "content": "/run " + selector},
        ]
    )
    with pytest.raises(ValueError, match=error):
        handle_source_reference_commands("run", [selector], step_mod=None, context=context)


def test_stage_without_selector_projects_the_whole_local_sequence():
    out = handle_source_reference_commands(
        "stage",
        [],
        step_mod=_Step,
        context=_ctx(
            [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/stage"}]
        ),
    )
    assert out[0]["content"] == "/run p1.."


def test_stage_plan_tail_resolves_to_absolute_forward_selector():
    out = handle_source_reference_commands(
        "stage",
        ["p-2.."],
        step_mod=_Step,
        context=_ctx(
            [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/stage"}]
        ),
    )
    assert out[0]["content"] == "/run p1.."


def test_source_root_survives_intervening_user_and_result_turns():
    out = handle_source_reference_commands(
        "stage",
        ["p1"],
        step_mod=_Step,
        context=_ctx(
            [
                {"role": "assistant", "id": "a1", "content": "source"},
                {"role": "user", "content": "intervening"},
                {"role": "result", "content": "audit"},
                {"role": "user", "content": "/stage p1"},
            ]
        ),
    )
    assert out[0]["content"] == "/run p1"
    assert out[0]["provenance"]["reference"]["message_id"] == "a1"


def test_state_reference_keeps_batch_continuation():
    import toas.step as step_mod

    state = {
        "role": "state",
        "metadata": {"marker": "## TOAS:STATE/1"},
        "content": "state: {}\ncontinue_on_error: true\npending_tools:\n- tool_name: echo\n  args: {text: hi}",
    }
    selections, _ = resolve_source_selections(
        step_mod=step_mod,
        context=_ctx([state, {"role": "user", "content": "/run"}]),
        args=[],
        command="run",
    )
    assert selections[0].continue_on_error


def test_run_executes_selected_source_in_assistant_lane():
    out = handle_source_reference_commands(
        "run",
        ["p2.o1"],
        step_mod=_Step,
        context=_ctx(
            [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/run p2.o1"}]
        ),
    )
    assert out[0]["plan"] == [{"tool_name": "echo", "args": {"text": "two"}}]
    assert out[0]["source_reference"]["selectors"] == ["p2.o1"]


@pytest.mark.parametrize("command", ["run", "stage"])
@pytest.mark.parametrize(
    "selector, run_selectors, staged_reference",
    [
        ("o1", ["p1.o1"], "/run p1.o1"),
        ("o-1", ["p1.o1"], "/run p1.o1"),
        ("o1..", ["p1.o1..", "p2"], "/run p1.."),
    ],
)
def test_operation_relative_selector_implies_first_plan(
    command, selector, run_selectors, staged_reference
):
    out = handle_source_reference_commands(
        command,
        [selector],
        step_mod=_Step,
        context=_ctx(
            [
                {"role": "assistant", "content": "source"},
                {"role": "user", "content": f"/{command} {selector}"},
            ]
        ),
    )
    if command == "stage":
        assert out[0]["content"] == staged_reference
    else:
        assert out[0]["source_reference"]["selectors"] == run_selectors


def test_failed_run_projects_direct_retry_and_user_reference_tail():
    class FailingStep(_Step):
        @staticmethod
        def _execute_plan(plan, **_kwargs):
            return [
                {"role": "result", "content": "ok", "payload": {"ok": True}},
                {
                    "role": "result",
                    "content": "failed",
                    "payload": {"tool_name": "echo", "ok": False, "error": "boom"},
                },
            ]

    out = handle_source_reference_commands(
        "run",
        [],
        step_mod=FailingStep,
        context=_ctx(
            [
                {
                    "role": "assistant",
                    "id": "a1",
                    "content": (
                        "```yaml\n- tool_name: echo\n  args:\n    text: one\n```\n"
                        "```yaml\n- tool_name: echo\n  args:\n    text: two\n- tool_name: echo\n  args:\n    text: three\n```"
                    ),
                },
                {"role": "user", "content": "/run"},
            ]
        ),
    )
    recovery = out[-1]
    assert recovery["role"] == "user"
    assert "timeout_s:" not in recovery["content"]
    assert (
        "Remaining referenced assistant source (user shell authority):\n\n/run p2.o2.."
        in recovery["content"]
    )
    assert recovery["provenance"]["source"] == "adopted"
    assert recovery["provenance"]["source_reference"]["selectors"] == ["p1..", "p2.."]
    assert recovery["recovery_transition"] == "frontier"


def test_failed_final_operation_of_one_plan_references_the_next_plan():
    class FirstFailureStep(_Step):
        @staticmethod
        def _execute_plan(plan, **_kwargs):
            return [{"role": "result", "content": "failed", "payload": {"ok": False}}]

    out = handle_source_reference_commands(
        "run",
        [],
        step_mod=FirstFailureStep,
        context=_ctx(
            [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/run"}]
        ),
    )
    assert "/run p2.." in out[-1]["content"]


def test_failed_referenced_python_fence_preserves_fence_form_and_materializes_timeout():
    class FailingFenceStep:
        @staticmethod
        def _select_assistant_plan_candidates(**kwargs):
            return select_user_intent_candidates(
                content=kwargs["content"],
                plan=None,
                operator_command=None,
                shell_command=None,
                shell_argv=None,
                yaml_position="any",
                include_plan_candidates=True,
                include_shell_candidates=False,
            )

        resolve_effective_env_modifiers = staticmethod(_Step.resolve_effective_env_modifiers)
        resolve_effective_shell_allowed = staticmethod(_Step.resolve_effective_shell_allowed)
        resolve_effective_shell_stream_stdout = staticmethod(
            _Step.resolve_effective_shell_stream_stdout
        )

        @staticmethod
        def _execute_plan(_plan, **_kwargs):
            return [{"role": "result", "content": "failed", "payload": {"ok": False}}]

    content = '```python exec runtime="uv run python"\nprint("hello")\n```'
    out = handle_source_reference_commands(
        "run",
        [],
        step_mod=FailingFenceStep,
        context=_ctx(
            [{"role": "assistant", "content": content}, {"role": "user", "content": "/run"}]
        ),
    )

    recovery = out[-1]["content"]
    assert '```python exec runtime="uv run python" timeout_s=5' in recovery
    assert 'print("hello")' in recovery
    assert "```yaml" not in recovery


def test_failed_referenced_bash_fence_preserves_fence_form_and_materializes_timeout():
    class FailingFenceStep:
        @staticmethod
        def _select_assistant_plan_candidates(**kwargs):
            return select_user_intent_candidates(
                content=kwargs["content"],
                plan=None,
                operator_command=None,
                shell_command=None,
                shell_argv=None,
                yaml_position="any",
                include_plan_candidates=True,
                include_shell_candidates=False,
            )

        resolve_effective_env_modifiers = staticmethod(_Step.resolve_effective_env_modifiers)
        resolve_effective_shell_allowed = staticmethod(_Step.resolve_effective_shell_allowed)
        resolve_effective_shell_stream_stdout = staticmethod(
            _Step.resolve_effective_shell_stream_stdout
        )
        _execute_plan_user_context = staticmethod(
            lambda _plan, **_kwargs: [
                {"role": "result", "content": "failed", "payload": {"ok": False}}
            ]
        )

    content = "```bash exec\nset -e\nprintf 'hello\\n'\n```"
    out = handle_source_reference_commands(
        "run",
        [],
        step_mod=FailingFenceStep,
        context=_ctx(
            [{"role": "assistant", "content": content}, {"role": "user", "content": "/run"}]
        ),
    )

    recovery = out[-1]["content"]
    assert "```bash exec timeout_s=5" in recovery
    assert "set -e\nprintf 'hello\\n'" in recovery
    assert "```yaml" not in recovery


def test_failed_referenced_body_marker_fence_patches_marker_and_keeps_plain_header():
    class FailingFenceStep:
        @staticmethod
        def _select_assistant_plan_candidates(**kwargs):
            return select_user_intent_candidates(
                content=kwargs["content"],
                plan=None,
                operator_command=None,
                shell_command=None,
                shell_argv=None,
                yaml_position="any",
                include_plan_candidates=True,
                include_shell_candidates=False,
            )

        resolve_effective_env_modifiers = staticmethod(_Step.resolve_effective_env_modifiers)
        resolve_effective_shell_allowed = staticmethod(_Step.resolve_effective_shell_allowed)
        resolve_effective_shell_stream_stdout = staticmethod(
            _Step.resolve_effective_shell_stream_stdout
        )
        _execute_plan = staticmethod(
            lambda _plan, **_kwargs: [
                {"role": "result", "content": "failed", "payload": {"ok": False}}
            ]
        )

    content = '```python\n# toas: exec runtime="uv run python"\nprint("hello")\n```'
    out = handle_source_reference_commands(
        "run",
        [],
        step_mod=FailingFenceStep,
        context=_ctx(
            [{"role": "assistant", "content": content}, {"role": "user", "content": "/run"}]
        ),
    )

    recovery = out[-1]["content"]
    assert (
        '```python\n# toas: exec runtime="uv run python" timeout_s=5\nprint("hello")\n```'
        in recovery
    )
    assert "```yaml" not in recovery


def test_failed_referenced_fence_surfaces_explicit_materialization_refusal(monkeypatch):
    class FailingFenceStep:
        _select_assistant_plan_candidates = staticmethod(
            lambda **kwargs: select_user_intent_candidates(
                content=kwargs["content"],
                plan=None,
                operator_command=None,
                shell_command=None,
                shell_argv=None,
                yaml_position="any",
                include_plan_candidates=True,
                include_shell_candidates=False,
            )
        )
        resolve_effective_env_modifiers = staticmethod(_Step.resolve_effective_env_modifiers)
        resolve_effective_shell_allowed = staticmethod(_Step.resolve_effective_shell_allowed)
        resolve_effective_shell_stream_stdout = staticmethod(
            _Step.resolve_effective_shell_stream_stdout
        )
        _execute_plan = staticmethod(
            lambda _plan, **_kwargs: [
                {"role": "result", "content": "failed", "payload": {"ok": False}}
            ]
        )

    monkeypatch.setattr(
        source_reference_operations,
        "materialize_executable_fence_timeout",
        lambda **_kwargs: RetryMaterialization(None, "unsupported fence contract"),
    )
    out = handle_source_reference_commands(
        "run",
        [],
        step_mod=FailingFenceStep,
        context=_ctx(
            [
                {"role": "assistant", "content": "```python exec\nprint(1)\n```"},
                {"role": "user", "content": "/run"},
            ]
        ),
    )

    assert (
        "Timeout could not be safely materialized: unsupported fence contract."
        in out[-1]["content"]
    )


def test_tail_selectors_are_empty_for_unmatched_failure_position():
    assert tail_selectors(selections=[], failed_index=0) == []
    selection = SourceSelection(
        plan=[{"tool_name": "echo", "args": {}}],
        selector="p1",
        source_plan_start=1,
        source_operation_start=1,
        source_operation_end=1,
        source_content="",
        candidate={},
    )
    assert tail_selectors(selections=[selection], failed_index=0) == []


@pytest.mark.parametrize(
    ("source", "projected", "refused"),
    [
        (
            "- tool_name: python_script\n  args: # authored\n"
            "    script: |\n      # timeout_s: 99\n      print(1)\n"
            "    runtime: [toas-missing-python]",
            "- tool_name: python_script\n  args: # authored\n"
            "    timeout_s: 5\n    script: |\n      # timeout_s: 99\n      print(1)\n"
            "    runtime: [toas-missing-python]",
            False,
        ),
        (
            '- tool_name: python_script\n  args: {script: "print(1)", runtime: [toas-missing-python]}',
            '- tool_name: python_script\n  args: {timeout_s: 5, script: "print(1)", runtime: [toas-missing-python]}',
            False,
        ),
        (
            '- tool_name: python_script\n  args: {runtime: [toas-missing-python], script: "print(1)", "timeout_s": 2}',
            None,
            False,
        ),
        (
            "- tool_name: python_script\n  args: {}",
            "- tool_name: python_script\n  args: {timeout_s: 5}",
            False,
        ),
        (
            "- tool_name: python_script",
            "- args:\n    timeout_s: 5\n  tool_name: python_script",
            False,
        ),
        ("{tool_name: python_script}", "{args: {timeout_s: 5}, tool_name: python_script}", False),
        ("- tool_name: python_script\n  args: null", None, True),
        ("- tool_name: python_script\n  args: {}\n  args: {}", None, True),
        ("- tool_name: python_script\n  args: {timeout_s: 2, timeout_s: 3}", None, True),
        ("- extra: &shared {}\n  tool_name: python_script\n  args: *shared", None, True),
        (
            '- tool_name: python_script\n  arguments: {script: "print(1)", runtime: [toas-missing-python]}',
            '- tool_name: python_script\n  arguments: {timeout_s: 5, script: "print(1)", runtime: [toas-missing-python]}',
            False,
        ),
        (
            '- args: {<<: {script: "print(1)", timeout_s: 2}, runtime: [toas-missing-python]}\n  tool_name: python_script',
            None,
            False,
        ),
        (
            '- tool_name: python_script\n  <<: {args: {script: "print(1)", runtime: [toas-missing-python]}}',
            None,
            True,
        ),
    ],
)
def test_referenced_yaml_retry_preserves_the_authored_operation(source, projected, refused):
    out = execute_operator_command(
        "run",
        ["p1"],
        execute=lambda _working, _plan: [],
        events=[],
        working=[
            {"role": "assistant", "content": f"```yaml\n{source}\n```"},
            {"role": "user", "content": "/run p1"},
        ],
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(Path(".").resolve())],
        config=OperatorConfig(),
    )
    recovery = out[-1]["content"]
    assert f"```yaml\n{projected or source}\n```" in recovery
    assert ("Timeout could not be safely materialized" in recovery) is refused


@pytest.mark.parametrize(
    "source",
    [
        "- tool_name: echo\n  args: &shared {text: hi}\n- tool_name: python_script\n  args: *shared",
        "[{tool_name: echo, args: {text: hi}}, {tool_name: python_script}]",
    ],
)
def test_referenced_yaml_retry_reports_source_without_an_isolated_operation(source):
    out = execute_operator_command(
        "run",
        ["p1.o2.."],
        execute=lambda _working, _plan: [],
        events=[],
        working=[
            {
                "role": "assistant",
                "content": f"```yaml\n{source}\n```\n```yaml\n- tool_name: echo\n  args: {{text: tail}}\n```",
            },
            {"role": "user", "content": "/run p1.o2.."},
        ],
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(Path(".").resolve())],
        config=OperatorConfig(),
    )
    preview = out[-1]["content"]
    assert "Timeout could not be safely materialized" in preview
    assert "/run p2.." in preview
    assert "/run" not in strip_inert_regions(preview)
    assert "```yaml" not in strip_inert_regions(preview)


@pytest.mark.parametrize("compound", [False, True])
def test_referenced_json_retry_retains_authored_fence_in_inert_preview(compound):
    failed = '{"tool_name":"python_script","args":{"script":"print(1)","runtime":["missing-toas-python"]}}'
    echo = '{"tool_name":"echo","args":{"text":"should stay pending"}}'
    body = f"[\n  {echo},\n  {failed},\n  {echo}\n]" if compound else failed
    source = f"  ```json exec\n{body}\n  ```  "
    later_plan = "\n```yaml\n- tool_name: echo\n  args: {text: later plan}\n```"
    selector = "p1.o2.." if compound else "p1.."
    out = execute_operator_command(
        "run",
        [selector],
        execute=lambda _working, _plan: [],
        events=[],
        working=[
            {"role": "assistant", "content": source + later_plan},
            {"role": "user", "content": f"/run {selector}"},
        ],
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(Path(".").resolve())],
        config=OperatorConfig(),
    )

    assert len(out) == 2
    assert out[0]["payload"]["tool_name"] == "python_script"
    assert out[0]["payload"]["ok"] is False
    preview = out[-1]["content"]
    assert (
        "Timeout could not be safely materialized: source fence has no header timeout contract."
        in preview
    )
    assert source in preview
    assert "```yaml" not in preview
    assert ("/run p1.o3.." if compound else "/run p2..") in preview
    active = strip_inert_regions(preview)
    assert "```json" not in active
    assert "/run" not in active


def test_source_spans_follow_candidate_identity_for_duplicate_plans_and_cross_plan_tail():
    import toas.step as step_mod

    content = (
        "```yaml\n- tool_name: echo # first\n  args:\n    text: same\n```\n"
        "```yaml\n- tool_name: echo # second\n  args:\n    text: same\n"
        "- tool_name: shell # second tail\n  args:\n    argv: [echo, tail]\n```"
    )
    selections, _ = resolve_source_selections(
        step_mod=step_mod,
        context=_ctx(
            [{"role": "assistant", "content": content}, {"role": "user", "content": "/run"}]
        ),
        args=["p1.o1.."],
        command="run",
    )
    assert "# first" in operation_source(selections[0], 0)[0]
    assert "# second" in operation_source(selections[1], 0)[0]
    assert "# second tail" in operation_source(selections[1], 1)[0]


def test_completed_shell_failure_does_not_create_reference_recovery():
    class ShellFailureStep(_Step):
        @staticmethod
        def _select_assistant_plan_candidates(**_kwargs):
            return [
                {"kind": "plan", "value": [{"tool_name": "shell", "args": {"argv": ["false"]}}]}
            ]

        @staticmethod
        def _execute_plan_user_context(plan, *, origin_role, **_kwargs):
            assert origin_role == "user"
            return [
                {
                    "role": "result",
                    "content": "exit=1",
                    "payload": {"tool_name": "shell", "ok": False, "exit_code": 1},
                }
            ]

    out = handle_source_reference_commands(
        "run",
        ["p1"],
        step_mod=ShellFailureStep,
        context=_ctx(
            [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/run p1"}]
        ),
    )
    assert len(out) == 1


def test_run_without_selector_executes_all_local_operations():
    out = handle_source_reference_commands(
        "run",
        [],
        step_mod=_Step,
        context=_ctx(
            [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/run"}]
        ),
    )
    assert [call["args"]["text"] for call in out[0]["plan"]] == ["one", "two", "three"]


def test_operation_tail_crosses_later_plans_in_source_order():
    out = handle_source_reference_commands(
        "run",
        ["p1.o1.."],
        step_mod=_Step,
        context=_ctx(
            [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/run"}]
        ),
    )
    assert [call["args"]["text"] for call in out[0]["plan"]] == ["one", "two", "three"]


def test_stage_operation_tail_keeps_the_compact_resolved_reference():
    class MultiStep(_Step):
        @staticmethod
        def _select_assistant_plan_candidates(**_kwargs):
            return [
                {
                    "kind": "plan",
                    "value": [
                        {"tool_name": "echo", "args": {"text": "one"}},
                        {"tool_name": "echo", "args": {"text": "two"}},
                    ],
                },
                {"kind": "plan", "value": [{"tool_name": "echo", "args": {"text": "three"}}]},
            ]

    out = handle_source_reference_commands(
        "stage",
        ["p1.o2.."],
        step_mod=MultiStep,
        context=_ctx(
            [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/stage"}]
        ),
    )
    assert out[0]["content"] == "/run p1.o2.."


@pytest.mark.parametrize("args", [["p0"], ["p1.o0"], ["p1.o1..o2"], ["a1.p0"]])
def test_invalid_selectors_are_rejected(args):
    with pytest.raises(ValueError, match="(usage|index out of range)"):
        handle_source_reference_commands(
            "stage",
            args,
            step_mod=_Step,
            context=_ctx(
                [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/stage"}]
            ),
        )


def test_selector_argument_and_negative_index_errors():
    context = _ctx(
        [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/stage"}]
    )
    with pytest.raises(ValueError, match="usage"):
        handle_source_reference_commands("stage", ["p1", "p2"], step_mod=_Step, context=context)
    with pytest.raises(ValueError, match="plan index out of range"):
        handle_source_reference_commands("stage", ["p-3"], step_mod=_Step, context=context)


def test_source_reference_errors_and_dispatch_guard():
    with pytest.raises(ValueError, match="no prior assistant"):
        handle_source_reference_commands(
            "stage", [], step_mod=_Step, context=_ctx([{"role": "user", "content": "/stage"}])
        )
    with pytest.raises(ValueError, match="no addressable"):
        handle_source_reference_commands(
            "stage",
            [],
            step_mod=type(
                "NoCandidates", (), {"_select_assistant_plan_candidates": lambda **_kwargs: []}
            ),
            context=_ctx(
                [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/stage"}]
            ),
        )
    assert handle_source_reference_commands("other", [], step_mod=_Step, context=_ctx([])) is None


def test_operator_dispatch_reaches_source_reference_handler():
    working = [
        {
            "role": "assistant",
            "id": "a1",
            "content": "```yaml\n- tool_name: echo\n  args:\n    text: hello\n```",
        },
        {"role": "user", "content": "/stage p1"},
    ]
    out = execute_operator_command(
        "stage",
        ["p1"],
        execute=lambda _working, _plan: [],
        events=[],
        working=working,
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(Path(".").resolve())],
        config=OperatorConfig(),
    )
    assert out[0]["content"] == "/run p1"
    assert out[0]["provenance"]["source"] == "assistant_reference"


def test_real_dispatch_keeps_inert_blocks_out_of_coordinates_and_recovers_tail():
    working = [
        {
            "role": "assistant",
            "id": "a1",
            "content": (
                "[[inert]]\n"
                "```yaml\n- tool_name: echo\n  args:\n    text: inert\n```\n"
                "[[/inert]]\n"
                "```yaml\n- tool_name: unknown_reference_tool\n  args: {}\n- tool_name: echo\n  args:\n    text: tail\n```"
            ),
        },
        {"role": "user", "content": "/run p1"},
    ]
    out = execute_operator_command(
        "run",
        ["p1"],
        execute=lambda _working, _plan: [],
        events=[],
        working=working,
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(Path(".").resolve())],
        config=OperatorConfig(),
    )
    assert out[-1]["role"] == "user"
    assert "timeout_s:" not in out[-1]["content"]
    assert out[-1]["content"].endswith(
        "Remaining referenced assistant source (user shell authority):\n\n/run p1.o2"
    )


def test_empty_candidate_plan_is_not_selectable():
    class EmptyStep(_Step):
        @staticmethod
        def _select_assistant_plan_candidates(**_kwargs):
            return [{"kind": "plan", "value": []}]

    with pytest.raises(ValueError, match="no executable operations"):
        handle_source_reference_commands(
            "stage",
            [],
            step_mod=EmptyStep,
            context=_ctx(
                [{"role": "assistant", "content": "source"}, {"role": "user", "content": "/stage"}]
            ),
        )


def test_control_run_dispatches_shell_in_user_authority_and_user_lane():
    class ControlShellStep(_Step):
        @staticmethod
        def _select_assistant_plan_candidates(**_kwargs):
            return [
                {"kind": "plan", "value": [{"tool_name": "shell", "args": {"argv": ["uname"]}}]}
            ]

        @staticmethod
        def _execute_plan_user_context(plan, *, origin_role, **_kwargs):
            assert origin_role == "user"
            return [
                {
                    "role": "result",
                    "content": "Linux",
                    "origin_role": "user",
                    "origin_kind": "user_shell",
                    "projection_lane": "user",
                    "payload": {"tool_name": "exec", "ok": True, "exit_code": 0},
                }
            ]

    base_ctx = _ctx(
        [{"role": "assistant", "content": "source"}, {"role": "control", "content": "/run p1"}]
    )
    control_ctx = OperatorCommandContext(
        execute=base_ctx.execute,
        events=base_ctx.events,
        working=base_ctx.working,
        frontier_role="control",
        transcript=base_ctx.transcript,
        command_cwd=base_ctx.command_cwd,
        previous_command_cwd=base_ctx.previous_command_cwd,
        workspace_mode=base_ctx.workspace_mode,
        workspace_roots=base_ctx.workspace_roots,
        config=base_ctx.config,
        config_sources=base_ctx.config_sources,
        already_executed_indices=base_ctx.already_executed_indices,
    )
    out = handle_source_reference_commands(
        "run", ["p1"], step_mod=ControlShellStep, context=control_ctx
    )
    assert len(out) == 1
    assert out[0]["origin_role"] == "user"
    assert out[0]["projection_lane"] == "user"


def test_run_on_unexecuted_malformed_xml_fence_points_to_extract():
    import toas.step as step_mod

    malformed = (
        "<tool_call>\n<function=bash exec>\necho hi\n</parameter>\n</function>\n</tool_call>"
    )
    with pytest.raises(
        ValueError, match=r"run `/extract` to normalize malformed XML <tool_call> fence-verb blocks"
    ):
        handle_source_reference_commands(
            "run",
            [],
            step_mod=step_mod,
            context=_ctx(
                [{"role": "assistant", "content": malformed}, {"role": "user", "content": "/run"}]
            ),
        )


def test_run_bounded_preserves_assistant_bounds_and_rejects_invalid_flag_usage():
    seen: list[dict] = []

    class BoundedStep(_Step):
        @staticmethod
        def _select_assistant_plan_candidates(**_kwargs):
            return [
                {
                    "kind": "plan",
                    "value": [{"tool_name": "shell_script", "args": {"script": "chezmoi status"}}],
                }
            ]

        @staticmethod
        def _execute_plan(plan, **kwargs):
            seen.append({"plan": plan, **kwargs})
            return [
                {
                    "role": "result",
                    "content": "[OK] shell_script: exit=0",
                    "payload": {"tool_name": "shell_script", "ok": True, "exit_code": 0},
                }
            ]

    out = handle_source_reference_commands(
        "run",
        ["--bounded"],
        step_mod=BoundedStep,
        context=_ctx(
            [
                {"role": "assistant", "content": "source"},
                {"role": "user", "content": "/run --bounded"},
            ]
        ),
    )
    assert len(out) == 1
    assert seen[0]["origin_role"] == "assistant"
    assert seen[0]["executable_grant_policy"].default is True

    out_sel = handle_source_reference_commands(
        "run",
        ["p1", "--bounded"],
        step_mod=BoundedStep,
        context=_ctx(
            [
                {"role": "assistant", "content": "source"},
                {"role": "user", "content": "/run p1 --bounded"},
            ]
        ),
    )
    assert len(out_sel) == 1

    with pytest.raises(ValueError, match="usage: /run"):
        handle_source_reference_commands(
            "stage",
            ["--bounded"],
            step_mod=BoundedStep,
            context=_ctx(
                [
                    {"role": "assistant", "content": "source"},
                    {"role": "user", "content": "/stage --bounded"},
                ]
            ),
        )
    with pytest.raises(ValueError, match="usage: /run"):
        handle_source_reference_commands(
            "run",
            ["--bounded", "--bounded"],
            step_mod=BoundedStep,
            context=_ctx(
                [
                    {"role": "assistant", "content": "source"},
                    {"role": "user", "content": "/run --bounded --bounded"},
                ]
            ),
        )


@pytest.mark.parametrize(
    ("body", "expect_timeout", "expected_snippet"),
    [
        ('toas.python_script(script="import sys; sys.exit(1)")', True, "timeout_s=5"),
        ('toas.python_script(script="α = 1; raise SystemExit(1)")', True, "timeout_s=5"),
        ('toas.python_script(script="raise SystemExit(1)", timeout_s=10)', True, "timeout_s=10"),
        ("toas.python_script(script=ref('b1'))", True, "script=ref('b1'), timeout_s=5"),
        ("toas.find()", True, "toas.find(timeout_s=5)"),
        ('toas.read_file(path="missing.py")', False, 'toas.read_file(path="missing.py")'),
    ],
)
def test_run_python_toolset_preserves_fence_injects_timeout_and_carries_ref_blocks(
    tmp_path, monkeypatch, body, expect_timeout, expected_snippet
):
    from toas.runtime.step_runtime import run_step

    monkeypatch.chdir(tmp_path)
    assistant = (
        "```python inert block_id=b1\n"
        "raise SystemExit(1)\n"
        "```\n\n"
        "```python exec toolset=toas\n"
        f"{body}\n"
        'toas.echo(text="after-python-toolset")\n'
        "```\n"
    )

    class _RunFailStep:
        resolve_effective_env_modifiers = staticmethod(_Step.resolve_effective_env_modifiers)
        resolve_effective_shell_allowed = staticmethod(_Step.resolve_effective_shell_allowed)
        resolve_effective_shell_stream_stdout = staticmethod(
            _Step.resolve_effective_shell_stream_stdout
        )
        _execute_plan = staticmethod(
            lambda calls, **_kw: [
                {
                    "role": "result",
                    "content": "failed",
                    "payload": {"tool_name": calls[0]["tool_name"], "ok": False},
                }
            ]
        )

    out = handle_source_reference_commands(
        "run",
        [],
        step_mod=_RunFailStep,
        context=_ctx(
            [{"role": "assistant", "content": assistant}, {"role": "user", "content": "/run"}]
        ),
    )
    recovery = out[-1]["content"]
    assert "```python exec toolset=toas" in recovery
    assert expected_snippet in recovery
    assert "```yaml" not in recovery
    assert "Timeout could not be safely materialized" not in recovery
    assert (
        "Remaining referenced assistant source (user shell authority):\n\n/run p1.o2.." in recovery
    )
    if "ref('b1')" in body:
        assert "```python inert block_id=b1\nraise SystemExit(1)\n```" in recovery
        # Retry turn is directly steppable without ref target errors.
        fixed_retry = recovery.split("Remaining referenced assistant source")[0].replace(
            "raise SystemExit(1)", "print('fixed')"
        )
        _, retry_out = run_step(
            transcript=f"## TOAS:ASSISTANT\n\n{assistant}\n\n## TOAS:USER\n\n{fixed_retry}\n",
            log=[{"role": "assistant", "content": assistant, "id": "a1"}],
        )
        assert "fixed" in "\n".join(node["content"] for node in retry_out)
    if not expect_timeout:
        assert "timeout_s" not in recovery


def test_run_write_and_replace_fences_preserve_authored_fence_without_timeout_refusal(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "existing.txt").write_text("keep\n", encoding="utf-8")
    (tmp_path / "target.py").write_text("a = 1\n", encoding="utf-8")
    for assistant in (
        "```text write path=existing.txt\nnew text\n```\n",
        "```python search\nmissing = 1\n```\n\n```python replace path=target.py\na = 2\n```\n",
        "```python inert block_id=s1\nmissing = 1\n```\n\n```python replace path=target.py search=s1\na = 2\n```\n",
    ):
        out = execute_operator_command(
            "run",
            ["p1"],
            execute=lambda _w, _p: [],
            events=[],
            working=[
                {"role": "assistant", "content": assistant},
                {"role": "user", "content": "/run p1"},
            ],
            transcript="",
            command_cwd=".",
            previous_command_cwd=None,
            workspace_mode="strict",
            workspace_roots=[str(tmp_path)],
            config=OperatorConfig(),
        )
        recovery = out[-1]["content"]
        assert "Timeout could not be safely materialized" not in recovery
        assert "potency=inert" not in recovery
        assert assistant.strip() in recovery
        assert "```yaml" not in recovery


def test_run_yaml_exec_and_json_toolset_recognition(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    yaml_exec_no_timeout = (
        "```yaml exec toolset=toas\n- tool_name: read_file\n  args: {path: absent.txt}\n```"
    )
    out_no_timeout = execute_operator_command(
        "run",
        ["p1"],
        execute=lambda _w, _p: [],
        events=[],
        working=[
            {"role": "assistant", "content": yaml_exec_no_timeout},
            {"role": "user", "content": "/run p1"},
        ],
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(tmp_path)],
        config=OperatorConfig(),
    )
    assert "Timeout could not be safely materialized" not in out_no_timeout[-1]["content"]
    assert yaml_exec_no_timeout in out_no_timeout[-1]["content"]

    json_toolset_timeout = '```json exec toolset=toas\n{"tool_name": "python_script", "args": {"script": "print(1)", "runtime": ["missing-python"]}}\n```'
    out_timeout = execute_operator_command(
        "run",
        ["p1"],
        execute=lambda _w, _p: [],
        events=[],
        working=[
            {"role": "assistant", "content": json_toolset_timeout},
            {"role": "user", "content": "/run p1"},
        ],
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(tmp_path)],
        config=OperatorConfig(),
    )
    assert (
        "Timeout could not be safely materialized: source fence has no header timeout contract."
        in out_timeout[-1]["content"]
    )
    assert json_toolset_timeout in out_timeout[-1]["content"]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "```yaml\n- tool_name: read_file\n  args: &shared {path: missing.txt}\n- tool_name: read_file\n  args: *shared\n```",
            "path: missing.txt",
        ),
        (
            "```bash write path=probe.sh exec cwd=..\nprintf blocked\n```",
            "the authored operation cannot be isolated",
        ),
    ],
)
def test_run_never_replays_the_enclosing_source_when_isolation_fails(
    tmp_path, monkeypatch, source, expected
):
    monkeypatch.chdir(tmp_path)
    out = execute_operator_command(
        "run",
        ["p1.o2", "--bounded"],
        execute=lambda _w, _p: [],
        events=[],
        working=[
            {"role": "assistant", "content": source},
            {"role": "user", "content": "/run p1.o2 --bounded"},
        ],
        transcript="",
        command_cwd=".",
        previous_command_cwd=None,
        workspace_mode="strict",
        workspace_roots=[str(tmp_path)],
        config=OperatorConfig(),
    )
    recovery = out[-1]["content"]
    assert expected in recovery
    assert source not in recovery
    assert not Path("probe.sh").exists()
    if "write" in source:
        assert "potency=inert" in recovery
    else:
        assert recovery.count("read_file") == 1
