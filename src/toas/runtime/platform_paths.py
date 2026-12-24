from __future__ import annotations

import re

_MSYS_DRIVE_PATH = re.compile(r"/([A-Za-z])(?:/(.*))?")


def msys_drive_to_windows(path: str) -> str:
    """Translate a Git Bash drive path before passing it to native Windows APIs."""
    if match := _MSYS_DRIVE_PATH.fullmatch(path):
        drive, rest = match.groups()
        windows_rest = (rest or "").replace("/", "\\")
        return f"{drive.upper()}:\\{windows_rest}"
    return path
