# TOAS Workboard

> **Status:** Active Development
> **Last Sync:** 2026-12-18

## 0. Manual Triage

### Current focus — 2026-12-18

- **Next focus — full offline tool-error feedback (`261127-continue-on-error-in-multistep-offline`).**
  Operator-confirmed: in offline/bounded runs under
  `runtime.command_error_recovery`, **all** model-recoverable tool failures
  (`read_file`, `replace_block`, `apply_patch`, `write_file`, `python_script`,
  validation/unknown-tool errors, as well as shell) must skip staging an
  interactive operator retry and feed the `[ERROR]` result straight back to the
  model on the next turn. Keep interactive single-step retry staging and
  Layer-3 authorization halts unchanged. See
  [continue on error in multi-step offline](open/261127-continue-on-error-in-multistep-offline.md#decisions).
- **Delegated skill worker (`261204-skill-delegated-isolated-inference`).**
  Slice 3a routing/policy narrowing landed (`eaf8e8c6`). Operator-confirmed:
  drop the Slice 3b filesystem-read-ban blocker—R2 is prompt/context isolation
  plus an implementation recursion guard, not a symlink/`rg` read ban on
  `session.md`/`events.jsonl`. Proceed to Slice 3c (write-capable delegation in
  shared and isolated workspaces with recursion guard) when prioritized.
- **Settled claims (`261215-settled-claims-and-frontier-pinned-invariants`).**
  Operator-confirmed: keep open for attributed `model` claims (droppable/promotable
  by the operator, never overwriting `operator` claims) plus a projection
  setting controlling which claim provenance tiers enter `llm-input`.
- **Attributed multi-command shell output (`261217-attributed-multi-command-shell-output`).**
  Operator-confirmed design: orthogonal stream capture (`separate` | `combined`
  unsplit) and boundary extraction (`unsplit`, free-text `headers` `auto`|`off`,
  and `xtrace` via POSIX `PS4` sharing one extractor), rendering **nested**
  attributed inner blocks (`cat`/`sed -n`/`head`/`tail` + explicit headers,
  with `cd`-tracked `path=` and inner `block_id`s) inside one outer `toas-output`
  fence while keeping ordinary commands inline and silent commands omitted
  ("silence is golden"), with per-block spill + `max_blocks`. Split into Slice A
  (combined stream + extractor + free-text headers + nested renderer) and Slice B
  (`xtrace` producer + reader enrichment + role/fence config).
- **Release review.** `0.0.8.0` is current (`1d` since tag, below scheduling
  thresholds); design debt (`403.45`) is below the next release ceiling (`437.97`).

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
   and the [ingress parent](open/260803-tool-intent-ingress-separation.md#gemini-rest-advertisement-boundary-2026-12-02).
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
- `260803-tool-intent-ingress-separation`
- `260614-architecture-follow-through-coordination`
- `260627-release-process-and-weekly-release-lane`
<!-- WORKBOARD:RELATIONSHIP_ROOTS:END -->

### Active Arc Map

*Generated first-mention relationship tree; repeated tasks use `@task-id`.*

<!-- WORKBOARD:RELATIONSHIP_TREE:START -->
- 260803-tool-intent-ingress-separation Completed child: `261118-native-tool-response-harvest` implements inbound native response preservation and projection into the existing editable TOAS ... (related `260803-language-exec-fenced-block-lane`, `260412-json-callable-lane-parser-and-policy`, `260803-seed-prompt-composition-study`, `260803-first-failure-plan-recovery`, `260628-gemini-endpoint-discovery`, `171`, `174`)
  - 260831-transcript-source-reference-operations Transcript-Native Assistant Source Reference Operations (related `260803-language-exec-fenced-block-lane`, `260803-first-failure-plan-recovery`, `260831-verbatim-staged-plan-restaging`, `260627-history-affordances-semantic-restaging`, `260830-exec-grant-policy-matchers`)
- 260614-architecture-follow-through-coordination Architecture Follow-Through Coordination
  - 260614-legacy-and-fidelity-adapter-precedence Legacy And Fidelity-Adapter Precedence
  - 260626-transcript-parallelism-design-pressures Transcript Parallelism Design Pressures (related `261204-skill-delegated-isolated-inference`, `561`, `260509-multi-operator-orchestration`, `260524-exploratory-work-representation-model`, `260626-events-jsonl-multiplicity-and-merge-provenance`)
  - 260627-history-affordances-semantic-restaging History Affordances And Semantic Restaging (related `260626-transcript-parallelism-design-pressures`, `260524-exploratory-work-representation-model`)
  - 260811-activity-health-telemetry Define and implement a low-volume activity-health signal that makes runtime and transport stalls diagnosable without using always-on wire logs as the ... (related `260602-transport-equivalence-certification`, `260530-shell-lane-spawn-semantics`)
- 260627-release-process-and-weekly-release-lane Release Process And Weekly Release Lane (related `260628-project-checks-and-ci-posture`, `260627-release-helper-tooling`)
<!-- WORKBOARD:RELATIONSHIP_TREE:END -->

## 1. Open Queue

*Generated inventory. Read Manual Triage for readiness and sequencing.*

<!-- WORKBOARD:NOW:START -->
- **[T260428-cross-repo-intent-routing]** Define scope/routing semantics for intents that span multiple repositories/workspaces without violating local history invariants.
- **[T260509-alternative-operator-frontends]** Evaluate and stage a medium-horizon path for operator frontends beyond Vim, including VS Code, Antigravity, and/or Web surfaces. ⚠️ Stale
- **[T260509-multi-operator-orchestration]** Evaluate how TOAS can support an operator/driver relationship in which a human or Codex holds the larger intent and trajectory, while TOAS and its con... ⚠️ Stale
- **[T260524-attention-focused-workboard-layout]** Design and implement an "Attention-Focused" layout for the Workboard that highlights high-impact tasks and suppresses noise. ⚠️ Stale
- **[T260524-auto-inferred-task-dependencies]** Develop a mechanism to automatically infer task dependencies from code changes and commit history, reducing manual overhead and improving accuracy. ⚠️ Stale
- **[T260524-exploratory-work-representation-model]** Define a flexible task schema that supports both "Verified Implementation" tasks and "Exploratory/Research" tasks without forcing one into the other's... ⚠️ Stale
- **[T260524-workboard-as-control-surface]** Transform `WORKBOARD.md` from a passive report into an active control surface that allows the operator to influence system behavior.
- **[T260602-transport-equivalence-certification]** Only if and when it becomes worthwhile, push beyond task `669`'s contract-bounding bar toward stronger transport-equivalence proof and possibly a more... ⚠️ Stale
- **[T260614-architecture-follow-through-coordination]** Architecture Follow-Through Coordination ⚠️ Stale
- **[T260614-legacy-and-fidelity-adapter-precedence]** Legacy And Fidelity-Adapter Precedence ⚠️ Stale
- **[T260626-transcript-parallelism-design-pressures]** Transcript Parallelism Design Pressures
- **[T260627-history-affordances-semantic-restaging]** History Affordances And Semantic Restaging ⚠️ Stale
- **[T260627-release-process-and-weekly-release-lane]** Release Process And Weekly Release Lane
- **[T260803-tool-intent-ingress-separation]** Completed child: `261118-native-tool-response-harvest` implements inbound native response preservation and projection into the existing editable TOAS ...
- **[T260811-activity-health-telemetry]** Define and implement a low-volume activity-health signal that makes runtime and transport stalls diagnosable without using always-on wire logs as the ... ⚠️ Stale
- **[T260813-transcript-highlighting-design]** Explore a role-aware syntax-highlighting model for TOAS transcripts in Vim. The transcript remains an ordinary Markdown document, but its role heading...
- **[T260823-conversation-map-projection]** Explore an inspectable conversation-map projection that reifies intent-tracking events, focus changes, and related provenance without adding cognitive... ⚠️ Stale
- **[T260823-intent-tail-focus-trace]** Explore how TOAS can derive a durable or inspectable trace of changing focus from intent-tracking tails and surrounding transcript evidence. ⚠️ Stale
- **[T260831-transcript-source-reference-operations]** Transcript-Native Assistant Source Reference Operations
- **[T260907-extraction-execution-boundary]** Trace one representative mixed-intent recovery/execution path from candidate extraction through the adjacent preview, adoption, authorization, and exe... ⚠️ Stale
- **[T261010-rolling-tool-failure-memory]** Status: OPEN; maintain a compact rolling log of recent tool attempts and failures in observation to prevent repeating dead ends
- **[T261111-state-transition-fluidity]** Make it possible to enter structured state from conversation and return with a useful handoff, while preserving the operator's transcript and durable ...
- **[T261125-allow-temporary-cd-into-subdirectory-for-inspection]** Check temporary subdirectory inspection
- **[T261127-continue-on-error-in-multistep-offline]** One-line intent: in a multi-step or offline TOAS run, a recoverable error should be passed straight back to the model on the next turn so the model ne...
- **[T261128-native-tool-name-discoverability]** Investigate guessed native tool names
- **[T261204-skill-delegated-isolated-inference]** Skill-delegated isolated inference worker
- **[T261214-model-input-reasoning-roundtrip]** Model-input reasoning roundtrip
- **[T261214-reasoning-lifecycle-contract]** Reasoning lifecycle contract
- **[T261215-settled-claims-and-frontier-pinned-invariants]** Settled claims and frontier-pinned invariants
- **[T261217-attributed-multi-command-shell-output]** Preserve per-command output attribution when a shell fence runs multiple commands—especially stateful sequences where earlier lines set working direct...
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

- **macOS:** Full `scripts/check.sh` passed for the
  [zero-match successor fix](closed/260825-successor-binding-and-continuation-probes.md#first-successor-step-with-zero-matching-turns--2026-12-13)
  on 2026-12-13 with 4,872 passes, nine skips, 100.00% statement coverage,
  all 17 acceptance scenarios, Ruff, and mypy. Fresh CLI replays covered
  parentage, command audit, carried directory edits, and model projection.
- **Windows:** Full `scripts/check.sh` on 2026-10-30 at `85a7b4ce` with explicit
  native Vim: 3,612 passed, eight skipped, 17 deselected; 100.00% coverage;
  all 17 acceptance scenarios, Ruff, and mypy pass. Separate gVim real-host
  smoke passes. MSYS login-environment facsimile passes; see editor evidence
  for the failing native-launched harness and its environment/path mismatch.
- **Linux:** No current run recorded in this review.
- **Check policy:** `docs/checks.md` owns the gated local spine. Ruff and mypy
  are gates, not advisory. Hosted cross-platform CI is implemented; see
  `docs/checks.md` for its contract.
- **Maintenance:** Generated stale markers measure age; they do not establish
  bugs, urgency, or unfinished implementation. Recurring templates remain
  available under `tasks/recurring/`; this review is not a full docs audit.

## 4. Recent Closures

*Generated recent-task sample, not a complete completion ledger.*

<!-- WORKBOARD:CLOSED:START -->
- **[T261217-test-suite-speed-and-timing-ratchet]** Reduce full `scripts/check.sh` runtime from ~105s down toward ~15s (and fast inner-loop runs down toward ~5s) while keeping 100.00% statement coverage...
- **[T261217-include-omitted-line-range-and-scratch-path-in-spill-omission-dividers]** Status: CLOSED (2026-12-17)
- **[T261217-decompose-state-step-hotspots]** Filed as: `tasks/open/261217-decompose-state-step-hotspots.md` - Status: done (ready for ratchet update at integration) - Goal: Burn down normalized e...
- **[T261217-body-marker-fence-activation]** Allow executable and materializing Markdown fences to activate via an explicit leading body marker so ordinary ```` ```bash ```` / ```` ```python ````...
- **[T261216-windows-ci-parity-and-cross-platform-guidance]** Windows CI parity and cross-platform guidance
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
