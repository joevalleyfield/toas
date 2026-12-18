"""Extract explicit report section boundaries from captured text streams."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

_HEADER = re.compile(r"^::toas:section[ \t]+(\S(?:[^\r\n]*\S)?)[ \t]*$")


@dataclass(frozen=True)
class OutputSection:
    label: str | None
    content: str


def extract_output_sections(content: str, *, max_blocks: int) -> list[OutputSection]:
    """Keep preamble and capped overflow verbatim; consume only recognized headers."""
    sections: list[OutputSection] = []
    label: str | None = None
    lines: list[str] = []
    capped = False
    for line in content.splitlines(keepends=True):
        match = _HEADER.fullmatch(line.rstrip("\r\n"))
        if match is not None and not capped and len(sections) + bool(lines) < max_blocks:
            if lines:
                sections.append(OutputSection(label, "".join(lines)))
            label = match.group(1)
            lines = []
        else:
            if match is not None and not capped:
                # The final bounded block retains every remaining header verbatim.
                if label is not None:
                    lines.insert(0, f"::toas:section {label}\n")
                label = "remaining output (max_blocks reached)"
                capped = True
            lines.append(line)
    if lines:
        sections.append(OutputSection(label, "".join(lines)))
    return sections


def render_sectioned_output(
    content: str, *, stream: str, tool_name: str, max_blocks: int,
    render_block: Callable[..., str], fence_for: Callable[[str], str],
) -> str | None:
    sections = extract_output_sections(content, max_blocks=max_blocks)
    if not any(section.label is not None for section in sections):
        return None
    parts = []
    for index, section in enumerate(sections):
        identity = json.dumps([tool_name, stream, section.label, index, section.content])
        block_id = f"ib_{sha256(identity.encode('utf-8')).hexdigest()[:16]}" if section.label is not None else None
        rendered = render_block(content=section.content, block_id=block_id)
        if section.label is not None:
            parts.append(f"::toas:section {section.label}\n{rendered}")
        elif rendered.startswith("```text ") and rendered.endswith("\n```"):
            # Keep ordinary text inline when its bounded rendering is safe to inline.
            parts.append(rendered.split("\n", 1)[1].removesuffix("\n```"))
        else:
            parts.append(rendered)
    body = "\n".join(parts)
    fence = fence_for(body)
    return f"{fence}text toas-output kind={stream} source=tool.{tool_name} potency=inert sections=auto\n{body}\n{fence}"


def has_output_section(content: str) -> bool:
    return any(_HEADER.fullmatch(line) is not None for line in content.splitlines())
