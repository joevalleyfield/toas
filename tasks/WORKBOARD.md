# TOAS Workboard

> **Status:** Active Development
> **Last Sync:** 2026-12-14

## 0. Manual Triage

### Current focus — 2026-12-14

[First successor step](open/260825-visible-transcript-turn-ids.md#first-successor-step-with-zero-matching-turns--2026-12-13)
now starts at the virtual root when no submitted turns match. Fresh CLI
steps with and without a prior sibling gave the same ancestry and command
audit. Removing the carried directory restored the workspace directory.
Keeping the declaration applied it.

[Policy serialization during successor construction](open/260825-visible-transcript-turn-ids.md#successor-construction-serializes-a-siblings-scalar-policy--2026-12-13)
now reads the submitted predecessor's matched history. Fresh CLI replays
produced identical successor bytes in both sibling orders. Keeping the
replayed timeout applied 31, removing it from the successor restored the
workspace default, and removing it from the predecessor before
continuation carried the earlier matched 23. Equal-prefix authority and
explicit historical source selection remain separate.

[Script artifact labels in RESULT](closed/261213-script-result-artifact-labels.md)
now distinguish an existing script file from a retained scratch artifact.
Fresh Python CLI replays matched both labels to the file on disk and the
journal. Historical results with an explicit lifetime still use it.

[USER Bash save-and-run](closed/261213-user-bash-save-and-run.md) now runs
the saved file. Fresh CLI replays verified a path with spaces, an append
whose code depended on the existing file, and execution from a separate
working directory. The assistant path still applied its shell grants.

[Fence authorization recovery](open/260803-language-exec-fenced-block-lane.md#authorization-recovery-at-the-fence-frontier-2026-12-13)
now stages later operations after a denial. A fresh CLI replay saw one
completed prefix and one denial, then one edited retry and one separately
adopted suffix. The journal and the file written by the commands agreed on
their order, with each successful operation running once.

A denied inline Bash fence now returns as an editable USER fence. A fresh
CLI replay preserved its working directory and timeout, recorded the edited
script against its own turn, and ran the suffix after separate adoption.

[Bash sequencing after a nonzero exit](open/260803-language-exec-fenced-block-lane.md#bash-fence-sequencing-after-a-nonzero-exit-2026-12-14)
now stops later assistant actions by default. Fresh CLI steps recorded the
same two outcomes as YAML. The failing fence's `continue_on_error=true`
allowed the suffix to run. In the compound cases, the saved script remained
on disk in both modes.

[USER Bash and YAML output destinations](open/260803-language-exec-fenced-block-lane.md#user-shell-output-destinations)
now write the named files and report their paths. Fresh CLI steps verified
Bash stdout and appended stderr separately, YAML stdout, and refusal of
the active transcript as a destination before dispatch. The journal kept
separate streams and the authored transcript stayed byte-identical.

Decided (cycle). Next, check [stdin delivery on USER Bash](open/260803-language-exec-fenced-block-lane.md#user-bash-stdin-delivery).
The journal records the resolved input, but the child reads EOF. Deliver
that input through the direct USER runner and verify the resulting stream
against the request.

[Journal reasoning retention](closed/261214-journal-reasoning-retention-and-retrieval.md)
now supports `toas reasoning` and independent storage depth. A CLI replay
retrieved full text from a rotated segment and showed the presence-only
status for the latest hot call. The
[model-input follow-on](open/261214-model-input-reasoning-roundtrip.md)
prioritizes investigating plaintext Qwen reasoning and reduction.

[Code-fences prompt continuity](closed/261212-handoff-reuse-code-fences-prompt.md)
now carries an exact USER prompt selection into the successor. Fresh CLI
replays verified branch-local selection, the workspace seed, and CONTROL
inspection. All three preserved the predecessor and journal prefix.

[Vim end-of-turn scrolling](closed/261212-vim-end-of-turn-scroll.md)
keeps completed output visible when a shorter canonical reply replaces
the streamed region. In a real Vim `:ToasStep` replay the same streamed view
ended with one reply line visible before the fix and nine after it.

[Bash fence output destinations](closed/261212-bash-fence-output-redirection.md)
now capture stdout and stderr separately. A fresh assistant step wrote
stdout to scratch and appended stderr to the named workspace file.
The adoption preview kept both paths and preserved the journal prefix.

[Unified executable fences](closed/261213-unify-fence-verbs-and-prompt.md#operator-replay--2026-12-13)
stage plain Python exec scripts in content-addressed scratch storage. The
fresh CLI replay verified Python save-and-run, the retired `persist=true`
diagnostic, and a one-line native replacement.

[RESULT fence ownership](closed/261211-remove-outer-result-wrapper.md)
keeps the producer's sized fence intact when a Markdown file contains a
command example. A fresh CLI replay preserved the next authored USER turn
and appended its own durable command records. Workspace paths and separate
tool result bodies now carry their own inert fences. Adopting either an
echoed command or a workspace path reached inference without running it.

[Joined Python output fence](closed/261211-joined-output-fence-opener.md)
is resolved as an investigation. The operator’s Vim undo history
identified normal-mode `J` as the cause. A fresh Vim replay produced the
same joined line, and the next TOAS preview folded the assistant reply
into the USER turn.

[Vim bounded-run cancellation](closed/261211-vim-cancel-double-finalization.md)
keeps completed turns when the timer watcher finalizes before the cancel
reply arrives. The deterministic replay lost the command and RESULT on the
old plugin and preserved both in the run region with the fix. Undo stepped
through terminal cancellation and the prior projection before returning to
the authored transcript. All 19 cancellation Vader cases passed.

[State RESULT adoption](closed/261010-state-result-history-sideslip.md)
now persists submitted RESULT turns on the first accepted inference.
The successor follows those turns in transcript order, while its state
reference still points to the preceding state. Fresh CLI replays reused
the same successor on retry and continuation, forked when an observation
changed, and advanced a pre-fix journal with its prior bytes intact.
Adoption and inference did not rerun the shell commands.

[Handoff restoration](closed/261211-deliberate-handoff-restoration-and-user-toas-md.md)
stages the user instructions before repository instructions, keeps targeted
reads editable, and waits for the operator's step. A fresh successor step
verified the user instruction read, workspace instructions, and a targeted
file slice. The predecessor transcript and journal prefix stayed intact.

The [compact bounds follow-on](closed/261211-compact-bounds-display-and-profile-regions.md)
has landed. Routine inline output stays quiet, brake clamps remain visible,
and the spill path is on its own line for easy copying. Calls share the
bounds contract. A fresh CLI comparison kept a three-line read quiet and put
the limits and standalone scratch path on a 160-line spill. Revisit profile
region sizing if a real preview exposes a concrete limitation.

The [direct-argv tool rename](closed/261210-rename-shell-tool-to-exec.md)
advertises `exec`. Existing `shell` tool calls and journals continue to resolve
through the alias, and `/shell` still manages assistant grants.
The [user shell shorthand follow-on](closed/261211-user-shell-shorthand-as-script.md)
shares the launcher used by user-authored `bash exec` fences. A fresh step
verified tilde expansion, quoting, redirection, and backslash continuations.

[Main-thread `/step` source selection](open/261205-subchannel-frontier-targeting-for-step-and-llm-input.md#closed-channel-source-lookup)
now uses authored line positions. Closed sidebars before, between, and
after the main commands match the channel-free control, with one pwd
result and one durable command pair. Fenced `/step 3` stays literal. Fresh
processes preserved the authored file and prior journal bytes. Active
sidebar stepping still awaits the append and refusal decision below.

[Path-shaped shell grants](closed/261210-allow-slash-in-shell-grants.md#fresh-cli-verification--2026-12-10)
are verified through declaration adoption, exact and prefix execution,
removal, and restoration of a workspace grant with `/shell unset`. A
state approval recorded an exact grant for a plain path and a glob for
a path containing a space. Fresh steps preserved authored transcript
and prior journal bytes.

[Scalar model effort configuration](closed/261209-model-effort-configuration.md)
is closed. [Per-target generation knob mapping](open/261213-per-endpoint-generation-knob-mapping.md)
owns provider-specific spelling and accepted values. The OpenAI-compatible
[generation retry fix](closed/261209-model-effort-configuration.md#openai-compatible-retry-accounting--2026-12-10)
keeps retry accounting in TOAS. Fresh CLI retries matched the configured
budget to HTTP requests and durable attempt numbers.

[Authored STATE YAML diagnostics](closed/261209-clear-yaml-parse-diagnostics.md#authored-state-cli-follow-up--2026-12-09)
now report the cause, line, column, and source snippet on one stderr line.
Fresh CLI steps preserved the transcript and journal on refusal, then
continued to STATE/2 after the operator corrected the value. A rejected
generated seed still appears in an inert USER RESULT.

[Generated state seeds](closed/261209-yaml-healing-indicator-scalars.md) now accept unquoted
leading backticks and `@` in single-line block mapping and list values.
Fresh CLI steps verified seed adoption and continuation, with prior
journal bytes and the authored transcript preserved. Unsupported YAML
still returns an inert rejection with the original diagnostic. Five
shell grant tests now declare their starting allowlist so the expanded
defaults do not mask branch, scope, and approval behavior.

[State patch field placement](open/261208-normalize-state-context-schema-drift.md)
advanced while decisions about state and CONTROL policy authority are
pending. The default model instructions now show how to update a root
field and a nested context field in the same patch. The loopback replay
verified both paths through adoption and preserved operator-authored state.
Use the next natural local-model trace with both root fields and context
to check recurrence before deciding whether more intervention is needed.

[Active branch carryover at journal rollover](closed/261208-carry-active-policy-on-journal-rollover.md)
preserves the selected model, shell grant, and session config through a
normal seal and across post-rename interruptions via staged `.carryover.tmp`
promotion in `read_log` and `seal_hot_journal`. Companion work on
[content-addressed message IDs](closed/261208-content-addressed-message-ids.md)
(SHA-256 Crockford Base32 over `(parent, role, content[, channel])`, idempotent
writes, and 72-byte index records) and
[7-character `*`-delimited shortest-prefix hints](closed/261208-transcript-shortest-prefix-id-hints.md)
(in `toas graph`, decorated markers, and unambiguous CLI prefix lookup) is also
closed.

[Policy hook launch and session context](open/261208-policy-hook-launch-and-session-context.md)
is the active follow-on after the
[payload-bound policy cutover](closed/261109-payload-bound-execution-safety-hooks.md#slice-2-2026-12-08).
Hooks now inspect the prepared invocation across all five execution lanes.
The same launcher, working directory, script operand, and effective
environment reach the subprocess after authorization. Ordinary assistant
payload hooks now see the selected session path and recent turns from the
submitted transcript (914f8776). Fresh file, stdin, and editor submissions
verified the snapshot and preserved the authored file and prior history.
Decide how workspace policy should interact with state batches, state
`/approve`, and CONTROL source references before extending the hook to those
paths. The unbounded-mode path-validator contract also remains open.

[State-batch attempt recovery](closed/261201-preserve-state-batch-result-identity.md)
now returns the recorded USER/RESULT turns for `toas transcript <anchor>
--attempt attempt1`. A later run and removal of the input file leave the
original result available for explicit adoption. Interrupted runs keep
their number. Source-qualified inspection keeps sealed and hot attempts
separate even when both sources use the same message ID.

The [state episode trace](closed/260926-state-step-requirements.md#full-state-episode-and-exit-recovery-2026-12-07)
verified entry, approval, exact recovery after another attempt, and adoption
of an edited result. The preview matched the next inference request, and the
adopted handoff carried the episode into ordinary chat.

[Durable state episode exit](closed/260926-state-step-requirements.md#durable-exit-implementation-2026-12-07)
preserves the authored `/done` suffix and its handoff. An exact retry
reuses its journal entry, edits branch at their last matching turn, and
equally matching distinct parents produce a diagnostic. Fresh CLI and
persistent stdio checks verified recovery, overlap, and retry after lost
output. The current hot journal is the retry boundary.

The [inline channel parser](closed/261205-transcript-channel-block-parsing-and-rendering.md)
and [durable channel lineage](closed/261205-graph-native-channel-side-branch-storage-and-lineage.md)
are in place. State-step redaction uses the authored working buffer and
preserves closed channels. [Vim channel folding](closed/261205-vim-syntax-and-folding-for-transcript-subchannels.md)
is available through `:ToasChannelFolds`.

[Unnamed sidebar stepping](open/261205-subchannel-frontier-targeting-for-step-and-llm-input.md#append-editor-submission-and-retry-evidence)
still stops at the flat parser. This remains the next channel implementation
slice once the operator confirms the append and refusal rules. Draft inspection
already works, but an operator cannot yet generate and adopt a sidebar reply.
Fresh CLI disk and stdin submissions preserved the
authored transcript and any existing journal. A missing journal was created
empty. The editor RPC refused before calling the provider and recorded the
failed run. Fresh writer processes preserved prior bytes on a stale selection
and showed that an edited branch becomes impossible to extend by tip alone
once two side heads exist. The
[request and reply findings](open/261205-subchannel-frontier-targeting-for-step-and-llm-input.md#request-and-reply-boundaries-for-sidebar-stepping)
also require keeping literal side text out of model selection and emitting a
scoped assistant marker. Ask the operator to confirm the pre-edit assertions
before implementing shared preview and step routing. Keep reply adoption,
rollover, and the closed-channel source lookup regression in acceptance
coverage.

[Gemini REST cancellation](closed/261206-gemini-rest-cancellation-changes-to-failure.md)
is fixed for ordinary chat. After a late stream packet, stdio watch, a fresh
subscription, and the journal keep the original cancelled outcome. A fresh
step used the edited authored turn with the cancelled answer absent.

The [state-mode stabilization plan](closed/260926-state-step-requirements.md#state-mode-stabilization-work-plan-2026-12-06)
covers result identity, approval receipts, and
[explicit shell shorthand](closed/261206-state-mode-shorthand-intent-gap.md).
The exact USER turn before STATE/4 now runs its final command through the
ordinary user lane. The [stale state-plan replay](closed/261206-state-stale-plan-replay.md)
is fixed by resolving ordinary commands at the active USER or CONTROL
turn. An active /run still searches the preceding transcript for its plan.

[Rejected state responses](closed/261204-state-step-repair-roundtrip.md)
remain visible and inert in CLI and persistent Vim. A real Vim retry sent
the same state, complete rejected response, and diagnostic on the next
request. The corrected reply produced a single STATE/2 turn. Quoted
state directives in the rejection remain inert.

[Help and meta draft profiles](open/261205-help-and-meta-subchannel-projection-profiles.md#read-only-draft-verification--2026-12-06)
are available through read-only `llm-input`. Help supplies a reference index
with no main-thread turns. Meta wraps the current authored main prefix as
subject data and reflects edits on the next inspection. Fresh CLI processes
preserved the working transcript and journal. Verify inference parity after
frontier routing lands.

[Ordinary chat preview](closed/261206-support-preview-request-and-preview-response-for-all-conversation-types.md#manual-cycle-2-evidence)
now leaves pending commands untouched and preserves the transcript and
journal after a response preview. A real loopback response confirmed that
model-backed operator requests still preview.

[State batch approval](closed/261204-state-batch-grant-and-run-friction.md#local-cli-verification)
runs pending operations and records the needed session grants on the
approval turn. A fresh CLI step refused the command after the approval
turn was removed. It retained the original journal records. The README
now documents the shipped approval path. A
[USER /run over a state proposal](closed/261204-state-batch-grant-and-run-friction.md#user-run-batch-error-cadence-2026-12-07)
now inherits the proposal's `continue_on_error: true` cadence.

The [state episode round trip](closed/261203-state-episode-entry-and-exit.md)
is verified and closed. A fresh user observation after model completion reaches
another state request. Exiting with `/done` in either a USER or CONTROL turn
now carries the assistant handoff and surrounding conversation into the next
chat request. This shipped operator path was selected because the earlier
blank-entry and control-exit smoke had left normal conversation inference
and the alternate exit route unverified.

The [successor binding investigation](open/260825-visible-transcript-turn-ids.md)
records interruption and overlap evidence. The
[successor alignment correction](open/260825-visible-transcript-turn-ids.md#alignment-correction--2026-12-05)
establishes the LCP rule and editable policy declarations. The registered
successor's first step now follows it for zero matches. Ambiguous matches
and retries after a shell effect with uncertain audit remain open.
Explicit historical selection still needs a decision on whether the
journal suffices or a matching predecessor is required.

The [direct user-shell audit replay](closed/261010-state-result-history-sideslip.md#direct-user-shell-audit-replay-2026-12-03)
found one matching journal request and result for each attempted command
in ordinary and state-seeded transcripts. A mixed turn staged its retry
at the first failure, and a fresh step after adoption preserved the
original journal. The adoption fix preserved that execution history.

[Offline stopped-plan feedback](open/261127-continue-on-error-in-multistep-offline.md#stopped-plan-feedback)
is verified with local Qwen. One bounded offline run sent the completed
prefix and failed command to the model. Qwen corrected the read and
authored a fresh suffix operation. The original prefix ran once.

The [live command-decision round trip](open/261128-pause-for-command-decision.md#real-telegram-round-trip)
is verified. The phone reply entered its originating transcript once,
and ordinary step preserved the completed prefix. The local simulation
finished independently while the live track waited. In the
[two-project routing trial](open/260428-cross-repo-intent-routing.md#two-project-permission-handoff-trial),
the coordinator saw that difference and later saw both tracks reach
review. The read-only view now shows each current subject's declared
needs, blockers, and evidence references. The
[independent waiter](open/261128-pause-for-command-decision.md#independent-reply-waiter)
adopts a later deny and exits for operator takeover. A
[combined offline run](open/261128-pause-for-command-decision.md#combined-offline-handoff)
verified model recovery, a permission pause, and ordinary operator
takeover in one transcript. The
[journal-side resolver is retired](open/261128-pause-for-command-decision.md#journal-resolver-retirement);
historical entries remain readable.

[Terminal generation failure](open/261126-toas-offline-runner.md#terminal-generation-failure)
now leaves completed results in the working transcript when a decision
run loses its model endpoint. A fresh CLI retry recorded another model
failure without replaying the completed command. Counted offline steps
continue to emit their completed results on stdout.

The [offline timeout probe](open/261126-toas-offline-runner.md#offline-timeout-probe)
verified the shared five-second assistant shell default and the workspace
and per-operation overrides in both entry points. Both accepted a
5.6-second model response. A shell timeout recorded a failed result and
exposed an editable retry, with exit status 0 and no model request. Keep
the current timeout default pending evidence from an operator workload.
[Offline retry observability](open/261126-toas-offline-runner.md#offline-retry-stop-observability)
is verified in both entry points. Timeout, quiescence, and one-turn tool
success all exit zero. Counted step emits the retry for adoption. Decision
start saves the retry and prints `error`. Both edited retries succeeded
in fresh processes and preserved the journal prefix. Revisit the stop
contract when a named caller needs a stable signal or a different recovery
path.

The [independent workspace reference trial](open/260428-cross-repo-intent-routing.md#independent-workspace-reference-trial)
verified that bare transcript paths and node IDs can resolve to the
coordinator's own records. Absolute paths identify the source until it
moves. Opening the intended root and using its local selector still
works, with all journals unchanged during inspection. Keep that workflow
and revisit portable references when a caller needs to follow them across
workspace moves.

The [spill workload review](open/261111-spill-threshold-tuning.md#observed-sample-review-2026-11-30)
found 308 eligible blocks, 47 spills, and four confirmed rereads in an
ordered operator journal. Shell scripts produced 25 spills, including
19 in the 41–100 line bucket. The
[known-profile calibration](open/261111-spill-threshold-tuning.md#known-profile-shell-script-calibration-2026-12-01)
kept 81–100 lines inline in the adoptable RESULT and still spilled large
and over-byte-limit output. The live shell stream already showed the raw
output. A later [50-line Python probe](closed/261208-raise-default-spill-thresholds.md)
showed that the default 40-line threshold omitted useful output below the
byte cap. The default is now 80 lines with a 40-line preview. Keep the
per-tool tuning study open for recurring workloads with a known profile.

The [state observation probe](open/261010-rolling-tool-failure-memory.md#state-observation-retention-probe)
confirmed that a failed read reaches the next model request and drops out
after one accepted progress-only transition. An explicit uncertainty note
stays visible in later requests. The journal and adopted working transcript
retain the failure, while ordinary transcript projection omits its result
body. The request behavior matches the documented single-observation contract.

In the [live Qwen comparison](open/261010-rolling-tool-failure-memory.md#live-qwen-comparison-probe),
one of two trials reached a request after the failure dropped out. Qwen
retained the missing-file note and used the fallback. Its only identical
retry occurred while the failure was still visible. Wait for an operator
trace of a repeat after both the outcome and its note are absent before
testing a rolling hint.

The [deterministic state-batch replay](closed/260926-state-step-requirements.md#mixed-state-batch-outcome-correlation)
confirmed the live mismatch with the failed operation first, middle, and
last. The journal retained all three outcomes. Stdout attached the failure
line to the last successful result, and the next request joined result
bodies by position. Deleting one of two successful results also gave the
surviving body the deleted operation's artifact metadata.

[State-batch RESULT identity](closed/261201-preserve-state-batch-result-identity.md#implementation-evidence-2026-12-06)
now survives edits, reordering, and deletion in the local CLI request.
An explicitly re-exposed plan gets a new run handle for the same operation
IDs. Both daemon watch and persistent Vim delivery are verified. Use
`toas transcript <anchor> --attempt attempt1` to recover the original batch
results for review and adoption.

[Projection discoverability](closed/260823-projection-discoverability.md#cli-help-correction-2026-12-01)
is verified and closed. Top-level and transcript help describe the emitted
handoff, optional verbose prompt, and explicit continuation after adoption.
The deterministic replay confirmed both handoff modes and the resulting
successor files.

An allow reply currently hands control back to the operator. Any
automated allow behavior requires a separate decision about exact,
visible command intent under ordinary policy.

[Session prompt seeding](closed/261128-discoverable-session-prompt-seeding.md)
is verified and closed. Top-level help points to step help, which shows how
to add a system prompt or bootstrap an empty transcript. Both routes were
checked in fresh scratch sessions. The
[guessed tool names report](open/261128-native-tool-name-discoverability.md)
is parked until a failing request captures the effective advertisement lane
and visible names.

[Native tool-result correlation](closed/261128-native-tool-result-correlation.md)
is verified and closed for a complete, unchanged batch with one unambiguous
execution. Local Qwen accepted the original call ID and adopted result in
JSON and SSE. Repeated attempts, edits, partial batches, and legacy journals
stay textual. The [ingress parent](open/260803-tool-intent-ingress-separation.md#first-correlation-slice)
tracks remaining provider and occurrence-selection work.

[Gemini REST native advertisement](closed/261202-advertise-gemini-rest-native-tools.md)
is verified against loopback JSON and SSE. An explicit native lane sends
the selected visible declarations with automatic function selection, and
the journal records the same fields and configuration source. Hidden-only
selection stops before HTTP. Inbound calls stage for a separate step, and
adopted results reach Gemini as text. The OpenAI-compatible control still
carries the original call ID on the follow-up. Live Gemini acceptance
remains unverified.

[Nested repository inspection](open/261125-allow-temporary-cd-into-subdirectory-for-inspection.md#help-follow-up)
is documented in live shell capability help. Both shell tools explain
that an omitted `cwd` uses the workspace root. Stepping the rendered
`shell` example in a fresh fixture selected the nested Git history,
and omitting `cwd` selected the root history. The original compound-call
report remains parked pending the exact call and effective policy.

[Native-derived retries](closed/261128-native-verbatim-retry.md) are verified
and closed. After the missing file was supplied, stepping the emitted retry
verbatim read it without another model request. The remaining operation ran
on its own step, and the journal retained the original failure and retry.

[One advertisement lane](closed/261127-share-advertisement-lane.md) now
governs seed rendering and conversation requests. Live local Qwen in JSON
and SSE received the native seed and advertised `read_file`, then staged
an editable plan for a separate step. The
[native tool selection](closed/261127-select-native-tools.md) continues to
filter names by effective visibility, and inbound staging remains
independent of advertisement.

The [offline runner](open/261126-toas-offline-runner.md) refines bounded
stepping with deterministic transitions. Assistant prose with no callable
action remains quiescent. The local inbox carries replies into the
transcript when a step requires operator input.

[Compound shell spill budgets](closed/261125-compound-shell-spill-budget.md)
are verified and closed. Live steps confirmed that direct user commands and
registry scripts honor the scaled budget, explicit overrides, and safety caps
in the final result.

[Prompt reference shortcuts](closed/261125-prompt-ref-shortcuts.md) are
verified and closed. All four aliases match their full references through
the CLI and transcript selector. The fence bootstrap, state selectors, and
top-level browse output were also checked.

[Scoped config](closed/261125-scoped-config-set.md) and
[effective shell grants in prompts](closed/261125-prompt-effective-shell-grants.md)
are verified and closed. The CLI, transcript prompt selector, and session
continuation show the same grant list, including when it is empty. Config
merges now retain the tools-guidance constraints used in those renders.

[Session shell declarations](open/260831-transcript-source-reference-operations.md#operator-decision-on-session-shell-grants-2026-12-02)
now carry policy when adopted into a USER or CONTROL turn. Fresh local,
daemon, and editor-channel steps agreed on the effective grant after editing
an earlier turn. A declaration-only step makes no model call, and changing
the declaration heading to CONTROL preserves policy while hiding its text
from the model.

[Retry materialization](closed/260901-retry-materialization-adapters.md)
is verified and closed. Python fence and YAML retries preserve authored
source and enforce the visible timeout. A failed referenced JSON fence now
appears in an inert preview with a reason and the bounded continuation.
Review [local intake](in/README.md) at the start of the next pass.

[XML call harvesting](closed/261125-xml-tool-call-harvester.md) is verified
and closed. The captured Qwen `read_file` shape worked at the assistant
frontier and through editable `/extract` adoption. Fenced and explicitly
inert copies produced no tool events or candidates.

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

1. **Verify live Gemini REST acceptance when a configured endpoint is
   available.** Use the [ingress parent](open/260803-tool-intent-ingress-separation.md#gemini-rest-advertisement-boundary-2026-12-02)
   to record whether Gemini accepts the advertised declaration and stages an
   editable call. Provider-native result correlation requires separate call
   and response metadata evidence.
2. **Resolve workspace policy authority for state and source references.**
   The [policy session follow-on](open/261208-policy-hook-launch-and-session-context.md)
   records the different outcomes for ordinary assistant steps, automatic
   state batches, state `/approve`, and CONTROL source references. The
   [rollover follow-on](closed/261208-carry-active-policy-on-journal-rollover.md)
   is closed after interrupted-seal recovery verification.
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
- `260926-state-step-requirements`
- `260803-tool-intent-ingress-separation`
- `260803-language-exec-fenced-block-lane`
- `260614-architecture-follow-through-coordination`
- `260627-release-process-and-weekly-release-lane`
<!-- WORKBOARD:RELATIONSHIP_ROOTS:END -->

### Active Arc Map

*Generated first-mention relationship tree; repeated tasks use `@task-id`.*

<!-- WORKBOARD:RELATIONSHIP_TREE:START -->
- Warning: root `260926-state-step-requirements` not rendered (closed task).
- 260803-tool-intent-ingress-separation Completed child: `261118-native-tool-response-harvest` implements inbound native response preservation and projection into the existing editable TOAS ... (related `260803-language-exec-fenced-block-lane`, `260412-json-callable-lane-parser-and-policy`, `260803-seed-prompt-composition-study`, `260803-first-failure-plan-recovery`, `260628-gemini-endpoint-discovery`, `171`, `174`)
  - 260831-transcript-source-reference-operations Transcript-Native Assistant Source Reference Operations (related `260803-language-exec-fenced-block-lane`, `260803-first-failure-plan-recovery`, `260831-verbatim-staged-plan-restaging`, `260627-history-affordances-semantic-restaging`, `260830-exec-grant-policy-matchers`)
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
- **[T260825-visible-transcript-turn-ids]** Define transcript-facing human names and explicit references backed by canonical identity, so users and editor or CLI surfaces can select a turn witho...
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
- **[T261128-pause-for-command-decision]** Pause for a command decision
- **[T261204-skill-delegated-isolated-inference]** Skill-delegated isolated inference worker
- **[T261205-help-and-meta-subchannel-projection-profiles]** Help and meta subchannel projection profiles
- **[T261205-inline-transcript-subchannels]** Inline transcript subchannels
- **[T261205-model-lane-help-coverage-parent]** Model-lane help coverage (cross-lane routing parent)
- **[T261205-subchannel-frontier-targeting-for-step-and-llm-input]** Subchannel frontier targeting for step and llm-input
- **[T261208-normalize-state-context-schema-drift]** Preserve field paths in proposed state patches
- **[T261208-policy-hook-launch-and-session-context]** Bind policy requests to the child they're authorizing and supply the session context needed to inspect that request.
- **[T261213-allow-user-shell-policy-generation]** Allow generation on USER shell policy declarations
- **[T261213-effort-behavioral-effect-unmeasured]** Measure whether effort level changes model output
- **[T261213-fence-shaped-tool-calls]** Fence-shaped tool calls
- **[T261213-per-endpoint-generation-knob-mapping]** Make generation knob mapping per-target data
- **[T261213-unvalidated-target-generation-overlay-read-path]** Validate the target generation overlay read path
- **[T261214-model-input-reasoning-roundtrip]** Model-input reasoning roundtrip
- **[T261214-reasoning-lifecycle-contract]** Reasoning lifecycle contract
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
  [zero-match successor fix](open/260825-visible-transcript-turn-ids.md#first-successor-step-with-zero-matching-turns--2026-12-13)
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
- **[T261214-journal-reasoning-retention-and-retrieval]** Journal reasoning retention and retrieval
- **[T261214-ci-windows-macos-parity]** Restore GitHub CI green across Ubuntu, macOS, and Windows
- **[T261213-user-bash-save-and-run]** Run the staged file in USER Bash save-and-run
- **[T261213-unify-fence-verbs-and-prompt]** Unify fence verbs, retire `persist=true`, and rewrite fence-lane prompt
- **[T261213-task-minting-friction]** Make task minting match the repository workflow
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
