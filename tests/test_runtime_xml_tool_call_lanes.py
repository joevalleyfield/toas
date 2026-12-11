"""Tests for harvesting literal XML `<tool_call>` blocks."""

from __future__ import annotations

from toas.runtime.frontier_resolution import extract_frontier_assistant_candidates
from toas.runtime.intent_arbitration_edges import select_user_intent_candidates
from toas.runtime.xml_tool_call_lanes import extract_xml_tool_call_plans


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
    assert candidates[0]["value"] == [{"tool_name": "read_file", "args": {"path": "~/Documents/Journal/inbox.md"}}]

    extracted, skipped = extract_frontier_assistant_candidates(content)
    assert skipped == []
    assert len(extracted) == 1
    assert extracted[0]["kind"] == "tool_plan"
    assert "read_file" in extracted[0]["adopt"]
    assert "~/Documents/Journal/inbox.md" in extracted[0]["adopt"]

    invalid_content = "<tool_call>\n<function=nonexistent_tool>\n<x>1</x>\n</function>\n</tool_call>"
    extracted_bad, skipped_bad = extract_frontier_assistant_candidates(invalid_content)
    assert extracted_bad == []
    assert len(skipped_bad) == 1
    assert "unknown tool" in skipped_bad[0]


def test_xml_tool_call_normalizes_exec_shell_and_shell_script():
    content = (
        '<tool_call>\n<function=exec>\n<parameter=argv>["pwd"]</parameter>\n</function>\n</tool_call>\n\n'
        '<tool_call>\n<function=shell>\n<parameter=argv>["ls"]</parameter>\n</function>\n</tool_call>\n\n'
        '<tool_call>\n<function=shell_script>\n<parameter=script>echo hi</parameter>\n</function>\n</tool_call>'
    )
    plans = extract_xml_tool_call_plans(content)
    assert [p[0][0] for p in plans] == [
        {"tool_name": "exec", "args": {"argv": ["pwd"]}},
        {"tool_name": "exec", "args": {"argv": ["ls"]}},
        {"tool_name": "shell_script", "args": {"script": "echo hi"}},
    ]
