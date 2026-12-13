Filed as: 261213-script-result-artifact-labels
FKA:
AKA: distinguish script artifacts in result
Legacy index:

keywords: active, projection, implementation, correctness, fences

Parent: `261213-unify-fence-verbs-and-prompt`

# Distinguish script artifacts in RESULT

## Intent

Identify workspace scripts and content-addressed scratch artifacts accurately in the rendered execution result.

## Context & Motivation

Decided (cycle). Advance this defect at `1478fb1c`. The
[parent replay](../closed/261213-unify-fence-verbs-and-prompt.md#operator-replay--2026-12-13)
observed the same temporary label for a persisted workspace script and a retained
scratch artifact. The parent closed for the completed runtime verbs and prompt,
and this task owns the remaining projection mismatch.

## Acceptance Criteria

1. Fresh `TOAS_RPC_MODE=off toas step` from a USER turn with
   `python write path=example.py exec` and the body `print("hello")`
   identifies `example.py` as a workspace file. Its path matches the retained
   file and the terminal script result in the journal.
2. The identical body in `python exec` identifies a scratch artifact. Its
   projected path matches the retained scratch file and the journal result with
   the content-addressed artifact ID.
3. Historical result payloads that explicitly supply `persist` still render
   the recorded lifetime. Preserve script execution and journal semantics.
