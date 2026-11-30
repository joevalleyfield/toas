Filed as: 464-cross-repo-intent-routing-and-projection-scope
FKA: 464-cross-repo-intent-routing-and-projection-scope
AKA: cross-repo intent; workspace routing; projection scope
Legacy index: 464

keywords: surface, exploration, parked, research, projection, cross-repo

Related: `260428-session-identity-orchestration`; `260626-transcript-parallelism-design-pressures`; `261128-pause-for-command-decision`

# Cross-Repo Intent Routing and Projection Scope

Define scope/routing semantics for intents that span multiple repositories/workspaces without violating local history invariants.

## Why

Cross-repo mission workflows were identified as a follow-on at `456` closure.

## Scope

- define cross-repo intent scope model and identifiers
- define safe projection/selection semantics across workspace boundaries
- define guardrails so local durable history remains canonical per repo

## Done When

- cross-repo intent model is documented with concrete invariants
- implementation tasks are split/estimated (or bounded prototype lands)

## Two-project permission handoff trial

On 2026-11-29, one objective was routed to two scratch project inboxes.
The Agent Messaging track used the extracted executable at `31610abc`
and the existing Telegram deployment. The TOAS track used the
credential-free inbox and the handoff at `1475e5a7`. Each received an
explicit delegation and kept its own working transcript and journal.
A third transcript recorded the coordinator's declarations.

The local track reached review while the live track was waiting for
the operator. The operator tapped Deny, a fresh TOAS process appended
the reply to the live transcript once, and ordinary `/pwd` confirmed
takeover. Each track had one completed prefix and one denied attempt.
Neither suffix ran. Neither inbox changed the execution history before
ordinary step. The local and live evidence stayed in their originating
workspaces.

The coordinator's actual `/coordination show` rendered these transitions:

| Subject | While the operator reply was pending | After ordinary takeover |
| --- | --- | --- |
| `toas-local` | Reached review barrier | Reached review barrier |
| `agent-messaging-live` | Blocked awaiting phone reply | Reached review barrier |

The second live declaration superseded the blocked declaration and both
subjects appeared in the verified review cohort. The prototype used
explicit per-workspace paths, an objective reference, and stable subject
names. The coordinator declared what had been observed. Each declaration
carried a workspace-relative evidence reference, which resolved on disk.
The compact view displayed status and summary but omitted the evidence
reference and the structured `needs` field.

The read-only coordinator view now prints declared needs, blockers, and
evidence under each current subject. A fresh CLI projection over a
copy of the trial journal exposed the pending phone reply and showed
separate evidence for the live and local subjects. Every displayed
reference resolved relative to the coordinator workspace. The
completed view showed both outcome references and no stale blocked
details. Querying the views added no coordination declarations.
`scripts/check.sh` passed with 4,304 tests, 9 skips, 100% statement
coverage, 17 acceptance scenarios, Ruff, and mypy.

## Independent workspace reference trial

On 2026-11-30, fresh local CLI processes at `9eb71ebc` opened three
separate scratch roots with RPC off. Alpha and Beta each used
`.toas/session.md`, and their journals each assigned `n1` to a
different control turn (`/pwd` and `/help`). From a separate
coordinator root, `toas step --control "/coordination show portability"`
showed both subjects in the review cohort and printed the same two
references, `.toas/session.md` and `n1`, under each. Following the
path and running `toas transcript n1` from the coordinator root
opened the coordinator's own declaration. Opening the intended root
first made the same local selectors resolve to the correct source.

Two explicit superseding declarations supplied the absolute transcript
paths alongside the local `n1` IDs. The displayed paths identified
the source and gave the operator the location from which to run
`toas transcript n1`. After Beta's root was renamed, its old path
stopped resolving, the view printed the same old path, and `n1` still
resolved to `/help` from the renamed root. Projection and evidence
inspection left the coordinator transcript and all three journals
byte-identical. Only the four explicit declarations added coordination
records, and the latter two superseded the former pair.

The [procedure step taxonomy](../../docs/notes/2026-07-16-procedure-step-taxonomy.md)
calls for durable IDs or stable external artifact references. This
trial identifies the missing scope: a local record ID needs an
identified source journal, and a filesystem path identifies its
current location. For a consumer that needs references across moves,
verify that it can supply an explicit workspace-to-root mapping and
open the existing local transcript or record selector there.
Verification should include two projects sharing the same local
selector, a renamed root, and an unavailable source that stays
unresolved. Keep explicit per-root inspection for the current trial
workflow and revisit implementation when a caller needs to reopen
evidence across moves.
