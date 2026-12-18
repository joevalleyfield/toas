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

## Settled Design

- **Marker spelling:** Explicit leading comment directive line matching
  `^(?:#|//|--)\s*toas:\s+(?P<directive>.+)$` on line 1, or on line 2 when line
  1 begins with a `#!` shebang. Empty directives (`# toas:`) and malformed
  quoting (`shlex.split` errors) or directives lacking an activation verb fail
  closed (`status="unsupported"`).
- **Stripping:** Before execution, materialization, or toolset parsing, only
  the body-marker line and its line terminator are removed, preserving `#!`
  shebang lines, LF/CRLF line endings, and bash `$ ` prompt-line stripping.
- **Precedence & conflicts:** Only plain single-token `<language>` fences
  (`len(info_tokens) == 1`, excluding `inert` and `toas-output`) may activate
  via body marker. Fences with `inert`, `toas-output`, or passive metadata
  (`block_id=`, `source=`, `search`, etc.) stay `inert`. Combining header
  activation verbs with a body `toas:` directive fails closed as conflicting.
- **Shared pipeline:** `src/toas/runtime/fence_activation.py` shares token
  classification, attribute validation, and `FenceActivation` construction
  across header and body-marker fences, exposing `resolve_fence_activation_tokens`,
  `resolve_fence_body_text`, and `body_marker_timeout_target` for
  `executable_fence_lanes.py`, `toolset_fence_lanes.py`,
  `intent_arbitration_edges.py`, and `retry_materialization.py`.
- **Prompt profile selection:** Prompt assets remain on envelope verbs by
  default; `docs/capabilities.md` documents body-marker syntax alongside
  envelope fences.

## Acceptance Criteria

- [x] A named body-marker activation predicate is settled and documented with
  explicit shebang, comment-prefix, and stripping rules.
- [x] Plain `<language>` fences with a valid body marker compile through the
  same `FENCE_TOOL_SPECS` / `toolset_fence_lanes` pipeline and authority path
  as envelope-activated fences.
- [x] Explicit `inert`, quoted examples, and non-active `toas-output` blocks
  override the body marker; malformed or conflicting markers fail closed.
- [x] Specimen tests cover renderer-friendly plain-language fences and
  info-string-stripped proxy transforms without widening execution authority.

## Release Note

Added body-marker fence activation (`# toas: ...`, `// toas: ...`, `-- toas: ...`) for plain single-token `<language>` Markdown fences, keeping shebangs, inert overrides, passive metadata (`block_id=`, `source=`, `search`), and fail-closed conflict/validation semantics intact.
