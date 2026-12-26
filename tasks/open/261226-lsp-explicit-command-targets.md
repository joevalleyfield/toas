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

## Acceptance

- [ ] Ambiguous commands fail visibly without host actions. Explicit URI
  commands preserve live text, branch boundaries and per-run cancellation.
- [ ] Stock Helix exposes document actions for full step, cancel and rollover
  alongside branch and flip choices. VS Code requires a target for cancel.
- [ ] Exercise live switching, journal and disk effects, and run project gates.
