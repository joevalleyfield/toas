Filed as: 261216-continue-visible-transcript-turn-ids
FKA:
AKA: visible turn ids; transcript node labels; transcript decorators triage
Legacy index:

Parent: `260823-concept-graph-artifact-reuse`
Related: `260825-successor-binding-and-continuation-probes`; `docs/notes/2026-10-04-transcript-decorators.md`; `docs/notes/2026-10-04-transcript-reference-contract.md`

keywords: transcript, surface, parked, projection, usability, contract, triage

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

## Remaining Triage Questions (Before Any Implementation)

Only promote a follow-on if real operator friction confirms a gap against what
is already shipped above:

1. **Retained references after truncation/continuation:** Do `[[handle]]` or
   short `m_...` references need a retained-target lifecycle once the referenced
   turn leaves the visible transcript (across save/reopen or continuation)?
2. **Reference-aware LCP comparison:** Is there any remaining mismatch between
   decorated headers / in-prose references and transcript-to-journal LCP
   alignment?
3. **Ergonomic handle-to-command wiring:** Are there CLI or Vim operations that
   still require a full canonical ID where a visible turn handle or short
   `m_<prefix>*<rest>` ID should work directly?
4. **Close vs. slice:** If triage against current operator usage finds no
   unmet need across (1)–(3), close this task directly rather than inventing
   speculative machinery.
