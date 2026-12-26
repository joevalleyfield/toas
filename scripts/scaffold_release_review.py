#!/usr/bin/env python3
"""Scaffold a recurring release-review run record under tasks/recurring/runs/.

Generates a transparent, operator-edited Markdown run record aligned with
``docs/release-process.md`` and
``tasks/recurring/templates/release-review-weekly-tagged-lane.md``.
Composes with ``scripts/release_tripwire.py`` to pre-fill factual slice metrics
without hiding release judgments behind generated defaults.
"""

from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from release_tripwire import evaluate_tripwire  # noqa: E402
from validate_release import is_valid_release_version  # noqa: E402

REPO_ROOT = SCRIPT_DIR.parent
TEMPLATE_REL = "tasks/recurring/templates/release-review-weekly-tagged-lane.md"
VALID_OUTCOMES = ("cut", "deferred", "skipped")


def _git(*args: str, repo_root: Path) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=repo_root,
        text=True,
    ).strip()


def _slice_summary_for_tag(since_tag: str, repo_root: Path) -> dict[str, object]:
    tag_date_str = _git("log", "-1", "--format=%cs", since_tag, repo_root=repo_root)
    tag_date = datetime.date.fromisoformat(tag_date_str)
    days_since = (datetime.date.today() - tag_date).days
    rev_range = f"{since_tag}..HEAD"
    total_commits = int(_git("rev-list", "--count", rev_range, repo_root=repo_root))
    subjects = [
        s
        for s in _git("log", "--format=%s", rev_range, repo_root=repo_root).splitlines()
        if s.strip()
    ]
    feat_fix_commits = sum(1 for s in subjects if s.startswith(("feat", "fix")))
    closed_raw = _git(
        "log",
        "--diff-filter=A",
        "--name-only",
        "--pretty=format:",
        rev_range,
        "--",
        "tasks/closed/",
        repo_root=repo_root,
    )
    closed_tasks = len({line.strip() for line in closed_raw.splitlines() if line.strip()})
    return {
        "due": None,
        "reason": f"explicit range {rev_range}",
        "last_tag": since_tag,
        "last_tag_date": tag_date_str,
        "days_since_tag": days_since,
        "total_commits": total_commits,
        "feat_fix_commits": feat_fix_commits,
        "closed_tasks": closed_tasks,
        "burndown": None,
    }


def run_record_path(review_date: str, repo_root: Path = REPO_ROOT) -> Path:
    """Return the canonical path for a dated release-review run record."""
    return (
        repo_root
        / "tasks"
        / "recurring"
        / "runs"
        / f"{review_date}-release-review-weekly-tagged-lane.md"
    )


def scaffold_release_review(
    *,
    version: str = "<next-version>",
    outcome: str = "cut",
    review_date: str | None = None,
    since_tag: str | None = None,
    reason: str | None = None,
    repo_root: Path = REPO_ROOT,
) -> str:
    """Render a recurring release-review run record as Markdown."""
    if outcome not in VALID_OUTCOMES:
        raise ValueError(
            f"invalid outcome {outcome!r}; expected one of {', '.join(VALID_OUTCOMES)}"
        )
    if version != "<next-version>" and not is_valid_release_version(version):
        raise ValueError(
            f"invalid release version {version!r}: expected EPOCH.MAJOR.MINOR.PATCH[-rN] with no 'v' prefix"
        )

    date_str = review_date or datetime.date.today().isoformat()
    datetime.date.fromisoformat(date_str)

    summary = (
        _slice_summary_for_tag(since_tag, repo_root)
        if since_tag
        else evaluate_tripwire(repo_root=repo_root)
    )

    lines: list[str] = [
        f"# Release Review Weekly Tagged Lane: {date_str}",
        "",
        f"Template: `{TEMPLATE_REL}`",
        f"Outcome: `{outcome}`",
        f"Candidate version: `{version}`",
    ]
    if outcome == "cut":
        lines.extend(
            [
                f"Git tag: `{version}`",
                f"Release notes: `docs/releases/{version}.md`",
            ]
        )
    else:
        reason_text = (
            reason.strip()
            if reason and reason.strip()
            else f"<TODO: record why this window was {outcome}>"
        )
        lines.append(f"Reason: {reason_text}")

    lines.extend(["", "## Trigger and Scope", ""])
    last_tag = summary.get("last_tag")
    if last_tag:
        due = summary.get("due")
        if due is True:
            trigger_line = f"Mechanical release tripwire (`scripts/release_tripwire.py`): DUE ({summary['reason']})."
        elif due is False:
            trigger_line = f"Mechanical release tripwire (`scripts/release_tripwire.py`): NOT DUE ({summary['reason']})."
        else:
            trigger_line = f"Slice window: `{last_tag}..HEAD`."
        lines.append(trigger_line)
        lines.append(
            f"Since `{last_tag}` ({summary['last_tag_date']}, {summary['days_since_tag']}d ago): "
            f"{summary['total_commits']} commits ({summary['feat_fix_commits']} `feat`/`fix`, "
            f"{summary['closed_tasks']} closed tasks)."
        )
    else:
        lines.append("No prior release tag exists yet in this repository.")

    burndown = summary.get("burndown")
    if isinstance(burndown, dict) and burndown.get("prev_debt") is not None:
        gate_state = "READY" if burndown["ok"] else "NEEDS REFACTOR"
        lines.append(
            f"Release debt gate ({burndown['min_reduction_pct']}%): {gate_state} "
            f"(current {burndown['curr_debt']:.2f} vs target <= {burndown['target_debt']:.2f}; "
            f"{burndown['reason']})."
        )

    lines.extend(
        [
            "",
            "<TODO: summarize why this version bump (EPOCH/MAJOR/MINOR/PATCH) or outcome was chosen and note any intentionally excluded work.>",
            "",
            "## Review",
            "",
            "- [ ] Reviewed `docs/release-process.md`, `docs/checks.md`, and `tasks/WORKBOARD.md`.",
            "- [ ] Confirmed slice eligibility (`feat`/`fix` changes) and version classification.",
        ]
    )
    if outcome == "cut":
        lines.extend(
            [
                f"- [ ] Generated and edited release notes at `docs/releases/{version}.md` (started from `scripts/draft_release_notes.py`).",
                f"- [ ] Validated release artifact consistency (`uv run python scripts/validate_release.py --version {version}`).",
            ]
        )
    lines.extend(
        [
            "- [ ] Confirmed routine local check set (`./scripts/check.sh`) and release debt gate (`scripts/check_metrics.py --release-gate`).",
            "- [ ] Confirmed cross-platform check gate across Linux, macOS, and Windows (including MSYS Vim smoke) via hosted CI or equivalent hosts.",
            "- [ ] Confirmed no known unresolved regression is being stamped as stable.",
            "",
            "## Verification",
            "",
            "<TODO: record exact verification commands and observed results for the candidate commit.>",
            "",
        ]
    )
    if outcome == "cut":
        lines.extend(
            [
                "## Publication",
                "",
                f"Tag the release commit as `{version}` (exact match, no `v` prefix). "
                "No package publication or hosted release asset is part of the current release definition.",
            ]
        )
    else:
        lines.extend(
            [
                "## Follow-Up",
                "",
                "<TODO: link any blocking or follow-on tasks opened in `tasks/open/`.>",
            ]
        )

    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version",
        default="<next-version>",
        help="Candidate release version (EPOCH.MAJOR.MINOR.PATCH[-rN]).",
    )
    parser.add_argument(
        "--outcome",
        choices=VALID_OUTCOMES,
        default="cut",
        help="Review outcome (default: cut).",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Review date in YYYY-MM-DD format (default: today).",
    )
    parser.add_argument(
        "--since-tag",
        default=None,
        help="Override start tag for slice summary (default: latest git tag).",
    )
    parser.add_argument(
        "--reason",
        default=None,
        help="Reason for deferred/skipped outcome.",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write the scaffold to tasks/recurring/runs/<date>-release-review-weekly-tagged-lane.md.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing run record when used with --write.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory (default: current repository).",
    )
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    date_str = args.date or datetime.date.today().isoformat()
    try:
        rendered = scaffold_release_review(
            version=args.version,
            outcome=args.outcome,
            review_date=date_str,
            since_tag=args.since_tag,
            reason=args.reason,
            repo_root=repo_root,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not args.write:
        print(rendered, end="")
        return 0

    target = run_record_path(date_str, repo_root=repo_root)
    if target.exists() and not args.force:
        rel = target.relative_to(repo_root).as_posix()
        print(f"error: {rel} already exists (pass --force to overwrite)", file=sys.stderr)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(rendered)
    print(target.relative_to(repo_root).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
