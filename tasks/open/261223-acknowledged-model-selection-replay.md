# Preserve acknowledged model selection across transcript edits

Filed as: 261223-acknowledged-model-selection-replay
FKA:
AKA: model selection branch continuity
Legacy index:
Parent: `260831-transcript-source-reference-operations`
keywords: runtime, implementation, active, correctness, config, authority, transcript

## Intent

An operator changes earlier dialogue while keeping the selection they already acknowledged. Model inspection and the next inference should agree on that route without executing the selection again. Removing the selection and its acknowledgment, or leaving a later selection unattempted after an earlier failure, must not leak that route into a different lineage.

## Verified reproduction

On main `c45d4233`, create a workspace with fallback model `fallback`, configured target `chosen` (model `chosen-model`), and endpoint `ep` with catalog `org/brand`. In a transcript with an initial user typo and assistant response, step `/model select chosen` and adopt its actual stdout. Step `/model` and adopt stdout. Fix the typo while retaining the original selection and result. The first `/model` reports stale prior target; a second fresh `/model` reports fallback. Repeat with `/model select ep brand`; the auto-created `ep-brand` route also disappears on the edited branch. `toas step --preview-request` on the first rewrite can still request the discarded route even after the command and acknowledgment are removed.

## Acceptance

Use authored transcript and deterministic CLI requests to show named and auto-created selections survive the edit and rebuild, including API model identity. Removal and pending mixed-turn commands remain inert; previous journal bytes are preserved and no selection is rerun. Model inspection and the model request agree.
