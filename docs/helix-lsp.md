# Helix (and LSP Editor) Integration

`toas lsp` is a stdlib-only stdio Language Server Protocol adapter over
`toas host serve --stdio-json` and `toas outline`. It gives stock Helix (and
other LSP-capable editors) non-blocking streaming steps, two-stage cancellation,
statusline progress, and fuzzy symbol-picker turn navigation without replacing
`vim/plugin/toas.vim`.

## Helix Configuration

Add the server to `~/.config/helix/languages.toml`:

```toml
[language-server.toas-lsp]
command = "toas"
args = ["lsp"]

[[language]]
name = "markdown"
language-servers = ["toas-lsp"]
```

If you run TOAS via `uv` inside a checkout, point `command` at your installed
`toas` wrapper or `uv` invocation.

Add keybindings and progress display to `~/.config/helix/config.toml`:

```toml
[editor.lsp]
display-messages = true
display-progress-messages = true
display-inlay-hints = true

[keys.normal.space]
t = ":lsp-workspace-command toas.step"
c = ":lsp-workspace-command toas.cancel"
r = ":lsp-workspace-command toas.continue"
b = ":lsp-workspace-command toas.board"
```

## Usage

- **`<space>t` (`toas.step`)**: Sends the live buffer text (`session_text`) to
  `toas host`, inserts a `## TOAS:RUN <run_id>` .. `## /TOAS:RUN <run_id>`
  region, streams deltas with live `$/progress` statusline updates, and replaces
  the `RUN` region with the finalized turn on completion.
  Model requests report `syncing...`, `sending to <model>...` and then
  `connected - awaiting first token` when the stream opens. A retry shows
  its attempt number and restarts the first-token timer on connection.
- **Turn headers (`textDocument/inlayHint`)** show the short message ID,
  model, available turn telemetry and unambiguous tool status. While a step
  is running, a unique submitted user turn can show its streamed decoration
  before its ID is committed. Helix 25.07.1 requests fresh hints on the next
  cursor motion after completion. Move the cursor to see the committed IDs.
- **`<space>k` (`textDocument/hover`)** on a turn's header or body shows its
  provenance, message and parent IDs, and the recorded reasoning for an
  assistant turn. If only a presence flag or opaque items were retained,
  hover reports the retention state. Inspection reads the live buffer and
  journal without saving, stepping or writing history.
- **`<space>c` (`toas.cancel`)**: Two-stage cancel scoped to the target URI
  (explicit `[uri]` argument or the most recently opened/edited buffer).
  First press requests graceful cancellation (`cancelling`); pressing again
  while cancelling forces termination without disturbing concurrent runs on
  other open transcripts.
- **`<space>r` (`toas.continue`)**: Runs two-step `session_continue` on the
  target URI (succeeds even while other transcripts are streaming) and opens the
  new rolled-over transcript directly in Helix via `window/showDocument`.
- **`<space>b` (`toas.board`)**: Queries the workspace `toas host`
  `control_plane_snapshot` across active/open workspaces and displays the
  3-tier plain-text control-plane board (`attention`, `active`, `ready`/`idle`)
  via `window/showMessage` (and returns the rendered text and aggregated
  snapshot in the command result). Pass `[uri]` or `[workdir]` to filter to one
  workspace.
- **`<space>s` (`textDocument/documentSymbol`)**: Opens Helix's native symbol
  picker populated by `toas outline` to jump directly to any turn or intention
  tail.
- **`<space>a` (`textDocument/codeAction`)**: Context-aware actions on the live
  (even unsaved) buffer:
  - At `ge` after a compaction/handoff turn (when unblocked): offers
    **`TOAS: Rollover to new session`** (`toas.continue`).
  - At `ge` on a staged `USER` disallow frontier (`/run`, `/shell add ...`):
    flips in-place between `grant-session`, `grant-workspace`, `edit`, `run`,
    and `bounded`.
  - At `ge` on a staged `ASSISTANT` tool turn: flips in-place between `python`,
    `mixed`, `diff`, `json`, `yaml`, and `original`.
  - Anywhere mid-transcript (above `ge`): **`TOAS: Step here`** (Helix
    equivalent of Vim's `\S` / `ToasStepHere`) sends lines up to the cursor to
    `toas host` and streams into a `## TOAS:RUN` region right above your
    untouched tail.

Hints and hover follow the matching transcript prefix on the current branch.
Editing a turn, flipping a staged view or inserting a reply above an old tail
can break that match. Restoring the matching text restores inspection. When
several calls share a message ID, hover keeps the provenance and omits the
reasoning. Mixed tool outcomes omit the status badge.

## Multi-URI Concurrency & Control Plane

- `toas lsp` tracks active runs per document URI (`1` active run per URI,
  concurrent across multiple open `.toas/*.md` transcripts) and manages one
  `toas host serve --stdio-json` process per workspace root.
- Custom LSP JSON-RPC extensions for thin editor UIs (such as the VS Code /
  Antigravity Control Plane sidebar):
  - `toas/controlPlaneSnapshot` request (optional `{uri}` or `{workdir}` filter;
    defaults to all open/active/workspace roots) returning host-assembled 3-tier
    surfaces and counts without reading `events.jsonl` directly.
  - `toas/controlPlaneChanged` notification emitted on run start, cancel
    request, completion, and rollover so sidebars refresh reactively.

## Concurrent Editing & Undo Ergonomics

- You can keep typing in Insert mode above or below `## TOAS:RUN` while tokens
  stream. `toas lsp` uses versioned `TextDocumentEdit` (`version`) with bounded
  retries so keystroke races never corrupt the buffer.
- While you are actively typing, incoming chunks are held for `--debounce-ms`
  (default `350` ms) and coalesced on `--coalesce-ms` (default `80` ms) so
  concurrent Insert-mode typing remains a single atomic `u` undo step.
- If `## TOAS:RUN` / `## /TOAS:RUN` markers are deleted mid-stream, `toas lsp`
  fails closed and pauses buffer edits rather than overwriting surrounding text.
