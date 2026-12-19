"""Display xtrace progress without changing the captured process stream."""

from collections.abc import Callable
from dataclasses import dataclass

XTRACE_MARKER = "::toas:xtrace: "
XTRACE_PREFIX = "::toas:xtrace:"


def _extract_xtrace_payload(marker: str) -> tuple[str | None, bool]:
    """Return (payload, needs_more_bytes) for a candidate line starting with XTRACE_PREFIX."""
    rest = marker[len(XTRACE_PREFIX) :]
    if rest.startswith(" "):
        return rest[1:], False
    if ": " in rest:
        tag, payload = rest.split(": ", 1)
        if tag and not any(ch.isspace() for ch in tag):
            return payload, False
    if not rest.endswith("\n") and not any(ch.isspace() for ch in rest):
        return None, True
    return None, False


@dataclass
class XtraceProgress:
    """Recognize the trace prefix at a line boundary across streaming chunks."""

    emitter: Callable[[str, dict], None]
    pending: str = ""
    line_start: bool = True

    def __call__(self, kind: str, payload: dict) -> None:
        text = self.format(payload["text"])
        if text:
            self.emitter(kind, {**payload, "text": text})

    def format(self, text: str) -> str:
        if not text:
            remainder, self.pending = self.pending, ""
            return remainder
        parts: list[str] = []
        for line in text.splitlines(keepends=True):
            if self.line_start:
                candidate = self.pending + line
                self.pending = ""
                marker = candidate.lstrip("+")
                depth = len(candidate) - len(marker)
                if depth and marker.startswith(XTRACE_PREFIX):
                    payload, needs_more = _extract_xtrace_payload(marker)
                    if needs_more:
                        self.pending = candidate
                        continue
                    line = f"{'  ' * (depth - 1)}$ {payload}" if payload is not None else candidate
                elif depth and XTRACE_PREFIX.startswith(marker):
                    self.pending = candidate
                    continue
                else:
                    line = candidate
            parts.append(line)
            self.line_start = line.endswith("\n")
        return "".join(parts)
