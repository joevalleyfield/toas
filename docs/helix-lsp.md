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
b = ":lsp-workspace-command toas.board"
```

## Usage

Use **`<space>a`** in the transcript you want to act on. Helix sends that
document's URI with each TOAS action. Use the arrow keys and Enter to choose
an action. `ge` moves to the tail, where **Step** is available alongside
any applicable rollover and staged-view changes.

- **TOAS: Step** (`toas.step`) sends the entire live buffer to `toas host`,
  inserts a `## TOAS:RUN <run_id>` .. `## /TOAS:RUN <run_id>` region and
  streams deltas until it replaces that region with the finalized turn.
  Model requests report `syncing...`, `sending to <model>...` and then
  `connected - awaiting first token` when the stream opens. A retry shows
  its attempt number and restarts the first-token timer on connection.
- **TOAS: Recover completed step** (`toas.recover`) appears when the open
  text matches a completed run's input. Reopening during a run detaches the
  old stream. Wait for completion, then use `<space>a` to restore the result
  in the buffer. If the text differs, inspect `toas recover <run_id>` in the
  workspace before deciding how to merge.
- **TOAS: Step here** (`toas.stepHere`) above the tail submits through the
  cursor line and inserts the result above the untouched tail.
- **TOAS: Cancel run** (`toas.cancel`) appears in a running transcript.
  Select it once for graceful cancellation and again while cancelling to
  force termination. Each action carries the run ID for that document.
- **TOAS: Rollover to new session** (`toas.continue`) appears at the tail
  when the transcript contains a recorded `/compact` handoff and the workspace
  has no continuation blocker. Save the transcript first. The host checks
  the live text against the saved file at suggestion and commit, carries the
  saved tail forward and attaches the new session to that exact handoff.
  Helix opens the successor via `window/showDocument`.
- **TOAS: Flip view** changes staged views in place. On a disallowed user
  frontier, choose among `grant-session`, `grant-workspace`, `edit`, `run` and
  `bounded`. On a staged assistant tool turn, choose among `python`, `mixed`,
  `diff`, `json`, `yaml` and `original`.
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
- **`<space>b` (`toas.board`)**: Queries the workspace `toas host`
  `control_plane_snapshot` across active/open workspaces and displays the
  3-tier plain-text control-plane board (`attention`, `active`, `ready`/`idle`)
  with a `Scope:` line identifying that `session host + journal` view via
  `window/showMessage` (and returns the rendered text and aggregated snapshot in
  the command result). Pass `[uri]` or `[workdir]` to filter to one workspace.
- **`<space>s` (`textDocument/documentSymbol`)**: Opens Helix's native symbol
  picker populated by `toas outline` to jump directly to any turn or intention
  tail.

Hints and hover follow the matching transcript prefix on the current branch.
Editing a turn, flipping a staged view or inserting a reply above an old tail
can break that match. Restoring the matching text restores inspection. When
several calls share a message ID, hover keeps the provenance and omits the
reasoning. Mixed tool outcomes omit the status badge.

If you edit a prompt above RUN, the reply still belongs to the earlier
submission. Hover over the answer to inspect it, including after saving and
reopening the file. A **candidate · earlier submission** hint means the
answer matches a single recorded completion on this transcript path. Hover
shows that completion's message, parent, available reasoning and a
`toas recover <run_id>` command to inspect the recorded submission.
The edited prompt gets no badge from the earlier run. The next step uses
the text in the buffer.

The candidate is a text match. A pasted copy can look identical. Inspection
requires an unchanged assistant block at the same turn position, with only
user turns changed before it and a uniquely aligned recorded projection.
An old tail after a `stepHere` reply can remain in place. Repeated copies
or identical completions on the same path give recovery commands in hover
without a message ID, hint or reasoning. Edited answers, projections that
rewrite the submitted prefix and older runs without recovery data may have
no candidate. Use the run ID from the RUN marker or recovery notice to
inspect a specific completion.

## Multi-URI Concurrency & Control Plane

- For `workspace/executeCommand`, pass `[uri]` to `toas.step`, `toas.recover`, `toas.continue`
  and `toas.cancel`. Sidebar clients use `toas.boardStep` with `[uri]` to check
  that the latest completed step is present before stepping. Pass `[uri, line]` to `toas.stepHere` with a zero-based
  line. Step and rollover require an open file document. Cancel requires a
  matching active run and accepts `[uri, run_id]` to guard against stale
  selections. A run can still be cancelled explicitly after its buffer closes.
- The argument-less step, cancel and rollover shortcuts work only when one
  document is open and no other document has a pending or active run. This
  counts every Markdown buffer attached to the server. When multiple buffers
  are open, use `<space>a` in the intended transcript. Ambiguous or invalid
  targets return an error and display a message before any host command runs.
  Background inspection and streaming edits never select a target.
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
