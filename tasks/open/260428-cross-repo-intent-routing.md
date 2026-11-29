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

Next, use the displayed references in a run where the project
workspaces open independently. That will show which references need
a portable project or transcript identifier.
