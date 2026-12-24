import sys

import pytest

from toas.shell_grants import (
    ShellGrantParser,
    ShellScriptCommandSegmenter,
    normalize_shell_grants,
    segment_shell_script,
    shell_command_allowed,
    shell_command_decision,
    shell_script_segment_commands,
    shell_tokens,
)


def test_normalize_shell_grants_supports_exact_prefix_and_glob():
    assert normalize_shell_grants(("echo", "prefix:py", "glob:git*")) == (
        "echo",
        "prefix:py",
        "glob:git*",
    )
    assert normalize_shell_grants(
        ("./scripts/check.sh", "/usr/bin/python3", "prefix:./scripts/")
    ) == (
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
    assert shell_script_segment_commands("cat <<'EOF'\none\ntwo\nEOF\npython -V") == [
        "cat",
        "python",
    ]


def test_shell_script_segment_commands_handles_incomplete_tail_and_unterminated_quotes():
    assert shell_script_segment_commands('echo "one\ntwo') == []
    assert shell_script_segment_commands("echo one \\\ntwo") == ["echo"]


def test_shell_script_segment_commands_skips_control_words_and_assignment_prefixes():
    assert shell_script_segment_commands("for x in 1; do echo hi; done") == ["echo"]
    assert shell_script_segment_commands("if true; then echo hi; fi") == ["true", "echo"]
    assert shell_script_segment_commands("FOO=bar echo hi") == ["echo"]
    assert shell_script_segment_commands("FOO=bar python -V") == ["python"]


def test_normalize_shell_grants_allows_shell_test_tokens_and_rejects_invalid_entry():
    assert normalize_shell_grants(("[", "[[", "test")) == ("[", "[[", "test")
    assert shell_command_allowed("[", ("[",))
    assert shell_command_allowed("[[", ("[[",))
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


def test_segment_shell_script_distinguishes_empty_ok_and_parse_error():
    assert segment_shell_script("   ").status == "empty"
    assert segment_shell_script("# comment only").status == "empty"
    assert segment_shell_script("FOO=bar").status == "empty"

    ok = segment_shell_script("echo hi | head -1")
    assert ok.status == "ok"
    assert ok.commands == ("echo", "head")
    assert ok.error is None

    err_dq = segment_shell_script('echo "one\ntwo')
    assert err_dq.status == "parse_error"
    assert err_dq.commands == ()
    assert err_dq.error is not None and "shell_tokens: unclosed double quote" in err_dq.error

    err_sq = segment_shell_script("echo 'unterminated")
    assert err_sq.status == "parse_error"
    assert err_sq.error is not None and "shell_tokens: unclosed single quote" in err_sq.error

    err_sub = segment_shell_script("echo $(wc -l")
    assert err_sub.status == "parse_error"
    assert (
        err_sub.error is not None and "shell_tokens: unclosed command substitution" in err_sub.error
    )


def test_segment_shell_script_handles_nested_quotes_and_escaped_prose():
    nested = 'echo "count: $(wc -l < "$f")"'
    assert segment_shell_script(nested).commands == ("echo",)

    # Regression from session-261212-1018 (papa-3): escaped double quotes inside
    # double-quoted --intent prose must not desync quoting and turn "; mode B" into a command.
    mint_call = (
        "uv run python .agents/skills/record-task/scripts/mint_task.py \\\n"
        '  --title "test" \\\n'
        "  --intent \"shlex.shlex with punctuation_chars='|&;()' does not re-enter quoting inside $(). "
        'Scripts like echo \\"count: $(wc -l < \\"$f\\")\\" produce a lex failure. '
        "Mode A converts this to a hard reject with 'could not parse command segments'; "
        'mode B silently bypasses checks." \\\n'
        "  --kind bugfix"
    )
    assert segment_shell_script(mint_call).commands == ("uv",)

    # Also exercise nested command substitution, escapes, and single quotes inside $(...).
    deep = 'echo "outer $(printf \'%s\' \\"$(date)\\") done"\n# trailing comment\nls'
    assert segment_shell_script(deep).commands == ("echo", "ls")
    assert segment_shell_script("echo $(foo \\; bar) && pwd").commands == ("echo", "pwd")
    assert segment_shell_script("echo foo\\ bar || ls\n# comment\necho end").commands == (
        "echo",
        "ls",
        "echo",
    )
    assert shell_tokens("echo a # comment\nls") == ["echo", "a", "ls"]


def test_shell_tokens_and_segmenter_strip_posix_line_continuations():
    assert shell_tokens("echo a && \\\n  echo b") == ["echo", "a", "&&", "echo", "b"]
    assert shell_tokens("echo a | \\\n  grep a") == ["echo", "a", "|", "grep", "a"]
    assert shell_tokens("echo a && \\\necho b") == ["echo", "a", "&&", "echo", "b"]
    assert shell_tokens("echo a \\\n  b") == ["echo", "a", "b"]
    assert shell_tokens("ec\\\nho hi") == ["echo", "hi"]
    assert shell_tokens("echo a && \\\r\n  echo b") == ["echo", "a", "&&", "echo", "b"]
    assert shell_tokens("ec\\\r\nho hi") == ["echo", "hi"]
    assert shell_tokens("echo a\\\\\necho b") == ["echo", "a\\\\", "echo", "b"]

    assert segment_shell_script("echo a && \\\n  echo b").commands == ("echo", "echo")
    assert segment_shell_script("echo a | \\\n  grep a").commands == ("echo", "grep")
    assert segment_shell_script("if true; then \\\n  echo hi\nfi").commands == ("true", "echo")
    assert segment_shell_script("\\\necho hi").commands == ("echo",)
    assert segment_shell_script("echo a && \\\n  python -V").commands == ("echo", "python")


def test_shell_grants_accept_windows_drive_and_backslash_paths():
    win_py = r"D:\a\toas\toas\.venv\Scripts\python.exe"
    win_fwd = "C:/Python312/python.exe"
    cmake_win = r"C:\Program Files\CMake\bin\cmake.exe"
    cmake_fwd = "C:/Program Files/CMake/bin/cmake.exe"
    cmake_msys = "/c/Program Files/CMake/bin/cmake.exe"
    make_x86 = r"C:\Program Files (x86)\GnuWin32\bin\make.exe"
    make_msys = "/c/Program Files (x86)/GnuWin32/bin/make.exe"
    unc_tool = r"\\server\share\Program Files\tool.exe"
    unc_fwd = "//server/share/Program Files/tool.exe"
    short_tool = r"C:\Users\RUNNER~1\AppData\Local\Temp\tool.exe"

    assert shell_command_allowed(win_py, [win_py]) is True
    assert shell_command_allowed(win_fwd, [win_fwd]) is True
    assert shell_command_allowed(win_py, ["prefix:D:\\a\\toas\\"]) is True
    assert shell_command_allowed(cmake_fwd, [cmake_win]) is True
    assert shell_command_allowed(cmake_msys, [cmake_win]) is True
    assert shell_command_allowed(cmake_win, [cmake_msys]) is True
    assert shell_command_allowed(make_msys, [make_x86]) is True
    assert shell_command_allowed(cmake_msys.lower(), [r"prefix:C:\Program Files\CMake\\"]) is True
    assert shell_command_allowed(cmake_win, ["prefix:/c/Program Files/"]) is True
    assert shell_command_allowed(cmake_msys, [r"glob:C:\Program Files*\cmake.exe"]) is True
    assert shell_command_allowed(cmake_win, ["glob:/c/Program Files/*/cmake.exe"]) is True
    assert shell_command_allowed(unc_fwd, [unc_tool]) is True
    assert shell_command_allowed(short_tool, [short_tool]) is True
    assert (
        shell_command_allowed(
            r"C:\Program Files (x86)\Tool\tool.exe", ["prefix:C:\\Program Files\\"]
        )
        is False
    )
    assert (
        shell_command_allowed(
            "/c/Program Files/Tool/tool.exe", [r"C:\Program Files\Tool\other.exe"]
        )
        is False
    )

    # Preserve strict validation for non-path tokens, POSIX space paths, colons, and metacharacters.
    for bad in (
        "foo:bar",
        r"C:\foo:bar",
        "foo(bar)",
        "./my scripts/check.sh",
        "/opt/my dir/tool",
        r"C:\Program Files\foo;bar",
        r"C:\Program Files\foo|bar",
        r"C:\Program Files\foo&bar",
        r"C:\Program Files\$(id)",
        "C:\\Program Files\\foo`id`",
    ):
        with pytest.raises(ValueError, match="invalid exact grant"):
            normalize_shell_grants((bad,))

    # Case-sensitive on POSIX hosts; case-insensitive on Windows hosts.
    win32 = sys.platform == "win32"
    assert shell_command_allowed("/c/my/tool", ["/c/my/tool"]) is True
    assert shell_command_allowed("/c/MY/TOOL", ["/c/my/tool"]) is win32
    assert shell_command_allowed("/c/my/tool", ["glob:/c/*"]) is True
    assert shell_command_allowed("./SCRIPTS/check.sh", ["./scripts/check.sh"]) is win32


def test_shell_grants_windows_relative_backslash_and_segmenter(monkeypatch):
    import toas.shell_grants as shell_grants

    segmenter = ShellScriptCommandSegmenter()
    assert segmenter(r'"C:\Program Files (x86)\GnuWin32\bin\make.exe" all') == [
        r"C:\Program Files (x86)\GnuWin32\bin\make.exe"
    ]
    assert segmenter(r'"/c/Program Files/CMake/bin/cmake.exe" --version') == [
        "/c/Program Files/CMake/bin/cmake.exe"
    ]
    assert (
        shell_command_allowed(
            segmenter(r'"C:\Program Files (x86)\GnuWin32\bin\make.exe" all')[0],
            ["/c/Program Files (x86)/GnuWin32/bin/make.exe"],
        )
        is True
    )

    monkeypatch.setattr(shell_grants, "_WINDOWS", True)
    assert shell_command_allowed(r".\scripts\check.bat", ["./scripts/check.bat"]) is True


@pytest.mark.parametrize(
    "script, commands",
    [
        ("cat <<'EOF'\ndrop; bogus\nit's literal $(bogus)\nEOF\necho end", ("cat", "echo")),
        ("cat<<-'EOF'\n\tit’s literal\n\tEOF\npython -V", ("cat", "python")),
        ('cat <<"E O F"\n\'unmatched\nE O F', ("cat",)),
        ("cat <<'A' <<'B' # comment\nB\nA\ndrop; bogus\nB\npython -V", ("cat", "python")),
        ("cat <<'EOF' ; bogus\nbody\nEOF", ("cat", "bogus")),
        ("cat <<'EOF' | head -1\nbody\nEOF", ("cat", "head")),
        ("cat <<'EOF' |\nbody\nEOF\nhead -1", ("cat", "head")),
        ("cat <<'EOF' &&\nbody\nEOF\nbogus", ("cat", "bogus")),
        ("cat <<'EOF' 2>&1\nbody\nEOF", ("cat",)),
        ("cat <<'EOF' &>out\nbody\nEOF", ("cat",)),
        ("cat <<'EOF' & bogus\nbody\nEOF", ("cat", "bogus")),
        ("cat <<'EOF' |& bogus\nbody\nEOF", ("cat", "bogus")),
        ("<<'EOF' cat\nbody\nEOF", ("cat",)),
        ("cat <<EOF\nplain text $HOME ${name}\nEOF", ("cat",)),
        ("cat <<'EOF' \\\n  >out\nbody\nEOF", ("cat",)),
        ("cat <<'EOF'\nEOF \nnot the end\nEOF", ("cat",)),
        ("cat <<< 'hello' && echo ok", ("cat", "echo")),
        ("echo '<<EOF' # literal\necho done", ("echo", "echo")),
    ],
)
def test_segment_shell_script_consumes_heredocs_in_lexical_order(script, commands):
    assert segment_shell_script(script).commands == commands


@pytest.mark.parametrize(
    "script, diagnostic",
    [
        ("cat <<'EOF'\nbody", "unterminated heredoc"),
        ("cat <<'EOF'\nEOF ", "unterminated heredoc"),
        ("cat <<'EOF'", "unterminated heredoc"),
        ("cat <<'EOF' && echo ok # comment", "unterminated heredoc"),
        ("cat <<'A' <<'B'\nA\n", "unterminated heredoc"),
        ("cat <<EOF\n$(bogus)\nEOF", "expanding heredoc"),
        ("cat <<EOF\nfoo\\\nEOF", "expanding heredoc"),
        ("cat <<'E'OF\nEOF", "unsupported heredoc delimiter"),
    ],
)
def test_segment_shell_script_rejects_ambiguous_or_incomplete_heredocs(script, diagnostic):
    result = segment_shell_script(script)
    assert result.status == "parse_error"
    assert not result.commands
    assert result.error is not None and diagnostic in result.error
