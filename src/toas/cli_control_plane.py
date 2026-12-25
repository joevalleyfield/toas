"""Thin CLI renderer for the parallel control-plane board."""

from __future__ import annotations

import json
from pathlib import Path

from .runtime.control_plane import build_control_plane_snapshot, render_control_plane_snapshot

_USAGE = "usage: toas board [--json] [--workdir <path>]"


def run_board_cli(argv: list[str]) -> str:
    """Parse `toas board` arguments and render the workspace control-plane snapshot."""
    as_json = False
    workdir: str | Path = Path.cwd().resolve()
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--json":
            as_json = True
            i += 1
        elif arg == "--workdir":
            if i + 1 >= len(argv) or not argv[i + 1].strip():
                raise ValueError(_USAGE)
            workdir = argv[i + 1].strip()
            i += 2
        else:
            raise ValueError(_USAGE)
    snapshot = build_control_plane_snapshot(workdir=workdir)
    if as_json:
        return json.dumps(snapshot, indent=2, sort_keys=True)
    return render_control_plane_snapshot(snapshot)
