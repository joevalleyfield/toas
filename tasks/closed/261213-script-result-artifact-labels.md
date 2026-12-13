Filed as: 261213-script-result-artifact-labels
FKA:
AKA: distinguish script artifacts in result
Legacy index:

keywords: historical, projection, implementation, correctness, fences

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
   identifies the workspace script `example.py` as an existing file. Its path
   matches the retained file and the terminal script result in the journal.
2. The identical body in `python exec` identifies a scratch artifact. Its
   projected path matches the retained scratch file and the journal result with
   the content-addressed artifact ID.
3. Historical result payloads that explicitly supply `persist` still render
   the recorded lifetime. Preserve script execution and journal semantics.

## Verified completion — 2026-12-13

Fresh CLI steps with RPC off showed `Script path (existing file)` for saved
scripts and `Script path (scratch artifact)` for content-addressed files in
both the USER Python and ASSISTANT Bash lanes. All four projected paths
matched their journal result and the script remained available on disk.
The two scratch results recorded their artifact IDs. The authored transcripts
were unchanged. Explicit historical `persist` values still report their
recorded lifetime.

Decided (cycle). Use “existing file” because an explicitly selected file can
be reachable through an allowed root outside the workspace. The rendered path
identifies the concrete file without inferring its scope.

Two new public rendering cases failed before the fix and passed afterward.
The full macOS `./scripts/check.sh` passed with local IPC enabled: 4,880 tests,
nine skips, 100% statement coverage, 17 acceptance scenarios, Ruff and mypy.
