"""Public-seam tests for the declarative fence-to-tool mapping table."""

from __future__ import annotations

import pytest

from toas.runtime.executable_fence_lanes import (
    FENCE_TOOL_SPECS,
    FenceToolSpec,
    diagnose_executable_fence,
    extract_all_fence_plans,
    extract_fence_plans,
    parse_fence_plan,
    parse_json_exec_fence,
    parse_replace_fence,
    parse_script_exec_fence,
    parse_write_fence,
)
from toas.runtime.fence_activation import classify_fence_activation
from toas.runtime.intent_arbitration_edges import select_user_intent_candidates
from toas.runtime.markdown_fence import scan_markdown_fences


def test_declarative_one_row_big_arg_verb_works_end_to_end(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(
        FENCE_TOOL_SPECS,
        "note",
        FenceToolSpec(
            "note",
            "save_note",
            "body",
            {"target": "target", "title": "title"},
            required_attrs=("target",),
            verb="note",
        ),
    )

    raw_body = '    indented: "yaml: [not, parsed]"\n\t\ttabbed \\n raw\n'
    transcript = (
        '```markdown note target="docs/design notes.md" title="Draft: \\"Q4\\" Plan" continue_on_error=true\n'
        f"{raw_body}"
        "```\n"
    )
    fence = scan_markdown_fences(transcript)[0]
    activation = classify_fence_activation(fence)
    assert activation.status == "active"
    assert activation.predicate == "explicit-note"
    assert activation.non_exec_verb == "note"
    assert activation.reason == "explicit note marker"

    expected_plan = [
        {
            "tool_name": "save_note",
            "args": {
                "target": "docs/design notes.md",
                "title": 'Draft: "Q4" Plan',
                "body": raw_body,
            },
            "continue_on_error": True,
        }
    ]
    assert parse_fence_plan(fence, content=transcript) == expected_plan
    assert extract_all_fence_plans(transcript) == [(expected_plan, 0, None)]

    candidates = select_user_intent_candidates(
        content=transcript,
        plan=None,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position="tail",
    )
    assert len(candidates) == 1
    assert candidates[0]["kind"] == "plan"
    assert candidates[0]["value"] == expected_plan

    # Ref fallback when body is blank
    (tmp_path / "seed.md").write_text("from ref\n", encoding="utf-8")
    ref_fence = scan_markdown_fences("```markdown note target=docs/a.md ref=seed.md\n\n```")[0]
    assert parse_fence_plan(ref_fence) == [
        {"tool_name": "save_note", "args": {"target": "docs/a.md", "body": "from ref\n"}}
    ]

    # Validation: missing required attr, empty required attr, unsupported attr, disallowed combo, inert override
    missing = classify_fence_activation(scan_markdown_fences("```markdown note\nhi\n```")[0])
    assert missing.status == "unsupported"
    assert missing.reason == "note fence requires target attribute"

    empty_req = classify_fence_activation(
        scan_markdown_fences("```markdown note target=\nhi\n```")[0]
    )
    assert empty_req.status == "unsupported"
    assert empty_req.reason == "target value is empty"

    combo = classify_fence_activation(
        scan_markdown_fences("```markdown note exec target=a.md\nhi\n```")[0]
    )
    assert combo.status == "unsupported"
    assert "cannot be combined" in combo.reason

    bad_attr_fence = scan_markdown_fences("```markdown note target=a.md timeout_s=5\nhi\n```")[0]
    assert parse_fence_plan(bad_attr_fence) is None
    assert "does not support timeout_s attribute" in (
        diagnose_executable_fence(bad_attr_fence, classify_fence_activation(bad_attr_fence)) or ""
    )

    inert_fence = scan_markdown_fences("```markdown note inert target=a.md\nhi\n```")[0]
    assert classify_fence_activation(inert_fence).status == "inert"
    assert parse_fence_plan(inert_fence) is None


def test_quoted_small_args_and_raw_multiline_indented_body_preservation():
    tricky_body = (
        "def render():\n"
        '    """triple quotes and \\n escapes"""\n'
        '    mapping = {"a": "b: c", "tpl": "{{x}}"}\n'
        '    return """\n'
        "```python\n"
        "nested_code()\n"
        "```\n"
        '"""\n'
    )
    transcript = (
        '````python write path="dir with spaces/my module.py" force=true\n'
        f"{tricky_body}"
        "````\n\n"
        "````python block_id=s1\n"
        "    old_indented = 'a'\n"
        "````\n\n"
        '````python replace path="dir with spaces/my module.py" search=s1 match_mode=strict\n'
        "    new_indented = 'b'\n"
        "````\n\n"
        "```python exec cwd='sub dir' runtime=\"uv run python\"\n"
        'print("ok")\n'
        "```\n"
    )
    extracted = extract_all_fence_plans(transcript)
    assert len(extracted) == 3

    write_plan, _, write_src = extracted[0]
    assert write_src is None
    assert write_plan == [
        {
            "tool_name": "write_file",
            "args": {
                "path": "dir with spaces/my module.py",
                "content": tricky_body,
                "force": True,
            },
        }
    ]

    replace_plan, _, replace_src = extracted[1]
    assert replace_src is None
    assert replace_plan == [
        {
            "tool_name": "replace_block",
            "args": {
                "path": "dir with spaces/my module.py",
                "search_block": "    old_indented = 'a'\n",
                "replacement_block": "    new_indented = 'b'\n",
                "match_mode": "strict",
            },
        }
    ]

    exec_plan, _, exec_src = extracted[2]
    assert exec_src is None
    assert exec_plan == [
        {
            "tool_name": "python_script",
            "args": {
                "script": 'print("ok")',
                "cwd": "sub dir",
                "runtime": ["uv", "run", "python"],
            },
        }
    ]

    # Malformed unterminated quote in header fails closed
    malformed = scan_markdown_fences('```python write path="unclosed\nx = 1\n```')[0]
    assert classify_fence_activation(malformed).status == "inert"
    assert parse_fence_plan(malformed) is None


@pytest.mark.parametrize(
    "header",
    [
        "python write inert path=a.py",
        "bash exec inert",
        "python write path=a.py exec inert",
        "python replace inert path=a.py search=s1",
        "json exec inert",
        "yaml exec inert",
        "inert write path=a.py",
        "inert exec",
        "toas-output exec",
        "toas-output write path=a.py",
        "python path=a.py",
        "python search",
        "python block_id=s1",
    ],
)
def test_inert_override_safety_across_all_active_verbs(header):
    content = f"```{header}\nx = 1\n```\n"
    fence = scan_markdown_fences(content)[0]
    assert classify_fence_activation(fence).status == "inert"
    assert parse_fence_plan(fence, content=content) is None
    assert extract_all_fence_plans(content) == []


def test_extract_all_fence_plans_matches_per_lane_parsers_and_preserves_order():
    transcript = (
        "```python search\n"
        "old = 1\n"
        "```\n"
        "```python replace path=app.py\n"
        "old = 2\n"
        "```\n\n"
        "```bash exec timeout_s=15\n"
        "echo hello\n"
        "```\n\n"
        "```python write path=scripts/gen.py exec cwd=scripts\n"
        "print(42)\n"
        "```\n\n"
        "```json exec\n"
        '{"tool_name": "echo", "args": {"text": "structured"}}\n'
        "```\n\n"
        "```yaml exec\n"
        "tool_name: echo\n"
        "args:\n"
        "  text: yaml_lane\n"
        "```\n\n"
        "```toas-output\n"
        "ignored output\n"
        "```\n"
    )
    fences = scan_markdown_fences(transcript)
    all_plans = extract_all_fence_plans(transcript)

    # 5 active fences: replace, bash exec, python write+exec, json exec, yaml exec
    assert len(all_plans) == 5
    offsets = [offset for _, offset, _ in all_plans]
    assert offsets == sorted(offsets)

    # Parity with individual lane parsers
    assert all_plans[0] == (
        parse_replace_fence(fences[1], content=transcript),
        fences[1].opening_offset,
        None,
    )
    assert all_plans[1] == (
        parse_script_exec_fence(fences[2], content=transcript, lane="bash"),
        fences[2].opening_offset,
        None,
    )
    assert all_plans[2] == (
        parse_write_fence(fences[3], content=transcript),
        fences[3].opening_offset,
        None,
    )
    assert all_plans[3] == (parse_json_exec_fence(fences[4]), fences[4].opening_offset, "toas")
    assert all_plans[4] == (
        [{"tool_name": "echo", "args": {"text": "yaml_lane"}}],
        fences[5].opening_offset,
        "toas",
    )

    # YAML exec fence compiles through the unified toolset fence lane
    assert parse_fence_plan(fences[5], content=transcript) == [
        {"tool_name": "echo", "args": {"text": "yaml_lane"}}
    ]

    # Parity with per-lane extract_fence_plans (also exercises skipping non-matching active lanes)
    assert extract_fence_plans(transcript, "replace") == [(all_plans[0][0], all_plans[0][1])]
    assert extract_fence_plans(transcript, "bash") == [(all_plans[1][0], all_plans[1][1])]
    assert extract_fence_plans(transcript, "write") == [(all_plans[2][0], all_plans[2][1])]
    assert extract_fence_plans(transcript, "json") == [(all_plans[3][0], all_plans[3][1])]
    assert extract_fence_plans(transcript, "python") == []


def test_body_marker_specimens_and_proxy_stripped_info_parity(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "seed.sh").write_text("echo from_seed\n", encoding="utf-8")

    # Simulate an intermediary/renderer-friendly form where info-string tokens after language live in the body marker.
    transcript = (
        "```python search\n"
        "old = 1\n"
        "```\n"
        "```python\n"
        "# toas: replace path=app.py match_mode=strict\n"
        "old = 2\n"
        "```\n\n"
        "```bash\n"
        "# toas: exec timeout_s=15\n"
        "$ echo one\n"
        "$ echo two\n"
        "```\n\n"
        "```bash\n"
        "#!/usr/bin/env bash\n"
        "# toas: exec cwd=sub\n"
        "echo shebang\n"
        "```\n\n"
        "```rust\n"
        "// toas: write path=src/main.rs\r\n"
        "fn main() {}\r\n"
        "```\n\n"
        "```python\n"
        "# toas: write path=scripts/gen.py exec cwd=scripts\n"
        "print(42)\n"
        "```\n\n"
        "```bash\n"
        "# toas: exec ref=seed.sh\n"
        "```\n\n"
        "```python block_id=ib_read1\n"
        "# toas: exec\n"
        "print('must stay inert')\n"
        "```\n"
    )
    fences = scan_markdown_fences(transcript)
    all_plans = extract_all_fence_plans(transcript)
    assert len(all_plans) == 6
    assert all_plans[0][0] == [
        {
            "tool_name": "replace_block",
            "args": {
                "path": "app.py",
                "match_mode": "strict",
                "search_block": "old = 1\n",
                "replacement_block": "old = 2\n",
            },
        }
    ]
    assert all_plans[1][0] == [
        {"tool_name": "shell_script", "args": {"script": "echo one\necho two", "timeout_s": 15}}
    ]
    assert all_plans[2][0] == [
        {
            "tool_name": "shell_script",
            "args": {"script": "#!/usr/bin/env bash\necho shebang", "cwd": "sub"},
        }
    ]
    assert all_plans[3][0] == [
        {"tool_name": "write_file", "args": {"path": "src/main.rs", "content": "fn main() {}\r\n"}}
    ]
    assert all_plans[4][0] == [
        {"tool_name": "write_file", "args": {"path": "scripts/gen.py", "content": "print(42)\n"}},
        {"tool_name": "python_script", "args": {"path": "scripts/gen.py", "cwd": "scripts"}},
    ]
    assert all_plans[5][0] == [{"tool_name": "shell_script", "args": {"script": "echo from_seed"}}]

    # Parity with per-lane parsers and inert block_id safety
    assert parse_replace_fence(fences[1], content=transcript) == all_plans[0][0]
    assert parse_script_exec_fence(fences[2], content=transcript, lane="bash") == all_plans[1][0]
    assert parse_write_fence(fences[4], content=transcript) == all_plans[3][0]
    assert parse_fence_plan(fences[-1], content=transcript) is None
    assert (
        diagnose_executable_fence(
            fences[1], classify_fence_activation(fences[1]), content=transcript
        )
        is None
    )
