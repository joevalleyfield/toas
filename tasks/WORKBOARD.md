# TOAS Workboard

> **Status:** Active Development
> **Last Sync:** 2026-12-28

## 0. Manual Triage

### Current focus — 2026-12-28

- **History reuse.** [Replay executed status and dry-run preview](closed/261228-replay-executed-status-and-dry-run-preview.md)
  now derives `already_executed_indices` from durable `tool_request` records
  (including `bind_index > 0` rotations and sealed segments), attaches replayed
  records via `target_message_id`, and previews concrete YAML operations and
  `--force` requirements in `/replay --dry-run`. Cross-lane evaluation in
  [history reuse](open/260627-history-affordances-semantic-restaging.md) shows
  `/replay` skips modern fences (`json exec`, `bash exec`, `write`/`replace`),
  `/extract` stops at the latest assistant turn, and `TOAS:CONTROL` reruns stay
  hidden from `toas llm-input`.
- **Next.** Implement [named-turn `/run`, `/stage`, and view cycling](open/261228-named-turn-run-stage-and-view-cycling.md)
  (transcript `gosub` over existing turn handles like `bravo.p1` with `<space>a`
  and `:ToasFlipView` support on `## TOAS:USER` `/run` turns), then
  [retire interactive `/replay` and `/queue`](open/261228-retire-interactive-replay-and-queue.md).
- **Release.** [0.0.15.0](../docs/releases/0.0.15.0.md) is the current baseline.
  The [release review](recurring/runs/2026-12-28-release-review-weekly-tagged-lane.md)
  records the platform checks and debt reduction.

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
4. **Keep larger capability research conditional.** Transcript parallelism,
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
- Parallelism research remains open, but session/surface identity is already
  implemented and its duplicate task is closed. It is not the next missing
  prerequisite.
- Use `260614-architecture-follow-through-coordination` as the architecture
  reference, `260920-branch-projected-policy-program` for policy decomposition,
  and `260926-state-step-requirements` for state-mode requirements. Their
  existence does not authorize broad refactoring or reopen completed children.
- Release review is recurring operation. Add helpers when a manual review
  exposes repetitive friction, and keep the check gate in `docs/checks.md`.

### Relationship Roots

*Open coordination/requirements homes; inclusion is not execution priority.*

<!-- WORKBOARD:RELATIONSHIP_ROOTS:START -->
- `260614-architecture-follow-through-coordination`
- `260627-release-process-and-weekly-release-lane`
<!-- WORKBOARD:RELATIONSHIP_ROOTS:END -->

### Active Arc Map

*Generated first-mention relationship tree; repeated tasks use `@task-id`.*

<!-- WORKBOARD:RELATIONSHIP_TREE:START -->
- 260614-architecture-follow-through-coordination Architecture Follow-Through Coordination
  - 260626-transcript-parallelism-design-pressures Transcript Parallelism Design Pressures (related `261204-skill-delegated-isolated-inference`, `561`, `260509-multi-operator-orchestration`, `260524-exploratory-work-representation-model`, `260626-events-jsonl-multiplicity-and-merge-provenance`)
  - 260627-history-affordances-semantic-restaging History Affordances And Semantic Restaging (related `260626-transcript-parallelism-design-pressures`, `260524-exploratory-work-representation-model`, `261228-replay-executed-status-and-dry-run-preview`, `261228-named-turn-run-stage-and-view-cycling`, `261228-retire-interactive-replay-and-queue`)
    - 261228-named-turn-run-stage-and-view-cycling Named-Turn `/run`, `/stage`, And View Cycling (blocks `261228-retire-interactive-replay-and-queue`)
    - 261228-retire-interactive-replay-and-queue Retire Interactive `/replay` And `/queue` (blocked by `261228-named-turn-run-stage-and-view-cycling`)
- 260627-release-process-and-weekly-release-lane Release Process And Weekly Release Lane (related `260628-project-checks-and-ci-posture`, `260627-release-helper-tooling`)
<!-- WORKBOARD:RELATIONSHIP_TREE:END -->

## 1. Open Queue

*Generated inventory. Read Manual Triage for readiness and sequencing.*

<!-- WORKBOARD:NOW:START -->
- **[T260428-cross-repo-intent-routing]** Define scope/routing semantics for intents that span multiple repositories/workspaces without violating local history invariants.
- **[T260509-multi-operator-orchestration]** Evaluate how TOAS can support an operator/driver relationship in which a human or Codex holds the larger intent and trajectory, while TOAS and its con... ⚠️ Stale
- **[T260524-attention-focused-workboard-layout]** Design and implement an "Attention-Focused" layout for the Workboard that highlights high-impact tasks and suppresses noise. ⚠️ Stale
- **[T260524-auto-inferred-task-dependencies]** Develop a mechanism to automatically infer task dependencies from code changes and commit history, reducing manual overhead and improving accuracy. ⚠️ Stale
- **[T260524-exploratory-work-representation-model]** Define a flexible task schema that supports both "Verified Implementation" tasks and "Exploratory/Research" tasks without forcing one into the other's... ⚠️ Stale
- **[T260524-workboard-as-control-surface]** Transform `WORKBOARD.md` from a passive report into an active control surface that allows the operator to influence system behavior. ⚠️ Stale
- **[T260602-transport-equivalence-certification]** Only if and when it becomes worthwhile, push beyond task `669`'s contract-bounding bar toward stronger transport-equivalence proof and possibly a more... ⚠️ Stale
- **[T260614-architecture-follow-through-coordination]** Architecture Follow-Through Coordination
- **[T260626-transcript-parallelism-design-pressures]** Transcript Parallelism Design Pressures
- **[T260627-history-affordances-semantic-restaging]** History Affordances And Semantic Restaging
- **[T260627-release-process-and-weekly-release-lane]** Release Process And Weekly Release Lane
- **[T260823-conversation-map-projection]** Explore an inspectable conversation-map projection that reifies intent-tracking events, focus changes, and related provenance without adding cognitive... ⚠️ Stale
- **[T260823-intent-tail-focus-trace]** Explore how TOAS can derive a durable or inspectable trace of changing focus from intent-tracking tails and surrounding transcript evidence. ⚠️ Stale
- **[T261125-allow-temporary-cd-into-subdirectory-for-inspection]** Check temporary subdirectory inspection
- **[T261228-named-turn-run-stage-and-view-cycling]** Named-Turn `/run`, `/stage`, And View Cycling
- **[T261228-retire-interactive-replay-and-queue]** Retire Interactive `/replay` And `/queue`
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

- **macOS:** The [0.0.15.0 release review](recurring/runs/2026-12-28-release-review-weekly-tagged-lane.md)
  records `6,073` passes, `9` skips, `100.00%` coverage (`41,281` statements),
  `18` acceptance passes (`1` skipped), timing ratchet, Ruff, Mypy, workboard
  invariants, metrics ratchet (`241.47`), and VS Code extension tests passing.
- **Windows:** Hosted CI (`52314765782` on `850d5a64`) passed `6,014` tests
  (`68` skipped, `19` deselected, `100.00%` coverage), `19` acceptance scenarios,
  the MSYS Vim acceptance smoke, Ruff, Mypy, workboard, metrics, and wheel
  smoke. Earlier gVim real-host smoke also passed.
- **Linux:** Hosted CI (`52314765782` on `850d5a64`) passed `6,067` tests
  (`15` skipped, `19` deselected, `100.00%` coverage), `18` acceptance scenarios
  (`1` skipped), Ruff, Mypy, workboard, metrics, and wheel smoke.
- **Check policy:** `docs/checks.md` owns the gated local spine. Ruff and mypy
  are gates, not advisory. Hosted cross-platform CI is implemented; see
  `docs/checks.md` for its contract.
- **Maintenance:** Generated stale markers measure age; they do not establish
  bugs, urgency, or unfinished implementation. Recurring templates remain
  available under `tasks/recurring/`; this review is not a full docs audit.

## 4. Recent Closures

*Generated recent-task sample, not a complete completion ledger.*

<!-- WORKBOARD:CLOSED:START -->
- **[T261228-windows-test-determinism-and-vim-python]** Fix Windows test determinism in LSP adapter and Vim ConPTY suites
- **[T261228-vim-syntax-results-and-exec-fences]** Align Vim Transcript Syntax With Results And Executable Fences
- **[T261228-test-performance-and-vim-timer-sweep]** Harden Vim timer tests and scale down slow test bottlenecks
- **[T261228-split-macos-ci-workflow]** Split macOS CI into a separate workflow file
- **[T261228-retire-stream-read-aggregate]** Retire the stream_read aggregate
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
