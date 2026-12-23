from __future__ import annotations

import yaml

from toas.runtime.frontier_resolution import extract_frontier_assistant_candidates
from toas.runtime.yaml_healing import heal_assistant_completion, heal_candidate_yaml


def test_heal_candidate_yaml_empty_or_invalid_inputs():
    assert heal_candidate_yaml("") is None
    assert heal_candidate_yaml("   \n\t  ") is None
    assert heal_candidate_yaml(None) is None  # type: ignore[arg-type]


def test_heal_candidate_yaml_clean_valid_block():
    block = (
        "- operation: replace_block\n"
        "  arguments:\n"
        "    path: foo.py\n"
        "    search_block: |\n"
        "      hello\n"
        "    replacement_block: |\n"
        "      world\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert parsed[0]["operation"] == "replace_block"
    assert parsed[0]["arguments"]["search_block"] == "hello\n"
    assert parsed[0]["arguments"]["replacement_block"] == "world\n"


def test_heal_candidate_yaml_outdented_arguments_under_list_item():
    block = (
        "- operation: replace_block\n"
        "arguments:\n"
        "path: foo.py\n"
        "search_block: |\n"
        "  line 1\n"
        "  line 2\n"
        "replacement_block: |\n"
        "  line 1\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert isinstance(parsed, list)
    assert parsed[0]["operation"] == "replace_block"
    assert parsed[0]["arguments"]["path"] == "foo.py"
    assert parsed[0]["arguments"]["search_block"] == "line 1\nline 2\n"
    assert parsed[0]["arguments"]["replacement_block"] == "line 1\n"


def test_heal_candidate_yaml_bare_mapping_with_outdented_subkeys():
    block = (
        "operation: replace_block\n"
        "arguments:\n"
        "path: foo.py\n"
        "search_block: |\n"
        "  line 1\n"
        "replacement_block: |\n"
        "  line 1\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert isinstance(parsed, dict)
    assert parsed["operation"] == "replace_block"
    assert parsed["arguments"]["path"] == "foo.py"


def test_heal_candidate_yaml_sibling_indent_search_block():
    # search_block: | has code lines at same indentation as search_block
    block = (
        "- operation: replace_block\n"
        "  arguments:\n"
        "    path: foo.py\n"
        "    search_block: |\n"
        "    def foo():\n"
        "        pass\n"
        "    replacement_block: |\n"
        "    def foo():\n"
        "        return 42\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert parsed[0]["arguments"]["search_block"] == "def foo():\n    pass\n"
    assert parsed[0]["arguments"]["replacement_block"] == "def foo():\n    return 42\n"


def test_heal_candidate_yaml_internal_outdent_requires_indent_indicator():
    # First line indented by 4, subsequent line indented by 0 (top-level function or comment),
    # including an empty blank line in between.
    block = (
        "- operation: replace_block\n"
        "  arguments:\n"
        "    path: foo.py\n"
        "    search_block: |\n"
        "        def bar():\n"
        "\n"
        "            pass\n"
        "    def baz():\n"
        "        return 1\n"
        "    replacement_block: |\n"
        "        def bar():\n"
        "            return 2\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert "def baz():\n    return 1\n" in parsed[0]["arguments"]["search_block"]
    assert "    def bar():\n\n        pass" in parsed[0]["arguments"]["search_block"]
    assert parsed[0]["arguments"]["replacement_block"].strip() == "def bar():\n    return 2"


def test_heal_candidate_yaml_preserves_nested_code_matching_delim_names():
    # Code inside search_block has a nested type annotation matching a tool argument name `path:`
    block = (
        "- operation: replace_block\n"
        "  arguments:\n"
        "    path: foo.py\n"
        "    search_block: |\n"
        "      class Item:\n"
        "          path: str = 'nested'\n"
        "    replacement_block: |\n"
        "      class Item:\n"
        "          path: Path = Path('nested')\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert "path: str = 'nested'" in parsed[0]["arguments"]["search_block"]
    assert "path: Path = Path('nested')" in parsed[0]["arguments"]["replacement_block"]


def test_heal_candidate_yaml_chomper_variants():
    block_strip = (
        "operation: replace_block\n"
        "arguments:\n"
        "  search_block: |-\n"
        "    hello\n"
        "  replacement_block: |+\n"
        "    world\n"
        "  content: >-\n"
        "    some text\n"
    )
    healed = heal_candidate_yaml(block_strip)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert parsed["arguments"]["search_block"] == "hello"
    assert parsed["arguments"]["replacement_block"] == "world\n"
    assert parsed["arguments"]["content"] == "some text"


def test_heal_candidate_yaml_preserves_inline_scalar_and_write_file_flags():
    # Even when the block needs healing elsewhere (outdented arguments / sibling
    # block scalar), an inline content value must be preserved verbatim and
    # force/append must be recognized as sibling keys rather than swallowed.
    block = (
        "- operation: write_file\n"
        "arguments:\n"
        "path: ../project/native/VERSION\n"
        'content: "0.2.0\\n"\n'
        "force: true\n"
        "  intent: Rewrite native/VERSION cleanly with exact PEP 440 version string\n"
        "- operation: write_file\n"
        "  arguments:\n"
        "    path: notes.txt\n"
        "    content: |\n"
        "    hello\n"
        "    append: true\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert parsed[0]["arguments"] == {
        "path": "../project/native/VERSION",
        "content": "0.2.0\n",
        "force": True,
    }
    assert parsed[1]["arguments"] == {
        "path": "notes.txt",
        "content": "hello\n",
        "append": True,
    }


def test_heal_candidate_yaml_missing_pipe_on_block_scalar():
    block = (
        "- operation: write_file\n"
        "  arguments:\n"
        "    path: notes.txt\n"
        "    content:\n"
        "    hello\n"
        "    force: true\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert parsed[0]["arguments"] == {
        "path": "notes.txt",
        "content": "hello\n",
        "force": True,
    }


def test_heal_candidate_yaml_empty_scalar_body():
    block = "operation: replace_block\narguments:\n  search_block: |\n  replacement_block: |\n"
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert parsed["arguments"]["search_block"] is None or parsed["arguments"]["search_block"] == ""


def test_heal_candidate_yaml_unhealable_returns_none():
    block = "- operation: replace_block\n  arguments: { [ bad yaml : [ } }\n"
    assert heal_candidate_yaml(block) is None


def test_heal_candidate_yaml_quotes_unquoted_mid_colon_intent():
    # A phrase-colon in an unquoted intent is a high-frequency lightweight-model
    # misfire. The heal layer must wrap the value in double quotes so the block
    # parses; everything else stays byte-identical.
    block = (
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/runtime/yaml_healing.py\n"
        "  intent: Fix this: it's broke\n"
    )
    healed = heal_candidate_yaml(block)
    assert healed is not None
    parsed = yaml.safe_load(healed)
    assert parsed[0]["operation"] == "read_file"
    assert parsed[0]["arguments"]["path"] == "src/toas/runtime/yaml_healing.py"
    assert parsed[0]["intent"] == "Fix this: it's broke"


def test_heal_candidate_yaml_leaves_trailing_colon_intent_unhealed():
    # A trailing colon is a different malformation (possibly a nested mapping or
    # block scalar intent) and must NOT be healed.
    block = (
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/runtime/yaml_healing.py\n"
        "  intent: Fix this:\n"
    )
    assert heal_candidate_yaml(block) is None


def test_heal_candidate_yaml_does_not_requote_clean_or_quoted_intent():
    clean = (
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/runtime/yaml_healing.py\n"
        "  intent: Read the healing code\n"
    )
    assert heal_candidate_yaml(clean) == clean

    quoted = (
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/runtime/yaml_healing.py\n"
        '  intent: "Read the healing code: a note"\n'
    )
    assert heal_candidate_yaml(quoted) == quoted


def test_heal_candidate_yaml_already_quoted_intent_not_requoted():
    # A failing block whose intent is already quoted: the recovery must decline
    # (the startswith guard), not double-quote it.
    block = (
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/runtime/yaml_healing.py\n"
        '  intent: "Fix this: it''s broke"\n'
        "  { broken: [\n"
    )
    assert heal_candidate_yaml(block) is None


def test_heal_candidate_yaml_no_mid_colon_failing_block_unhealed():
    # A failing block whose intent has no mid-value colon is a different misfire;
    # the recovery must decline (return None), not guess.
    block = (
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/runtime/yaml_healing.py\n"
        "  intent: Read the healing code\n"
        "  { broken: [\n"
    )
    assert heal_candidate_yaml(block) is None


def test_heal_candidate_yaml_requoted_but_still_broken_returns_none():
    # The mid-colon intent is re-quoted, but the block has a separate flaw the
    # recovery does not own; the re-parse fails and the function returns None.
    block = (
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/runtime/yaml_healing.py\n"
        "  intent: Fix this: it's broke\n"
        "  { broken: [\n"
    )
    assert heal_candidate_yaml(block) is None


def test_extract_frontier_assistant_candidates_recovers_mid_colon_intent():
    content = (
        "Let me look.\n"
        "```yaml\n"
        "- operation: read_file\n"
        "  arguments:\n"
        "    path: src/toas/runtime/yaml_healing.py\n"
        "  intent: Fix this: it's broke\n"
        "```\n"
    )
    candidates, skipped = extract_frontier_assistant_candidates(content)
    assert len(candidates) == 1
    assert skipped == []
    assert candidates[0]["kind"] == "tool_plan"


def test_extract_frontier_assistant_candidates_recovers_healed_yaml():
    content = (
        "Here is the change:\n"
        "```yaml\n"
        "- operation: replace_block\n"
        "arguments:\n"
        "path: src/main.py\n"
        "search_block: |\n"
        "def run():\n"
        "    pass\n"
        "replacement_block: |\n"
        "def run():\n"
        "    print('hello')\n"
        "```\n"
    )
    candidates, skipped = extract_frontier_assistant_candidates(content)
    assert len(candidates) == 1
    assert skipped == []
    cand = candidates[0]
    assert cand["kind"] == "tool_plan"
    assert "replace_block" in cand["preview"]


def test_extract_frontier_assistant_candidates_healed_invalid_call_skipped():
    # Heals structurally to YAML, but tool_plan item fails validation (unknown operation)
    content = (
        "```yaml\n"
        "- operation: nonexistent_custom_tool\n"
        "arguments:\n"
        "path: src/main.py\n"
        "search_block: |\n"
        "hello\n"
        "```\n"
    )
    candidates, skipped = extract_frontier_assistant_candidates(content)
    assert len(candidates) == 0
    assert len(skipped) == 1
    assert "yaml parse error" in skipped[0]


def test_heal_assistant_completion_non_string_or_empty():
    assert heal_assistant_completion("") == ""
    assert heal_assistant_completion(None) is None  # type: ignore[arg-type]


def test_heal_assistant_completion_preserves_plain_prose_or_other_languages():
    prose = "I looked at the code and think we should proceed.\n"
    assert heal_assistant_completion(prose) == prose

    python_fence = "Here is Python code:\n```python\ndef foo():\n    pass\n```\n"
    assert heal_assistant_completion(python_fence) == python_fence


def test_heal_assistant_completion_preserves_clean_yaml():
    clean = (
        "```yaml\n"
        "- operation: replace_block\n"
        "  arguments:\n"
        "    path: foo.py\n"
        "    search_block: |\n"
        "      hello\n"
        "    replacement_block: |\n"
        "      world\n"
        "```\n"
    )
    assert heal_assistant_completion(clean) == clean


def test_heal_assistant_completion_preserves_valid_inline_write_file():
    raw = (
        "```yaml\n"
        "- operation: write_file\n"
        "  arguments:\n"
        "    path: ../project/native/VERSION\n"
        '    content: "0.2.0\\n"\n'
        "    force: true\n"
        "  intent: Rewrite native/VERSION cleanly with exact PEP 440 version string\n"
        "```\n"
    )
    assert heal_assistant_completion(raw) == raw


def test_heal_assistant_completion_ignores_non_callable_yaml():
    config_yaml = "```yaml\nversion: 1.0.0\npackage: toas\n```\n"
    assert heal_assistant_completion(config_yaml) == config_yaml


def test_heal_assistant_completion_heals_broken_replace_block():
    raw = (
        "I'll update the function now:\n\n"
        "```yaml\n"
        "- operation: replace_block\n"
        "arguments:\n"
        "path: src/main.py\n"
        "search_block: |\n"
        "def run():\n"
        "    pass\n"
        "replacement_block: |\n"
        "def run():\n"
        "    return 42\n"
        "```\n\n"
        "Let me know if that works!"
    )
    healed = heal_assistant_completion(raw)
    assert "I'll update the function now:\n\n" in healed
    assert "\n\nLet me know if that works!" in healed
    assert "search_block: |2\n      def run():\n          pass" in healed
    assert "replacement_block: |2\n      def run():\n          return 42" in healed
    # Verify the healed block inside the fence parses cleanly with yaml.safe_load
    block_str = healed.split("```yaml\n")[1].split("\n```")[0]
    parsed = yaml.safe_load(block_str)
    assert parsed[0]["operation"] == "replace_block"
    assert parsed[0]["arguments"]["search_block"] == "def run():\n    pass\n"


def test_heal_assistant_completion_staged_fence():
    raw = (
        "```yaml staged\n"
        "- operation: replace_block\n"
        "arguments:\n"
        "path: src/main.py\n"
        "search_block: |\n"
        "def run():\n"
        "    pass\n"
        "replacement_block: |\n"
        "def run():\n"
        "    return 1\n"
        "```\n"
    )
    healed = heal_assistant_completion(raw)
    assert healed.startswith("```yaml staged\n")
    assert "search_block: |2" in healed


def test_heal_assistant_completion_unfenced_callable():
    raw = (
        "- operation: replace_block\n"
        "arguments:\n"
        "path: src/main.py\n"
        "search_block: |\n"
        "def run():\n"
        "    pass\n"
        "replacement_block: |\n"
        "def run():\n"
        "    return 1\n"
    )
    healed = heal_assistant_completion(raw)
    assert "search_block: |2\n      def run():\n          pass" in healed


def test_heal_assistant_completion_unhealable_syntax_error():
    raw = "```yaml\n- operation: replace_block\n  arguments: { [ bad yaml : [ } }\n```\n"
    assert heal_assistant_completion(raw) == raw


def test_heal_assistant_completion_fenced_healed_conflicting_keys_untouched():
    raw = (
        "```yaml\n"
        "- tool_name: foo\n"
        "  operation: bar\n"
        "  search_block: |\n"
        "  hello\n"
        "```\n"
    )
    healed = heal_assistant_completion(raw)
    assert healed == raw


def test_format_yaml_error_includes_problem_location_and_snippet():
    from toas.runtime.yaml_healing import format_yaml_error

    bad = "goal: test\ndone_when: `jj status` on @ shows no changes\n"
    try:
        yaml.safe_load(bad)
    except yaml.YAMLError as exc:
        msg = format_yaml_error(exc, bad, label="/state seed YAML")
    assert "\n" not in msg
    assert "invalid /state seed YAML:" in msg
    assert "found character '`'" in msg
    assert "line 2, col 12" in msg
    assert "done_when: `jj status`" in msg

    # Long offending line is truncated cleanly and unmarked YAMLError falls back.
    long_bad = f"goal: `{'x' * 150}\n"
    try:
        yaml.safe_load(long_bad)
    except yaml.YAMLError as exc:
        long_msg = format_yaml_error(exc, long_bad)
    assert "..." in long_msg
    assert format_yaml_error(yaml.MarkedYAMLError(problem="bad scalar")) == "invalid YAML: bad scalar"
    assert format_yaml_error(yaml.YAMLError("plain error")) == "invalid YAML: plain error"



