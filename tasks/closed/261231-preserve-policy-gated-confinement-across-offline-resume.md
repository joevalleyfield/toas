Filed as: 261231-preserve-policy-gated-confinement-across-offline-resume
FKA:
AKA: preserve policy-gated confinement across offline resume
Legacy index:

keywords: active, bugfix, mcp, offline, resume, policy-gated

Related: `261230-mcp-bounded-dispatch`

# Preserve policy-gated confinement across offline resume

## Intent

Persist policy_gated and pinned_workdir on Layer-3 BlockPacket records and carry them through resume_offline so approving or denying one blocked MCP turn does not drop policy gating or workspace confinement on subsequent turns.

## Context & Motivation

`toas mcp serve` dispatches bounded work through `run_offline(..., policy_gated=True, pinned_workdir=self.root)`. Previously, Layer-3 `BlockPacket` records did not persist `policy_gated` or `pinned_workdir`, and `resume_offline` called `run_offline` with the default unconfined settings (`policy_gated=False, pinned_workdir=None`). Approving or denying a single blocked MCP command via `toas offline resume` therefore dropped policy gating and workspace pinning on all subsequent model turns.

## In Scope

- [x] Record `policy_gated` and `pinned_workdir` durably on Layer-3 block `decision` payloads (both runtime blocks in `run_offline` and admission `policy_unavailable` blocks in `mcp_dispatch_admission.py`).
- [x] Propagate `policy_gated` and `pinned_workdir` through `resume_offline`, scoping a one-shot `approved_policy_gated_decision` context in `delegation_guard.py` / `frontier_user_execution.py` so `--reply allow` authorizes only the single human-approved `/decision allow <id>` while keeping subsequent turns strictly policy-gated and confined.
- [x] Document the preserved confinement guarantee in `docs/capabilities.md` and cover allow/deny/policy-unavailable resume paths with end-to-end and in-process tests.

## Out of Scope

- Changing interactive `toas step` or non-policy-gated `toas offline resume` semantics.

## Acceptance Criteria

1. Resuming a policy-gated MCP block with `--reply allow` executes the single approved command in the pinned workspace, blocks subsequent `.toas/` writes and unapproved commands, and emits follow-on Layer-3 blocks with `policy_gated=True` and `pinned_workdir` preserved.
2. Resuming a policy-gated block with `--reply deny` or resuming a `policy_unavailable` block preserves `policy_gated=True` and `pinned_workdir` and rejects human-only frontier shorthand.
3. Full `./scripts/check.sh` passes (100% coverage, acceptance tests, ruff, mypy, workboard invariants, Pylint design metrics).

## Resolution

Completed in `src/toas/runtime/delegation_guard.py`, `src/toas/runtime/frontier_user_execution.py`, `src/toas/runtime/offline_replay_edges.py`, `src/toas/runtime/offline_runner.py`, `src/toas/runtime/mcp_dispatch_admission.py`, `src/toas/runtime/mcp_dispatch.py`, `docs/capabilities.md`, `tests/test_mcp_dispatch.py`, and `tests/test_mcp_dispatch_unit.py`.

## Release Note

After `toas offline resume` on an MCP run, subsequent turns still use the
original workspace and policy. An `allow` reply approves only the reviewed
command, so a later command can require a new decision.
