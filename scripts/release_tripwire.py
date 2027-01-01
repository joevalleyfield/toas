#!/usr/bin/env python3
"""Evaluate the TOAS release tripwire against git history.

A release review is due when:
  - >= 7 days have elapsed since the latest release tag AND >= 1 feat/fix commit landed, OR
  - >= 20 tasks have been closed (added under tasks/closed/) since the latest release tag.
"""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from check_metrics import (  # noqa: E402
    RELEASE_BURNDOWN_PCT,
    _load_baseline,
    evaluate_release_burndown,
)
from validate_release import git_command, list_release_tags  # noqa: E402

REPO_ROOT = SCRIPT_DIR.parent
DAYS_THRESHOLD = 7
CLOSED_TASKS_THRESHOLD = 20


def _git(*args: str, repo_root: Path = REPO_ROOT) -> str:
    return subprocess.check_output(
        git_command(repo_root, *args),
        cwd=repo_root,
        text=True,
    ).strip()


def evaluate_tripwire(
    *,
    days_threshold: int = DAYS_THRESHOLD,
    closed_threshold: int = CLOSED_TASKS_THRESHOLD,
    repo_root: Path = REPO_ROOT,
) -> dict[str, object]:
    tags = list_release_tags(repo_root)
    if not tags:
        return {
            "due": True,
            "reason": "no release tags exist yet",
            "last_tag": None,
            "last_tag_date": None,
            "days_since_tag": None,
            "closed_tasks": 0,
            "feat_fix_commits": 0,
            "total_commits": 0,
        }

    last_tag = tags[-1]
    tag_date_str = _git("log", "-1", "--format=%cs", last_tag, repo_root=repo_root)
    tag_date = datetime.date.fromisoformat(tag_date_str)
    today = datetime.date.today()
    days_since = (today - tag_date).days

    rev_range = f"{last_tag}..HEAD"
    total_commits = int(_git("rev-list", "--count", rev_range, repo_root=repo_root))
    subjects = [
        s for s in _git("log", "--format=%s", rev_range, repo_root=repo_root).splitlines() if s.strip()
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

    reasons: list[str] = []
    if days_since >= days_threshold and feat_fix_commits >= 1:
        reasons.append(f"{days_since}d >= {days_threshold}d with {feat_fix_commits} feat/fix commit(s)")
    if closed_tasks >= closed_threshold:
        reasons.append(f"{closed_tasks} closed tasks >= {closed_threshold}")

    burndown: dict[str, object] | None = None
    if repo_root.resolve() == REPO_ROOT.resolve():
        try:
            burndown = evaluate_release_burndown(
                _load_baseline(),
                since_tag=last_tag,
                min_reduction_pct=RELEASE_BURNDOWN_PCT,
            )
        except FileNotFoundError:
            burndown = None

    return {
        "due": bool(reasons),
        "reason": "; ".join(reasons) if reasons else "below tripwire thresholds",
        "last_tag": last_tag,
        "last_tag_date": tag_date_str,
        "days_since_tag": days_since,
        "closed_tasks": closed_tasks,
        "feat_fix_commits": feat_fix_commits,
        "total_commits": total_commits,
        "thresholds": {
            "days": days_threshold,
            "closed_tasks": closed_threshold,
        },
        "burndown": burndown,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    parser.add_argument("--days", type=int, default=DAYS_THRESHOLD)
    parser.add_argument("--closed", type=int, default=CLOSED_TASKS_THRESHOLD)
    args = parser.parse_args()

    result = evaluate_tripwire(days_threshold=args.days, closed_threshold=args.closed)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        status = "DUE" if result["due"] else "NOT DUE"
        print(
            f"Release review: {status} ({result['reason']})\n"
            f"  last tag: {result['last_tag']} ({result['last_tag_date']}, {result['days_since_tag']}d ago)\n"
            f"  since tag: {result['total_commits']} commits, "
            f"{result['feat_fix_commits']} feat/fix, {result['closed_tasks']} closed tasks"
        )
        burndown = result.get("burndown")
        if isinstance(burndown, dict) and burndown.get("prev_debt") is not None:
            gate_state = "READY" if burndown["ok"] else "NEEDS REFACTOR"
            print(
                f"  debt gate ({burndown['min_reduction_pct']}%): {gate_state} — "
                f"current {burndown['curr_debt']:.2f} vs target <= {burndown['target_debt']:.2f} "
                f"({burndown['reason']})"
            )
            top = burndown.get("top_files") or []
            if top and not burndown["ok"]:
                top_str = ", ".join(f"{p} ({s:.2f})" for p, s in top)
                print(f"  top debt files: {top_str}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
