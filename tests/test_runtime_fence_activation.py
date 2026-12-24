from __future__ import annotations

from toas.runtime.fence_activation import (
    body_marker_timeout_target,
    classify_fence_activation,
    resolve_fence_activation_tokens,
    resolve_fence_body_text,
)
from toas.runtime.markdown_fence import scan_markdown_fences


def _fence(info: str):
    return scan_markdown_fences(f"```{info}\nbody\n```")[0]


def test_classify_fence_activation_accepts_registered_exec_language_alias():
    result = classify_fence_activation(_fence("sh exec"))

    assert result.status == "active"
    assert result.language == "bash"
    assert result.predicate == "explicit-exec"


def test_classify_fence_activation_defaults_structured_toolset_and_accepts_explicit_toas():
    implicit = classify_fence_activation(_fence("json exec"))
    explicit = classify_fence_activation(_fence("yaml exec toolset=toas"))

    assert implicit.toolset == "toas"
    assert explicit.status == "active"
    assert explicit.toolset == "toas"


def test_classify_fence_activation_rejects_unknown_structured_toolset():
    result = classify_fence_activation(_fence("json exec toolset=other"))

    assert result.status == "unsupported"


def test_classify_fence_activation_rejects_duplicate_unknown_and_empty_attributes():
    duplicate = classify_fence_activation(_fence("json exec toolset=toas toolset=toas"))
    unknown = classify_fence_activation(_fence("json exec mystery=value"))
    empty = classify_fence_activation(_fence("json exec toolset="))

    assert duplicate.reason == "activation form repeats an attribute"
    assert unknown.reason == "activation form has unknown attributes"
    assert empty.reason == "toolset value is empty"


def test_classify_fence_activation_rejects_blank_info_tokens():
    result = classify_fence_activation(_fence('json exec runtime="unterminated'))

    assert result.status == "inert"


def test_classify_fence_activation_leaves_ordinary_fence_inert():
    result = classify_fence_activation(_fence("yaml"))

    assert result.status == "inert"
    assert result.predicate == "none"


def test_classify_fence_activation_explicit_inert_wins():
    result = classify_fence_activation(_fence("yaml inert"))

    assert result.status == "inert"
    assert result.predicate == "explicit-inert"


def test_classify_fence_activation_rejects_unknown_or_ambiguous_exec_forms():
    unknown = classify_fence_activation(_fence("ruby exec"))
    extra = classify_fence_activation(_fence("bash exec extra"))

    assert unknown.status == "unsupported"
    assert extra.status == "unsupported"


def test_classify_fence_activation_allows_unknown_language_with_explicit_runtime():
    result = classify_fence_activation(_fence("bc exec runtime=bc"))

    assert result.status == "active"
    assert result.language == "bc"
    assert result.predicate == "explicit-runtime"


def test_classify_fence_activation_keeps_unknown_language_without_runtime_unsupported():
    result = classify_fence_activation(_fence("bc exec"))

    assert result.status == "unsupported"


def test_classify_fence_activation_treats_output_and_missing_structure_as_inert_or_malformed():
    output = classify_fence_activation(_fence("toas-output"))
    malformed = classify_fence_activation(None)

    assert output.status == "inert"
    assert malformed.status == "malformed"


def test_classify_fence_activation_accepts_pure_write_fence():
    result = classify_fence_activation(_fence("python write path=src/example.py"))
    assert result.status == "active"
    assert result.language == "python"
    assert result.predicate == "explicit-write"
    assert result.path == "src/example.py"
    assert result.has_write is True
    assert result.has_exec is False


def test_classify_fence_activation_pure_write_is_open_over_unregistered_languages():
    result = classify_fence_activation(_fence("rust write path=src/main.rs"))
    assert result.status == "active"
    assert result.language == "rust"
    assert result.predicate == "explicit-write"
    assert result.path == "src/main.rs"
    assert result.has_write is True
    assert result.has_exec is False


def test_classify_fence_activation_accepts_composite_write_and_exec():
    result = classify_fence_activation(_fence("python write path=scripts/migrate.py exec"))
    assert result.status == "active"
    assert result.language == "python"
    assert result.predicate == "explicit-write-exec"
    assert result.path == "scripts/migrate.py"
    assert result.has_write is True
    assert result.has_exec is True


def test_classify_fence_activation_rejects_write_without_path_or_empty_path():
    no_path = classify_fence_activation(_fence("python write"))
    empty_path = classify_fence_activation(_fence("python write path="))

    assert no_path.status == "unsupported"
    assert no_path.reason == "write fence requires path attribute"
    assert empty_path.status == "unsupported"
    assert empty_path.reason == "path value is empty"


def test_classify_fence_activation_rejects_repeated_verbs():
    result = classify_fence_activation(_fence("python write write path=foo.py"))
    assert result.status == "unsupported"
    assert result.reason == "activation form repeats a verb"


def test_classify_fence_activation_accepts_io_channels():
    result = classify_fence_activation(
        _fence(
            "python exec stdin=ib_data123 out=artifacts/build.log err=artifacts/build.err append_out=true append_err=false"
        )
    )
    assert result.status == "active"
    assert result.stdin == "ib_data123"
    assert result.out == "artifacts/build.log"
    assert result.err == "artifacts/build.err"
    assert result.append_out is True
    assert result.append_err is False


def test_classify_fence_activation_accepts_io_channels_on_explicit_runtime():
    result = classify_fence_activation(
        _fence(
            "bc exec runtime=bc stdin=input.txt out=output.txt err=error.txt append_out=false append_err=true"
        )
    )
    assert result.status == "active"
    assert result.predicate == "explicit-runtime"
    assert result.stdin == "input.txt"
    assert result.out == "output.txt"
    assert result.err == "error.txt"
    assert result.append_out is False
    assert result.append_err is True


def test_classify_fence_activation_rejects_empty_io_channels():
    empty_stdin = classify_fence_activation(_fence("python exec stdin="))
    empty_out = classify_fence_activation(_fence("python exec out="))
    empty_err = classify_fence_activation(_fence("python exec err="))

    assert empty_stdin.status == "unsupported"
    assert empty_stdin.reason == "stdin value is empty"
    assert empty_out.status == "unsupported"
    assert empty_out.reason == "out value is empty"
    assert empty_err.status == "unsupported"
    assert empty_err.reason == "err value is empty"


def test_classify_fence_activation_validates_append_flags():
    no_out = classify_fence_activation(_fence("python exec append_out=true"))
    no_err = classify_fence_activation(_fence("python exec append_err=true"))
    bad_out = classify_fence_activation(_fence("python exec out=out.txt append_out=maybe"))
    bad_err = classify_fence_activation(_fence("python exec err=err.txt append_err=invalid"))

    assert no_out.status == "unsupported"
    assert no_out.reason == "append_out requires out attribute"
    assert no_err.status == "unsupported"
    assert no_err.reason == "append_err requires err attribute"
    assert bad_out.status == "unsupported"
    assert bad_out.reason == "append_out must be true or false"
    assert bad_err.status == "unsupported"
    assert bad_err.reason == "append_err must be true or false"


def test_classify_fence_activation_accepts_spill_bound_attributes_on_script_lanes():
    for header in (
        "bash exec max_lines=200 max_bytes=10000 max_line_length=80",
        "python exec max_lines=100",
        "powershell exec max_bytes=5000",
        "bc exec runtime=bc max_line_length=120",
        "python write path=app.py exec max_lines=50",
    ):
        result = classify_fence_activation(_fence(header))
        assert result.status == "active", header


def test_classify_fence_activation_rejects_non_toolset_attributes_on_structured_fences():
    for header, expected_lang in (
        ("json exec max_lines=200", "json"),
        ("yaml exec timeout_s=10", "yaml"),
        ("json exec max_lines=bad", "json"),
        ("yaml exec cwd=.", "yaml"),
        ("json write path=data.json exec", "json"),
    ):
        result = classify_fence_activation(_fence(header))
        assert result.status == "unsupported", header
        assert result.language == expected_lang
        assert result.reason.startswith(
            f"structured {expected_lang} fence does not accept header attribute(s):"
        )

    pure_write = classify_fence_activation(_fence("json write path=data.json"))
    assert pure_write.status == "active"
    assert pure_write.has_write is True
    assert pure_write.has_exec is False


def test_replace_fence_activation_and_inert_search_blocks():
    search_only = classify_fence_activation(scan_markdown_fences("```python search\nx = 1\n```")[0])
    labeled = classify_fence_activation(
        scan_markdown_fences("```python block_id=s1\nx = 1\n```")[0]
    )
    active = classify_fence_activation(
        scan_markdown_fences("```python replace path=app.py search=s1\nx = 2\n```")[0]
    )
    no_path = classify_fence_activation(scan_markdown_fences("```python replace\nx = 2\n```")[0])
    empty_search = classify_fence_activation(
        scan_markdown_fences("```python replace path=app.py search=\nx = 2\n```")[0]
    )
    combo = classify_fence_activation(
        scan_markdown_fences("```python replace exec path=app.py\nx = 2\n```")[0]
    )

    assert search_only.status == "inert"
    assert labeled.status == "inert"
    assert active.status == "active"
    assert active.has_replace is True
    assert active.path == "app.py"
    assert active.search == "s1"
    assert no_path.status == "unsupported"
    assert "requires path attribute" in no_path.reason
    assert empty_search.status == "unsupported"
    assert "search value is empty" in empty_search.reason
    assert combo.status == "unsupported"
    assert "cannot be combined" in combo.reason


def test_body_marker_activation_across_prefixes_shebangs_and_crlf():
    cases = [
        ("bash", "# toas: exec\necho hi\n", "bash", {"exec"}),
        ("sh", "#!/usr/bin/env sh\n# toas: exec cwd=sub\necho hi\n", "bash", {"exec"}),
        (
            "python",
            "#!/usr/bin/env python3\r\n# toas: exec timeout_s=5\r\nprint(1)\r\n",
            "python",
            {"exec"},
        ),
        ("rust", "// toas: write path=src/main.rs\nfn main() {}\n", "rust", {"write"}),
        ("sql", "-- toas: exec runtime=sqlite3\nselect 1;\n", "sql", {"exec"}),
        ("json", '// toas: exec\n{"tool_name":"echo","args":{"text":"hi"}}\n', "json", {"exec"}),
        ("yaml", "# toas: exec\ntool_name: echo\nargs:\n  text: hi\n", "yaml", {"exec"}),
    ]
    for info, body, expected_lang, expected_verbs in cases:
        fence = scan_markdown_fences(f"```{info}\n{body}```")[0]
        activation = classify_fence_activation(fence)
        assert activation.status == "active", (info, body)
        assert activation.language == expected_lang
        assert activation.verbs == frozenset(expected_verbs)

    # Empty body or shebang without body marker remains inert
    assert classify_fence_activation(scan_markdown_fences("```bash\n```")[0]).status == "inert"
    assert (
        classify_fence_activation(
            scan_markdown_fences("```bash\n#!/usr/bin/env bash\n```")[0]
        ).status
        == "inert"
    )
    assert (
        classify_fence_activation(
            scan_markdown_fences("```bash\n#!/usr/bin/env bash\necho hi\n```")[0]
        ).status
        == "inert"
    )


def test_body_marker_inert_overrides_conflicts_and_fail_closed_validation():
    for snippet in (
        "```\n# toas: exec\necho hi\n```",
        "```inert\n# toas: exec\necho hi\n```",
        "```toas-output\n# toas: exec\necho hi\n```",
        "```python inert\n# toas: exec\nprint(1)\n```",
        "```python block_id=ib_1\n# toas: exec\nprint(1)\n```",
        "```python source=app.py\n# toas: exec\nprint(1)\n```",
        "```python search\n# toas: exec\nprint(1)\n```",
        "```python path=app.py\n# toas: exec\nprint(1)\n```",
    ):
        fence = scan_markdown_fences(snippet)[0]
        assert classify_fence_activation(fence).status == "inert", snippet
        assert resolve_fence_body_text(fence) == fence.body

    for conflict in (
        "```bash exec\n# toas: exec\necho hi\n```",
        "```python write path=a.py\n# toas: exec\nprint(1)\n```",
        "```python exec\n# toas:\nprint(1)\n```",
    ):
        result = classify_fence_activation(scan_markdown_fences(conflict)[0])
        assert result.status == "unsupported", conflict
        assert "conflicting" in result.reason

    for invalid, expected_fragment in (
        ("```python\n# toas:\nprint(1)\n```", "empty"),
        ("```python\n# toas:   \nprint(1)\n```", "empty"),
        ('```python\n# toas: exec runtime="unterminated\nprint(1)\n```', "malformed"),
        ("```python\n# toas: bogus\nprint(1)\n```", "requires an activation verb"),
        ("```python\n# toas: path=a.py\nprint(1)\n```", "requires an activation verb"),
        ("```python\n# toas: write\nprint(1)\n```", "requires path attribute"),
        ("```python\n# toas: exec mystery=1\nprint(1)\n```", "unknown attributes"),
        ("```ruby\n# toas: exec\nputs 1\n```", "not registered"),
        ("```json\n# toas: exec cwd=.\n{}\n```", "does not accept header attribute"),
    ):
        result = classify_fence_activation(scan_markdown_fences(invalid)[0])
        assert result.status == "unsupported", invalid
        assert expected_fragment in result.reason, (invalid, result.reason)

    plain_inert = scan_markdown_fences("```python\nprint(1)\n```")[0]
    assert resolve_fence_activation_tokens(plain_inert) == ()
    assert resolve_fence_body_text(plain_inert) == "print(1)\n"
    assert body_marker_timeout_target(plain_inert) is None
    assert (
        body_marker_timeout_target(scan_markdown_fences("```python exec\nprint(1)\n```")[0]) is None
    )
    assert resolve_fence_activation_tokens(
        scan_markdown_fences("```python block_id=ib_1\n# toas: exec\n```")[0]
    ) == ("block_id=ib_1",)
