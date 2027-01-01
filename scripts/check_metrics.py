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

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_release import git_command  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = Path(__file__).resolve().parent / "metrics_baseline.json"
BASELINE_REL = "scripts/metrics_baseline.json"
TARGET_DIR = "src/toas"
RELEASE_BURNDOWN_PCT = 3.4  # ~20-release half-life: (1 - 0.034)^20 ~= 0.5007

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

RULE_TO_LIMIT_KEY: dict[str, str] = {
    "C0302": "max-module-lines",
    "R0902": "max-attributes",
    "R0904": "max-public-methods",
    "R0911": "max-returns",
    "R0912": "max-branches",
    "R0913": "max-args",
    "R0914": "max-locals",
    "R0915": "max-statements",
    "R0916": "max-bool-expr",
    "R0917": "max-positional-arguments",
    "R1702": "max-nested-blocks",
    "R1260": "max-complexity",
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


def normalized_excess(
    violations: dict[str, int],
    ideal_limits: dict[str, int] = IDEAL_LIMITS,
) -> float:
    total = 0.0
    for key, actual in violations.items():
        _, _, rule = key.rsplit(":", 2)
        ideal = ideal_limits[RULE_TO_LIMIT_KEY[rule]]
        if actual > ideal:
            total += (actual - ideal) / ideal
    return round(total, 4)


def top_debt_files(
    violations: dict[str, int],
    *,
    limit: int = 3,
    ideal_limits: dict[str, int] = IDEAL_LIMITS,
) -> list[tuple[str, float]]:
    by_file: dict[str, float] = {}
    for key, actual in violations.items():
        path, _, rule = key.rsplit(":", 2)
        ideal = ideal_limits[RULE_TO_LIMIT_KEY[rule]]
        if actual > ideal:
            by_file[path] = by_file.get(path, 0.0) + (actual - ideal) / ideal
    ranked = sorted(by_file.items(), key=lambda kv: (-kv[1], kv[0]))
    return [(path, round(score, 2)) for path, score in ranked[:limit]]


def latest_release_tag() -> str | None:
    proc = subprocess.run(
        git_command(REPO_ROOT, "tag", "--sort=creatordate"),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    tags = [
        line.strip()
        for line in proc.stdout.splitlines()
        if line.strip() and not line.strip().startswith("archive/")
    ]
    return tags[-1] if tags else None


def load_baseline_at_tag(tag: str) -> dict[str, int] | None:
    proc = subprocess.run(
        git_command(REPO_ROOT, "show", f"{tag}:{BASELINE_REL}"),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    data = json.loads(proc.stdout)
    return {str(k): int(v) for k, v in data.get("violations", {}).items()}


def evaluate_release_burndown(
    current_violations: dict[str, int],
    *,
    since_tag: str | None = None,
    min_reduction_pct: float = RELEASE_BURNDOWN_PCT,
) -> dict[str, object]:
    tag = since_tag or latest_release_tag()
    curr_debt = normalized_excess(current_violations)
    top_files = top_debt_files(current_violations, limit=3)
    if not tag:
        return {
            "ok": True,
            "reason": "no prior release tag",
            "since_tag": None,
            "prev_debt": None,
            "curr_debt": curr_debt,
            "target_debt": None,
            "shortfall": 0.0,
            "min_reduction_pct": min_reduction_pct,
            "top_files": top_files,
        }
    prev_violations = load_baseline_at_tag(tag)
    if prev_violations is None:
        return {
            "ok": True,
            "reason": f"no baseline recorded at tag {tag}",
            "since_tag": tag,
            "prev_debt": None,
            "curr_debt": curr_debt,
            "target_debt": None,
            "shortfall": 0.0,
            "min_reduction_pct": min_reduction_pct,
            "top_files": top_files,
        }
    prev_debt = normalized_excess(prev_violations)
    if prev_debt == 0.0:
        return {
            "ok": curr_debt == 0.0,
            "reason": "debt already zero" if curr_debt == 0.0 else "debt regressed above zero",
            "since_tag": tag,
            "prev_debt": 0.0,
            "curr_debt": curr_debt,
            "target_debt": 0.0,
            "shortfall": round(curr_debt, 2),
            "min_reduction_pct": min_reduction_pct,
            "top_files": top_files,
        }
    if prev_debt <= 1.0:
        ok = curr_debt < prev_debt or curr_debt == 0.0
        target = 0.0
    else:
        target = round(prev_debt * (1.0 - min_reduction_pct / 100.0), 2)
        ok = curr_debt <= target
    shortfall = max(0.0, round(curr_debt - target, 2))
    achieved_pct = round(100.0 * (prev_debt - curr_debt) / prev_debt, 2)
    return {
        "ok": ok,
        "reason": (
            f"reduced {achieved_pct:.2f}% (target >= {min_reduction_pct:.1f}%)"
            if ok
            else f"reduced {achieved_pct:.2f}%, need >= {min_reduction_pct:.1f}% (shed {shortfall:.2f} more)"
        ),
        "since_tag": tag,
        "prev_debt": round(prev_debt, 2),
        "curr_debt": round(curr_debt, 2),
        "target_debt": target,
        "shortfall": shortfall,
        "achieved_pct": achieved_pct,
        "min_reduction_pct": min_reduction_pct,
        "top_files": top_files,
    }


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
    parser.add_argument(
        "--release-gate",
        action="store_true",
        help="Also enforce per-release normalized-excess burn-down vs. the latest git tag.",
    )
    parser.add_argument(
        "--since-tag",
        default=None,
        help="Override the prior release tag for --release-gate.",
    )
    parser.add_argument(
        "--min-reduction-pct",
        type=float,
        default=RELEASE_BURNDOWN_PCT,
        help=f"Minimum normalized-excess reduction percent for --release-gate (default {RELEASE_BURNDOWN_PCT}).",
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

    if args.release_gate:
        gate = evaluate_release_burndown(
            observed,
            since_tag=args.since_tag,
            min_reduction_pct=args.min_reduction_pct,
        )
        if not gate["ok"]:
            print(
                f"Release burn-down gate failed vs {gate['since_tag']}: "
                f"debt {gate['curr_debt']:.2f} > target {gate['target_debt']:.2f} "
                f"({gate['reason']}).",
                file=sys.stderr,
            )
            top = gate["top_files"]
            if top:
                print("Top debt files:", file=sys.stderr)
                for path, score in top:
                    print(f"  {score:6.2f}  {path}", file=sys.stderr)
            return 1
        print(
            f"Release burn-down gate passed vs {gate['since_tag']} "
            f"(debt {gate['curr_debt']:.2f}; {gate['reason']})."
        )
        return 0

    print(
        f"Code-quality metrics ratchet passed ({len(baseline)} grandfathered entries, "
        f"debt {normalized_excess(baseline):.2f})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
