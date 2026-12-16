# Release review for 2026-12-15

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`  
Outcome: `cut`  
Candidate version and Git tag: `0.0.7.0`  
Release notes: [TOAS 0.0.7.0](../../../docs/releases/0.0.7.0.md)

## Trigger and scope

Closing per-target effort mapping was the 20th task closure since `0.0.6.0`.
The release tripwire counted 20 feature or fix commits one day after that tag.
The release advances the minor component inside epoch 0 for compatible additions
to inline channels, model configuration, shell execution, and editor workflows.

Reviewed the mechanical draft against the landed history, the rolling workboard,
and the roadmap. The release includes the scoped effort mapping in `af782f32`.
The next ready fix is to refuse unresolved successor lineage ties before effects.

## Verification

The integrated primary source passed `./scripts/check.sh` locally on macOS.
The suite reported 5,038 passes, nine skips, 100.00% statement coverage,
and 17 replay-only acceptance passes. Ruff, mypy, workboard invariants, and
the design-metric ratchet passed. The release debt gate reported 491.49
against a maximum of 504.60, a 5.91% reduction from `0.0.6.0`.

A fresh local HTTP fixture verified the mapped `xhigh` and `off` values,
suppression, failure before dispatch for unsupported values, and a
byte-identical request for an unmapped model. Target inspection and the
read-only preview agreed with the captured request outcomes. The replay
preserved each submitted transcript and each prior journal prefix.

The release record and notes follow the verified implementation and planning
commits. The release tag is local.
