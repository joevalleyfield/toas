"""Read saved TOAS documents and their agreed durable branch."""

from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path

from ..graph import message_lineage, read_log
from ..graph_message_edges import message_event_map
from ..transcript import parse_transcript
from .lineage_alignment import PrefixIndex, path_evidence
from .request_ops import resolve_events_path
from .session_file_edges import SavedTranscript
from .settled_claims import fold_settled_claims


def _state_dir(root: Path) -> Path:
    state = root / ".toas"
    if state.is_symlink() or state.resolve() != state:
        raise FileNotFoundError
    return state


def inspection_journal(root: Path) -> Path:
    _state_dir(root)
    journal = resolve_events_path(root)
    if journal.is_symlink() or journal.resolve() != journal:
        raise FileNotFoundError
    if journal.exists() and (not journal.is_file() or journal.stat().st_nlink != 1):
        raise FileNotFoundError
    return journal


def saved_sessions(root: Path) -> Iterator[SavedTranscript]:
    """Enumerate direct, regular TOAS Markdown documents inside the trusted state directory."""
    for path in sorted(_state_dir(root).glob("*.md")):
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
                continue
            text = path.read_bytes().decode("utf-8")
            if parse_transcript(text):
                yield SavedTranscript(path.relative_to(root).as_posix(), text)
        except (OSError, ValueError):
            continue


def recorded_claims(root: Path, session: SavedTranscript) -> dict:
    events = read_log(str(inspection_journal(root)), recover=False)
    turns = parse_transcript(session.text)
    evidence = path_evidence(events, session_path=session.path, workdir=root)
    index = PrefixIndex(message_event_map(events), evidence)
    prefix, best = index.alignment(turns)
    head = prefix[-1]["id"] if prefix else None
    # A successor's visible turns omit the inherited parent and its claims.
    lineage = message_lineage(events, head_id=head) if head else []
    claims = fold_settled_claims(lineage, events)
    return {
        "head": head,
        "aligned_turns": len(prefix),
        "total_turns": len(turns),
        "ambiguous": best > len(prefix),
        "complete": len(prefix) == len(turns),
        "claims": {key: asdict(value) for key, value in claims.items()},
    }
