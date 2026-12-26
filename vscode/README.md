# TOAS for VS Code & Antigravity IDE

Thin LSP client extension connecting VS Code and VS Code forks (such as
Antigravity IDE) to `toas lsp` over stdio.

## Install Locally (Antigravity IDE)

```bash
cd vscode
npm install --omit=dev
npm run package
"/Applications/Antigravity IDE.app/Contents/Resources/app/bin/antigravity-ide" \
  --install-extension toas-lsp-0.1.0.vsix --force
```

Then reload the Antigravity IDE window (`Cmd+Shift+P` -> **Developer: Reload Window**).

For standard VS Code, run `code --install-extension toas-lsp-0.1.0.vsix --force`
instead.

## Commands & Default Keybindings

Step and Step Here use the active editor's live text. Cancel requires an
active editor or a selected sidebar run. Save before rollover so the host
can verify the transcript and its recorded handoff.

| Action | Command Palette | macOS | Windows / Linux |
| --- | --- | --- | --- |
| Step | `TOAS: Step` | `Cmd+Alt+Enter` | `Ctrl+Alt+Enter` |
| Recover | `TOAS: Recover completed step` | Command Palette | Command Palette |
| Step Here (at cursor) | `TOAS: Step Here` | `Cmd+Alt+Shift+Enter` | `Ctrl+Alt+Shift+Enter` |
| Cancel (two-stage, active buffer) | `TOAS: Cancel Active Run` | `Cmd+Alt+Backspace` | `Ctrl+Alt+Backspace` |
| Continue / Rollover | `TOAS: Continue / Rollover Session` | Command Palette or `Cmd+.` | Command Palette or `Ctrl+.` |
| Restart Server | `TOAS: Restart Language Server` | Command Palette | Command Palette |

Built-in LSP features work automatically on matching files (`**/session*.md` by default) and support concurrent runs across multiple open transcripts (with per-workspace `toas host` isolation and URI-targeted cancel/continue):

- **TOAS Control Plane Sidebar**: Activity Bar container (**TOAS** -> **TOAS Control Plane**) backed by `toas/controlPlaneSnapshot` and refreshed reactively via `toas/controlPlaneChanged`. Renders the 3-tier rows (`attention`, `active`, `ready`/`idle`) with inline and row actions:
  - **Open** (click row or inline open action): opens the transcript in the editor and marks any terminal `run_id` as locally seen.
  - **Step**: triggers `toas.boardStep` for that row's open document. If the latest result is missing, open the transcript and choose **TOAS: Recover completed step**. If edits differ, inspect `toas recover <run_id>` in the workspace terminal.
  - **Cancel**: triggers `toas.cancel` for that row's active URI without interrupting other streaming transcripts.
  - **Dismiss / Mark Seen**: hides the attention badge on terminal runs in client-local memory only (no durable sidecar files).
  - **Refresh**: manually re-queries `toas/controlPlaneSnapshot`.

- **Quick Fix / Code Actions (`Cmd+.` / `Ctrl+.`)**: `TOAS: Step`, `TOAS: Step here` mid-transcript, `TOAS: Cancel run` during a step, `TOAS: Rollover to new session` after a recorded `/compact`, and in-place view changes on staged turns.
- **Outline & Go to Symbol (`Cmd+Shift+O` / `Ctrl+Shift+O`)**: Jump across turns and intention tails.
- **Inlay Hints**: Inline short message IDs, model, duration/tokens, and tool status on turn headers.
- **Hover**: Provenance, message/parent IDs, and recorded reasoning.
- **Status Bar Progress**: Live `$/progress` phases (`syncing...`, `sending to <model>...`, `prompt X/Y`, `thinking...`, `streaming...`, `tool: ...`).

## Optional VSCodeVim Mappings

If you use `vscodevim.vim`, you can add leader mappings in `settings.json`:

```json
"vim.normalModeKeyBindingsNonRecursive": [
  { "before": ["<leader>", "t"], "commands": ["toas.editor.step"] },
  { "before": ["<leader>", "S"], "commands": ["toas.editor.stepHere"] },
  { "before": ["<leader>", "c"], "commands": ["toas.editor.cancel"] },
  { "before": ["<leader>", "r"], "commands": ["toas.editor.continue"] }
]
```

## Settings

- `toas.command` (default `"toas"`): Executable name or absolute path. On macOS/Linux, automatically falls back to `~/.local/bin/toas` if GUI `PATH` omits it.
- `toas.args` (default `["lsp"]`): Arguments passed to `toas`.
- `toas.documentPatterns` (default `["**/session*.md"]`): Glob patterns for Markdown files attached to `toas lsp`.
