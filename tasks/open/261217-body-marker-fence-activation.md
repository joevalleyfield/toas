Filed as: 261217-body-marker-fence-activation
FKA:
AKA: renderer-friendly fence activation; proxy-survivable fence activation; comment-directive fence activation
Legacy index:

keywords: tooling, inception, contract, markdown, exec, fence, projection

Parent: `260803-language-exec-fenced-block-lane`
Related: `261213-fence-shaped-tool-calls`

# Body-Marker Fence Activation

Allow executable and materializing Markdown fences to activate via an explicit
leading body marker so ordinary ```` ```bash ```` / ```` ```python ```` fences
retain clean syntax highlighting in Markdown renderers and survive proxies or
copy-paste paths that strip extra info-string tokens like `exec`.

## Current Reality

`classify_fence_activation` in `src/toas/runtime/fence_activation.py` only
activates fences via info-string envelope verbs (`bash exec`, `python exec
toolset=toas`, `python write path=...`, `python replace path=...`). Single-token
fences (` ```bash `, ` ```python `) are always `inert`. Many Markdown viewers
and editors break syntax highlighting on multi-token info strings, and some
intermediaries strip tokens after the language tag.

## Desired Reality

An explicit, fail-closed leading body marker (exact spelling TBD) can carry the
same activation verbs and small header attributes (`exec`, `write path=...`,
`replace path=...`, `toolset=...`, bounds, I/O channels) inside a plain
`<language>` fence, stripped before execution or materialization while keeping
the exact same authority, inert-override, and fail-closed rules as envelope
activation.

## Open Design Decisions

- **Marker spelling:** Choose one concise, unmistakable directive spelling that
  works cleanly in Markdown renderers across languages (e.g. `# toas: exec ...`
  for `#`-comment languages vs. a language-aware comment prefix table or
  language-agnostic line-1 directive).
- **Shebang interaction:** Define whether a shebang (`#!/usr/bin/env bash`) on
  line 1 allows the marker on line 2.
- **Precedence & conflicts:** Explicit `inert` / `toas-output` fences still win;
  conflicting header verbs and body markers fail closed.
- **Prompt profile selection:** Decide whether prompt assets should stay on
  envelope verbs by default and offer body-marker profiles only when configured
  for renderer-sensitive or stripping transports.

## Acceptance Criteria

- [ ] A named body-marker activation predicate is settled and documented with
  explicit shebang, comment-prefix, and stripping rules.
- [ ] Plain `<language>` fences with a valid body marker compile through the
  same `FENCE_TOOL_SPECS` / `toolset_fence_lanes` pipeline and authority path
  as envelope-activated fences.
- [ ] Explicit `inert`, quoted examples, and non-active `toas-output` blocks
  override the body marker; malformed or conflicting markers fail closed.
- [ ] Specimen tests cover renderer-friendly plain-language fences and
  info-string-stripped proxy transforms without widening execution authority.
