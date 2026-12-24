import pytest

from toas.tools_cluster.file_match_ops import (
    INFERRED_INDENT_GROUP,
    best_equal_length_region,
    replace_block_mismatch_diagnostics,
    replace_block_pattern,
    uniform_indent_block_pattern,
)


def test_replace_block_pattern_modes():
    assert replace_block_pattern("a\n\nb\n", "strict").search("a\n\nb\n")
    assert replace_block_pattern("a\n\nb\n", "default").search("a\n\nb\n")
    assert replace_block_pattern("a b", "lax").search("a    b")
    with pytest.raises(RuntimeError, match="match_mode must be one of strict, default, lax"):
        replace_block_pattern("x", "weird")


def test_uniform_indent_block_pattern_captures_exact_added_prefix():
    pattern = uniform_indent_block_pattern("first\n\n  second\n")

    assert pattern is not None
    match = pattern.search("before\n \tfirst\n   \n \t  second\nafter\n")
    assert match is not None
    assert match.group(INFERRED_INDENT_GROUP) == " \t"
    assert match.group(0) == " \tfirst\n   \n \t  second\n"


def test_uniform_indent_block_pattern_rejects_nonuniform_or_non_line_prefixes():
    pattern = uniform_indent_block_pattern("first\n    second\n")

    assert pattern is not None
    assert pattern.search("    first\n      second\n") is None
    assert pattern.search("prefix first\n        second\n") is None
    assert uniform_indent_block_pattern("\n  \n") is None


def test_replace_block_mismatch_diagnostics_contains_overlap_hints():
    out = replace_block_mismatch_diagnostics("foo\nbar\n", "foo\nbaz\n")
    assert "search chars=" in out
    assert "closest overlap:" in out


def test_replace_block_mismatch_diagnostics_newline_mismatch_and_none_overlap():
    out = replace_block_mismatch_diagnostics("foo\r\nbar\r\n", "zzz\n")
    assert "newline style mismatch" in out

    out2 = replace_block_mismatch_diagnostics("", "abc")
    assert "closest overlap: none" in out2


def test_best_equal_length_region_edge_cases():
    assert best_equal_length_region("", "abc") is None
    assert best_equal_length_region("abc", "") is None
    out = best_equal_length_region("abc", "abcdef")
    assert out == {
        "start": 0,
        "end": 3,
        "text": "abc",
        "similarity": 2 / 3,
        "exhausted_budget": False,
        "candidates_considered": 1,
    }


def test_best_equal_length_region_end_window_beats_sampled_windows():
    search = "Z" * 20
    content = ("A" * 4000) + search
    out = best_equal_length_region(content, search)
    assert out is not None
    assert out["start"] == len(content) - len(search)


def test_best_equal_length_region_end_window_improves_ratio():
    search = "abcz"
    content = ("wxyz" * 600) + "abcz"
    out = best_equal_length_region(content, search)
    assert out is not None
    assert out["text"] == "abcz"


def test_best_equal_length_region_explicit_end_fallback_path(monkeypatch):
    class _FakeMatcher:
        def __init__(self, *, a, b, autojunk):
            self._b = b

        def ratio(self):
            # Simulate sampled windows all scoring lower than the final window.
            return 1.0 if self._b == "Z" else 0.2

    monkeypatch.setattr("toas.tools_cluster.file_match_ops.SequenceMatcher", _FakeMatcher)
    # total_windows=6000 -> stride=2, sampled starts are even; end_start=5999 is unsampled.
    out = best_equal_length_region("A" * 5999 + "Z", "Z")
    assert out is not None
    assert out["start"] == 5999


def test_replace_block_mismatch_diagnostics_renders_full_diff_without_spilling(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    from toas.tools_cluster.rendering import shape_result_content

    content_lines = [f"line_{i:03d}_common_payload_text" for i in range(60)]
    search_lines = [
        f"line_{i:03d}_changed_paylod_text" if i % 2 == 0 else f"line_{i:03d}_common_payload_text"
        for i in range(60)
    ]
    content = "\n".join(content_lines) + "\n"
    search_block = "\n".join(search_lines) + "\n"

    diag = replace_block_mismatch_diagnostics(content, search_block)
    assert "lines 1-60" in diag
    assert "-line_058_changed_paylod_text" in diag

    rendered = shape_result_content(
        {
            "ok": False,
            "tool_name": "replace_block",
            "error": f"tool replace_block found no matches\n{diag}",
        },
    )
    assert "[ERROR] replace_block:" in rendered
    assert "best-window diff:" in rendered
    assert "-line_058_changed_paylod_text" in rendered
    assert "Output exceeded threshold" not in rendered


def test_replace_block_mismatch_diagnostics_bounds_large_overlap(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from toas.tools_cluster.rendering import shape_result_content

    prefix = "".join(f"seg{i:04d}_" for i in range(600))
    content = f"{prefix}\nactual_tail\n"
    search_block = f"{prefix}\nexpected_tail\n"

    diag = replace_block_mismatch_diagnostics(content, search_block)
    assert "file context near overlap:" in diag
    context_line = next(
        line for line in diag.splitlines() if line.startswith("file context near overlap:")
    )
    assert len(context_line) < 200

    rendered = shape_result_content(
        {
            "ok": False,
            "tool_name": "replace_block",
            "error": f"tool replace_block found no matches\n{diag}",
        },
    )
    assert "Output exceeded threshold" not in rendered
