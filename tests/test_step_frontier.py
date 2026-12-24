import pytest
import yaml

from toas.runtime import frontier_resolution as step_frontier


def test_render_loose_command_preview_plain_and_multiline():
    assert step_frontier.render_loose_command_preview("echo hi") == "$ echo hi"
    rendered = step_frontier.render_loose_command_preview("echo hi\necho bye")
    assert rendered.startswith("```sh\n")
    assert "echo hi" in rendered


def test_render_plan_as_yaml_preview():
    rendered = step_frontier.render_plan_as_yaml_preview(
        [{"tool_name": "echo", "args": {"text": "hi"}}]
    )
    assert rendered.startswith("```yaml\n")
    assert "tool_name: echo" in rendered


def test_plan_recovery_projection_keeps_only_retry_callable_and_round_trips_remainder():
    retry = {
        "tool_name": "replace_block",
        "args": {"path": "a.py", "search_block": "old", "replacement_block": "new"},
    }
    remainder = [
        {"tool_name": "read_file", "args": {"path": "a.py"}},
        {"tool_name": "exec", "args": {"argv": ["pytest", "-q"]}},
    ]

    rendered = step_frontier.render_plan_recovery(retry, remainder)

    assert step_frontier.extract_staged_plan(rendered) == remainder
    assert "```yaml staged" in rendered
    assert "Retry failed operation" in rendered
    assert step_frontier.extract_yaml_blocks(rendered) == [
        "- tool_name: replace_block\n  args:\n    path: a.py\n    search_block: old\n    replacement_block: new"
    ]


def test_plan_recovery_projection_without_remainder_is_still_directly_editable():
    retry = {"tool_name": "echo", "args": {"text": "again"}}

    rendered = step_frontier.render_plan_recovery(retry, [])

    assert "```yaml staged" not in rendered
    assert step_frontier.extract_staged_plan(rendered) == []


def test_extract_staged_plan_rejects_malformed_yaml():
    assert step_frontier.extract_staged_plan("```yaml staged\n- [\n```") == []


def test_extract_plan_source_handles_mapping_and_rejects_invalid_or_mismatched_blocks():
    mapping = "```yaml\ntool_name: echo\nargs:\n  text: hi\n```"
    plan = step_frontier.extract_plan_source(
        mapping,
        plan=[{"tool_name": "echo", "args": {"text": "hi"}}],
    )
    assert plan is not None
    assert plan.operation_sources == ("tool_name: echo\nargs:\n  text: hi",)
    assert step_frontier.extract_plan_source(mapping, plan=[]) is None
    assert step_frontier.extract_plan_source("```yaml\n- [\n```", plan=[]) is None


def test_source_operation_spans_rejects_non_sequence_node_with_list_plan(monkeypatch):
    scalar = yaml.compose("value")
    monkeypatch.setattr(step_frontier.yaml, "compose", lambda _body: scalar)
    assert step_frontier._source_operation_spans("value", [], []) is None


def test_plan_recovery_preserves_authored_operation_spans():
    content = """```yaml
# authored plan header
- tool_name: shell # keep this comment
  args:
    command: "rg --glob '[' src"  # malformed-but-parseable token

- tool_name: echo
  args:
    text: |
      line one
      line two
```"""
    plan = step_frontier.extract_plan_source(
        content,
        plan=[
            {
                "tool_name": "exec",
                "args": {"argv": ["rg", "--glob", "[", "src"], "command": "rg --glob '[' src"},
            },
            {"tool_name": "echo", "args": {"text": "line one\nline two"}},
        ],
    )

    assert plan is not None
    rendered = step_frontier.render_plan_recovery(
        plan.plan[0],
        plan.plan[1:],
        retry_source=plan.operation_sources[0],
        remainder_source="".join(plan.operation_sources[1:]),
    )
    assert "# keep this comment" in rendered
    assert "command: \"rg --glob '[' src\"" in rendered
    assert "text: |" in rendered
    assert "      line two" in rendered
    assert rendered.index("command:") < rendered.index("text:")


def test_render_plan_as_yaml_preview_compacts_shell_default_and_keeps_verbose_option():
    compact = step_frontier.render_plan_as_yaml_preview(
        [{"tool_name": "shell", "args": {"argv": ["pwd"]}}]
    )
    assert compact == "$ pwd"

    verbose = step_frontier.render_plan_preview(
        [{"tool_name": "shell", "args": {"argv": ["pwd"]}}],
        verbose=True,
    )
    assert verbose.startswith("```yaml\n")
    assert "tool_name: shell" in verbose

    forced_yaml = step_frontier.render_plan_preview(
        [{"tool_name": "shell", "args": {"argv": ["pwd"]}}],
        projection_shape="yaml",
    )
    assert forced_yaml.startswith("```yaml\n")

    forced_shell = step_frontier.render_plan_preview(
        [{"tool_name": "shell", "args": {"argv": ["pwd"]}}],
        projection_shape="shell",
    )
    assert forced_shell == "$ pwd"

    single_command_token = step_frontier.render_plan_preview(
        [{"tool_name": "shell", "args": {"argv": ["rg -n 'needle' src"]}}]
    )
    assert single_command_token == "$ rg -n 'needle' src"


def test_render_plan_as_yaml_preview_preserves_multiline_shell_shape():
    rendered = step_frontier.render_plan_as_yaml_preview(
        [{"tool_name": "shell", "args": {"argv": ["sh", "-lc", "cat <<'EOF'\na\nEOF"]}}]
    )
    assert rendered == "cat <<'EOF'\na\nEOF"


def test_render_plan_as_yaml_preview_compacts_multi_shell_plan():
    rendered = step_frontier.render_plan_as_yaml_preview(
        [
            {"tool_name": "shell", "args": {"argv": ["pwd"]}},
            {"tool_name": "shell_script", "args": {"script": "printf 'x\\n' | wc -l"}},
        ]
    )
    assert rendered == "$ pwd\n$ printf 'x\\n' | wc -l"


def test_render_compact_plan_preview_rejects_non_dict_and_bad_args():
    assert step_frontier.render_compact_plan_preview([None]) is None
    assert step_frontier.render_compact_plan_preview([{"tool_name": "shell", "args": None}]) is None
    assert step_frontier.render_compact_plan_preview([]) is None
    assert (
        step_frontier.render_compact_plan_preview(
            [{"tool_name": "shell", "args": {"argv": ["", "x"]}}]
        )
        is None
    )


def test_render_plan_as_yaml_preview_keeps_yaml_for_mixed_tool_plan():
    rendered = step_frontier.render_plan_as_yaml_preview(
        [
            {"tool_name": "shell", "args": {"argv": ["pwd"]}},
            {"tool_name": "echo", "args": {"text": "hi"}},
        ]
    )
    assert rendered.startswith("```yaml\n")
    assert "tool_name: echo" in rendered

    forced_shell = step_frontier.render_plan_preview(
        [
            {"tool_name": "shell", "args": {"argv": ["pwd"]}},
            {"tool_name": "echo", "args": {"text": "hi"}},
        ],
        projection_shape="shell",
    )
    assert forced_shell.startswith("```yaml\n")


def test_assistant_loose_command_projection_recovered_and_not():
    normal = step_frontier.assistant_loose_command_projection("echo hi", recovered=False)
    assert normal == {"role": "user", "content": "$ echo hi"}

    recovered = step_frontier.assistant_loose_command_projection("echo hi", recovered=True)
    assert recovered["role"] == "user"
    assert "[WARN] loose command YAML parse failed" in recovered["content"]


def test_extract_user_shell_argv():
    assert step_frontier.extract_user_shell_argv("echo hi") == ["echo", "hi"]
    assert step_frontier.extract_user_shell_argv("echo one\necho two") == [
        "sh",
        "-lc",
        "echo one\necho two",
    ]


def test_extract_operator_command_variants():
    assert step_frontier.extract_operator_command("") is None
    assert step_frontier.extract_operator_command("hello") is None
    assert step_frontier.extract_operator_command("/  ") is None
    assert step_frontier.extract_operator_command("/x 'unterminated") is None
    assert step_frontier.extract_operator_command("first\n  /config set x y") is None
    assert step_frontier.extract_operator_command("first\nnote: /config set x y") is None
    assert step_frontier.extract_operator_command("first\n/config set x y") == (
        "config",
        ["set", "x", "y"],
    )


def test_extract_operator_commands_collects_all_slash_lines_in_order():
    content = "/help\n/config set extraction.yaml_position tail\nnote\n/config values extraction.yaml_position"
    assert step_frontier.extract_operator_commands(content) == [
        ("help", []),
        ("config", ["set", "extraction.yaml_position", "tail"]),
        ("config", ["values", "extraction.yaml_position"]),
    ]


def test_extract_frontier_assistant_candidates_command_and_cmd_paths():
    content = (
        "```yaml\ncommand: echo hi\n```\n"
        "```yaml\ncmd: echo bye\n```\n"
        "```yaml\ncommand: '   '\n```\n"
    )
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(content)
    assert len(candidates) == 2
    assert candidates[0]["kind"] == "assistant_loose_command"
    assert candidates[1]["kind"] == "assistant_loose_command"
    assert skipped == ["3. callable-looking YAML block did not match supported shapes"]


def test_extract_frontier_assistant_candidates_tool_plan_valid_and_invalid(monkeypatch):
    monkeypatch.setattr(
        step_frontier,
        "normalize_tool_plan",
        lambda parsed: ([{"tool_name": "echo", "args": {"text": "x"}}], None),
    )

    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(
        "```yaml\n- tool_name: echo\n  args:\n    text: x\n```"
    )
    assert candidates[0]["kind"] == "tool_plan"
    assert skipped == []

    monkeypatch.setattr(
        step_frontier, "validate_call", lambda item: (_ for _ in ()).throw(RuntimeError("bad item"))
    )
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(
        "```yaml\n- tool_name: echo\n  args:\n    text: x\n```"
    )
    assert candidates == []
    assert skipped == ["1. invalid tool plan item: bad item"]


def test_extract_frontier_assistant_candidates_compact_tool_plan_exposes_verbose_variants(
    monkeypatch,
):
    monkeypatch.setattr(
        step_frontier,
        "normalize_tool_plan",
        lambda parsed: (
            [
                {"tool_name": "shell", "args": {"argv": ["pwd"]}},
                {"tool_name": "shell_script", "args": {"script": "echo hi"}},
            ],
            None,
        ),
    )

    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(
        "```yaml\n- tool_name: shell\n```"
    )
    assert skipped == []
    assert candidates[0]["preview"] == "$ pwd\n$ echo hi"
    assert candidates[0]["adopt"] == "$ pwd\n$ echo hi"
    assert candidates[0]["preview_verbose"].startswith("```yaml\n")
    assert candidates[0]["adopt_verbose"].startswith("```yaml\n")

    candidates_yaml, _ = step_frontier.extract_frontier_assistant_candidates(
        "```yaml\n- tool_name: shell\n```",
        projection_shape="yaml",
    )
    assert candidates_yaml[0]["preview"].startswith("```yaml\n")


def test_extract_frontier_assistant_candidates_callable_shape_errors(monkeypatch):
    monkeypatch.setattr(
        step_frontier,
        "normalize_tool_plan",
        lambda parsed: (None, "conflicting callable keys: tool_name and operation"),
    )
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(
        "```yaml\ntool_name: echo\noperation: shell\n```"
    )
    assert candidates == []
    assert skipped == [
        "1. invalid callable block: conflicting callable keys: tool_name and operation"
    ]

    monkeypatch.setattr(
        step_frontier, "normalize_tool_plan", lambda parsed: (None, "not-supported")
    )
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(
        "```yaml\noperation: unknown\n```"
    )
    assert candidates == []
    assert skipped == ["1. callable-looking YAML block did not match supported shapes"]


def test_extract_operator_commands_skips_bad_shlex_lines():
    content = "/help\n/x 'unterminated\n/config show"
    assert step_frontier.extract_operator_commands(content) == [("help", []), ("config", ["show"])]


def test_extract_operator_commands_skips_empty_argv_line():
    assert step_frontier.extract_operator_commands("/   \n/help") == [("help", [])]


def test_select_user_intent_candidates_any_yaml_parse_error_path():
    from toas.runtime.intent_arbitration_edges import select_user_intent_candidates

    out = select_user_intent_candidates(
        content="```yaml\n: bad\n```\n```yaml\n- operation: echo\n  arguments:\n    text: ok\n```",
        plan=None,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position="any",
    )
    assert len(out) == 1
    assert out[0]["kind"] == "plan"


def test_extract_frontier_assistant_candidates_yaml_error_includes_location_and_snippet():
    long = "operation: " + ("x" * 100)
    content = f"```yaml\n{long}\n: bad\n```"
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(content)
    assert candidates == []
    assert len(skipped) == 1
    assert skipped[0].startswith("1. yaml parse error")
    assert "near `operation:" in skipped[0]


def test_extract_frontier_assistant_candidates_non_callable_yaml_error_is_ignored():
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates("```yaml\n: bad\n```")
    assert candidates == []
    assert skipped == []


@pytest.mark.parametrize("argv", ["[echo, [hello]", '\n    - "unterminated'])
def test_extract_frontier_assistant_candidates_near_miss_argv_hint(argv):
    content = f"```yaml\noperation: shell\narguments:\n  argv: {argv}\n```"
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(content)
    assert candidates == []
    assert len(skipped) == 1
    assert (
        'under `arguments`, use `argv: ["pwd"]` or indent a YAML list below `argv:`' in skipped[0]
    )


def test_extract_frontier_assistant_candidates_reconciles_all_active_lanes_in_source_order():
    from toas.runtime.intent_arbitration_edges import select_user_intent_candidates

    content = (
        "```text inert block_id=b1\nhello from ref\n```\n\n"
        "```python inert\n# plain inert fence\nx = 1\n```\n\n"
        "```python exec toolset=toas\n"
        "toas.echo(text=ref('b1'))\n"
        "```\n\n"
        "```bash exec\necho two\n```\n\n"
        "```yaml\n- tool_name: echo\n  args: {text: three}\n```\n\n"
        "```text write path=note.txt\nfour\n```\n\n"
        "```python search\nold = 1\n```\n"
        "```python replace path=app.py\nold = 2\n```\n\n"
        "```python\n# toas: exec\nprint('six')\n```\n\n"
        '```json exec\n{"tool_name": "echo", "args": {"text": "seven"}}\n```\n\n'
        "<tool_call>\n<function=echo>\n<parameter=text>eight</parameter>\n</function>\n</tool_call>\n\n"
        "```yaml staged\n- tool_name: echo\n  args: {text: staged-ignored}\n```\n\n"
        '```json exec\n{"just": "a mapping"}\n```\n'
    )
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(content)
    assert skipped == []
    assert len(candidates) == 8

    # Exact parity with /stage & /run plan coordinate ordering (p1..p8).
    plan_candidates = [
        c
        for c in select_user_intent_candidates(
            content=content,
            plan=None,
            operator_command=None,
            shell_command=None,
            shell_argv=None,
            yaml_position="any",
            include_plan_candidates=True,
            include_shell_candidates=False,
        )
        if c["kind"] == "plan"
    ]
    assert len(plan_candidates) == 8

    # Candidate 1 (python exec toolset=toas) carries referenced block_id=b1 so it executes self-contained.
    assert "```text inert block_id=b1\nhello from ref\n```" in candidates[0]["adopt"]
    assert "```python exec toolset=toas\ntoas.echo(text=ref('b1'))\n```" in candidates[0]["adopt"]
    assert candidates[1]["adopt"] == "```bash exec\necho two\n```"
    assert candidates[2]["adopt"].startswith("```yaml\n")
    assert candidates[3]["adopt"] == "```text write path=note.txt\nfour\n```"
    assert (
        candidates[4]["adopt"]
        == "```python search\nold = 1\n```\n\n```python replace path=app.py\nold = 2\n```"
    )
    assert candidates[5]["adopt"] == "```python\n# toas: exec\nprint('six')\n```"
    assert (
        candidates[6]["adopt"]
        == '```json exec\n{"tool_name": "echo", "args": {"text": "seven"}}\n```'
    )
    assert "eight" in candidates[7]["adopt"]
    assert all(
        "plain inert" not in c["adopt"] and "staged-ignored" not in c["adopt"] for c in candidates
    )

    yaml_cands, _ = step_frontier.extract_frontier_assistant_candidates(
        content, projection_shape="yaml"
    )
    assert all(c["adopt"].startswith("```yaml\n") for c in yaml_cands)

    shell_cands, _ = step_frontier.extract_frontier_assistant_candidates(
        content, projection_shape="shell"
    )
    assert shell_cands[1]["adopt"] == "$ echo two"


def test_extract_frontier_assistant_candidates_reports_invalid_active_fences_in_skipped(
    monkeypatch,
):
    content = (
        "```bash exec bogus=1\necho bad\n```\n\n"
        "```python exec toolset=toas\ntoas.read_file(\n```\n\n"
        "```python replace path=app.py\nx = 2\n```\n\n"
        "```yaml\n# toas: exec\n- tool_name: unknown_tool\n  args: {}\n```\n"
    )
    candidates, skipped = step_frontier.extract_frontier_assistant_candidates(content)
    assert candidates == []
    assert len(skipped) == 4
    assert "unknown attributes" in skipped[0]
    assert "syntax error" in skipped[1]
    assert "immediately preceding search fence" in skipped[2]
    assert "invalid tool plan item" in skipped[3]
