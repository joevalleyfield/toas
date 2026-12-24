#!/usr/bin/env python3
"""Project a Markdown release-note draft from closed tasks and commits since a git tag.

Reads `## Release Note` sections from tasks added under `tasks/closed/` in
`<since_tag>..<to_ref>` and pairs them with `feat`/`fix` commit subjects so the
PM cycle starts from fresh per-closure prose without bloating `tasks/WORKBOARD.md`.
"""

from __future__ import annotations

import argparse
import datetime
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKIP_VALUES = {"none", "n/a", "internal", "chore", "-"}


@dataclass(frozen=True)
class ClosedTaskNote:
    task_id: str
    title: str
    note: str
    kind: str  # "highlight", "fix", or "skip"


def _git(*args: str) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=REPO_ROOT,
        text=True,
    ).strip()


def _latest_tag() -> str | None:
    tags = [
        t
        for t in _git("tag", "--sort=creatordate").splitlines()
        if t and not t.startswith("archive/")
    ]
    return tags[-1] if tags else None


def _extract_h1(lines: list[str], fallback: str) -> str:
    for line in lines:
        s = line.strip()
        if s.startswith("# ") and not s.startswith("## "):
            return s[2:].strip()
    return fallback


def _extract_release_note(lines: list[str]) -> str:
    start = next(
        (
            idx
            for idx, line in enumerate(lines)
            if line.strip().casefold() in ("## release note", "## release notes")
        ),
        None,
    )
    if start is None:
        return ""
    body: list[str] = []
    for line in lines[start + 1 :]:
        if line.strip().startswith("## "):
            break
        body.append(line.rstrip())
    return "\n".join(body).strip()


def _classify_task(lines: list[str], title: str) -> str:
    keywords = ""
    for line in lines[:20]:
        if line.strip().lower().startswith("keywords:"):
            keywords = line.split(":", 1)[1].lower()
            break
    if any(tok in keywords for tok in ("bug", "fix", "regression", "defect")):
        return "fix"
    if re.search(r"\b(fix|bug|regression|repair|prevent)\b", title.lower()):
        return "fix"
    return "highlight"


def _load_task_at_ref(rel_path: str, to_ref: str) -> ClosedTaskNote | None:
    try:
        text = _git("show", f"{to_ref}:{rel_path}")
    except subprocess.CalledProcessError:
        path = REPO_ROOT / rel_path
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    task_id = Path(rel_path).stem
    title = _extract_h1(lines, task_id)
    note = _extract_release_note(lines)
    if note.strip().lower().rstrip(".") in SKIP_VALUES:
        return ClosedTaskNote(task_id=task_id, title=title, note="", kind="skip")
    kind = _classify_task(lines, title)
    return ClosedTaskNote(task_id=task_id, title=title, note=note, kind=kind)


def draft_release_notes(
    *,
    since_tag: str | None = None,
    to_ref: str = "HEAD",
    version: str = "<next-version>",
) -> str:
    tag = since_tag or _latest_tag()
    rev_range = f"{tag}..{to_ref}" if tag else to_ref

    closed_raw = _git(
        "log", "--diff-filter=A", "--name-only", "--pretty=format:", rev_range, "--", "tasks/closed/"
    )
    closed_paths = sorted({line.strip() for line in closed_raw.splitlines() if line.strip().endswith(".md")})

    highlights: list[ClosedTaskNote] = []
    fixes: list[ClosedTaskNote] = []
    missing_notes: list[ClosedTaskNote] = []

    for rel_path in closed_paths:
        entry = _load_task_at_ref(rel_path, to_ref)
        if entry is None or entry.kind == "skip":
            continue
        if not entry.note:
            missing_notes.append(entry)
            continue
        if entry.kind == "fix":
            fixes.append(entry)
        else:
            highlights.append(entry)

    subjects = [s for s in _git("log", "--format=%s", rev_range).splitlines() if s.strip()]
    feat_commits = [s for s in subjects if s.startswith("feat")]
    fix_commits = [s for s in subjects if s.startswith("fix")]

    today = datetime.date.today().isoformat()
    out: list[str] = [
        f"# TOAS {version}",
        "",
        f"Release date: {today}",
        f"Range: `{rev_range}` ({len(subjects)} commits, {len(closed_paths)} closed tasks)",
        "",
        "## Highlights",
        "",
    ]
    if highlights:
        for item in highlights:
            out.append(f"- **{item.title}** (`{item.task_id}`): {item.note}")
    else:
        out.append("- _No task release notes recorded yet._")

    out.extend(["", "## Notable Fixes", ""])
    if fixes:
        for item in fixes:
            out.append(f"- **{item.title}** (`{item.task_id}`): {item.note}")
    else:
        out.append("- _No fix release notes recorded yet._")

    if missing_notes:
        out.extend(["", "## Closed Tasks Without `## Release Note`", ""])
        for item in missing_notes:
            out.append(f"- `{item.task_id}` — {item.title}")

    out.extend(["", "## Commit Inventory (`feat` / `fix`)", ""])
    if feat_commits or fix_commits:
        for subj in [*feat_commits, *fix_commits]:
            out.append(f"- {subj}")
    else:
        out.append("- _None in range._")

    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since-tag", default=None, help="Start tag (default: latest git tag).")
    parser.add_argument("--to-ref", default="HEAD", help="End git ref (default: HEAD).")
    parser.add_argument("--version", default="<next-version>", help="Candidate release version.")
    args = parser.parse_args()
    print(
        draft_release_notes(
            since_tag=args.since_tag,
            to_ref=args.to_ref,
            version=args.version,
        ),
        end="",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
