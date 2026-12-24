"""Request a human decision without coupling its delivery to execution."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Protocol


@dataclass(frozen=True)
class DecisionMessage:
    id: str
    subject: str
    what_happened: str
    question: str
    choices: tuple[str, ...]
    source: str


class DecisionTransport(Protocol):
    def publish(self, message: DecisionMessage) -> None: ...

    def poll(self, message_id: str) -> str | None: ...


class ExecutableDecisionTransport:
    """Use the optional standalone messaging executable for delivery."""

    def __init__(self, directory: Path, *, executable: str = "agent-messaging"):
        self.directory = directory
        self.executable = executable

    def publish(self, message: DecisionMessage) -> None:
        self._run(
            ["publish", "--state-dir", str(self.directory)], stdin=json.dumps(asdict(message))
        )

    def poll(self, message_id: str) -> str | None:
        output = self._run(["poll", "--state-dir", str(self.directory), "--id", message_id])
        try:
            answer = json.loads(output)
        except ValueError as exc:
            raise RuntimeError("messaging poll returned invalid JSON") from exc
        if not isinstance(answer, dict) or "choice" not in answer:
            raise RuntimeError("messaging poll returned no choice field")
        choice = answer["choice"]
        if choice is not None and not isinstance(choice, str):
            raise RuntimeError("messaging poll returned an invalid choice")
        return choice

    def _run(self, args: list[str], *, stdin: str = "") -> str:
        try:
            result = subprocess.run(
                [self.executable, *args],
                input=stdin,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"messaging {args[0]} failed: {exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.strip() or f"exit {result.returncode}"
            raise RuntimeError(f"messaging {args[0]} failed: {detail}")
        return result.stdout


class LocalDecisionInbox:
    """An inspectable, credential-free transport for local runs and CI."""

    def __init__(self, directory: Path):
        self.directory = directory

    def publish(self, message: DecisionMessage) -> None:
        if len(message.choices) < 2 or len(set(message.choices)) != len(message.choices):
            raise ValueError("a decision message needs at least two distinct choices")
        self._publish_json(self._path(message.id, "request"), asdict(message))

    def read(self, message_id: str) -> DecisionMessage:
        request = json.loads(self._path(message_id, "request").read_text(encoding="utf-8"))
        request["choices"] = tuple(request["choices"])
        return DecisionMessage(**request)

    def reply(self, message_id: str, choice: str) -> None:
        if choice not in self.read(message_id).choices:
            raise ValueError(f"unknown choice for decision {message_id}: {choice!r}")
        self._publish_json(self._path(message_id, "reply"), {"choice": choice})

    def poll(self, message_id: str) -> str | None:
        message = self.read(message_id)
        try:
            reply = self._path(message_id, "reply").read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        choice = json.loads(reply)["choice"]
        if choice not in message.choices:
            raise ValueError(f"unknown choice for decision {message_id}: {choice!r}")
        return choice

    def _path(self, message_id: str, kind: str) -> Path:
        if re.fullmatch(r"[a-zA-Z0-9_-]+", message_id) is None:
            raise ValueError("invalid decision message ID")
        return self.directory / f"{message_id}.{kind}.json"

    def _publish_json(self, path: Path, payload: dict) -> None:
        content = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        self.directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.directory) as staging_directory:
            with NamedTemporaryFile(
                dir=staging_directory, mode="w", encoding="utf-8", delete=False
            ) as staged:
                staged.write(content)
            try:
                # Readers see a complete document, and competing writers cannot replace it.
                os.link(staged.name, path)
            except FileExistsError:
                if path.read_text(encoding="utf-8") != content:
                    raise
