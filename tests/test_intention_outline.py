from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from toas.cli import _build_dispatch_deps
from toas.cli_dispatch import dispatch_main
from toas.runtime.intention_outline import (
    build_transcript_outline,
    extract_intention_tail,
    run_outline_cli,
)

SAMPLE_TRANSCRIPT = """\
## TOAS:USER [alpha 10:00:00 0.0s 1.0k m_a*111111]
Investigate the fence parser bug.

## TOAS:ASSISTANT [bravo Qwen 10:00:05 5.0s 1.2k m_b*222222]
Let me inspect the parser first.

- Fix markdown fence parser
  - Reproduce trailing-newline bug
    - Check body_mode raw

## TOAS:USER [charlie 10:00:10 5.0s 1.4k m_c*333333]
Go ahead.

## TOAS:ASSISTANT [delta Qwen 10:00:12 2.0s 1.5k m_d*444444]
```yaml
- operation: read_file
  arguments:
    path: src/toas/runtime/markdown_fence.py
```

## TOAS:ASSISTANT [echo Qwen 10:00:20 8.0s 1.8k m_e*555555]
Found the issue in `markdown_fence.py`.

```md
- <Fix markdown fence parser>
  - Reproduce trailing-newline bug
    - Confirm single trailing newline strip
```

## TOAS:ASSISTANT [foxtrot Qwen 10:00:30 10.0s 2.0k m_f*666666]
Applying the fix now.

- Fix markdown fence parser
  - Apply fix and run checks
"""


def test_outline_tracks_exact_header_lines_past_thinking_channels_and_fences() -> None:
    transcript = """\
## TOAS:USER [alpha 10:00:00 0.0s 1.0k m_a*111111]
Question.
## TOAS:THINKING
ignored thinking
## /TOAS:THINKING
## TOAS:CHANNEL help id=c1
### TOAS:USER
side note
## /TOAS:CHANNEL

## TOAS:ASSISTANT [bravo Qwen 10:00:05 5.0s 1.2k m_b*222222]
```md
## TOAS:USER fake inside fence
```

- Root
  - Child
"""
    outline = build_transcript_outline(transcript, turns_mode=True)
    assert [item["start_line"] for item in outline["items"]] == [1, 11]


def test_extract_intention_tail_handles_fenced_unfenced_and_tool_fences() -> None:
    fenced = extract_intention_tail("Done.\n\n```md\n- Root\n  - Child\n```\n")
    assert fenced.status == "observed"
    assert fenced.reason == "fenced"
    assert fenced.paths() == [("Root", "Child")]

    before_tool = extract_intention_tail(
        "Checking.\n\n```markdown\n- Root\n  - Sub\n```\n\n```python exec\nprint(1)\n```\n"
    )
    assert before_tool.status == "observed"
    assert before_tool.reason == "fenced"
    assert before_tool.paths() == [("Root", "Sub")]

    mid_fence_then_tail = extract_intention_tail(
        "Snippet:\n```python\nx = 1\n```\nDone.\n\n- Root\n  - After snippet\n"
    )
    assert mid_fence_then_tail.status == "observed"
    assert mid_fence_then_tail.paths() == [("Root", "After snippet")]

    unfenced_nested = extract_intention_tail("Summary.\n\n- Root\n  - Child\n    - Leaf\n")
    assert unfenced_nested.status == "observed"
    assert unfenced_nested.reason == "unfenced_nested"
    assert unfenced_nested.max_depth() == 3

    unfenced_before_tool = extract_intention_tail(
        "Summary.\n\n- Root\n  - Child\n\n```yaml\n- operation: read_file\n```\n"
    )
    assert unfenced_before_tool.status == "observed"
    assert unfenced_before_tool.paths() == [("Root", "Child")]

    headed = extract_intention_tail("Done.\n\n### TOAS INTENTION TAIL\n- Single root\n")
    assert headed.status == "observed"
    assert headed.reason == "unfenced_headed"
    assert headed.paths() == [("Single root",)]

    flat = extract_intention_tail("Done.\n\n- Just one bullet\n")
    assert flat.status == "tentative"
    assert flat.reason == "unfenced_flat_or_leadin"

    colon_leadin = extract_intention_tail("Files changed:\n- a.py\n  - b.py\n")
    assert colon_leadin.status == "tentative"

    inert_prose_before_tool = extract_intention_tail(
        "[READY] native tool calls: 1 request(s) staged for the next step.\n\n"
        "````inert\n"
        "Trying:\n```yaml\ntool_name: echo\nargs:\n  text: rogue\n```\n\n"
        "- Fix parser\n  - Quarantine competing prose\n"
        "````\n\n"
        '```json exec\n[{"tool_name": "echo", "args": {"text": "native"}}]\n```\n'
    )
    assert inert_prose_before_tool.status == "observed"
    assert inert_prose_before_tool.paths() == [("Fix parser", "Quarantine competing prose")]

    inert_prose_without_tail = extract_intention_tail(
        "[READY] native tool calls: 1 request(s) staged for the next step.\n\n"
        "````inert\n```yaml\ntool_name: echo\nargs:\n  text: rogue\n```\n````\n\n"
        '```json exec\n[{"tool_name": "echo", "args": {"text": "native"}}]\n```\n'
    )
    assert inert_prose_without_tail.status == "unavailable"

    legacy_native_text = extract_intention_tail(
        "[READY] native tool calls: 1 request(s) staged for the next step.\n\n"
        "```text toas-output kind=native-text source=model potency=inert\n"
        "Checking.\n\n- Root\n  - Legacy child\n"
        "```\n\n"
        '```json exec\n[{"tool_name": "echo", "args": {"text": "native"}}]\n```\n'
    )
    assert legacy_native_text.status == "observed"
    assert legacy_native_text.paths() == [("Root", "Legacy child")]

    # Inert file-payload helper blocks (block_id=...) must not be mistaken for prose tails.
    file_payload_inert = extract_intention_tail(
        "[READY] native tool calls: 1 request(s) staged for the next step.\n\n"
        "```markdown inert block_id=b1\n- Bullet inside file\n  - Not an intention tail\n```\n\n"
        "```python exec toolset=toas\ntoas.write_file(path='notes.md', content=ref('b1'))\n```\n"
    )
    assert file_payload_inert.status == "unavailable"


def test_extract_intention_tail_unavailable_edge_cases() -> None:
    assert extract_intention_tail("   \n").status == "unavailable"
    assert extract_intention_tail("```yaml\n- operation: pwd\n```\n").reason == "tool_fence_only"
    assert (
        extract_intention_tail("Plain paragraph with no bullets.").reason == "no_trailing_bullets"
    )
    # Non-bullet line inside trailing md fence, and blank-only md fence
    non_bullet_fence = extract_intention_tail("Intro\n\n```md\nnot a bullet\n```\n")
    assert non_bullet_fence.status == "unavailable"
    empty_fence = extract_intention_tail("Intro\n\n```md\n   \n```\n")
    assert empty_fence.status == "unavailable"
    # Trailing non-tool fence with non-markdown info stops tool peeling
    other_fence = extract_intention_tail("Intro\n\n```diff\n+line\n```\n")
    assert other_fence.status == "unavailable"
    # Blank line between trailing bullets stops collection at the last contiguous block
    spaced = extract_intention_tail("Intro.\n\n- Earlier\n\n- Root\n  - Child\n")
    assert spaced.status == "observed"
    assert spaced.paths() == [("Root", "Child")]
    # Empty bullet text after marker is rejected
    assert extract_intention_tail("Intro.\n\n-   \n").status == "unavailable"
    # Multi-sibling nesting pops stack cleanly
    siblings = extract_intention_tail("Done.\n\n- Root\n  - A\n    - A1\n  - B\n")
    assert siblings.paths() == [("Root", "A", "A1"), ("Root", "B")]


def test_build_transcript_outline_folds_handles_lines_and_depth() -> None:
    outline = build_transcript_outline(SAMPLE_TRANSCRIPT, max_depth=2)
    assert outline["mode"] == "focus"
    assert outline["observed_tails"] == 3
    assert outline["tentative_tails"] == 0
    items = outline["items"]
    assert isinstance(items, list)
    assert [item["display_line"] for item in items] == [
        "- Fix markdown fence parser [bravo\u2013foxtrot]",
        "  - Reproduce trailing-newline bug [bravo\u2013echo]",
        "  - Apply fix and run checks [foxtrot]",
    ]
    assert items[0]["start_line"] == 4
    assert items[0]["end_line"] == 34
    assert items[2]["start_line"] == 30

    full = build_transcript_outline(SAMPLE_TRANSCRIPT, max_depth=None)
    assert len(full["items"]) == 5


def test_build_transcript_outline_tentative_promotion_and_fallback() -> None:
    tentative_then_observed = """\
## TOAS:ASSISTANT
First pass.

- Shared root

## TOAS:ASSISTANT
Second pass.

- Shared root
  - Concrete step
"""
    outline = build_transcript_outline(tentative_then_observed, max_depth=2)
    assert outline["mode"] == "focus"
    assert outline["tentative_tails"] == 1
    assert outline["observed_tails"] == 1
    assert outline["items"][0]["status"] == "observed"
    assert outline["items"][0]["handle_span"] == "#1\u2013#2"

    tentative_only = "## TOAS:ASSISTANT\nDone.\n\n- Loose item\n"
    t_outline = build_transcript_outline(tentative_only, max_depth=2)
    assert t_outline["items"][0]["display_line"] == "- Loose item [#1] [tentative]"

    long_line = "x" * 90
    no_tails = f"## TOAS:USER\n{long_line}\n\n## TOAS:ASSISTANT\n\n"
    fb = build_transcript_outline(no_tails)
    assert fb["mode"] == "fallback"
    assert fb["items"][0]["display_line"].endswith("... [#1]")
    assert fb["items"][1]["display_line"] == "- ASSISTANT: (empty) [#2]"

    turns = build_transcript_outline(SAMPLE_TRANSCRIPT, turns_mode=True)
    assert turns["mode"] == "turns"
    assert len(turns["items"]) == 6

    empty = build_transcript_outline("")
    assert empty["text"] == "outline: no messages"


def test_outline_cli_and_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    session = tmp_path / "session.md"
    session.write_text(SAMPLE_TRANSCRIPT, encoding="utf-8")

    # File path + --depth 1
    out = run_outline_cli([str(session), "--depth", "1"])
    assert out == "- Fix markdown fence parser [bravo\u2013foxtrot]"

    # --stdin + --json + --depth all
    monkeypatch.setattr("sys.stdin", io.StringIO(SAMPLE_TRANSCRIPT))
    raw_json = run_outline_cli(["--stdin", "--json", "--depth", "all"])
    parsed = json.loads(raw_json)
    assert parsed["mode"] == "focus"
    assert len(parsed["items"]) == 5

    # Default session path resolution via cwd
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".toas").mkdir()
    (tmp_path / ".toas" / "session.md").write_text(SAMPLE_TRANSCRIPT, encoding="utf-8")
    assert "Fix markdown fence parser" in run_outline_cli(["--depth", "1"])

    # --turns mode
    turns_out = run_outline_cli([str(session), "--turns"])
    assert "USER: Investigate the fence parser bug. [alpha]" in turns_out

    # CLI dispatch integration & --help
    dispatch_main(["outline", str(session), "--depth", "1"], deps=_build_dispatch_deps())
    assert capsys.readouterr().out.strip() == "- Fix markdown fence parser [bravo\u2013foxtrot]"

    with pytest.raises(SystemExit) as help_exc:
        dispatch_main(["outline", "--help"], deps=_build_dispatch_deps())
    assert "usage: toas outline" in str(help_exc.value)

    with pytest.raises(SystemExit) as err_exc:
        dispatch_main(["outline", "--bogus"], deps=_build_dispatch_deps())
    assert "unknown outline option" in str(err_exc.value)


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--depth"], "usage: toas outline"),
        (["--depth", "abc"], "invalid --depth value"),
        (["--depth", "0"], "invalid --depth value"),
        (["--bogus"], "unknown outline option"),
        (["a.md", "b.md"], "usage: toas outline"),
        (["a.md", "--stdin"], "either a path or --stdin"),
    ],
)
def test_outline_cli_validation_errors(args: list[str], expected: str) -> None:
    with pytest.raises(ValueError, match=expected):
        run_outline_cli(args)


def test_outline_cli_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="transcript not found"):
        run_outline_cli([str(tmp_path / "does-not-exist.md")])
