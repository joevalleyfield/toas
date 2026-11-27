Filed as: 261127-share-advertisement-lane
FKA:
AKA: shared prompt and wire advertisement selection
Legacy index:

keywords: config, implementation, active, prompts, native
Parent: `260803-tool-intent-ingress-separation`

# Share the advertisement lane across prompt and request

Use one explicit capability advertisement selector for text-callable, native,
and conversation-only operation. Reuse the role and conversation guidance
across lanes and keep tool instructions in lane-specific prompt blocks.
Preserve existing prompt and wire behavior when the selector is omitted.

An explicit native selection with no compatible transport or visible schema
reports an operator error. Acceptance, execution, state packets, and already
authored prompt text retain their existing semantics.

Verify rendered prompts and actual request fields, including the missing
native prerequisites and compatibility paths.

## Completion evidence

Closed 2026-11-27. Set `capability_advertisement.lane` to `text-callable`,
`native`, or `none`. Omission preserves legacy prompt and request
selection. Explicit native requires an eligible target and visible
`native_tools`. The runtime records the lane and source, gives an actionable
error for missing prerequisites, and stops before sending a model request.

- Inspected the default and code-fences seeds for all three modes in six
  disposable workspaces. In each workspace the CLI render matched the
  slash prompt, empty-session bootstrap, and session continuation seed.
- Captured live JSON and SSE requests to local Qwen3.8-27B using the actual
  rendered native seed. Both sent the seed and one visible `read_file`
  schema, then staged an editable call. The separate execution step
  returned the fixture and made no further model request. The journal
  recorded the lane, source, and wire fields.
- Deterministic CLI wire tests checked text-callable and none with a native
  selection present, legacy opt-ins, unsolicited inbound calls, and both
  no-request diagnostic paths.
- `scripts/check.sh` passed with 4,252 tests, 9 skipped, 100.00% statement
  coverage, 17 acceptance scenarios, Ruff, and mypy.
