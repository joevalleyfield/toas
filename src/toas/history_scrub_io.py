from __future__ import annotations

import getpass
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from gzip import open as gzip_open
from pathlib import Path
from typing import TextIO

from .graph_integrity_edges import ensure_message_graph_integrity
from .graph_message_edges import message_channel
from .transcript import escape_transcript_content, render_transcript_marker

_BRACKETED_PASTE_START = "\x1b[200~"
_BRACKETED_PASTE_END = "\x1b[201~"
_SEGMENT_NAME_RE = re.compile(r"(\d+)-events\.jsonl(?:\.gz)?")


@dataclass(frozen=True)
class MalformedLine:
    line_number: int
    reason: str
    tainted: bool = False


@dataclass(frozen=True)
class SealedSegmentHit:
    path: Path
    hit_count: int


@dataclass(frozen=True)
class NeedleInputSpec:
    needle_files: tuple[Path, ...] = ()
    needle_envs: tuple[str, ...] = ()
    use_stdin: bool = False


@dataclass(frozen=True)
class ScrubMessageRef:
    message_id: str
    role: str
    channel: str | None = None


@dataclass(frozen=True)
class ScrubDropSummary:
    directly_tainted_messages: tuple[ScrubMessageRef, ...] = ()
    pruned_subtree_roots: tuple[ScrubMessageRef, ...] = ()
    pruned_messages: tuple[ScrubMessageRef, ...] = ()
    non_message_counts: tuple[tuple[str, int], ...] = ()
    non_message_total: int = 0
    malformed_lines: tuple[MalformedLine, ...] = ()
    dropped_malformed_count: int = 0


@dataclass(frozen=True)
class ScrubCleanDescendantSummary:
    focus_head_id: str | None = None
    focus_head_status: str = "none"
    at_risk: tuple[ScrubMessageRef, ...] = ()
    already_restepped: tuple[ScrubMessageRef, ...] = ()
    abandoned: tuple[ScrubMessageRef, ...] = ()
    export_messages: tuple[dict, ...] = ()


@dataclass(frozen=True)
class ScrubOptions:
    focus_head: str | None = None
    apply: bool = False
    force: bool = False
    backup: bool = True
    drop_malformed: bool = False
    output_path: Path | None = None
    export_restep_path: Path | None = None


@dataclass(frozen=True)
class HistoryScrubResult:
    status: str
    kept_events: tuple[dict, ...]
    needle_lengths: tuple[int, ...]
    drops: ScrubDropSummary
    descendants: ScrubCleanDescendantSummary
    sealed_segment_hits: tuple[SealedSegmentHit, ...] = ()


@dataclass(frozen=True)
class ScrubFileOutcome:
    result: HistoryScrubResult
    source_path: Path
    output_path: Path | None = None
    backup_path: Path | None = None
    restep_export_path: Path | None = None
    index_rebuilt: bool = False


def validate_write_preconditions(result: HistoryScrubResult, *, opts: ScrubOptions) -> None:
    if result.drops.malformed_lines and not opts.drop_malformed:
        line_list = ", ".join(str(item.line_number) for item in result.drops.malformed_lines[:10])
        raise ValueError(
            f"found {len(result.drops.malformed_lines)} malformed JSONL line(s) "
            f"(lines: {line_list}); pass --drop-malformed to drop them"
        )
    if result.descendants.at_risk and not opts.force:
        ids = ", ".join(ref.message_id for ref in result.descendants.at_risk)
        raise ValueError(
            f"refusing to drop {len(result.descendants.at_risk)} at-risk clean descendant(s) "
            f"on focused head ({ids}); restep first, inspect with --export-restep, or pass --force"
        )


def safe_message_ref(event: dict, needles: tuple[str, ...]) -> ScrubMessageRef:
    raw_id = event.get("id")
    msg_id = raw_id if isinstance(raw_id, str) and raw_id else "<missing-id>"
    raw_role = event.get("role")
    role = raw_role if isinstance(raw_role, str) and raw_role else "unknown"
    channel = message_channel(event)
    return ScrubMessageRef(
        message_id=redact_needles(msg_id, needles),
        role=redact_needles(role, needles),
        channel=redact_needles(channel, needles) if channel is not None else None,
    )


def strip_bracketed_paste(text: str) -> str:
    return text.replace(_BRACKETED_PASTE_START, "").replace(_BRACKETED_PASTE_END, "")


def _parse_needle_lines(raw: str) -> list[str]:
    cleaned = strip_bracketed_paste(raw)
    return [line.rstrip("\r") for line in cleaned.split("\n") if line.rstrip("\r").strip()]


def _read_needle_file(needle_path: Path) -> list[str]:
    if not needle_path.exists():
        raise FileNotFoundError(f"needle file not found: {needle_path}")
    with needle_path.open("r", encoding="utf-8", newline="\n") as handle:
        return _parse_needle_lines(handle.read())


def _read_needle_env(env_name: str) -> str:
    raw_val = os.environ.get(env_name)
    cleaned = strip_bracketed_paste(raw_val) if raw_val is not None else ""
    if not cleaned.strip():
        raise ValueError(f"needle environment variable {env_name!r} is unset or empty")
    return cleaned


def load_needles(
    spec: NeedleInputSpec | None = None,
    *,
    stdin: TextIO | None = None,
    getpass_fn: Callable[[str], str] | None = None,
) -> tuple[str, ...]:
    source = spec or NeedleInputSpec()
    collected: list[str] = []
    for needle_path in source.needle_files:
        collected.extend(_read_needle_file(needle_path))
    for env_name in source.needle_envs:
        collected.append(_read_needle_env(env_name))

    stream = stdin if stdin is not None else sys.stdin
    if source.use_stdin:
        collected.extend(_parse_needle_lines(stream.read()))
    elif not source.needle_files and not source.needle_envs:
        if not stream.isatty():
            collected.extend(_parse_needle_lines(stream.read()))
        else:
            prompt_fn = getpass_fn or getpass.getpass
            entered = strip_bracketed_paste(prompt_fn("Secret needle (hidden): ")).rstrip("\r\n")
            if entered.strip():
                collected.append(entered)

    deduped = tuple(dict.fromkeys(collected))
    if not deduped:
        raise ValueError("no secret needles provided")
    return deduped


def contains_needle(value: object, needles: tuple[str, ...]) -> bool:
    if isinstance(value, str):
        return any(needle in value for needle in needles)
    if isinstance(value, dict):
        return any(
            contains_needle(key, needles) or contains_needle(item, needles)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(contains_needle(item, needles) for item in value)
    return False


def redact_needles(text: str, needles: tuple[str, ...]) -> str:
    redacted = text
    for needle in sorted(needles, key=len, reverse=True):
        redacted = redacted.replace(needle, "[REDACTED]")
    return redacted


def read_jsonl_strict(
    path: Path, *, needles: tuple[str, ...] = ()
) -> tuple[list[dict], tuple[MalformedLine, ...]]:
    events: list[dict] = []
    malformed: list[MalformedLine] = []
    with path.open("r", encoding="utf-8", newline="\n") as handle:
        raw_lines = handle.read().split("\n")

    for line_number, raw_line in enumerate(raw_lines, start=1):
        line = raw_line.rstrip("\r")
        if not line.strip():
            continue
        tainted = bool(needles) and any(needle in line for needle in needles)
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError as exc:
            malformed.append(MalformedLine(line_number, f"json:{exc.msg}", tainted=tainted))
            continue
        if not isinstance(parsed, dict):
            malformed.append(
                MalformedLine(
                    line_number,
                    f"expected object, got {type(parsed).__name__}",
                    tainted=tainted,
                )
            )
            continue
        events.append(parsed)
    return events, tuple(malformed)


def _sealed_segment_candidates(events_path: Path) -> list[Path]:
    candidates: dict[Path, tuple[int, str]] = {}
    resolved_target = events_path.resolve()
    for directory in (events_path.parent / "segments", events_path.parent):
        if not directory.is_dir():
            continue
        for entry in directory.iterdir():
            match = _SEGMENT_NAME_RE.fullmatch(entry.name)
            if match is None or not entry.is_file():
                continue
            resolved = entry.resolve()
            if resolved != resolved_target and resolved not in candidates:
                candidates[resolved] = (int(match.group(1)), entry.name)
    return [path for path, _sort in sorted(candidates.items(), key=lambda kv: kv[1])]


def _line_contains_needle(line: str, needles: tuple[str, ...]) -> bool:
    try:
        parsed = json.loads(line)
    except json.JSONDecodeError:
        return any(needle in line for needle in needles)
    if isinstance(parsed, dict):
        return contains_needle(parsed, needles)
    return any(needle in line for needle in needles)


def scan_sealed_segments(
    events_path: Path, needles: tuple[str, ...]
) -> tuple[SealedSegmentHit, ...]:
    hits: list[SealedSegmentHit] = []
    for seg_path in _sealed_segment_candidates(events_path):
        open_fn = gzip_open if seg_path.name.endswith(".gz") else open
        with open_fn(str(seg_path), "rt", encoding="utf-8", newline="\n") as handle:
            raw_lines = handle.read().split("\n")
        hit_count = sum(
            1
            for raw_line in raw_lines
            if (line := raw_line.rstrip("\r")).strip() and _line_contains_needle(line, needles)
        )
        if hit_count:
            hits.append(SealedSegmentHit(path=seg_path, hit_count=hit_count))
    return tuple(hits)


def render_restep_export(
    messages: tuple[dict, ...],
    *,
    focus_head_id: str | None,
    needles: tuple[str, ...],
) -> str:
    head_label = redact_needles(focus_head_id, needles) if focus_head_id else "none"
    lines = [f"<!-- restep export: focus_head={head_label} turns={len(messages)} -->", ""]
    for message in messages:
        role = str(message.get("role") or "user")
        try:
            marker = render_transcript_marker(role)
        except ValueError:
            marker = f"## TOAS:{redact_needles(role.upper(), needles)}"
        content = redact_needles(str(message.get("content") or ""), needles)
        lines.extend((marker, "", escape_transcript_content(content).rstrip("\n"), ""))
    return redact_needles("\n".join(lines).rstrip("\n") + "\n", needles)


def verify_candidate_output(
    kept_events: tuple[dict, ...], needles: tuple[str, ...], source: str
) -> None:
    ensure_message_graph_integrity(list(kept_events), source=source)
    for event in kept_events:
        if any(needle in json.dumps(event, ensure_ascii=False) for needle in needles):
            raise RuntimeError("post-scrub verification failed: needle still present in output")
