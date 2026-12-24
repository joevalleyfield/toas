"""Tests for harvesting literal XML `<tool_call>` blocks."""

from __future__ import annotations

from toas.runtime.frontier_resolution import extract_frontier_assistant_candidates
from toas.runtime.intent_arbitration_edges import select_user_intent_candidates
from toas.runtime.xml_tool_call_lanes import (
    diagnose_xml_fence_near_miss,
    extract_malformed_xml_fence_repairs,
    extract_xml_tool_call_plans,
    normalize_xml_fence_tool_calls,
)


def test_extracts_qwen_direct_tag_read_file_call():
    content = (
        "Good, I have the recency lead.\n\n"
        "<tool_call>\n"
        "<function=read_file>\n"
        "<path>~/Documents/Journal/inbox.md</path>\n"
        "</function>\n"
        "</tool_call>"
    )
    plans = extract_xml_tool_call_plans(content)
    assert len(plans) == 1
    plan, offset = plans[0]
    assert offset == content.index("<tool_call>")
    assert plan == [{"tool_name": "read_file", "args": {"path": "~/Documents/Journal/inbox.md"}}]


def test_extracts_qwen_parameter_tag_with_typed_scalar_coercion():
    content = (
        "<tool_call>\n"
        "<function=read_file>\n"
        "<parameter=path>src/toas/cli.py</parameter>\n"
        "<parameter=start_line>10</parameter>\n"
        "<parameter=show_line_numbers>true</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    plans = extract_xml_tool_call_plans(content)
    assert len(plans) == 1
    assert plans[0][0] == [
        {
            "tool_name": "read_file",
            "args": {"path": "src/toas/cli.py", "start_line": 10, "show_line_numbers": True},
        }
    ]


def test_extracts_multiline_value_and_json_tool_call_and_raw_shell():
    content = (
        "<tool_call>\n"
        "<function=write_file>\n"
        "<path>notes.txt</path>\n"
        "<content>\nline 1\nline 2\n</content>\n"
        "</function>\n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        '{"tool_name": "echo", "args": {"text": "hi"}}\n'
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=shell>\n"
        "find ~/Documents -maxdepth 3\n"
        "</function>\n"
        "</tool_call>"
    )
    plans = extract_xml_tool_call_plans(content)
    assert [p[0][0] for p in plans] == [
        {"tool_name": "write_file", "args": {"path": "notes.txt", "content": "line 1\nline 2"}},
        {"tool_name": "echo", "args": {"text": "hi"}},
        {"tool_name": "shell_script", "args": {"script": "find ~/Documents -maxdepth 3"}},
    ]


def test_extracts_empty_arg_function_and_ignores_invalid_or_protected_blocks():
    content = (
        "```xml\n"
        "<tool_call>\n<function=read_file>\n<path>ignored.md</path>\n</function>\n</tool_call>\n"
        "```\n\n"
        "[[inert]]\n"
        "<tool_call>\n<function=read_file>\n<path>inert.md</path>\n</function>\n</tool_call>\n"
        "[[/inert]]\n\n"
        "<tool_call>\n   \n</tool_call>\n"
        "<tool_call>\n{not json\n</tool_call>\n"
        "<tool_call>\n<function=read_file>\nuntagged body\n</function>\n</tool_call>\n"
        "<tool_call>\nnot a function\n</tool_call>\n"
        "<tool_call>\n<function=capability_help></function>\n</tool_call>\n"
        "<tool_call>\n<function=echo>\n<text>[not json</text>\n</function>\n</tool_call>"
    )
    assert extract_xml_tool_call_plans("plain text without tags") == []
    plans = extract_xml_tool_call_plans(content)
    assert len(plans) == 2
    assert plans[0][0] == [{"tool_name": "capability_help", "args": {}}]
    assert plans[1][0] == [{"tool_name": "echo", "args": {"text": "[not json"}}]


def test_xml_tool_call_integrates_with_intent_arbitration_and_frontier_extraction():
    content = (
        "<tool_call>\n"
        "<function=read_file>\n"
        "<path>~/Documents/Journal/inbox.md</path>\n"
        "</function>\n"
        "</tool_call>"
    )
    candidates = select_user_intent_candidates(
        content=content,
        plan=None,
        operator_command=None,
        shell_command=None,
        shell_argv=None,
        yaml_position="tail",
        include_plan_candidates=True,
        include_shell_candidates=False,
    )
    assert len(candidates) == 1
    assert candidates[0]["kind"] == "plan"
    assert candidates[0]["toolset"] == "toas"
    assert candidates[0]["value"] == [
        {"tool_name": "read_file", "args": {"path": "~/Documents/Journal/inbox.md"}}
    ]

    extracted, skipped = extract_frontier_assistant_candidates(content)
    assert skipped == []
    assert len(extracted) == 1
    assert extracted[0]["kind"] == "tool_plan"
    assert "read_file" in extracted[0]["adopt"]
    assert "~/Documents/Journal/inbox.md" in extracted[0]["adopt"]

    invalid_content = (
        "<tool_call>\n<function=nonexistent_tool>\n<x>1</x>\n</function>\n</tool_call>"
    )
    extracted_bad, skipped_bad = extract_frontier_assistant_candidates(invalid_content)
    assert extracted_bad == []
    assert len(skipped_bad) == 1
    assert "unknown tool" in skipped_bad[0]


def test_xml_tool_call_normalizes_exec_shell_and_shell_script():
    content = (
        '<tool_call>\n<function=exec>\n<parameter=argv>["pwd"]</parameter>\n</function>\n</tool_call>\n\n'
        '<tool_call>\n<function=shell>\n<parameter=argv>["ls"]</parameter>\n</function>\n</tool_call>\n\n'
        "<tool_call>\n<function=shell_script>\n<parameter=script>echo hi</parameter>\n</function>\n</tool_call>"
    )
    plans = extract_xml_tool_call_plans(content)
    assert [p[0][0] for p in plans] == [
        {"tool_name": "exec", "args": {"argv": ["pwd"]}},
        {"tool_name": "exec", "args": {"argv": ["ls"]}},
        {"tool_name": "shell_script", "args": {"script": "echo hi"}},
    ]


def test_normalizes_observed_xml_bash_exec_misfires():
    shape_1 = (
        "Let me inspect the README.\n\n"
        "<tool_call>\n"
        "<function=bash exec>\n"
        "head -50 README.md\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>\n\n"
        "Done."
    )
    assert normalize_xml_fence_tool_calls(shape_1) == (
        "Let me inspect the README.\n\n```bash exec\nhead -50 README.md\n```\n\nDone."
    )

    shape_2 = (
        "<tool_call>\n"
        "<function=bash exec sections=xtrace\n"
        'grep -rn "group" src/transcript_tree/toas_config.py\n'
        "cat src/transcript_tree/toas_config.py | head -30\n"
        "```\n"
        "```\n"
        "Following prose."
    )
    assert normalize_xml_fence_tool_calls(shape_2) == (
        "```bash exec sections=xtrace\n"
        'grep -rn "group" src/transcript_tree/toas_config.py\n'
        "cat src/transcript_tree/toas_config.py | head -30\n"
        "```\n"
        "Following prose."
    )


def test_normalizes_xml_fence_variants_and_parameter_wrappers():
    content = (
        "<tool_call><function=python exec cwd=sub>print('one')</function></tool_call>\n\n"
        "<tool_call>\n"
        "<function=sh exec>\n"
        "<parameter=script>\n"
        "echo two\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=ruby exec runtime=ruby>\n"
        "<parameter=script>\n"
        "puts 'three'\n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=bash exec>\n"
        "cat <<'EOF'\n"
        "```python\n"
        "print(1)\n"
        "```\n"
        "EOF\n"
        "</function>\n"
        "</tool_call>"
    )
    normalized = normalize_xml_fence_tool_calls(content)
    assert "```python exec cwd=sub\nprint('one')\n```" in normalized
    assert "```sh exec\necho two\n```" in normalized
    assert "```ruby exec runtime=ruby\nputs 'three'\n```" in normalized
    assert "````bash exec\ncat <<'EOF'\n```python\nprint(1)\n```\nEOF\n````" in normalized


def test_xml_fence_repair_boundaries_and_protected_regions():
    content = (
        "Inline `<tool_call>` mention.\n\n"
        "```xml\n"
        "<tool_call>\n<function=bash exec>\necho inside_fence\n</function>\n</tool_call>\n"
        "```\n\n"
        "[[inert]]\n"
        "<tool_call>\n<function=bash exec>\necho inside_inert\n</function>\n</tool_call>\n"
        "[[/inert]]\n\n"
        "<tool_call>\n"
        '<function=bash exec cwd="unterminated>\n'
        "echo bad_quote\n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=unknown exec>\n"
        "echo unknown_lang\n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=bash notaverb>\n"
        "echo bad_verb\n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=bash exec>\n"
        "   \n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=bash exec>\n"
        "echo before_next\n"
        "```\n"
        "<tool_call>\n"
        "<function=bash exec>\n"
        "echo before_inert\n"
        "[[inert]]ignored[[/inert]]\n\n"
        "<tool_call>\n"
        "<function=bash exec>\n"
        "echo at_eof"
    )
    assert normalize_xml_fence_tool_calls("plain text") == "plain text"
    repairs = extract_malformed_xml_fence_repairs(content)
    assert [r.body for r in repairs] == ["echo before_next", "echo before_inert", "echo at_eof"]
    normalized = normalize_xml_fence_tool_calls(content)
    assert "echo inside_fence" in normalized
    assert "<function=bash exec>\necho inside_inert" in normalized
    assert "```bash exec\necho before_next\n```" in normalized
    assert "```bash exec\necho before_inert\n```" in normalized
    assert "```bash exec\necho at_eof\n```" in normalized
    assert (
        extract_malformed_xml_fence_repairs(
            "<tool_call>\n<function=read_file>\n<path>x</path>\n</function>\n</tool_call>"
        )
        == []
    )
    assert (
        extract_malformed_xml_fence_repairs(
            "<tool_call>\n<function=bash>\necho x\n</function>\n</tool_call>"
        )
        == []
    )


def test_xml_fence_repair_stray_backticks_before_xml_closing_and_ref_empty():
    content = (
        "<tool_call>\n"
        "<function=bash exec>\n"
        "echo one\n"
        "```\n"
        "</function>\n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=bash exec>\n"
        "echo two\n\n"
        "</parameter>\n"
        "</function>\n"
        "</tool_call>\n\n"
        "<tool_call>\n"
        "<function=bash exec ref=missing.sh>\n"
        "</function>\n"
        "</tool_call>"
    )
    repairs = extract_malformed_xml_fence_repairs(content)
    assert len(repairs) == 3
    assert repairs[0].fence_text == "```bash exec\necho one\n```"
    assert repairs[1].fence_text == "```bash exec\necho two\n```"
    assert repairs[2].fence_text == "```bash exec ref=missing.sh\n```"

    extracted, skipped = extract_frontier_assistant_candidates(content)
    assert skipped == []
    assert len(extracted) == 3
    assert extracted[0]["adopt"] == "```bash exec\necho one\n```"
    assert extracted[1]["adopt"] == "```bash exec\necho two\n```"
    assert extracted[2]["adopt"] == "```bash exec ref=missing.sh\n```"


def test_xml_fence_repair_frontier_candidates_shapes_and_diagnostics():
    content = "<tool_call>\n<function=bash exec sections=xtrace\nhead -50 README.md\n```\n```"
    auto_cands, auto_skip = extract_frontier_assistant_candidates(content, projection_shape="auto")
    assert auto_skip == []
    assert auto_cands[0]["adopt"] == "```bash exec sections=xtrace\nhead -50 README.md\n```"
    assert auto_cands[0]["adopt_verbose"].startswith("```yaml\n")

    yaml_cands, _ = extract_frontier_assistant_candidates(content, projection_shape="yaml")
    assert yaml_cands[0]["adopt"].startswith("```yaml\n")
    assert "tool_name: shell_script" in yaml_cands[0]["adopt"]

    shell_cands, _ = extract_frontier_assistant_candidates(content, projection_shape="shell")
    assert shell_cands[0]["adopt"] == yaml_cands[0]["adopt"]
    assert "sections: xtrace" in shell_cands[0]["adopt"]

    diag = diagnose_xml_fence_near_miss(content)
    assert diag is not None
    assert "malformed XML <tool_call> fence-verb misfire" in diag
    assert "/extract" in diag
    assert "potency=inert" in diag
    assert "```bash exec sections=xtrace" in diag

    bad_attr = "<tool_call>\n<function=bash exec bogus=1>\nls\n</function>\n</tool_call>"
    bad_cands, bad_skip = extract_frontier_assistant_candidates(bad_attr)
    assert bad_cands == []
    assert len(bad_skip) == 1
    assert "unknown attributes" in bad_skip[0]
    bad_diag = diagnose_xml_fence_near_miss(bad_attr)
    assert bad_diag is not None
    assert "unknown attributes" in bad_diag

    bad_header = (
        "<tool_call>\n<function=python exec sections=xtrace>\nprint(1)\n</function>\n</tool_call>"
    )
    bad_hdr_cands, bad_hdr_skip = extract_frontier_assistant_candidates(bad_header)
    assert bad_hdr_cands == []
    assert len(bad_hdr_skip) == 1
    assert "sections=xtrace" in bad_hdr_skip[0]

    assert diagnose_xml_fence_near_miss("plain text") is None


def test_xml_fence_repair_handles_validate_call_rejection(monkeypatch):
    from toas.runtime import frontier_resolution as fr

    monkeypatch.setattr(
        fr, "validate_call", lambda _item: (_ for _ in ()).throw(RuntimeError("blocked tool"))
    )
    content = "<tool_call>\n<function=bash exec>\necho hi\n</function>\n</tool_call>"
    cands, skipped = fr.extract_frontier_assistant_candidates(content)
    assert cands == []
    assert skipped == ["xml. invalid tool plan item: blocked tool"]
