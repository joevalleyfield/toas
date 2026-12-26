Filed as: 261226-lsp-explicit-command-targets
FKA:
AKA: Helix focus; LSP executeCommand
Legacy index:

keywords: implementation, editor, lsp, async, cancel

Parent: `260626-transcript-parallelism-design-pressures`
Related: `260509-alternative-operator-frontends`; `261225-lsp-multi-uri-runs-and-editor-sidebar`

# Target the intended transcript in LSP editors

## Intent

Step, branch, cancel and roll over the selected transcript even while another
buffer receives background requests or edits. Preserve single-document use
and the workspace board. Reject ambiguous or invalid targets before dispatch.

## Reproduction

Verified on 2366ada2 with `toas lsp` over stdio in a fresh workspace. Open
`.toas/b.md` then `.toas/a.md` via `didOpen` with text
`## TOAS:USER\n\n$ echo b >> effects\n` (substitute a for b in A).
Request `textDocument/inlayHint` for B over lines 0–2, then send
`workspace/executeCommand` with `{"command":"toas.step","arguments":[]}`.
The server acknowledges success, starts and completes B, writes b to
`effects` and journals `shell_script` with `echo b >> effects`. Inspection
does not establish focus.

The same baseline linked an explicit rollover of A to B after stepping B.
Compact and save A, step B with `$ echo B-only`, then invoke `toas.continue`
with A's URI. The rollover action disappeared on A. The explicit command
recorded B's message as `continuation_parent_id` and the first successor
step started at `n0`. The journal must identify A's handoff at both points.

## Acceptance

- [x] Ambiguous commands fail visibly without host actions. Explicit URI
  commands preserve live text, branch boundaries and per-run cancellation.
- [x] Stock Helix exposes document actions for full step, cancel and rollover
  alongside branch and flip choices. VS Code requires a target for cancel.
- [x] Exercise live switching, journal and disk effects, and run project gates.

## Resolution and verification

Document actions carry their URI and cancellation also carries the run ID.
Argument-less commands require one open document and no competing run.
Editor rollover verifies the saved text twice and matches an unambiguous
recorded handoff using the transcript prefix. It preserves the saved tail
and uses historical successor binding. The CLI retains its existing modes.

- Verified over stdio that the original implicit step returns `-32602` and
  a visible error before any shell effect. A's action alone wrote a and
  journaled `echo a >> effects`.
- Stock Helix 25.07.1 opened both transcripts and cancelled B via its action.
  A completed. During first-token wait the worker reported B as `failed`
  with `run cancelled by user`. Both saved files retained their bytes.
- Switching to B and back exposed rollover only on A. Helix opened the new
  session. A fresh successor step produced `checked-next-a`. Its first
  message and the successor record both referenced A's `m_0ew2…` handoff
  after B's `m_2qr9…` shell step. The original journal remained a prefix.
- The VS Code extension tests and project check passed.

## Release Note

Use Helix document actions to step, branch, cancel or roll over a particular
transcript. Ambiguous LSP commands fail visibly, and editor rollover attaches
the successor to the selected transcript's recorded handoff.
