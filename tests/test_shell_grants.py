import pytest

from toas.shell_grants import (
    ShellGrantParser,
    ShellScriptCommandSegmenter,
    normalize_shell_grants,
    shell_command_allowed,
    shell_command_decision,
    shell_script_segment_commands,
)


def test_normalize_shell_grants_supports_exact_prefix_and_glob():
    assert normalize_shell_grants(("echo", "prefix:py", "glob:git*")) == ("echo", "prefix:py", "glob:git*")
    assert normalize_shell_grants(("./scripts/check.sh", "/usr/bin/python3", "prefix:./scripts/")) == (
        "./scripts/check.sh",
        "/usr/bin/python3",
        "prefix:./scripts/",
    )


def test_shell_command_allowed_matches_prefix_and_glob():
    grants = ("prefix:py", "glob:git*")
    assert shell_command_allowed("python", grants) is True
    assert shell_command_allowed("git", grants) is True
    assert shell_command_allowed("gitk", grants) is True
    assert shell_command_allowed("rg", grants) is False


def test_shell_command_allowed_matches_path_exact_and_prefix_grants():
    assert shell_command_allowed("./scripts/check.sh", ("./scripts/check.sh",)) is True
    assert shell_command_allowed("./scripts/other.sh", ("./scripts/check.sh",)) is False
    assert shell_command_allowed("/usr/bin/python3", ("/usr/bin/python3",)) is True
    assert shell_command_allowed("./scripts/check.sh", ("prefix:./scripts/",)) is True
    assert shell_command_allowed("./bin/check.sh", ("prefix:./scripts/",)) is False


def test_shell_command_decision_uses_shared_ordered_evaluator():
    decision = shell_command_decision("python", ("prefix:py", "glob:nope*"))

    assert decision.allowed is True
    assert decision.source == "matcher"
    assert decision.prefix == "python"
    assert decision.matcher_index == 0


def test_shell_script_segment_commands_extracts_pipeline_leaders():
    assert shell_script_segment_commands("echo hi | head -1 && wc -c") == ["echo", "head", "wc"]


def test_shell_script_segment_commands_treats_newline_as_command_boundary():
    assert shell_script_segment_commands("echo hi\npython -V") == ["echo", "python"]


def test_shell_script_segment_commands_preserves_quoted_newlines_and_heredoc_bodies():
    assert shell_script_segment_commands('printf "one\ntwo"\necho done') == ["printf", "echo"]
    assert shell_script_segment_commands("cat <<'EOF'\none\ntwo\nEOF\npython -V") == ["cat", "python"]


def test_shell_script_segment_commands_handles_incomplete_tail_and_unterminated_quotes():
    assert shell_script_segment_commands('echo "one\ntwo') == []
    assert shell_script_segment_commands("echo one \\\ntwo") == ["echo"]


def test_shell_script_segment_commands_skips_control_words_and_assignment_prefixes():
    assert shell_script_segment_commands("for x in 1; do echo hi; done") == ["echo"]
    assert shell_script_segment_commands("if true; then echo hi; fi") == ["true", "echo"]
    assert shell_script_segment_commands("FOO=bar echo hi") == ["echo"]
    assert shell_script_segment_commands("FOO=bar python -V") == ["python"]


def test_normalize_shell_grants_rejects_invalid_entry():
    with pytest.raises(ValueError, match="invalid exact grant"):
        normalize_shell_grants(("bad grant",))


def test_parse_and_normalize_shell_grants_cover_edge_branches():
    # parse_shell_grant empty text branch
    with pytest.raises(ValueError, match="empty grant"):
        normalize_shell_grants(("   ",))

    # invalid prefix/glob branches
    with pytest.raises(ValueError, match="invalid prefix grant"):
        normalize_shell_grants(("prefix:bad token",))
    with pytest.raises(ValueError, match="invalid glob grant"):
        normalize_shell_grants(("glob:   ",))

    # normalization skips non-string entries and de-dupes
    out = normalize_shell_grants(("echo", "echo", 123, "prefix:py"))  # type: ignore[arg-type]
    assert out == ("echo", "prefix:py")


def test_shell_command_allowed_exact_branch_and_script_empty_branches():
    grants = ("echo",)
    assert shell_command_allowed("echo", grants) is True
    assert shell_command_allowed("echox", grants) is False

    assert shell_script_segment_commands("   ") == []
    assert shell_script_segment_commands("# comment only") == []


def test_shell_grant_parser_functor_matches_existing_parse_behavior():
    parser = ShellGrantParser()
    grant = parser(" prefix:py ")
    assert grant.kind == "prefix"
    assert grant.raw == "prefix:py"


def test_shell_script_command_segmenter_functor_extracts_pipeline_leaders():
    segmenter = ShellScriptCommandSegmenter()
    assert segmenter("echo hi | head -1 && wc -c") == ["echo", "head", "wc"]


def test_shell_script_segmenter_ignores_unquoted_posix_grouping():
    segmenter = ShellScriptCommandSegmenter()
    assert segmenter("{ echo hi; ls; }") == ["echo", "ls"]
    assert segmenter("(echo hi && pwd)") == ["echo", "pwd"]
    assert segmenter('"{" arg') == ["{"]
