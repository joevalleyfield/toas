#!/usr/bin/env python3
"""Check pytest timing report against deliberate, non-flaky ratchet budgets."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

DEFAULT_MAX_FAST_TEST_S = 1.5
DEFAULT_MAX_SLOW_TEST_S = 5.0
DEFAULT_MAX_WALL_S = 35.0
MIN_WORKERS_FOR_GATE = 4


def _resolve_mode(explicit: str | None, *, workers: int) -> str:
    raw = (explicit or os.environ.get("TOAS_TIMING_RATCHET") or "auto").strip().lower()
    if raw in {"off", "warn", "gate"}:
        return raw
    if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS") or workers < MIN_WORKERS_FOR_GATE:
        return "warn"
    return "gate"


def evaluate_report(
    report: dict[str, object],
    *,
    max_fast_s: float = DEFAULT_MAX_FAST_TEST_S,
    max_slow_s: float = DEFAULT_MAX_SLOW_TEST_S,
    max_wall_s: float = DEFAULT_MAX_WALL_S,
) -> tuple[list[str], str]:
    wall_s = float(report.get("wall_s", 0.0))  # type: ignore[arg-type]
    workers = int(report.get("workers", 1))  # type: ignore[arg-type]
    tests = list(report.get("tests", []))  # type: ignore[arg-type]

    unmarked_slow: list[tuple[float, str]] = []
    oversized_slow: list[tuple[float, str]] = []
    slow_count = 0
    max_fast_seen = 0.0
    max_slow_seen = 0.0

    for item in tests:
        if not isinstance(item, dict):
            continue
        dur = float(item.get("duration_s", 0.0))
        nodeid = str(item.get("nodeid", ""))
        is_slow = bool(item.get("slow", False))
        if is_slow:
            slow_count += 1
            max_slow_seen = max(max_slow_seen, dur)
            if dur > max_slow_s:
                oversized_slow.append((dur, nodeid))
        else:
            max_fast_seen = max(max_fast_seen, dur)
            if dur > max_fast_s:
                unmarked_slow.append((dur, nodeid))

    violations: list[str] = []
    for dur, nodeid in sorted(unmarked_slow, reverse=True):
        violations.append(
            f"unmarked slow test ({dur:.2f}s > {max_fast_s:.1f}s): {nodeid} "
            "— tighten it or add @pytest.mark.slow"
        )
    for dur, nodeid in sorted(oversized_slow, reverse=True):
        violations.append(
            f"slow test exceeds ceiling ({dur:.2f}s > {max_slow_s:.1f}s): {nodeid} "
            "— split or tighten it"
        )
    if workers >= MIN_WORKERS_FOR_GATE and wall_s > max_wall_s:
        violations.append(
            f"parallel suite wall time {wall_s:.2f}s exceeded budget {max_wall_s:.1f}s "
            f"(workers={workers})"
        )

    summary = (
        f"Test timing ratchet: {len(tests)} tests ({slow_count} slow) in {wall_s:.2f}s "
        f"(workers={workers}, max_fast={max_fast_seen:.2f}s/{max_fast_s:.1f}s, "
        f"max_slow={max_slow_seen:.2f}s/{max_slow_s:.1f}s)"
    )
    return violations, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate pytest timing report against ratchet budgets.")
    parser.add_argument("report", type=Path, help="Path to JSON timing report produced by pytest --timing-report.")
    parser.add_argument("--mode", choices=("auto", "gate", "warn", "off"), default=None)
    parser.add_argument("--max-fast-s", type=float, default=DEFAULT_MAX_FAST_TEST_S)
    parser.add_argument("--max-slow-s", type=float, default=DEFAULT_MAX_SLOW_TEST_S)
    parser.add_argument("--max-wall-s", type=float, default=DEFAULT_MAX_WALL_S)
    args = parser.parse_args(argv)

    data = json.loads(args.report.read_text(encoding="utf-8"))
    workers = int(data.get("workers", 1))
    mode = _resolve_mode(args.mode, workers=workers)
    if mode == "off":
        print("Test timing ratchet: skipped (mode=off)")
        return 0

    violations, summary = evaluate_report(
        data,
        max_fast_s=args.max_fast_s,
        max_slow_s=args.max_slow_s,
        max_wall_s=args.max_wall_s,
    )
    if not violations:
        print(f"{summary} [OK, mode={mode}]")
        return 0

    label = "FAILED" if mode == "gate" else "WARN"
    stream = sys.stderr if mode == "gate" else sys.stdout
    print(f"{summary} [{label}, mode={mode}]", file=stream)
    for line in violations:
        print(f"  - {line}", file=stream)
    return 1 if mode == "gate" else 0


if __name__ == "__main__":
    raise SystemExit(main())
