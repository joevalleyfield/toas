"""File-backed edits to a single shell grant layer."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import tomllib

from ..config import discover_config_paths

_BEGIN = "# BEGIN TOAS shell grants"
_END = "# END TOAS shell grants"


def write_scoped_shell_grants(scope: str, action: str, grants: tuple[str, ...] = ()) -> Path:
    system, user, legacy_user, workspace, legacy_workspace, *_ = discover_config_paths(
        workdir=Path.cwd()
    )
    targets = {
        "global": system,
        "user": legacy_user if legacy_user.is_file() else user,
        "workspace": legacy_workspace if legacy_workspace.is_file() else workspace,
    }
    path = targets[scope].resolve()
    lock_path = path.with_name(f".{path.name}.toas-lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("x"):
            pass
    except OSError as exc:
        raise ValueError(f"cannot lock shell config {path}: {exc}") from exc
    temporary = None
    try:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        config = tomllib.loads(current)
        old = config.get("shell_grants", {})
        if "shell_grants" in config:
            before, marker, tail = current.rpartition(_BEGIN + "\n")
            _, end, after = tail.partition(_END + "\n")
            if not marker or not end or "shell_grants" in tomllib.loads(before + after):
                raise ValueError("shell_grants must be inside the managed section")
            current = before + after

        added = set(old.get("add", ()))
        removed = set(old.get("remove", ()))
        if action == "reset":
            added.clear()
            removed.clear()
        else:
            added.difference_update(grants)
            removed.difference_update(grants)
            if action == "add":
                added.update(grants)
            if action == "remove":
                removed.update(grants)

        if added or removed:
            current = current.rstrip("\n") + ("\n\n" if current else "")
            current += (
                f"{_BEGIN}\n[shell_grants]\n"
                f"add = {json.dumps(sorted(added), ensure_ascii=False)}\n"
                f"remove = {json.dumps(sorted(removed), ensure_ascii=False)}\n"
                f"{_END}\n"
            )
        tomllib.loads(current)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as output:
            temporary = Path(output.name)
            output.write(current)
        if path.exists():
            temporary.chmod(path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot update shell config {path}: {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        lock_path.unlink()
    return path
