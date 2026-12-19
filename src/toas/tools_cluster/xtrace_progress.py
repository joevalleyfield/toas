"""Display xtrace progress without changing the captured process stream."""

from collections.abc import Callable
from dataclasses import dataclass

XTRACE_MARKER = "::toas:xtrace: "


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
                if depth and marker.startswith(XTRACE_MARKER):
                    line = f"{'  ' * (depth - 1)}$ {marker[len(XTRACE_MARKER):]}"
                elif depth and XTRACE_MARKER.startswith(marker):
                    self.pending = candidate
                    continue
                else:
                    line = candidate
            parts.append(line)
            self.line_start = line.endswith("\n")
        return "".join(parts)
