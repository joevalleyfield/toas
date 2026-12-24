from __future__ import annotations

from toas.runtime.action_plan import (
    ActionPlan,
    ToolRequest,
    attach_call_warnings,
    normalize_warnings,
)


def test_tool_request_is_inert_and_serializes_to_incumbent_shape():
    request = ToolRequest("read_file", {"path": "README.md"}, "inspect the readme")

    assert request.as_dict() == {
        "tool_name": "read_file",
        "args": {"path": "README.md"},
        "intention": "inspect the readme",
    }


def test_action_plan_keeps_plan_context_outside_tool_request_arguments():
    plan = ActionPlan.from_normalized_plan(
        [{"tool_name": "echo", "args": {"text": "done"}}],
        origin="assistant",
        ingress="plan",
        source="42",
        plan_position=2,
        selection_id="d2",
    )

    assert plan.origin == "assistant"
    assert plan.ingress == "plan"
    assert plan.source == "42"
    assert plan.plan_position == 2
    assert plan.selection_id == "d2"
    assert plan.as_normalized_plan() == [{"tool_name": "echo", "args": {"text": "done"}}]


def test_action_plan_and_warning_helpers_normalize_and_merge_warnings():
    assert normalize_warnings(None) == ()
    assert normalize_warnings(["  first  ", "", 123, "second"]) == ("first", "second")

    plan = ActionPlan.from_normalized_plan(
        [
            {
                "tool_name": "shell_script",
                "args": {"script": "echo hi"},
                "warnings": ["  bad bound  ", ""],
            }
        ]
    )
    assert plan.requests[0].warnings == ("bad bound",)
    assert plan.as_normalized_plan() == [
        {"tool_name": "shell_script", "args": {"script": "echo hi"}, "warnings": ["bad bound"]}
    ]

    result: dict = {"ok": True, "warnings": ["existing"]}
    attach_call_warnings(result, ["  added  ", ""])
    assert result["warnings"] == ["existing", "added"]
