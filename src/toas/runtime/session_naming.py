from __future__ import annotations

import re
from datetime import date, datetime


def handoff_section(content: str, heading: str) -> list[str]:
    target_title = heading.lstrip("#").strip()
    heading_re = re.compile(rf"^#{{2,4}}\s+{re.escape(target_title)}$")
    lines = content.splitlines()
    try:
        start = (
            next(index for index, line in enumerate(lines) if heading_re.fullmatch(line.strip()))
            + 1
        )
    except StopIteration:
        return []
    out: list[str] = []
    for line in lines[start:]:
        stripped = line.strip()
        if re.match(r"^#{2,4}\s+", stripped):
            break
        if stripped:
            out.append(stripped)
    return out


def handoff_shell_entries(content: str, heading: str) -> list[str]:
    entries: list[str] = []
    for line in handoff_section(content, heading):
        normalized = line[2:].strip() if line.startswith(("- ", "* ")) else line
        if normalized.startswith("`") and normalized.endswith("`") and "`" not in normalized[1:-1]:
            normalized = normalized[1:-1].strip()
        if not normalized.startswith("$ "):
            continue
        command = normalized[2:].strip()
        if command:
            entries.append(command)
    return entries


def _objective_slug(handoff: str) -> str:
    objective = " ".join(handoff_section(handoff, "## Current Objective"))
    objective = re.sub(r"[`*_#]", "", objective).strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", objective).strip("-")
    if not slug:
        slug = "session-handoff"
    return slug[:48].rstrip("-")


def _successor_focus_slug(handoff: str) -> str | None:
    focus = " ".join(handoff_section(handoff, "## Successor Focus"))
    focus = re.sub(r"[`*_#]", "", focus).strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", focus).strip("-")
    return slug[:48].rstrip("-") or None


def suggested_continuation_name(
    handoff: str,
    *,
    today: date | None = None,
    now: datetime | None = None,
    name_format: str = "datetime-slug",
) -> str:
    if now is not None:
        dt = now
    elif isinstance(today, datetime):
        dt = today
    elif today is not None:
        dt = datetime.combine(today, datetime.min.time())
    else:
        dt = datetime.now()

    slug = _successor_focus_slug(handoff) or _objective_slug(handoff)
    if name_format == "datetime-slug":
        return f"{dt.strftime('%y%m%d-%H%M')}-{slug}"
    if name_format == "datetime":
        return dt.strftime("%y%m%d-%H%M")
    if name_format == "date-slug":
        return f"{dt.strftime('%y%m%d')}-{slug}"
    if name_format == "slug":
        return slug
    formatted = dt.strftime(name_format)
    if "{slug}" in formatted:
        formatted = formatted.replace("{slug}", slug)
    return formatted


def suggested_rotation_name(
    handoff: str,
    *,
    today: date | None = None,
    now: datetime | None = None,
    name_format: str = "datetime-slug",
) -> str:
    """Compatibility alias for the original public helper."""
    return suggested_continuation_name(handoff, today=today, now=now, name_format=name_format)
