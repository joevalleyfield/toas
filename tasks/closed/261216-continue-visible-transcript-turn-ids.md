Filed as: 261216-continue-visible-transcript-turn-ids
FKA:
AKA: visible turn ids; transcript node labels; transcript decorators triage
Legacy index:

Parent: `260823-concept-graph-artifact-reuse`
Related: `260825-successor-binding-and-continuation-probes`; `docs/notes/2026-10-04-transcript-decorators.md`; `docs/notes/2026-10-04-transcript-reference-contract.md`

keywords: transcript, surface, historical, projection, usability, contract, triage

# Continue Visible Transcript Turn IDs (Triage First)

## History & Context

### Original Description (2026-08-25)

Define transcript-facing human names and explicit references backed by canonical
identity, so users and editor or CLI surfaces can select a turn without relying
on cursor state or hidden global selection state. Human naming, LCP comparison,
and model-facing identification have separate contracts; display choices must
not silently choose an inference profile or become graph-parent authority.

### Where the Original Task Was Derailed

Originally filed as `260825-visible-transcript-turn-ids`, the task was derailed
starting 2026-12-03 into a 64 KB probe of `session_successor` binding, sibling
interleaving, journal rollover, retries, and synthetic prefix ties
(`#codex-gone-wild`). That file has been renamed and closed as
[`260825-successor-binding-and-continuation-probes`](../closed/260825-successor-binding-and-continuation-probes.md).
Meanwhile, most of the actual visible turn ID / decorator design shipped under
other task names.

## Triage: What Already Shipped Under Other Names

Before proposing any new work, account for what has already landed under
decorators, compact headers, turn handles, and short message IDs:

| Closed Task | What Landed |
| --- | --- |
| [`261104-visible-turn-ids-and-compact-headers`](../closed/261104-visible-turn-ids-and-compact-headers.md) | Visible turn handles, compact keyless header stamps, `[[handle]]` in-prose citation syntax, and stateless turn selection |
| [`261104-transcript-turn-telemetry-decorations`](../closed/261104-transcript-turn-telemetry-decorations.md) & [`261104-vim-telemetry-decorations-streaming-reconciliation`](../closed/261104-vim-telemetry-decorations-streaming-reconciliation.md) | Turn-header telemetry decorations and Vim streaming reconciliation |
| [`261105-user-turn-and-result-telemetry-decorations`](../closed/261105-user-turn-and-result-telemetry-decorations.md), [`261106-assistant-turn-handle-progression`](../closed/261106-assistant-turn-handle-progression.md), [`261106-token-count-decorations`](../closed/261106-token-count-decorations.md), [`261109-tool-result-decorations-elapsed-time`](../closed/261109-tool-result-decorations-elapsed-time.md) | User, assistant, and result turn-header decorations, handle progression, token counts, and elapsed-time stamps |
| [`261106-fence-aware-transcript-markers`](../closed/261106-fence-aware-transcript-markers.md) | Fence-aware marker parsing/rendering |
| [`261107-dense-turn-namespaces`](../closed/261107-dense-turn-namespaces.md), [`261111-result-turn-id-namespace-advance`](../closed/261111-result-turn-id-namespace-advance.md), [`261117-new-session-turn-handle-sequence`](../closed/261117-new-session-turn-handle-sequence.md) | Dense / role-partitioned turn namespaces and clean per-session `alpha`, `bravo`, ... handle starts |
| [`261213-model-facing-turn-message-ids`](../closed/261213-model-facing-turn-message-ids.md) | Short unambiguous `m_<prefix>*<rest>` message IDs surfaced to the model under an explicit model-input projection contract |
| [`261215-channel-scoped-assistant-telemetry-and-short-id`](../closed/261215-channel-scoped-assistant-telemetry-and-short-id.md) | Channel-scoped turn handles, token totals, and short message IDs |
| `82c8f801` (closed in `260825-successor-binding-and-continuation-probes`) | Explicit stateless historical handoff selection via `toas session continue --handoff <message_id>` / `:ToasContinue --handoff` |

## Closure — 2026-12-16

Decided (cycle): close the remaining triage obligation as covered by the
shipped turn display and recorded-handoff workflow. The remaining ideas
would extend reference lifetimes or selection syntax beyond existing
operator workflows. The task cites no operator report that needs either.

Verified at `5ae3d735` with separate CLI processes and RPC off in disposable
workspaces. After `toas step` ran `/pwd`, `toas transcript` rendered the
`alpha` handle and a short message ID. Reusing that decorated transcript
with a new turn citing `[[alpha]]` and running `/pwd` appended a single
message under the previous head plus the command request and result. Prior
journal bytes were preserved.

For continuation, a fixture supplied a recorded compaction and its
projection record. `toas history` exposed the full handoff ID, and
`toas transcript <id>` showed its content. `toas session continue --handoff
<id>` previewed without changing the journal. Adding `--name older-branch`
created a successor containing the historical handoff and excluding the
later turn. A fresh `toas step --session .toas/session-older-branch.md`
executed `/pwd`. Both the successor binding and first appended message
pointed to the chosen handoff, and prior journal bytes stayed intact.
The documented full-ID selector is discoverable through the ordinary CLI.

## Release Note

none
