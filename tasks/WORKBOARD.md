# TOAS Workboard

> **Status:** Active Development
> **Last Sync:** 2026-12-16

## 0. Manual Triage

### Current focus — 2026-12-16

Active work and immediate next steps (rolling window).

- **Current triage:** Closed four tasks from a parallel 5-task sprint:
  [live-run time-limit keys](closed/261215-live-run-time-limit-keys.md)
  (`<leader>t` / `<leader>T` in Vim for both shell lanes),
  [pause for command decision](closed/261128-pause-for-command-decision.md)
  (`allow` reply adoption with exact one-shot cwd/executable/replay checks),
  [journal duplicate-sibling integrity](closed/261216-journal-duplicate-sibling-integrity.md)
  (`duplicate_sibling` refusal at the graph/journal boundary with stopgap removal),
  and [state context schema drift](closed/261208-normalize-state-context-schema-drift.md)
  (verified live on local `Qwen 4 A3B Q8_K_XL` with 0 drift and 7/7 parity).
  Also completed the live Gemini REST native-tool advertisement check (`gemini-4-hydrogen`,
  JSON + SSE) under [tool-intent ingress separation](open/260803-tool-intent-ingress-separation.md#gemini-rest-advertisement-boundary-2026-12-02)
  and captured the required `part.thoughtSignature` + `functionCall.id` wire evidence.
- **Next queued slice:** Collapse the duplicated `_apply_live_config_update` +
  `applied` branches in `_branch_config_from_direct_declarations` in
  `src/toas/runtime/step_runtime.py` on the live `toas step` path, or scope the
  Gemini REST native result correlation follow-on (`part.thoughtSignature` +
  `functionCall.id` preservation in `GeminiRESTDriver`).
- **Design-metric debt burn-down (pre-release gate):** Cleared the `474.78`
  3.4% burn-down target for the next release review after `0.0.7.0`.
- **Open operator decisions:** None blocking the active queue.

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

1. **Gemini REST native result correlation (next bounded slice).** Live
   `gemini-4-hydrogen` advertisement (JSON + SSE) is verified under the
   [ingress parent](open/260803-tool-intent-ingress-separation.md#gemini-rest-advertisement-boundary-2026-12-02),
   and live correlation probes confirmed that `part.thoughtSignature` is
   required alongside `functionCall`/`functionResponse` pairs. Scope a bounded
   follow-on to preserve `part.thoughtSignature` and `functionCall.id` in
   `GeminiRESTDriver` and project native pairs on follow-up turns.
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
- `260803-language-exec-fenced-block-lane`
- `260614-architecture-follow-through-coordination`
- `260627-release-process-and-weekly-release-lane`
<!-- WORKBOARD:RELATIONSHIP_ROOTS:END -->

### Active Arc Map

*Generated first-mention relationship tree; repeated tasks use `@task-id`.*

<!-- WORKBOARD:RELATIONSHIP_TREE:START -->
- 260803-tool-intent-ingress-separation Completed child: `261118-native-tool-response-harvest` implements inbound native response preservation and projection into the existing editable TOAS ... (related `260803-language-exec-fenced-block-lane`, `260412-json-callable-lane-parser-and-policy`, `260803-seed-prompt-composition-study`, `260803-first-failure-plan-recovery`, `260628-gemini-endpoint-discovery`, `171`, `174`)
  - 260831-transcript-source-reference-operations Transcript-Native Assistant Source Reference Operations (related `260803-language-exec-fenced-block-lane`, `260803-first-failure-plan-recovery`, `260831-verbatim-staged-plan-restaging`, `260627-history-affordances-semantic-restaging`, `260830-exec-grant-policy-matchers`)
  - 261216-gemini-rest-native-result-correlation Gemini REST native result correlation
- 260803-language-exec-fenced-block-lane Define executable Markdown fence lanes with `<language> exec` as the clear canonical surface while preserving structurally activated and configurable ... (related `260412-json-callable-lane-parser-and-policy`, `260803-first-failure-plan-recovery`, `260803-seed-prompt-composition-study`, `260803-tool-intent-ingress-separation`, `299`)
- 260614-architecture-follow-through-coordination Architecture Follow-Through Coordination
  - 260614-legacy-and-fidelity-adapter-precedence Legacy And Fidelity-Adapter Precedence
  - 260626-events-jsonl-multiplicity-and-merge-provenance Events.jsonl Multiplicity And Merge Provenance (related `260626-transcript-parallelism-design-pressures`, `260509-multi-operator-orchestration`)
  - 260626-transcript-parallelism-design-pressures Transcript Parallelism Design Pressures (related `561`, `260509-multi-operator-orchestration`, `260524-exploratory-work-representation-model`, `260626-events-jsonl-multiplicity-and-merge-provenance`)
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
- **[T260530-shell-lane-spawn-semantics]** Track and defer a focused cleanup to eliminate unintended behavior differences between assistant and user shell execution lanes by centralizing spawn ... ⚠️ Stale
- **[T260602-transport-equivalence-certification]** Only if and when it becomes worthwhile, push beyond task `669`'s contract-bounding bar toward stronger transport-equivalence proof and possibly a more... ⚠️ Stale
- **[T260614-architecture-follow-through-coordination]** Architecture Follow-Through Coordination ⚠️ Stale
- **[T260614-legacy-and-fidelity-adapter-precedence]** Legacy And Fidelity-Adapter Precedence ⚠️ Stale
- **[T260626-events-jsonl-multiplicity-and-merge-provenance]** Events.jsonl Multiplicity And Merge Provenance ⚠️ Stale
- **[T260626-transcript-parallelism-design-pressures]** Transcript Parallelism Design Pressures
- **[T260627-history-affordances-semantic-restaging]** History Affordances And Semantic Restaging ⚠️ Stale
- **[T260627-release-helper-tooling]** Release Helper Tooling ⚠️ Stale
- **[T260627-release-process-and-weekly-release-lane]** Release Process And Weekly Release Lane
- **[T260803-language-exec-fenced-block-lane]** Define executable Markdown fence lanes with `<language> exec` as the clear canonical surface while preserving structurally activated and configurable ...
- **[T260803-tool-intent-ingress-separation]** Completed child: `261118-native-tool-response-harvest` implements inbound native response preservation and projection into the existing editable TOAS ...
- **[T260806-assistance-provenance-trailers]** Capture a durable, truthful commit-provenance convention that distinguishes a Codex task UUID from TOAS's source-qualified event and familiar transcri... ⚠️ Stale
- **[T260811-activity-health-telemetry]** Define and implement a low-volume activity-health signal that makes runtime and transport stalls diagnosable without using always-on wire logs as the ... ⚠️ Stale
- **[T260813-transcript-highlighting-design]** Explore a role-aware syntax-highlighting model for TOAS transcripts in Vim. The transcript remains an ordinary Markdown document, but its role heading... ⚠️ Stale
- **[T260823-conversation-map-projection]** Explore an inspectable conversation-map projection that reifies intent-tracking events, focus changes, and related provenance without adding cognitive... ⚠️ Stale
- **[T260823-intent-tail-focus-trace]** Explore how TOAS can derive a durable or inspectable trace of changing focus from intent-tracking tails and surrounding transcript evidence. ⚠️ Stale
- **[T260831-transcript-source-reference-operations]** Transcript-Native Assistant Source Reference Operations
- **[T260907-extraction-execution-boundary]** Trace one representative mixed-intent recovery/execution path from candidate extraction through the adjacent preview, adoption, authorization, and exe... ⚠️ Stale
- **[T261010-rolling-tool-failure-memory]** Status: OPEN; maintain a compact rolling log of recent tool attempts and failures in observation to prevent repeating dead ends
- **[T261011-streaming-mode-env-leak-parent]** The environment leak is fixed. Retain the design rationale and the prospective question of preserving distinct stdout/stderr in streamed tool results.... ⚠️ Stale
- **[T261111-spill-threshold-tuning]** Replace the arbitrary fixed spill thresholds (`threshold_lines=40` / `threshold_bytes=4000` defaults in `src/toas/config.py` `SpillProfile`) with per-...
- **[T261111-state-transition-fluidity]** Make it possible to enter structured state from conversation and return with a useful handoff, while preserving the operator's transcript and durable ...
- **[T261125-allow-temporary-cd-into-subdirectory-for-inspection]** Check temporary subdirectory inspection
- **[T261126-opencode-go-subscription]** One-line intent: update TOAS so it can use an OpenCode Go subscription as a good citizen, which also opens a config interface for spoofing user agents...
- **[T261126-toas-offline-runner]** One-line intent: TOAS needs an offline runner that runs without a human at the keyboard, messages the user when it blocks, and resumes when a response...
- **[T261127-continue-on-error-in-multistep-offline]** One-line intent: in a multi-step or offline TOAS run, a recoverable error should be passed straight back to the model on the next turn so the model ne...
- **[T261128-native-tool-name-discoverability]** Investigate guessed native tool names
- **[T261204-skill-delegated-isolated-inference]** Skill-delegated isolated inference worker
- **[T261205-inline-transcript-subchannels]** Inline transcript subchannels
- **[T261205-model-lane-help-coverage-parent]** Model-lane help coverage (cross-lane routing parent)
- **[T261213-effort-behavioral-effect-unmeasured]** Measure whether effort level changes model output
- **[T261213-fence-shaped-tool-calls]** Fence-shaped tool calls
- **[T261214-model-input-reasoning-roundtrip]** Model-input reasoning roundtrip
- **[T261214-reasoning-lifecycle-contract]** Reasoning lifecycle contract
- **[T261215-settled-claims-and-frontier-pinned-invariants]** Settled claims and frontier-pinned invariants
- **[T261216-collapse-direct-config-declaration-branches]** Collapse duplicated branches in `_branch_config_from_direct_declarations`
- **[T261216-continuation-id-and-kv-cache-affinity]** Continuation ID and KV-cache affinity
- **[T261216-gemini-rest-native-result-correlation]** Gemini REST native result correlation
- **[T261216-rationalize-and-wrap-legacy-vim-vader-test-suite]** Rationalize and wrap legacy Vim Vader test suite
- **[T261216-state-mixed-batch-observation-alignment]** Fix state-step mixed-batch observation alignment
- **[T261216-windows-ci-parity-and-cross-platform-guidance]** Windows CI parity and cross-platform guidance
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
- **[T261216-thread-typed-frontier-context-in-step-runtime]** Thread typed frontier context in step_runtime
- **[T261216-state-stream-artifact-capture]** State-step duplicates destination resolution and descriptor construction for stdout and stderr. Verified at baseline `1a62bda3`: each copy separately ...
- **[T261216-size-cycles-for-operator-outcomes]** Size PM-engineering cycles for operator outcomes
- **[T261216-journal-duplicate-sibling-integrity]** Broken-Journal Duplicate-Sibling Integrity Refusal
- **[T261216-continue-visible-transcript-turn-ids]** Continue Visible Transcript Turn IDs (Triage First)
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
