"""Markdown document patching and local-filesystem TaskTrackerAdapter."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from .tasks_models import (
    TaskBlockRequest,
    TaskCaptureEvent,
    TaskTrackerAdapter,
    format_inbox_item,
    format_micro_item,
    slugify,
)

_BLOCKED_META_KEYS = frozenset(
    {
        "status",
        "blocked by",
        "why blocked",
        "source capture id",
        "active message id",
        "resume condition",
        "suggested resume action",
    }
)


class MarkdownDocument:
    def __init__(self, content: str):
        self.lines = content.splitlines()
        self.headers: list[tuple[int, int, str]] = []
        for idx, line in enumerate(self.lines):
            m = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
            if m:
                self.headers.append((idx, len(m.group(1)), m.group(2).strip()))

    def find_section(self, section_name: str) -> int | None:
        target = section_name.lower()
        for idx, _level, title in self.headers:
            if title.lower() == target:
                return idx
        return None

    def get_section_bounds(self, header_idx: int) -> tuple[int, int]:
        level = next((lvl for idx, lvl, _ in self.headers if idx == header_idx), None)
        if level is None:
            return header_idx + 1, len(self.lines)

        start_idx = header_idx + 1
        end_idx = next(
            (idx for idx, lvl, _ in self.headers if idx > header_idx and lvl <= level),
            len(self.lines),
        )
        return start_idx, end_idx

    def _insert_into_section(self, start_idx: int, end_idx: int, item_text: str) -> None:
        list_items = [
            idx
            for idx in range(start_idx, end_idx)
            if re.match(r"^\s*([-*+]|\d+\.)(\s|$)", self.lines[idx])
        ]
        if list_items:
            indent_match = re.match(r"^(\s*)", self.lines[list_items[0]])
            indent = indent_match.group(1) if indent_match else ""
            self.lines.insert(list_items[-1] + 1, f"{indent}- [ ] {item_text}")
            return

        last_non_blank = max(
            (idx for idx in range(start_idx, end_idx) if self.lines[idx].strip()),
            default=None,
        )
        if last_non_blank is not None:
            self.lines[last_non_blank + 1 : last_non_blank + 1] = ["", f"- [ ] {item_text}"]
        elif start_idx == end_idx:
            self.lines.insert(start_idx, f"- [ ] {item_text}")
        else:
            self.lines[start_idx:end_idx] = ["", f"- [ ] {item_text}"]

    def edit_task_section(self, section_name: str, item_text: str) -> None:
        header_idx = self.find_section(section_name)
        if header_idx is not None:
            start_idx, end_idx = self.get_section_bounds(header_idx)
            self._insert_into_section(start_idx, end_idx, item_text)
            return

        if self.lines:
            while self.lines and self.lines[-1].strip() == "":
                self.lines.pop()
            self.lines.append("")
        self.lines.extend([f"## {section_name}", "", f"- [ ] {item_text}"])

    def mark_blocked(self, metadata_lines: list[str]) -> bool:
        h1_idx = next((idx for idx, level, _ in self.headers if level == 1), None)
        if h1_idx is None:
            return False

        insert_idx = h1_idx + 1
        remove_count = 0
        while insert_idx + remove_count < len(self.lines):
            line = self.lines[insert_idx + remove_count]
            m = re.match(r"^\s*-\s+\*\*([^*]+):\*\*\s+.*$", line)
            if m and m.group(1).strip().lower() in _BLOCKED_META_KEYS:
                remove_count += 1
                continue
            break

        new_lines = [f"- {line}" for line in metadata_lines]
        self.lines[insert_idx : insert_idx + remove_count] = new_lines
        return True

    def serialize(self) -> str:
        if not self.lines:
            return ""
        return "\n".join(self.lines) + "\n"


def _expected_checklist_item(event: TaskCaptureEvent) -> str | None:
    p = event.payload
    if event.outcome.target == "micro":
        return format_micro_item(p.title, p.evidence)
    if event.outcome.target == "inbox":
        return format_inbox_item(p.title, p.kind, p.evidence, p.active_task_id)
    return None


class LocalMarkdownAdapter(TaskTrackerAdapter):
    def __init__(self, workspace_root: Path):
        self.workspace_root = workspace_root.resolve()

    def log_event(self, event: TaskCaptureEvent) -> None:
        tasks_dir = self.workspace_root / "tasks"
        tasks_dir.mkdir(parents=True, exist_ok=True)
        ledger_path = tasks_dir / "events.jsonl"
        with ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event.to_dict()) + "\n")

    def find_existing_event(
        self,
        title: str,
        kind: str,
        active_task_id: str | None,
        capture_id: str | None = None,
    ) -> TaskCaptureEvent | None:
        ledger_path = self.workspace_root / "tasks" / "events.jsonl"
        if not ledger_path.exists():
            return None

        best_match = None
        with ledger_path.open("r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = TaskCaptureEvent.from_dict(json.loads(line))
                except Exception:
                    continue
                if capture_id and event.capture_id == capture_id:
                    return event
                if (
                    event.payload.title == title
                    and event.payload.kind == kind
                    and event.payload.active_task_id == active_task_id
                ):
                    best_match = event
        return best_match

    @staticmethod
    def _file_contains_checklist_item(full_path: Path, item_text: str) -> bool:
        try:
            content = full_path.read_text(encoding="utf-8")
            pattern = rf"-\s*\[[ xX/]\]\s*{re.escape(item_text)}"
            return bool(re.search(pattern, content))
        except Exception:
            return False

    def verify_physical_event(self, event: TaskCaptureEvent) -> bool:
        file_path = event.outcome.file_path
        if not file_path:
            return False

        full_path = self.workspace_root / file_path
        if not full_path.exists():
            return False

        if event.outcome.target in ("macro", "blocker"):
            return True

        expected_item = _expected_checklist_item(event)
        if expected_item is None:
            return False
        return self._file_contains_checklist_item(full_path, expected_item)

    def _sync_workboard(self) -> None:
        script_path = self.workspace_root / "tasks" / "scripts" / "sync_workboard.py"
        if not script_path.exists():
            return
        try:
            subprocess.run(
                [sys.executable, str(script_path)],
                cwd=str(self.workspace_root),
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception:
            pass

    def get_next_task_id(self) -> int:
        open_dir = self.workspace_root / "tasks" / "open"
        if not open_dir.exists():
            return 1
        max_id = 0
        for p in open_dir.glob("*.md"):
            match = re.match(r"^(\d+)-", p.name)
            if match:
                try:
                    max_id = max(max_id, int(match.group(1)))
                except ValueError:
                    continue
        return max_id + 1

    def _resolve_task_file(self, task_id_or_file: str) -> Path | None:
        if not task_id_or_file:
            return None
        if "/" in task_id_or_file or task_id_or_file.endswith(".md"):
            candidates = (
                self.workspace_root / task_id_or_file,
                self.workspace_root / "tasks" / "open" / Path(task_id_or_file).name,
            )
            return next((c.resolve() for c in candidates if c.exists()), None)

        open_dir = self.workspace_root / "tasks" / "open"
        if not open_dir.exists():
            return None
        target = str(task_id_or_file)
        for p in open_dir.glob("*.md"):
            match = re.match(r"^(\d+)-", p.name)
            if (match and match.group(1) == target) or p.stem == target:
                return p.resolve()
        return None

    def edit_task_section(self, task_file: str, section: str, item_text: str) -> bool:
        p = self._resolve_task_file(task_file)
        if not p or not p.exists():
            return False

        doc = MarkdownDocument(p.read_text(encoding="utf-8"))
        doc.edit_task_section(section, item_text)
        p.write_text(doc.serialize(), encoding="utf-8")
        return True

    def create_standalone_task(
        self,
        task_id: int,
        title: str,
        kind: str,
        *,
        evidence: str = "",
        active_task_id: str | None = None,
        active_message_id: str | None = None,
    ) -> str:
        open_dir = self.workspace_root / "tasks" / "open"
        open_dir.mkdir(parents=True, exist_ok=True)

        filename = f"{task_id}-{slugify(title)}.md"
        file_path = open_dir / filename

        kw_line = f"keywords: {kind}, captured"
        if active_message_id:
            kw_line += f", active_message_id={active_message_id}"

        why_text = (
            f"Captured during execution of active task {active_task_id}."
            if active_task_id
            else "Captured from active execution thread."
        )
        evidence_block = f"\n## Evidence\n\n{evidence}\n" if evidence else ""

        content = (
            f"# {task_id} {title}\n"
            f"{kw_line}\n\n"
            "## Goal\n\n"
            f"{title}\n\n"
            "## Why\n\n"
            f"{why_text}\n\n"
            "## Scope\n\n"
            f"- [ ] Implement {title}\n"
            f"{evidence_block}"
        )
        file_path.write_text(content, encoding="utf-8")
        return f"tasks/open/{filename}"

    def mark_task_blocked(self, request: TaskBlockRequest) -> bool:
        p = self._resolve_task_file(request.parent_task_file)
        if not p or not p.exists():
            return False

        doc = MarkdownDocument(p.read_text(encoding="utf-8"))
        cond = (
            request.resume_condition or f"Blocker task at {request.blocker_task_file} is completed."
        )
        act = (
            request.suggested_resume_action
            or "Verify the blocker is resolved and mark parent task status as active."
        )
        metadata_lines = [
            "**Status:** blocked",
            f"**Blocked By:** {request.blocker_task_file}",
            f"**Why Blocked:** {request.why_blocked}",
            f"**Source Capture ID:** {request.capture_id}",
        ]
        if request.active_message_id:
            metadata_lines.append(f"**Active Message ID:** {request.active_message_id}")
        metadata_lines.extend(
            [
                f"**Resume Condition:** {cond}",
                f"**Suggested Resume Action:** {act}",
            ]
        )

        if doc.mark_blocked(metadata_lines):
            p.write_text(doc.serialize(), encoding="utf-8")
            return True
        return False

    def route_to_inbox(
        self,
        title: str,
        kind: str,
        evidence: str = "",
        active_task_id: str | None = None,
    ) -> str:
        open_dir = self.workspace_root / "tasks" / "open"
        open_dir.mkdir(parents=True, exist_ok=True)

        inbox_path = open_dir / "inbox.md"
        if not inbox_path.exists():
            inbox_path.write_text(
                "# Task Review Inbox\n\n"
                "This file tracks low-confidence task capture events for manual review.\n\n"
                "## Items\n\n",
                encoding="utf-8",
            )

        item_text = format_inbox_item(title, kind, evidence, active_task_id)
        self.edit_task_section("tasks/open/inbox.md", "Items", item_text)
        return "tasks/open/inbox.md"
