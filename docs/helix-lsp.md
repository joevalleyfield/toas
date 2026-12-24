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

[keys.normal.space]
t = ":lsp-workspace-command toas.step"
c = ":lsp-workspace-command toas.cancel"
```

## Usage

- **`<space>t` (`toas.step`)**: Sends the live buffer text (`session_text`) to
  `toas host`, inserts a `## TOAS:RUN <run_id>` .. `## /TOAS:RUN <run_id>`
  region, streams deltas with live `$/progress` statusline updates, and replaces
  the `RUN` region with the finalized turn on completion.
- **`<space>c` (`toas.cancel`)**: Two-stage cancel. First press requests
  graceful cancellation (`cancelling`); pressing again while cancelling forces
  termination.
- **`<space>s` (`textDocument/documentSymbol`)**: Opens Helix's native symbol
  picker populated by `toas outline` to jump directly to any turn or intention
  tail.
- **`<space>a` (`textDocument/codeAction`)**: Context-aware actions on the live
  (even unsaved) buffer:
  - At `ge` on a staged `USER` disallow frontier (`/run`, `/shell add ...`):
    flips in-place between `grant-session`, `grant-workspace`, `edit`, `run`,
    and `bounded`.
  - At `ge` on a staged `ASSISTANT` tool turn: flips in-place between `python`,
    `mixed`, `diff`, `json`, `yaml`, and `original`.
  - Anywhere mid-transcript (above `ge`): **`TOAS: Step here`** (Helix
    equivalent of Vim's `\S` / `ToasStepHere`) sends lines up to the cursor to
    `toas host` and streams into a `## TOAS:RUN` region right above your
    untouched tail.

## Concurrent Editing & Undo Ergonomics

- You can keep typing in Insert mode above or below `## TOAS:RUN` while tokens
  stream. `toas lsp` uses versioned `TextDocumentEdit` (`version`) with bounded
  retries so keystroke races never corrupt the buffer.
- While you are actively typing, incoming chunks are held for `--debounce-ms`
  (default `350` ms) and coalesced on `--coalesce-ms` (default `80` ms) so
  concurrent Insert-mode typing remains a single atomic `u` undo step.
- If `## TOAS:RUN` / `## /TOAS:RUN` markers are deleted mid-stream, `toas lsp`
  fails closed and pauses buffer edits rather than overwriting surrounding text.
