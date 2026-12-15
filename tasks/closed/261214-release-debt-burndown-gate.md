Filed as: 261214-release-debt-burndown-gate
FKA:
AKA: release metrics burndown, 3.4 percent half-life gate
Legacy index:

keywords: governance, maintainability, active, tooling, docs, release, metrics

# Enforce 3.4% per-release design-metric debt burn-down gate

## Intent

Make the Pylint design-metric ratchet actively pay down grandfathered debt on every release (3.4% normalized-excess reduction per release, ~20-release half-life) rather than relying on voluntary cleanup, while keeping daily feature commits unblocked and keeping the operator out of the critical path.

## In Scope

- [x] Add normalized-excess debt math and `--release-gate` (default `3.4%` reduction vs. `<last_tag>:scripts/metrics_baseline.json`) to `scripts/check_metrics.py`.
- [x] Surface the release burn-down target, remaining debt gap, and top 3 debt files in `scripts/release_tripwire.py`.
- [x] Document the 3.4% burn-down gate in `docs/release-process.md` and wire automatic pre-release decomposition scheduling into `docs/pm-engineering-cycle.md`.

## Acceptance Criteria

1. `uv run python scripts/check_metrics.py --release-gate` compares current debt against `<last_tag>:scripts/metrics_baseline.json` and fails with the exact shortfall and top 3 debt files when reduction is `< 3.4%`.
2. `uv run python scripts/release_tripwire.py` reports both tripwire status and burn-down readiness without duplicating debt math.
3. `docs/release-process.md` and `docs/pm-engineering-cycle.md` document the autonomous pre-release decomposition loop.
