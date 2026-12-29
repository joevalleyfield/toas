"""Recover the exact projection of a completed editor step without executing it."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..graph import read_logical_history
from ..graph_hot_log import HotLogReader
from ..transcript import parse_transcript_document
from .control_plane import normalize_surface_path
from .rendering_edges import apply_newline_style
from .request_ops import resolve_events_path
from .session_step_edges import redact_secret_lines

if TYPE_CHECKING:
    from ..operator_api import StepOutcome
    from .async_activity_store_impl import AsyncRun
    from .lineage_alignment import PrefixIndex


_HOT_LOG = HotLogReader()


def recovery_payload(run: AsyncRun, outcome: StepOutcome | None) -> dict | None:
    """Retain the submitted text once, including unsaved content and result-only steps."""
    source = run.meta.get("submission")
    if source is None or outcome is None or outcome.transcript is None:
        return None
    submitted = redact_secret_lines(apply_newline_style(source.text, "\n"))
    transcript = redact_secret_lines(outcome.transcript)
    payload: dict = {
        "session_path": normalize_surface_path(run.workdir, source.path),
        "submitted": submitted,
    }
    if transcript.startswith(submitted):
        payload["suffix"] = transcript[len(submitted) :]
    else:
        # A consumed /step directive or rewrite (e.g. /abridge) changes the submitted prefix.
        payload["transcript"] = transcript
    rewritten_raw = run.meta.get("rewritten_transcript")
    if isinstance(rewritten_raw, str):
        rewritten = redact_secret_lines(apply_newline_style(rewritten_raw, "\n"))
        if rewritten not in {submitted, transcript}:
            payload["rewritten"] = rewritten
    markers = [
        item["marker"]
        for event in run.events
        if event["type"] == "marker_decorations"
        for item in event["payload"]["markers"]
    ]
    if markers:
        payload["markers"] = markers
    return payload


@dataclass(frozen=True)
class RunRecovery:
    run_id: str
    session_path: str
    submitted: str
    transcript: str
    markers: tuple[str, ...]
    rewritten: str | None = None

    def state(self, text: str) -> str:
        """Only replace an unchanged input, exact saved rewrite, or empty saved RUN region."""
        current = apply_newline_style(text, "\n").rstrip("\n")
        # Vim stamps the submitted USER header while LSP leaves it unchanged.
        for marker in self.markers:
            current = current.replace(marker + "\n", "## TOAS:USER\n", 1)
        completed = self.transcript.rstrip("\n")
        if current == completed or current.startswith(completed + "\n"):
            return "adopted"
        candidates = {self.submitted.rstrip("\n")}
        if self.rewritten is not None:
            candidates.add(self.rewritten.rstrip("\n"))
        if current in candidates:
            return "ready"
        marker = re.escape(self.run_id)
        saved = re.fullmatch(
            rf"(.*?)\n+## TOAS:RUN {marker}\n"
            rf"(?:status: (?:running|starting)(?: \d+:\d+)?\n"
            rf"(?:(?:tool: shell|stream: thinking=(?:on|off) prompt_progress=(?:on|off))\n)?)?"
            rf"\n*## /TOAS:RUN {marker}",
            current,
            re.DOTALL,
        )
        if saved and saved[1] in candidates:
            return "ready"
        return "diverged"


def completed_projections(events: list[dict], surface: str | None) -> Iterator[tuple[str, dict]]:
    """Read completed projections from the caller's journal snapshot, newest first."""
    for event in reversed(events):
        if event.get("kind") != "run":
            continue
        payload = event["payload"]
        if payload.get("status") != "succeeded":
            continue
        recovery = payload.get("recovery")
        if not recovery or (surface is not None and recovery["session_path"] != surface):
            continue
        yield payload["run_id"], recovery


@dataclass(frozen=True)
class RecordedAnswer:
    run_ids: tuple[str, ...]
    event: dict | None = None


def answer_projections(events: list[dict], surface: str) -> dict[str, list[tuple[str, str]]]:
    """Index exact appended blocks without copying each run's entire transcript."""
    projections: dict[str, list[tuple[str, str]]] = {}
    for run_id, recovery in completed_projections(events, surface):
        block = recovery.get("suffix", "").strip("\n")
        if block.startswith("## TOAS:ASSISTANT"):
            projections.setdefault(block, []).append((run_id, recovery["submitted"]))
    return projections


def edited_answer(
    index: PrefixIndex,
    projections: dict[str, list[tuple[str, str]]],
    turns: list[dict],
    blocks: list[str],
    *,
    position: int,
) -> RecordedAnswer | None:
    """Inspect only the first unmatched assistant and its submitted prefix."""
    block = blocks[position]
    matches = projections.get(block, [])
    if not matches:
        return None
    run_ids = tuple(identity for identity, _ in matches)
    if len(matches) != 1 or blocks.count(block) != 1:
        return RecordedAnswer(run_ids)

    _, submitted = matches[0]
    try:
        original = parse_transcript_document(submitted + "\n" + block).main_turns
    except ValueError:
        return RecordedAnswer(run_ids)
    if (
        len(original) != len(turns)
        or original[-1] != turns[-1]
        or original[-2]["role"] != "user"
        or original[:-1] == turns[:-1]
        or any(
            old != new and (old["role"] != "user" or new["role"] != "user")
            for old, new in zip(original[:-1], turns[:-1], strict=True)
        )
    ):
        return None
    visible = index.visible(original)
    if (
        len(visible) != len(original)
        or visible[-1].get("provenance", {}).get("source") != "llm_generated"
    ):
        return RecordedAnswer(run_ids)
    return RecordedAnswer(run_ids, visible[-1])


def find_recovery(
    workdir: Path,
    session_path: str | Path | None,
    run_id: str | None = None,
    *,
    archived: bool = False,
) -> RunRecovery | None:
    """Select by recorded surface, optionally requiring an exact run identity."""
    surface = normalize_surface_path(workdir, session_path) if session_path else None
    path = resolve_events_path(workdir)
    events = read_logical_history(str(path)) if archived else _HOT_LOG.read(path)
    for identity, recovery in completed_projections(events, surface):
        if run_id and identity != run_id:
            continue
        submitted = recovery["submitted"]
        transcript = recovery.get("transcript", submitted + recovery.get("suffix", ""))
        return RunRecovery(
            identity,
            recovery["session_path"],
            submitted,
            transcript,
            tuple(recovery.get("markers", ())),
            recovery.get("rewritten"),
        )
    return None


def recovery_state(match: RunRecovery | None, text: str | None) -> dict:
    if match is None:
        return {"state": "none"}
    return {
        "session_path": match.session_path,
        "run_id": match.run_id,
        "state": match.state(text) if text is not None else "available",
        "submitted": match.submitted,
        "transcript": match.transcript,
    }
