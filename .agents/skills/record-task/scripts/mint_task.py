#!/usr/bin/env python3
"""mint_task.py - Workspace-distilled deterministic task recorder."""
from __future__ import annotations

import argparse
import datetime
import os
import re
import subprocess
import sys
from pathlib import Path


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return cleaned or "task"


_LIFECYCLE_KEYWORDS = frozenset({"active", "inception", "parked", "blocked", "follow-on", "historical"})


def normalize_keywords(kind: str, raw_keywords: list[str] | None) -> list[str]:
    tokens: list[str] = []
    if kind.strip():
        tokens.append(kind.strip().lower())
    for item in raw_keywords or ():
        for part in item.split(","):
            token = part.strip().lower()
            if token:
                tokens.append(token)
    deduped = list(dict.fromkeys(tokens))
    lifecycle = [tok for tok in deduped if tok in _LIFECYCLE_KEYWORDS]
    if len(lifecycle) > 1:
        raise ValueError(f"conflicting lifecycle keywords: {', '.join(lifecycle)}")
    if not lifecycle:
        return ["active", *deduped]
    return [lifecycle[0], *[tok for tok in deduped if tok != lifecycle[0]]]


def _warn_unresolved_handles(ws: Path, handles: list[str]) -> None:
    known = {
        path.stem
        for subdir in ("open", "closed")
        if (ws / "tasks" / subdir).is_dir()
        for path in (ws / "tasks" / subdir).glob("*.md")
    }
    for handle in handles:
        if handle and handle not in known:
            print(f"warning: referenced task handle not found in tasks/open or tasks/closed: {handle}", file=sys.stderr)


def mint_task(
    title: str,
    intent: str = "",
    *,
    kind: str = "feature",
    slug: str | None = None,
    parent: str | None = None,
    depends_on: list[str] | None = None,
    related: list[str] | None = None,
    blocks: list[str] | None = None,
    blocked_by: list[str] | None = None,
    keywords: list[str] | None = None,
    workspace: Path | None = None,
    dry_run: bool = False,
) -> Path:
    ws = (workspace or Path(os.environ.get("TOAS_WORKSPACE", ".")).resolve()).resolve()
    target_dir = ws / "tasks" / "open"
    target_dir.mkdir(parents=True, exist_ok=True)

    effective_slug = slug or slugify(title)
    today = datetime.date.today().strftime("%y%m%d")
    base_name = f"{today}-{effective_slug}"
    filename = f"{base_name}.md"
    target_path = target_dir / filename
    counter = 1
    while target_path.exists():
        counter += 1
        filename = f"{base_name}-{counter}.md"
        target_path = target_dir / filename

    handle = filename.removesuffix(".md")
    kw_line = ", ".join(normalize_keywords(kind, keywords))

    lines = [
        f"Filed as: {handle}",
        "FKA:",
        f"AKA: {title.lower()}",
        "Legacy index:",
        "",
        f"keywords: {kw_line}",
        "",
    ]

    all_refs: list[str] = []
    relationships: list[str] = []
    if parent:
        relationships.append(f"Parent: `{parent}`")
        all_refs.append(parent)
    if depends_on:
        relationships.append("Depends on: " + "; ".join(f"`{d}`" for d in depends_on))
        all_refs.extend(depends_on)
    if blocks:
        relationships.append("Blocks: " + "; ".join(f"`{b}`" for b in blocks))
        all_refs.extend(blocks)
    if blocked_by:
        relationships.append("Blocked by: " + "; ".join(f"`{b}`" for b in blocked_by))
        all_refs.extend(blocked_by)
    if related:
        relationships.append("Related: " + "; ".join(f"`{r}`" for r in related))
        all_refs.extend(related)

    _warn_unresolved_handles(ws, all_refs)

    if relationships:
        lines.extend(relationships)
        lines.append("")

    lines.extend([
        f"# {title}",
        "",
        "## Intent",
        "",
        intent or f"Address: {title}",
        "",
        "## Context & Motivation",
        "",
        "Describe context, motivation, and references here.",
        "",
        "## In Scope",
        "",
        "- [ ] Core deliverables",
        "",
        "## Out of Scope",
        "",
        "- Out of scope items",
        "",
        "## Acceptance Criteria",
        "",
        "1. Verified implementation and test coverage.",
        "",
    ])

    content = "\n".join(lines)
    if not dry_run:
        target_path.write_text(content, encoding="utf-8")

        sync_script = ws / "tasks" / "scripts" / "sync_workboard.py"
        if sync_script.is_file():
            result = subprocess.run([sys.executable, str(sync_script)], cwd=str(ws), capture_output=True, text=True)
            if result.returncode != 0 and result.stderr:
                print(result.stderr.strip(), file=sys.stderr)

    return target_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mint task conforming to workspace conventions.")
    parser.add_argument("--title", required=True, help="Task title")
    parser.add_argument("--intent", default="", help="Summary of task intent")
    parser.add_argument("--slug", help="Explicit filename slug")
    parser.add_argument("--kind", default="feature", help="Task kind/category")
    parser.add_argument("--parent", help="Parent task handle")
    parser.add_argument("--depends-on", nargs="*", help="Prerequisite task handles")
    parser.add_argument("--related", nargs="*", help="Related task handles")
    parser.add_argument("--blocks", nargs="*", help="Tasks blocked by this task")
    parser.add_argument("--blocked-by", nargs="*", help="Tasks blocking this task")
    parser.add_argument("--keywords", nargs="*", help="Keywords (space- or comma-separated)")
    parser.add_argument("--dry-run", action="store_true", help="Print task content without writing to disk")
    args = parser.parse_args(argv)

    try:
        target_file = mint_task(
            title=args.title,
            intent=args.intent,
            kind=args.kind,
            slug=args.slug,
            parent=args.parent,
            depends_on=args.depends_on,
            related=args.related,
            blocks=args.blocks,
            blocked_by=args.blocked_by,
            keywords=args.keywords,
            dry_run=args.dry_run,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        print(f"[dry-run] Would create: {target_file}")
    else:
        print(f"Created task: {target_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
