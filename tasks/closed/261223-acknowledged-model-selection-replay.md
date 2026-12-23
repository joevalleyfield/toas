# Preserve acknowledged model selection across transcript edits

Filed as: 261223-acknowledged-model-selection-replay
FKA:
AKA: model selection branch continuity
Legacy index:
Parent: `260831-transcript-source-reference-operations`
keywords: runtime, implementation, historical, correctness, config, authority, transcript

## Intent

An operator changes earlier dialogue while keeping the selection they already acknowledged. Model inspection and the next inference should agree on that route without executing the selection again. Removing the selection and its acknowledgment, or leaving a later selection unattempted after an earlier failure, must not leak that route into a different lineage.

## Verified reproduction

On main `c45d4233`, create a workspace with fallback model `fallback`, configured target `chosen` (model `chosen-model`), and endpoint `ep` with catalog `org/brand`. In a transcript with an initial user typo and assistant response, step `/model select chosen` and adopt its actual stdout. Step `/model` and adopt stdout. Fix the typo while retaining the original selection and result. The first `/model` reports stale prior target; a second fresh `/model` reports fallback. Repeat with `/model select ep brand`; the auto-created `ep-brand` route also disappears on the edited branch. `toas step --preview-request` on the first rewrite can still request the discarded route even after the command and acknowledgment are removed.

## Acceptance

Use authored transcript and deterministic CLI requests to show named and auto-created selections survive the edit and rebuild, including API model identity. Removal and pending mixed-turn commands remain inert; previous journal bytes are preserved and no selection is rerun. Model inspection and the model request agree.

## Resolution

Selection success now emits a dedicated editable declaration with the target ID and, for endpoint/model selection, the exact API route. Inspection, prompt selection and model requests fold that declaration with visible durable policy. A raw historical selection command no longer silently chooses a route. Legacy receipts are recognized only next to the selection command, recovering omitted API IDs from matching immutable success facts and failing explicitly when identity is ambiguous or unavailable. Later config unset/restore wins. Model-list inspection cannot become a legacy model-name directive.

Verified in fresh processes against a loopback API: `/model select known` and `/model select local brand`, earlier typo correction, `/model`, index rebuild, `/model targets`, then a genuine next model request. Captured model IDs were `known-model`, `fallback` after branch removal, `org/brand`, and `fallback` after branch removal. Each original selection executed once. Submitted transcript remained byte-identical; original journal prefixes survived. A failed mixed turn with the selection as its unused suffix left fallback active. Regression fixtures cover earlier and later rewrites, stale selection withdrawal, canonical/legacy receipt authority, exact legacy identity vs changed catalogs, and ambiguous legacy identity.

## Release Note

Keep `Model selection:` acknowledgments when editing earlier transcript turns to preserve the selected target and exact discovered API model without executing selection again. Branches that remove the choice, successfully clear it, or contain an unattempted selection request no longer accidentally route to that model.
