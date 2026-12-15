#!/usr/bin/env python3
"""Monotonic Pylint design-metric ratchet for src/toas/.

New code must meet the ideal thresholds defined below. Existing violators are
grandfathered in scripts/metrics_baseline.json at their current value and may
only shrink. Use --update-ratchet to lower or remove baseline entries after
improving code (it never raises a ceiling or adds a new violator).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = Path(__file__).resolve().parent / "metrics_baseline.json"
TARGET_DIR = "src/toas"

# Ideal thresholds for newcomers (all classic Spyder/Pylint design rules + McCabe).
IDEAL_LIMITS: dict[str, int] = {
    "max-module-lines": 500,          # C0302 too-many-lines
    "max-attributes": 10,             # R0902 too-many-instance-attributes
    "max-public-methods": 15,         # R0904 too-many-public-methods
    "max-returns": 6,                 # R0911 too-many-return-statements
    "max-branches": 12,               # R0912 too-many-branches
    "max-args": 6,                    # R0913 too-many-arguments
    "max-locals": 15,                 # R0914 too-many-locals
    "max-statements": 50,             # R0915 too-many-statements
    "max-bool-expr": 5,               # R0916 too-many-boolean-expressions
    "max-positional-arguments": 4,    # R0917 too-many-positional-arguments
    "max-nested-blocks": 5,           # R1702 too-many-nested-blocks
    "max-complexity": 12,             # R1260 too-complex (mccabe)
}

ENABLED_RULES = (
    "too-many-lines,"
    "too-many-instance-attributes,"
    "too-many-public-methods,"
    "too-many-return-statements,"
    "too-many-branches,"
    "too-many-arguments,"
    "too-many-locals,"
    "too-many-statements,"
    "too-many-boolean-expressions,"
    "too-many-positional-arguments,"
    "too-many-nested-blocks,"
    "too-complex"
)

RATIO_RE = re.compile(r"\((\d+)/\d+\)")
MCCABE_RE = re.compile(r"McCabe rating is (\d+)")


def _extract_actual(message_id: str, message: str) -> int:
    if message_id == "R1260":
        match = MCCABE_RE.search(message)
    else:
        match = RATIO_RE.search(message)
    if not match:
        raise RuntimeError(f"Could not parse metric value from {message_id}: {message!r}")
    return int(match.group(1))


def collect_metrics() -> dict[str, int]:
    cmd = [
        sys.executable,
        "-m",
        "pylint",
        "-j",
        "0",
        "--load-plugins=pylint.extensions.mccabe",
        "--disable=all",
        f"--enable={ENABLED_RULES}",
        *(f"--{flag}={value}" for flag, value in IDEAL_LIMITS.items()),
        "--output-format=json",
        TARGET_DIR,
    ]
    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # Pylint exits nonzero when messages are emitted; bit 32 (usage error) or 1 (fatal)
    # indicates a real invocation failure.
    if proc.returncode & (1 | 32):
        raise RuntimeError(f"pylint failed (rc={proc.returncode}): {proc.stderr.strip()}")
    raw = proc.stdout.strip()
    entries = json.loads(raw) if raw else []
    observed: dict[str, int] = {}
    for item in entries:
        msg_id = str(item["message-id"])
        rel_path = Path(str(item["path"])).as_posix()
        obj = str(item.get("obj") or "<module>")
        actual = _extract_actual(msg_id, str(item["message"]))
        key = f"{rel_path}:{obj}:{msg_id}"
        observed[key] = max(observed.get(key, 0), actual)
    return dict(sorted(observed.items()))


def _load_baseline() -> dict[str, int]:
    if not BASELINE_PATH.exists():
        raise FileNotFoundError(
            f"Missing baseline file {BASELINE_PATH}; run with --init-baseline first."
        )
    data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    return {str(k): int(v) for k, v in data.get("violations", {}).items()}


def _save_baseline(violations: dict[str, int]) -> None:
    payload = {
        "ideal_limits": IDEAL_LIMITS,
        "violations": dict(sorted(violations.items())),
    }
    BASELINE_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--init-baseline",
        action="store_true",
        help="Write a fresh baseline from current src/toas/ measurements.",
    )
    mode.add_argument(
        "--update-ratchet",
        action="store_true",
        help="Monotonically lower or remove baseline entries where code improved.",
    )
    args = parser.parse_args()

    observed = collect_metrics()

    if args.init_baseline:
        _save_baseline(observed)
        print(f"Initialized {BASELINE_PATH.relative_to(REPO_ROOT)} with {len(observed)} entries.")
        return 0

    baseline = _load_baseline()
    new_violations: list[tuple[str, int]] = []
    regressions: list[tuple[str, int, int]] = []
    improvements: list[tuple[str, int, int]] = []
    resolved: list[tuple[str, int]] = []

    for key, actual in observed.items():
        if key not in baseline:
            new_violations.append((key, actual))
        elif actual > baseline[key]:
            regressions.append((key, baseline[key], actual))
        elif actual < baseline[key]:
            improvements.append((key, baseline[key], actual))

    for key, ceiling in baseline.items():
        if key not in observed:
            resolved.append((key, ceiling))

    if args.update_ratchet:
        updated = dict(baseline)
        for key, _old, new_val in improvements:
            updated[key] = new_val
        for key, _old in resolved:
            updated.pop(key, None)
        _save_baseline(updated)
        print(
            f"Ratcheted {BASELINE_PATH.relative_to(REPO_ROOT)}: "
            f"{len(improvements)} lowered, {len(resolved)} removed, "
            f"{len(updated)} remaining."
        )
        if not new_violations and not regressions:
            return 0

    if new_violations or regressions:
        if new_violations:
            print("New design-metric violations (must meet ideal limits):", file=sys.stderr)
            for key, actual in new_violations:
                print(f"  + {key} = {actual}", file=sys.stderr)
        if regressions:
            print("Regressed design-metric violations (exceeded ratchet ceiling):", file=sys.stderr)
            for key, ceiling, actual in regressions:
                print(f"  ^ {key}: {ceiling} -> {actual}", file=sys.stderr)
        return 1

    if improvements or resolved:
        print(
            f"Design metrics improved ({len(improvements)} lowered, {len(resolved)} resolved). "
            "Run `uv run python scripts/check_metrics.py --update-ratchet` to lock in the lower ceilings.",
            file=sys.stderr,
        )
        return 1

    print(f"Code-quality metrics ratchet passed ({len(baseline)} grandfathered entries).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
