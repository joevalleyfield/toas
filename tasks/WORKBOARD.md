# TOAS Workboard

> **Status:** Active Development
> **Last Sync:** 2026-12-30

## 0. Manual Triage

### Current focus — 2026-12-29

- **Backend status fingerprint.** [Preserve backend status fingerprint](closed/261229-preserve-backend-status-fingerprint.md)
  closed in `2c8eda44`. Both `toas daemon` and the stdio session host now
  forward the full backend status payload (including `fingerprint`) to
  `ModelBackendLifecycle.status`, reporting `status=stale` with restart
  guidance and the original PID when managed startup configuration changes.
- **Next.** Settle design decisions and split bounded follow-ons in either
  [the branch-prefix eval loop](open/261229-branch-prefix-eval-loop-and-retroactive-journal-miner.md)
  or [the outbound MCP server adapter](open/261229-toas-mcp-server-adapter.md),
  or take a bounded debt burn-down slice on top debt files
  (`apply_patch_ops.py`, `tasks.py`, `operator_command_config_help.py`).
- **Cadence.** [0.0.16.0](../docs/releases/0.0.16.0.md) shipped with
  [cross-platform verification](recurring/runs/2026-12-29-release-review-weekly-tagged-lane.md).
  Next review at 20 closures or seven days with a feature or fix.
  Debt target `<= 214.56` (currently `222.11`).

### Queue reading

The generated queue includes implementation, requirements, research, and
deferred work. Several broad parents contain landed slices and need a
remaining-gap audit. The dated inventory and theme counts below come from the
[October 20 open-set review](closed/261020-open-set-workboard-review.md).

### October 20 inventory

| Theme | Open | Review disposition |
| --- | ---: | --- |
| State-mode operation | 5 | Alpha exists. Request-composition/resilience has concrete experiments; artifact capture and failure memory need bounded design choices. |
| Policy, authority, and explicit objectives | 4 | Branch-projected policy program, scoped engine, provenance inspection, and one-shot ingress are complete. Central exec-grant matchers and declared objectives remain open. |
| Execution ingress and source fidelity | 6 | Native/text ingress, language fences, source references, retry adapters, materialization, and extraction boundaries have mixed landed and prospective scope. |
| Platform and patch behavior | 5 | October 20 inventory; October 30 follow-up closes launcher and MSYS verification. Native Windows checks, gVim smoke, and initialized MSYS smoke pass. Patch research remains parked. |
| Operator projections and provenance | 6 | Discovery, turn IDs, highlighting, focus/map projections, and assistance trailers are mostly design or partial-probe work. |
| Architecture, history, and stream observation | 7 | Coordination and research homes; no new storage or corruption project is implied. Telemetry and stderr separation need a concrete consumer or reproduction. |
| Release operation | 2 | Existing recurring release process plus conditional helper ergonomics; not missing release infrastructure. |
| Parked performance, orchestration, and planning experiments | 10 | Preserve as options. Age and stale markers alone do not promote them. |

### Practical sequence

1. **Gemini REST native ingress (advertisement + correlation complete).** Live
   `gemini-4-hydrogen` advertisement and native `functionCall`/`functionResponse`
   correlation (preserving `part.thoughtSignature`, provider `functionCall.id`,
   and `modelVersion`) are verified in JSON and SSE under
   [Gemini REST native result correlation](closed/261216-gemini-rest-native-result-correlation.md)
   and the [ingress parent](closed/260803-tool-intent-ingress-separation.md#gemini-rest-advertisement-boundary-2026-12-02).
2. **Workspace policy authority for state and source references (closed).**
   The [policy session follow-on](closed/261208-policy-hook-launch-and-session-context.md)
   and [rollover follow-on](closed/261208-carry-active-policy-on-journal-rollover.md)
   are closed: automatic state batches pass through `.toas/policy.py`, state
   `/approve` and `USER`/`CONTROL /run` carry explicit operator authority, and
   `toas policy init` uses `require_workspace_paths(respect_unbounded=True)`.
3. **Handle platform reports through current reproductions.** October 30
   verification closes the old launcher and MSYS evidence questions; gVim smoke
   also passes. MSYS Vim requires its initialized MSYS environment; direct
   native launch is outside scope. Linux parity remains unmeasured here.
4. **Keep larger capability research conditional.** Scripted cohorts,
   merged-history provenance, alternative frontends, inferred focus, and
   workboard automation should produce one bounded consumer/contract before
   becoming implementation programs.

The September operator vote still supplies useful values: explicit authority,
compact config feedback, and source-preserving recovery. Config-help work and
several fidelity fixes are closed. The August native-ingress/fence ordering is
historical context: executable lanes and `json exec` already have landed slices.
Neither dated vote is a literal current queue.

### Working boundaries

- Direct user execution and assistant capability policy remain distinct.
- Branch-local policy and append-only history remain authoritative; transport
  and editor adapters preserve their meaning.
- Interactive transcript coordination has shipped. Revisit scripted cohorts
  when an operator needs batch coordination beyond the current board.
- Use [runtime ownership](../docs/runtime-ownership.md) for architecture
  guidance, `260920-branch-projected-policy-program` for policy decomposition,
  and `260926-state-step-requirements` for state-mode requirements. Their
  existence does not authorize broad refactoring or reopen completed children.
- Release review is recurring operation. Add helpers when a manual review
  exposes repetitive friction, and keep the check gate in `docs/checks.md`.

### Relationship Roots

*Open coordination/requirements homes; inclusion is not execution priority.*

<!-- WORKBOARD:RELATIONSHIP_ROOTS:START -->
- `260627-release-process-and-weekly-release-lane`
- `261229-branch-prefix-eval-loop-and-retroactive-journal-miner`
<!-- WORKBOARD:RELATIONSHIP_ROOTS:END -->

### Active Arc Map

*Generated first-mention relationship tree; repeated tasks use `@task-id`.*

<!-- WORKBOARD:RELATIONSHIP_TREE:START -->
- 260627-release-process-and-weekly-release-lane Release Process And Weekly Release Lane (related `260628-project-checks-and-ci-posture`, `260627-release-helper-tooling`)
- 261229-branch-prefix-eval-loop-and-retroactive-journal-miner Branch-prefix eval loop and retroactive journal miner (related `261213-effort-behavioral-effect-unmeasured`, `261215-settled-claims-and-frontier-pinned-invariants`, `261111-spill-threshold-tuning`)
  - 261230-tier1-branch-prefix-evals Compare model lanes on a frozen branch prefix
<!-- WORKBOARD:RELATIONSHIP_TREE:END -->

## 1. Open Queue

*Generated inventory. Read Manual Triage for readiness and sequencing.*

<!-- WORKBOARD:NOW:START -->
- **[T260428-cross-repo-intent-routing]** Define scope/routing semantics for intents that span multiple repositories/workspaces without violating local history invariants. ⚠️ Stale
- **[T260509-multi-operator-orchestration]** Evaluate how TOAS can support an operator/driver relationship in which a human or Codex holds the larger intent and trajectory, while TOAS and its con... ⚠️ Stale
- **[T260524-attention-focused-workboard-layout]** Design and implement an "Attention-Focused" layout for the Workboard that highlights high-impact tasks and suppresses noise. ⚠️ Stale
- **[T260524-auto-inferred-task-dependencies]** Develop a mechanism to automatically infer task dependencies from code changes and commit history, reducing manual overhead and improving accuracy. ⚠️ Stale
- **[T260524-exploratory-work-representation-model]** Define a flexible task schema that supports both "Verified Implementation" tasks and "Exploratory/Research" tasks without forcing one into the other's... ⚠️ Stale
- **[T260524-workboard-as-control-surface]** Transform `WORKBOARD.md` from a passive report into an active control surface that allows the operator to influence system behavior. ⚠️ Stale
- **[T260627-release-process-and-weekly-release-lane]** Release Process And Weekly Release Lane
- **[T260823-conversation-map-projection]** Explore an inspectable conversation-map projection that reifies intent-tracking events, focus changes, and related provenance without adding cognitive... ⚠️ Stale
- **[T260823-intent-tail-focus-trace]** Explore how TOAS can derive a durable or inspectable trace of changing focus from intent-tracking tails and surrounding transcript evidence. ⚠️ Stale
- **[T261229-branch-prefix-eval-loop-and-retroactive-journal-miner]** Branch-prefix eval loop and retroactive journal miner
- **[T261229-toas-mcp-client-adapter-for-inbound-external-tools]** TOAS MCP client adapter for inbound external tools
- **[T261229-toas-mcp-server-adapter]** TOAS MCP server adapter
- **[T261230-tier1-branch-prefix-evals]** Compare model lanes on a frozen branch prefix
<!-- WORKBOARD:NOW:END -->

## 2. Task Inbox

<!-- WORKBOARD:INBOX:START -->

<!-- WORKBOARD:INBOX:END -->

## 2a. Pain-Point Log

*Raw current operator friction; resolve or link entries when evidence changes.*

- **Windows editor evidence:** MSYS Vim works in operator use. Windows gVim
  failed historically; its real-host startup/render/exit smoke passes on
  2026-10-30. The native-launched MSYS harness fails, but a login MSYS Bash
  facsimile with MSYS fixture paths passes host/render/exit checks both with
  clean and normal Vim configuration. Closed under `261017-msys-vim-native-host`;
  MSYS Bash → MSYS Vim → native TOAS/Python is a primary supported workflow;
  launching MSYS Vim outside its initialized environment is unsupported and
  requires no detection or repair feature.
- **State-mode reliability:** The closed
  [response-resilience task](closed/261010-state-inference-response-resilience.md)
  records the format fixes and experiment evidence. Use a current transcript
  to assess proposal and state-maintenance quality before opening follow-on work.

The October 5 speculative tool-kind latch failure was fixed under
`261005-vim-frontier-tool-heuristic-and-kind-latch`. The broader latency question
should return only with a current timing reproduction.

## 2b. Unelaborated Backlog

*Conditional pressure; promote only when selected and bounded.*

- **Local model driver:** Optional in-process `llama-cpp` driver when a concrete
  need appears.
- **Routing policy:** Endpoint catalogs, discovery, model selection, and basic
  switching exist. Automatic task-class routing for parallel or summary work
  remains prospective; do not reopen the implemented catalog as missing work.

## 3. System Health

- **macOS:** The [0.0.16.0 release review](recurring/runs/2026-12-29-release-review-weekly-tagged-lane.md)
  records `6,054` passes, `9` skips, `100.00%` coverage (`41,353` statements),
  `18` acceptance passes (`1` skipped), timing ratchet, Ruff, Mypy, workboard
  invariants, metrics ratchet (`222.11`), and VS Code extension tests passing.
- **Windows:** A Windows host check on `cc383f14` passed `6,036` tests
  (`27` skipped, `100.00%` coverage), `19` acceptance scenarios, the MSYS Vim
  acceptance smoke, Ruff, Mypy, workboard invariants, metrics (`222.11`), and
  wheel build/install smoke.
- **Linux:** A Linux host check on `cc383f14` passed `6,047` tests (`16`
  skipped, `100.00%` coverage), `18` acceptance scenarios (`1` skipped), Ruff,
  Mypy, workboard invariants, metrics (`222.11`), and wheel build/install smoke.
- **Check policy:** `docs/checks.md` owns the gated local spine. Ruff and mypy
  are gates, not advisory. Hosted cross-platform CI is implemented; see
  `docs/checks.md` for its contract.
- **Maintenance:** Generated stale markers measure age; they do not establish
  bugs, urgency, or unfinished implementation. Recurring templates remain
  available under `tasks/recurring/`; this review is not a full docs audit.

## 4. Recent Closures

*Generated recent-task sample, not a complete completion ledger.*

<!-- WORKBOARD:CLOSED:START -->
- **[T261229-waiting-run-board-visibility]** Distinguish waiting runs from stalled runs on the control-plane board
- **[T261229-waiting-run-board-cancel-and-recovery]** Identify, cancel, and recover around a waiting transcript
- **[T261229-skip-restaging-run-on-non-zero-exit]** Skip restaging /run on non-zero exit
- **[T261229-route-toasrecoverystate-over-warm-host-daemon-rpc]** Route ToasRecoveryState over warm host/daemon RPC
- **[T261229-route-toasoutline-over-warm-host-daemon-rpc]** Route ToasOutline over warm host/daemon RPC
<!-- WORKBOARD:CLOSED:END -->

### Impact Notes (Manual)

- State-step has an integrated alpha; model-fit and observation ergonomics
  are the remaining product questions, rather than whether the alpha exists.
- Branch-local config, grants, target selection, command/workspace context,
  and immutable config-load reconstitution have landed. Effective provenance
  inspection shipped through [`/config show --sources`](closed/260920-effective-policy-provenance-inspection.md).
- Segmented history, source-selection parity, and fatal-integrity refusal have
  landed. New history work should identify an observed affordance gap.
- Recent endpoint discovery/selection, continuity, and help fixes improve local
  model setup. Scratch ingestion and Vim control-result scope are now fixed.

## 5. Strategic Arcs

The current concerns and sequence are stated once in Manual Triage above.
`docs/roadmap.md` carries durable direction; task files own acceptance and
remaining scope. Earlier decomposition, runtime-ownership, acceptance, and
coverage umbrellas are historical foundations, not active blockers.
