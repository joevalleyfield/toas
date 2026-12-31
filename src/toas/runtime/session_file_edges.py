from dataclasses import dataclass
from pathlib import Path

from .rendering_edges import apply_newline_style, detect_newline_style


@dataclass(frozen=True)
class SavedTranscript:
    """An editor requires the saved predecessor to agree with its live buffer."""

    path: str
    text: str


def read_text_preserve_newlines(path: Path) -> str:
    with path.open("r", encoding="utf-8", newline="", errors="replace") as handle:
        return handle.read()


def write_text_with_newline_style(
    *,
    path: Path,
    text: str,
    newline: str,
    apply_newline_style_fn,
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(apply_newline_style_fn(text, newline))


def append_transcript(path: Path, before: str, addition: str) -> None:
    if read_text_preserve_newlines(path) != before:
        raise ValueError("transcript changed before adoption; inspect it before continuing")
    newline = detect_newline_style(before)
    separator = (
        ""
        if not before or before.endswith(newline * 2)
        else (newline if before.endswith(newline) else newline * 2)
    )
    with path.open("a", encoding="utf-8", newline="") as transcript:
        transcript.write(separator + apply_newline_style(addition, newline))
