"""Public-seam tests for declarative <lang> exec toolset=... fences and YAML-free code-fences."""

from __future__ import annotations

import pytest

from toas.prompts import load_prompt_ref
from toas.runtime import fence_activation
from toas.runtime.action_plan import ActionPlan
from toas.runtime.executable_fence_lanes import (
    diagnose_executable_fence,
    extract_all_fence_plans,
    extract_fence_plans,
    parse_fence_plan,
    parse_script_exec_fence,
)
from toas.runtime.fence_activation import classify_fence_activation
from toas.runtime.frontier_resolution import extract_staged_plan, render_plan_recovery
from toas.runtime.intent_arbitration_edges import select_user_intent_candidates
from toas.runtime.markdown_fence import scan_markdown_fences
from toas.runtime.toolset_fence_lanes import (
    has_python_toolset_fence,
    parse_toolset_fence_plan,
    render_python_toolset_calls,
    render_python_toolset_slice,
)
from toas.step import step


@pytest.mark.parametrize(
    ("header", "expected_toolsets"),
    [
        ("python exec toolset=toas", ("toas",)),
        ("python exec toolsets=toas", ("toas",)),
        ('python exec toolset="toas,toas"', ("toas",)),
        ("yaml exec", ("toas",)),
        ("yaml exec toolset=toas", ("toas",)),
        ("json exec toolsets=toas", ("toas",)),
    ],
)
def test_toolset_fence_activation_accepts_canonical_and_alias_forms(
    header: str, expected_toolsets: tuple[str, ...]
):
    fence = scan_markdown_fences(f"```{header}\n\n```")[0]
    activation = classify_fence_activation(fence)
    assert activation.status == "active"
    assert activation.toolsets == expected_toolsets
    assert activation.toolset == ",".join(expected_toolsets)


@pytest.mark.parametrize(
    ("header", "expected_reason"),
    [
        ("python exec toolset=toas toolsets=toas", "cannot specify both toolset and toolsets"),
        ("python write path=a.py toolset=toas", "write fence cannot specify toolset"),
        ("python exec toolset=toas,", "toolset value is empty"),
        ("python exec toolset=unknown", "toolset is not registered"),
        ("bash exec toolset=toas", "toolset fence is not supported for language bash"),
        (
            "python exec toolset=toas cwd=src",
            "toolset python fence does not accept header attribute(s): cwd",
        ),
    ],
)
def test_toolset_fence_activation_rejects_invalid_headers(header: str, expected_reason: str):
    fence = scan_markdown_fences(f"```{header}\n\n```")[0]
    activation = classify_fence_activation(fence)
    assert activation.status == "unsupported"
    assert expected_reason in activation.reason


def test_python_toolset_fence_parses_calls_intent_and_refs(tmp_path):
    scratch_dir = tmp_path / ".toas" / "scratch"
    scratch_dir.mkdir(parents=True)
    (scratch_dir / "ib_scratch1.txt").write_text("from scratch\n", encoding="utf-8")

    transcript = (
        "```text block_id=ev1\n"
        "Observed evidence line\n"
        "```\n\n"
        "```python exec toolset=toas\n"
        'toas.read_file(path="src/app.py", end_line=10, show_line_numbers=False, intent="inspect app")\n'
        'toas.capture_task_thread(title="Bug", kind="bug", evidence=ref("ev1"), intention="record bug")\n'
        'toas.echo(text=ref("ib_scratch1"))\n'
        "```\n"
    )
    fences = scan_markdown_fences(transcript)
    plan = parse_fence_plan(fences[1], content=transcript, workspace_root=tmp_path)
    assert plan == [
        {
            "tool_name": "read_file",
            "args": {"path": "src/app.py", "end_line": 10, "show_line_numbers": False},
            "intention": "inspect app",
        },
        {
            "tool_name": "capture_task_thread",
            "args": {"title": "Bug", "kind": "bug", "evidence": "Observed evidence line\n"},
            "intention": "record bug",
        },
        {
            "tool_name": "echo",
            "args": {"text": "from scratch\n"},
        },
    ]
    assert parse_script_exec_fence(fences[1], content=transcript) is None
    assert extract_fence_plans(transcript, "python") == []


@pytest.mark.parametrize(
    ("body", "expected_error"),
    [
        ("toas.read_file(\n", "syntax error"),
        ("   \n# comment only\n", "is empty"),
        ("for x in [1]:\n    toas.echo(text=str(x))\n", "declarative literal calls only"),
        ('read_file(path="a.py")\n', "<toolset>.<tool>(...) syntax"),
        ("github.get_issue(number=1)\n", "toolset 'github' is not declared"),
        ('toas.read_file("a.py")\n', "require keyword arguments"),
        ('toas.read_file(**{"path": "a.py"})\n', "require keyword arguments"),
        ("toas.read_file(path=ref())\n", "single non-empty string block_id"),
        ('toas.read_file(path=ref("missing_id"))\n', "ref target 'missing_id' was not found"),
        ("toas.read_file(path=1 + 2)\n", "declarative literal arguments or ref(...) only"),
        ('toas.read_file(path="a.py", intent="")\n', "intent must be a non-empty string"),
        ('toas.read_file(path="a.py", intent="a", intention="b")\n', "duplicate intent argument"),
        (
            'toas.read_file(path="a.py", continue_on_error="true")\n',
            "continue_on_error must be a boolean",
        ),
        ("toas.read_file(path='a.py')\n", None),
    ],
)
def test_python_toolset_fence_diagnostics_never_fall_through_to_subprocess(
    body: str, expected_error: str | None
):
    content = f"```python exec toolset=toas\n{body}```\n"
    fence = scan_markdown_fences(content)[0]
    activation = classify_fence_activation(fence)
    diag = diagnose_executable_fence(fence, activation, content=content)
    if expected_error is None:
        assert diag is None
        assert parse_fence_plan(fence, content=content) is not None
    else:
        assert diag is not None
        assert expected_error in diag
        assert parse_fence_plan(fence, content=content) is None
        candidates = select_user_intent_candidates(
            content=content,
            plan=None,
            operator_command=None,
            shell_command=None,
            shell_argv=None,
            yaml_position="tail",
        )
        assert [c["kind"] for c in candidates] == ["unsupported_exec"]


def test_multi_toolset_python_fence_and_action_plan_preserve_per_request_toolset(monkeypatch):
    monkeypatch.setattr(fence_activation, "REGISTERED_TOOLSETS", frozenset({"toas", "github"}))
    content = (
        '```python exec toolsets="toas,github"\n'
        'toas.read_file(path="README.md", end_line=5)\n'
        'github.get_issue(repo="tim/toas", number=7)\n'
        "```\n"
    )
    fence = scan_markdown_fences(content)[0]
    activation = classify_fence_activation(fence)
    assert activation.toolsets == ("toas", "github")
    plan = parse_fence_plan(fence, content=content)
    assert plan == [
        {"tool_name": "read_file", "args": {"path": "README.md", "end_line": 5}, "toolset": "toas"},
        {"tool_name": "get_issue", "args": {"repo": "tim/toas", "number": 7}, "toolset": "github"},
    ]
    action_plan = ActionPlan.from_normalized_plan(
        plan, toolset=activation.toolset, language_fence=False
    )
    assert [req.toolset for req in action_plan.requests] == ["toas", "github"]
    assert action_plan.language_fence is False
    assert action_plan.as_normalized_plan()[1]["toolset"] == "github"
    assert "toolset" not in action_plan.as_normalized_plan()[0]

    rendered = render_python_toolset_calls(plan, staged=False)
    assert rendered.startswith("```python exec toolset=toas,github\n")
    assert "github.get_issue(" in rendered


def test_yaml_and_json_exec_toolset_edge_cases():
    invalid_yaml = scan_markdown_fences("```yaml exec\n: : [\n```")[0]
    assert parse_fence_plan(invalid_yaml) is None

    non_plan_yaml = scan_markdown_fences("```yaml exec\njust: a mapping\n```")[0]
    assert parse_fence_plan(non_plan_yaml) is None

    non_plan_json = scan_markdown_fences('```json exec\n{"just": "a mapping"}\n```')[0]
    assert parse_fence_plan(non_plan_json) is None

    # Direct non-toolset fence returns (None, None) from parse_toolset_fence_plan
    plain_py = scan_markdown_fences("```python exec\nprint(1)\n```")[0]
    assert parse_toolset_fence_plan(plain_py, classify_fence_activation(plain_py)) == (None, None)

    # Unrecognized language with active toolsets returns (None, None)
    fake_activation = fence_activation.FenceActivation(
        "active", "ruby", "explicit-exec", "test", verbs=frozenset({"exec"}), toolset="toas"
    )
    assert parse_toolset_fence_plan(plain_py, fake_activation) == (None, None)


def test_python_toolset_step_read_to_replace_and_yaml_free_recovery(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "sample.py"
    target.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")

    # 1. Step a python exec toolset=toas read_file call -> gets block_id=ib_...
    read_turn = (
        "## TOAS:USER\n"
        "```python exec toolset=toas\n"
        'toas.read_file(path="sample.py", end_line=2, show_line_numbers=False, intent="read header")\n'
        "```\n"
    )
    events, out = step(read_turn, [])
    read_text = "\n".join(node["content"] for node in out)
    assert "[OK] read_file" in read_text
    assert "block_id=ib_" in read_text
    block_id = read_text.split("block_id=", 1)[1].split()[0]

    # 2. Consume that block_id in a replace search= fence
    edit_turn = (
        f"{read_turn}\n"
        "## TOAS:USER\n"
        f"```python replace path=sample.py search={block_id}\n"
        "a = 10\nb = 20\n"
        "```\n"
    )
    _, edit_out = step(edit_turn, events)
    edit_text = "\n".join(node["content"] for node in edit_out)
    assert "[OK] replace_block" in edit_text
    assert target.read_text(encoding="utf-8") == "a = 10\nb = 20\nc = 3\n"

    # 3. Multi-op python exec toolset=toas failure recovers in python exec toolset=toas (no YAML leak!)
    failing_batch = (
        "## TOAS:USER\n"
        "Inspect both files.\n"
        "## TOAS:ASSISTANT\n"
        "```python exec toolset=toas\n"
        'toas.read_file(path="missing.py")\n'
        'toas.read_file(path="sample.py", end_line=1, show_line_numbers=False)\n'
        "```\n"
    )
    events2, fail_out = step(failing_batch, [])
    recovery_turn = fail_out[-1]["content"]
    assert "```python exec toolset=toas" in recovery_turn
    assert "```python staged toolset=toas" in recovery_turn
    assert "```yaml" not in recovery_turn
    assert has_python_toolset_fence(recovery_turn) is True
    assert len(extract_staged_plan(recovery_turn)) == 1

    # 4. Fixing the failed op promotes the staged python remainder as python exec toolset=toas (still no YAML!)
    fixed_turn = (
        f"{failing_batch}\n## TOAS:USER\n{recovery_turn.replace('missing.py', 'sample.py')}\n"
    )
    _, recovered_out = step(fixed_turn, events2)
    promoted_text = "\n".join(node["content"] for node in recovered_out)
    assert "```python exec toolset=toas" in promoted_text
    assert "```yaml" not in promoted_text

    # Also verify staged extraction ignores malformed/non-matching staged python blocks
    assert extract_staged_plan("```python staged\nx = 1\n```\n") == []
    assert extract_staged_plan("```python staged foo=bar\nx = 1\n```\n") == []
    assert extract_staged_plan("```python staged toolset=,\n\n```\n") == []
    assert has_python_toolset_fence("```python exec\nprint(1)\n```\n") is False


def test_render_plan_recovery_python_toolset_format_and_code_fences_prompt():
    retry_block = render_python_toolset_calls(
        [{"tool_name": "read_file", "args": {"path": "a.py"}, "intention": "retry read"}],
        staged=False,
    )
    staged_block = render_python_toolset_calls(
        [{"tool_name": "skill", "args": {"name": "code-review"}}],
        staged=True,
    )
    rendered = render_plan_recovery(
        {"tool_name": "read_file", "args": {"path": "a.py"}, "intention": "retry read"},
        [{"tool_name": "skill", "args": {"name": "code-review"}}],
        retry_content=retry_block,
        remainder_source=staged_block,
    )
    assert "```python exec toolset=toas\n" in rendered
    assert "intent='retry read'" in rendered
    assert "```python staged toolset=toas\n" in rendered
    assert "```yaml" not in rendered

    prompt = load_prompt_ref("code-fences")
    assert "python exec toolset=toas" in prompt
    assert "toas.read_file(" in prompt
    assert "Schema format:" not in prompt
    assert "```yaml" not in prompt
    assert "operation: skill" not in prompt
    assert extract_all_fence_plans(prompt) == []


def test_python_toolset_recovery_preserves_normalized_controls_and_literals():
    plan = [
        {
            "tool_name": "read_file",
            "args": {"path": "a.py", "show_line_numbers": False},
            "intention": "inspect",
            "max_lines": 1,
            "spill_mode": "tail",
            "continue_on_error": False,
        },
        {
            "tool_name": "exec",
            "args": {"argv": ["cat"], "input": "````\nlast", "timeout_s": None},
            "continue_on_error": True,
        },
    ]
    rendered = render_python_toolset_calls(plan)
    assert rendered.startswith("`````python exec toolset=toas\n")
    assert parse_fence_plan(scan_markdown_fences(rendered)[0], content=rendered) == plan
    staged = render_python_toolset_calls(plan, staged=True)
    assert extract_staged_plan(staged) == plan
    assert ActionPlan.from_normalized_plan(plan, toolset="toas").as_normalized_plan() == plan


def test_python_toolset_continue_on_error_executes_later_call(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = (
        "## TOAS:USER\n\n"
        "```python exec toolset=toas\n"
        "toas.read_file(path='missing.py', continue_on_error=True)\n"
        "toas.write_file(path='after.txt', content='after failure', overwrite=False)\n"
        "```\n"
    )
    _, nodes = step(source, [])
    rendered = "\n".join(node["content"] for node in nodes)
    assert "[ERROR] read_file" in rendered
    assert "[OK] write_file" in rendered
    assert (tmp_path / "after.txt").read_text(encoding="utf-8") == "after failure"


def test_body_marker_toolset_fences_and_yaml_write_non_execution():
    transcript = (
        "```python\n"
        "# toas: exec toolset=toas\n"
        'toas.echo(text="py-body-marker")\n'
        "```\n\n"
        "```json\n"
        "// toas: exec\n"
        '{"tool_name": "echo", "args": {"text": "json-body-marker"}}\n'
        "```\n\n"
        "```yaml\n"
        "# toas: exec\n"
        "tool_name: echo\n"
        "args:\n"
        "  text: yaml-body-marker\n"
        "```\n\n"
        "```yaml\n"
        "# toas: write path=plan.yaml\n"
        "tool_name: echo\n"
        "args:\n"
        "  text: must-only-write\n"
        "```\n"
    )
    candidates = select_user_intent_candidates(
        content=transcript,
        plan=None,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position="tail",
    )
    assert [c["kind"] for c in candidates] == ["plan", "plan", "plan", "plan"]
    assert candidates[0]["value"] == [{"tool_name": "echo", "args": {"text": "py-body-marker"}}]
    assert candidates[1]["value"] == [{"tool_name": "echo", "args": {"text": "json-body-marker"}}]
    assert candidates[2]["value"] == [{"tool_name": "echo", "args": {"text": "yaml-body-marker"}}]
    assert candidates[3]["value"] == [
        {
            "tool_name": "write_file",
            "args": {
                "path": "plan.yaml",
                "content": "tool_name: echo\nargs:\n  text: must-only-write\n",
            },
        }
    ]


def test_python_toolset_non_nl_blocks_apply_patch_diff_preview_and_slice_recovery(
    tmp_path, monkeypatch
):
    from toas.runtime.plan_recovery_projection import resolve_recovery_plan_parts

    monkeypatch.chdir(tmp_path)
    patch_no_nl = (
        "*** Begin Patch\n*** Update File: notes.txt\n@@\n line 1\n-old\n+new\n*** End Patch"
    )
    plan = [
        {
            "tool_name": "replace_block",
            "args": {
                "path": "src/a.py",
                "search_block": "def f():\n    return 1\n",
                "replacement_block": "def f():\n    return 2",
                "search_indent": 4,
            },
        },
        {
            "tool_name": "replace_block",
            "args": {
                "path": "src/same.py",
                "search_block": "x = 1\ny = 2\n",
                "replacement_block": "x = 1\ny = 2",
            },
        },
        {
            "tool_name": "replace_block",
            "args": {
                "path": "src/inline.py",
                "search_block": "x = 1",
                "replacement_block": "x = 2",
            },
        },
        {"tool_name": "apply_patch", "args": {"patch": patch_no_nl}},
    ]
    rendered = render_python_toolset_calls(plan, extract_blocks=True, existing_block_ids=("b1",))
    # Existing block_id b1 is skipped; diff preview runs with 4-space search/replacement indent.
    assert (
        "```diff inert preview=replace_block\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1,2 +1,2 @@\n     def f():\n-        return 1\n+        return 2\n```"
        in rendered
    )
    assert "```python inert block_id=b2\n" in rendered
    assert "```python inert block_id=b3 trailing_newline=false\n" in rendered
    # Identical text differing only in trailing newline emits no empty diff preview.
    assert "--- a/src/same.py" not in rendered
    # Single-line replace_block stays inline without blocks or diff preview.
    assert (
        "toas.replace_block(path='src/inline.py', search_block='x = 1', replacement_block='x = 2')"
        in rendered
    )
    assert "```diff inert block_id=b6 trailing_newline=false\n" in rendered
    assert parse_fence_plan(scan_markdown_fences(rendered)[-1], content=rendered) == plan
    # Partial/non-str replace_block args safely skip diff preview.
    partial_rendered = render_python_toolset_calls(
        [{"tool_name": "replace_block", "args": {"path": "src/x.py"}}], extract_blocks=True
    )
    assert "diff inert" not in partial_rendered

    # Explicit trailing_newline=true and invalid trailing_newline=bad diagnostics.
    valid_true = rendered.replace("trailing_newline=false", "trailing_newline=true", 1)
    assert (
        parse_fence_plan(scan_markdown_fences(valid_true)[-1], content=valid_true)[0]["args"][
            "replacement_block"
        ]
        == "def f():\n    return 2\n"
    )
    bad_attr = rendered.replace("trailing_newline=false", "trailing_newline=maybe", 1)
    _, bad_err = parse_toolset_fence_plan(
        scan_markdown_fences(bad_attr)[-1],
        classify_fence_activation(scan_markdown_fences(bad_attr)[-1]),
        content=bad_attr,
    )
    assert bad_err == "invalid trailing_newline value 'maybe' on block 'b3'"

    # Slicing carries referenced block_id= blocks (preserving trailing_newline=false) and omits auxiliary previews.
    sliced = render_python_toolset_slice(
        scan_markdown_fences(rendered)[-1], content=rendered, start=0, end=1
    )
    assert "preview=replace_block" not in sliced
    assert "block_id=b2" in sliced and "block_id=b3 trailing_newline=false" in sliced
    assert parse_fence_plan(scan_markdown_fences(sliced)[-1], content=sliced) == [plan[0]]

    # Partial apply_patch recovery renders unapplied_patch as a diff inert block.
    parts = resolve_recovery_plan_parts(
        frontier_content=rendered,
        own_plan=plan,
        failed_index=3,
        results=[
            {"ok": True},
            {"ok": True},
            {"ok": True},
            {
                "tool_name": "apply_patch",
                "applied_hunks": [{"kind": "update"}],
                "unapplied_patch": patch_no_nl,
            },
        ],
        plan_call=type(
            "PlanCall",
            (),
            {
                "candidate": {"position": scan_markdown_fences(rendered)[-1].opening_offset},
                "following_candidates": [],
            },
        )(),
    )
    assert parts.retry_content is not None
    assert "```diff inert block_id=b1 trailing_newline=false\n" in parts.retry_content

    # Verb replace search=<block_id> honors trailing_newline=false and reports invalid values.
    target = tmp_path / "verb.py"
    target.write_text("alpha\nbeta", encoding="utf-8")
    verb_ok = (
        "## TOAS:USER\n"
        "```python inert block_id=b9 trailing_newline=false\nalpha\nbeta\n```\n\n"
        "```python replace path=verb.py search=b9 ensure_trailing_newline=false\nalpha\ngamma\n```\n"
    )
    _, verb_out = step(verb_ok, [])
    assert "[OK] replace_block" in verb_out[-1]["content"]
    assert target.read_text(encoding="utf-8") == "alpha\ngamma\n"
    bad_verb_text = verb_ok.replace("b9 trailing_newline=false", "b9 trailing_newline=bad")
    bad_verb_fence = scan_markdown_fences(bad_verb_text)[-1]
    assert (
        diagnose_executable_fence(
            bad_verb_fence, classify_fence_activation(bad_verb_fence), content=bad_verb_text
        )
        == "invalid trailing_newline value 'bad' on block 'b9'"
    )
