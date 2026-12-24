import pytest

from toas.capability_prompts import (
    _tool_shape_hint,
    render_tool_definitions,
    tool_summary,
)
from toas.config import CapabilityAdvertisementPolicy
from toas.tools import (
    REGISTRY,
    execute_call,
    get_tool,
    shape_result_content,
    validate_call,
)


def test_tool_registry_skill_entry():
    assert "skill" in REGISTRY
    assert "activate_skill" in REGISTRY

    tool = get_tool("skill")
    assert tool.name == "skill"
    assert tool.required_args == ("name",)
    assert tool.optional_args == ("arguments",)

    tool_alt = get_tool("activate_skill")
    assert tool_alt.name == "activate_skill"


def test_execute_skill_tool_success():
    call = {"tool_name": "skill", "args": {"name": "record-task", "arguments": "plan=fix"}}
    tool, args = validate_call(call)
    assert tool.name == "skill"
    assert args["name"] == "record-task"
    assert args["arguments"] == "plan=fix"

    result = execute_call(call)
    assert result["ok"] is True
    assert result["tool_name"] == "skill"
    assert "Activated skill: record-task" in result["summary"]
    assert "# Activated Skill: record-task" in result["content"]
    assert "plan=fix" in result["content"]


def test_execute_activate_skill_tool_success():
    call = {"tool_name": "activate_skill", "args": {"name": "jj-scratch-workspace"}}
    tool, args = validate_call(call)
    assert tool.name == "activate_skill"

    result = execute_call(call)
    assert result["ok"] is True
    assert "jj-scratch-workspace" in result["summary"]


@pytest.mark.parametrize("tool_name", ["skill", "activate_skill"])
def test_large_skill_instructions_project_inline(tool_name, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    skill_path = tmp_path / ".agents" / "skills" / "long-example" / "SKILL.md"
    skill_path.parent.mkdir(parents=True)
    instructions = "\n".join(
        [f"Instruction {index}." for index in range(1, 421)]
        + ["Full-width instruction: " + "x" * 600]
    )
    skill_path.write_text(
        f"---\nname: long-example\ndescription: Projection example.\n---\n\n{instructions}\n",
        encoding="utf-8",
    )

    result = execute_call({"tool_name": tool_name, "args": {"name": "long-example"}})
    rendered = shape_result_content(result)

    assert rendered.startswith("[OK] skill: Activated skill: long-example\n")
    assert instructions in rendered
    assert "Output exceeded threshold" not in rendered
    assert not list(tmp_path.glob(".toas/scratch/*.txt"))


def test_execute_skill_tool_invalid_args():
    with pytest.raises(RuntimeError, match="invalid arguments for tool skill: missing name"):
        validate_call({"tool_name": "skill", "args": {}})

    with pytest.raises(
        RuntimeError, match="invalid arguments for tool skill: name must be a non-empty string"
    ):
        execute_call({"tool_name": "skill", "args": {"name": ""}})

    with pytest.raises(
        RuntimeError, match="invalid arguments for tool skill: name must be a non-empty string"
    ):
        execute_call({"tool_name": "skill", "args": {"name": 123}})


def test_execute_skill_tool_not_found():
    with pytest.raises(RuntimeError, match="skill not found: non_existent_skill_xyz"):
        execute_call({"tool_name": "skill", "args": {"name": "non_existent_skill_xyz"}})


def test_capability_prompts_skill_definitions():
    assert "activate an agent skill on-demand" in tool_summary("skill")
    assert "activate an agent skill on-demand" in tool_summary("activate_skill")

    hint = _tool_shape_hint("skill")
    assert "operation: skill" in hint
    assert "name: record-task" in hint

    hint_alt = _tool_shape_hint("activate_skill")
    assert "operation: skill" in hint_alt

    # Render tool definitions includes skills catalog when skill is visible
    defs = render_tool_definitions(profile="core")
    assert "- skill (args: name, optional: arguments)" in defs
    assert "Available Skills:" in defs
    assert "record-task" in defs
    assert "```skills block_id=skills_catalog" in defs


def test_dynamic_v2_skills_catalog_block():
    from toas.prompts import PromptRenderOptions, _render_v2_dynamic_block

    rendered = _render_v2_dynamic_block(
        "capability/skills-catalog_v1",
        block_options={},
        options=PromptRenderOptions(
            capability_profile="core",
            capability_hidden_tools=(),
            skill_advertisement=CapabilityAdvertisementPolicy(skill_allowlist=("record-task",)),
        ),
    )
    assert "Available Skills:" in rendered
    assert "record-task" in rendered
    assert "- code-review:" not in rendered
    assert "```skills block_id=skills_catalog" in rendered


def test_execute_skill_tool_non_string_arguments():
    call = {"tool_name": "skill", "args": {"name": "record-task", "arguments": 123}}
    tool, args = validate_call(call)
    assert tool.name == "skill"
    assert args["name"] == "record-task"
    assert args["arguments"] == 123

    result = execute_call(call)
    assert result["ok"] is True
    assert "123" in result["content"]


def test_delegate_skill_registry_and_capability_prompts():
    assert "delegate_skill" in REGISTRY
    tool = get_tool("delegate_skill")
    assert tool.required_args == ("name", "task")
    assert "context_files" in tool.optional_args
    assert "isolated skill inference worker" in tool_summary("delegate_skill")
    assert "operation: delegate_skill" in _tool_shape_hint("delegate_skill")

    defs = render_tool_definitions(profile="full")
    assert "- delegate_skill (args: name, task, optional:" in defs
