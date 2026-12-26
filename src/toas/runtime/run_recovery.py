"""Recover the exact projection of a completed editor step without executing it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..graph import read_logical_history
from ..graph_hot_log import HotLogReader
from .control_plane import normalize_surface_path
from .rendering_edges import apply_newline_style
from .request_ops import resolve_events_path
from .session_step_edges import redact_secret_lines

if TYPE_CHECKING:
    from ..operator_api import StepOutcome
    from .async_activity_store_impl import AsyncRun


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
        # A consumed /step directive can change the submitted prefix.
        payload["transcript"] = transcript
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

    def state(self, text: str) -> str:
        """Only replace an unchanged input or an otherwise empty saved RUN region."""
        current = apply_newline_style(text, "\n").rstrip("\n")
        # Vim stamps the submitted USER header while LSP leaves it unchanged.
        for marker in self.markers:
            current = current.replace(marker + "\n", "## TOAS:USER\n", 1)
        completed = self.transcript.rstrip("\n")
        if current == completed or current.startswith(completed + "\n"):
            return "adopted"
        if current == self.submitted.rstrip("\n"):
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
        if saved and saved[1] == self.submitted.rstrip("\n"):
            return "ready"
        return "diverged"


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
    for event in reversed(events):
        if event.get("kind") != "run":
            continue
        payload = event["payload"]
        if payload.get("status") != "succeeded" or (run_id and payload["run_id"] != run_id):
            continue
        recovery = payload.get("recovery")
        if not recovery or (surface is not None and recovery["session_path"] != surface):
            continue
        submitted = recovery["submitted"]
        transcript = recovery.get("transcript", submitted + recovery.get("suffix", ""))
        return RunRecovery(
            payload["run_id"],
            recovery["session_path"],
            submitted,
            transcript,
            tuple(recovery.get("markers", ())),
        )
    return None
