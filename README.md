# TOAS

TOAS (**Transcript-Oriented Agent System**) is an agent harness built around an
editable Markdown transcript. Instead of hiding state inside a chat loop, TOAS
lets you edit the conversation directly, branch from earlier points, and advance
execution one layer of consequence at a time while preserving append-only
durable history.

## The Three Pieces

- **`.toas/session.md`** (default): your working transcript. Edit it freely;
  rewriting aligned history branches rather than mutating prior records.
- **`.toas/events.jsonl`** (default; legacy root `events.jsonl` honored when
  present): canonical append-only event graph (messages, tool calls/results,
  model calls, and control records), with automatic hot-journal rollover.
- **`toas step`**: aligns the working transcript against history and resolves
  exactly one layer of consequence, printing only new output on stdout so
  editor insertion (`:r !toas step` or Vim `:ToasStep`) is safe.

## Quick Start

1. **Create a dated transcript** (optional `--edit` opens your editor, `--lf`
   forces LF endings on Windows):

   ```bash
   toas new fix-login --edit
   ```

2. **Point TOAS at a model server** (defaults to `http://localhost:8080/v1` /
   `llama-cpp` style) directly from a `## TOAS:CONTROL` or `## TOAS:USER` turn:

   ```markdown
   ## TOAS:CONTROL
   /config endpoint add local http://localhost:8080/v1
   /models refresh local
   ```

   In Vim, Neovim, or VimR, run `:ToasStep`. From a shell, use
   `toas step --session <path>` (creation does not change the default session).
   Pick one of the printed selection commands, for example
   `/model select local Qwen.gguf`.

3. **Step the conversation:**
   - Non-callable `## TOAS:USER` tail → calls the model and emits `## TOAS:ASSISTANT`.
   - Callable tail (YAML tool plan, executable fence, or `$ ...` user shell
     shorthand) → executes and emits `## RESULT`.
   - Execution and generation stay separate steps so you can inspect, edit, or
     branch before the model sees the next turn.

## Everyday Operator Workflows

### Vim and Neovim (Recommended Editor Flow)

`toas new --edit` and `toas edit` load the invoking installation’s bundled
plugin when launching Vim, gVim, Neovim, or VimR. For direct use, add it to your
runtimepath:

```vim
set runtimepath^=/path/to/toas/vim
```

- `:ToasStep` — streams the next step in place over the local persistent host
  (falls back to sync RPC / CLI if needed).
- `:ToasCancel` (`<leader>x`) — cancels an active async run. `:ToasRecover`
  reattaches a paused watcher or restores a completed background step in
  the reopened buffer. On `:ToasBoard`, inspect `turn_limit` rows for pending
  work after a counted step. Adopt the completed transcript before stepping.
- `<leader>t` — doubles the time remaining on the active shell command.
- `<leader>T` — removes its time limit so the command can finish or be cancelled.
  Vim shows the time remaining, confirms removal, or reports that the run
  already timed out.
- `:ToasContinue` — creates a successor transcript carrying your handoff and
  restoration reads.
- `:ToasSyntax` — highlights transcript turns and results in Markdown. Closed
  fences keep sample markers literal. Set `g:toas_auto_syntax = 0` to disable
  automatic activation.
- `:ToasChannelFolds` — highlights and folds inline transcript subchannels (`zc` / `zo` / `zx`).
- `:ToasOutline` — toggles a live outline sidebar. Press Enter to jump to a turn,
  or `+`/`-` to change depth.
- `:ToasFlipView [view]` (`<leader>f`) — changes the plan or retry under the cursor.
  `original` restores the assistant turn or the selected `/run` reference.
  Choose `run` or `bounded` explicitly to change a reference's authority.

### Helix and LSP Editors

Configure [`toas lsp`](docs/helix-lsp.md) to step an unsaved transcript,
follow model and tool progress, and inspect turn provenance. In Helix,
`<space>a` offers **Step**, **Step here** above the tail, **Cancel run**
during a step, rollover after a saved handoff, and staged view changes.
Choose the action in the intended transcript. Use `<space>k` to inspect a turn.
Use `<space>b` to see live runs in that editor, or install the
[VS Code and Antigravity sidebar](vscode/README.md).

### Reopening a Background Step

If you close a transcript during a step, the result can reach the journal
while the saved file still contains the command. Reopen it and use
`:ToasRecover` or **TOAS: Recover completed step** in an LSP editor. Check
the restored text before saving or stepping. If your buffer differs, inspect
the exact run with `toas recover <run_id>` from the workspace root. This
prints the submitted text and result, including unsaved input. See
[recovery and export](docs/capabilities.md#background-step-recovery).

### Direct Shell Shorthand vs. Assistant Shell Policy

- **Direct user intent:** End a `## TOAS:USER` turn with `$ <command>` (or a
  `bash exec` fence) to run shell commands through the user launcher without
  assistant grant restrictions.
- **Assistant capability policy:** Assistant `exec` / `shell_script` / `bash exec`
  calls are bounded by grants. Manage session grants from the transcript with
  `/shell allow ...` / `/shell unset ...` (declarations take effect when
  adopted, and `## TOAS:CONTROL` declarations apply without entering model
  input). See [docs/executable-policy.md](docs/executable-policy.md) for
  payload-bound policy hooks.

To refresh an earlier observation, use `/run bravo.p1` with the handle from
`### RESULT [bravo.p1.o1 ...]`. Use `/stage bravo.p1` to put that reference
in a user turn for review, then use `:ToasFlipView` or LSP code actions to edit
the plan before stepping. [Named turns and authority](docs/capabilities.md).

### Executable Fences & Output Redirection

Fences such as ```` ```bash exec ```` or ```` ```python exec ```` run directly
at the frontier and accept attributes like `cwd=`, `stdin=`, `out=`, `err=`,
`append_out=true`, `append_err=true`, `timeout_s=`, `continue_on_error=true`,
and spill bounds (`max_lines=`, `max_bytes=`, `max_line_length=`). Scripts can
use `streams=combined` to capture interleaved stdout/stderr and print
`::toas:section <label>` lines (or set `sections=xtrace` on `bash exec`) to
attribute multi-command output. See the
[script output controls](docs/capabilities.md#script-output-attribution).

### Inspecting, Compacting, and Continuing a Transcript

```bash
toas heads                      # branch tips in durable history
toas history 20                 # bounded root-to-head lineage
toas llm-input                  # model-visible conversation on the selected journal lineage
toas reasoning                  # retained reasoning from latest (or named) call
toas spill telemetry            # aggregate spill and reread statistics
toas transcript <head_id> > .toas/session.md   # explicit lineage switch
```

For ordinary chat, a result printed by `step` enters this view after you adopt
it in the transcript and step again. Use `--envelope` to inspect native call
IDs and the associated results.

To send eligible retained reasoning back to the same model route, set
`llm.reasoning_roundtrip = "same_route"` and inspect the projected messages with
`toas llm-input --envelope`. The default is `off`. To switch models and keep
eligible reasoning, [approve the receiving URL and model](docs/capabilities.md#carry-plaintext-reasoning-to-a-different-model-route).

`toas outline [path]` gives a read-only map of a transcript from the shell.
For a local MCP client, [inspect the board, saved transcripts, outlines
and recorded claims](docs/capabilities.md#inspect-a-workspace-over-mcp) with
`toas mcp serve --workdir <workspace>`.

To ask a side question, add `## TOAS:CHANNEL help` at the end of the transcript
and write the question under `### TOAS:USER`. Use `meta` to discuss the main
thread as quoted context. Inspect the open channel with
`toas llm-input --envelope`, then run `toas step` and adopt its scoped reply.
Add `## /TOAS:CHANNEL` before the next main `## TOAS:USER` turn to keep the
side conversation out of the main request.

To continue from a recorded `/compact` handoff, run
`toas session continue --handoff <message_id> --name <session_name>`, or use
`:ToasContinue --handoff <message_id>` in Vim. The handoff and its policy come
from the workspace journal. See the
[continuation guide](docs/compaction-projections.md#continue-from-a-recorded-handoff).

To keep a confirmed convention visible after long tool results, put
`/claim set coordinates "A uses longitude, latitude"` in a
`## TOAS:CONTROL` turn and step it. Use `/claim set` with the same ID to
correct the text, `/claim promote <id>` to promote a model-proposed `claim`
tool entry to operator authority, or `/claim retire coordinates` to remove it
from the branch. Control which claim tiers enter model input with
`prompt.settled_claims` (`off`, `operator` default, or `all`), and inspect the
projected claims on a user frontier with `toas llm-input --envelope`.

In-transcript operator commands: `/prompt <ref>` (shortcuts: `default`,
`code-fences`, `state-swe`, `state-triage`), `/compact [--verbose]`,
`/concept-graph`, `/run`, `/stage`, `/extract`, `/lens`, and `/help`. See
[docs/compaction-projections.md](docs/compaction-projections.md).

### Delegate a Bounded Skill Task

Step an ordinary callable plan to run a skill in an isolated inference context:

```yaml
operation: delegate_skill
arguments:
  name: record-task
  task: Record the agreed implementation task.
  write_enabled: true
  allowed_tools: [read_file, exec]
```

The worker honors parent and skill permissions, including the executable
grant required by the task-recording script. Set `workspace` to an existing
parent-authorized scratch workspace for isolated edits. Inspect the returned
workspace, artifact paths, and trace before integrating the result. See the
[offline & delegation walkthrough](docs/guides/offline-stepping-and-delegation.md#3-delegate-bounded-tasks-with-delegate_skill)
and [delegation reference](docs/capabilities.md).

### Structured State Episodes (Tech Preview)

Enter a state-shaped episode from a `## TOAS:USER` turn with `/state`, approve
pending shell batches with `/approve`, and return to ordinary chat with `/done`
(carrying the assistant handoff forward). See [docs/state-step.md](docs/state-step.md).

### Bounded Offline Stepping

```bash
toas step 5 --offline
```

Runs up to `N` local steps, feeding stopped-plan model-recoverable tool and
command failures back to the model (`runtime.command_error_recovery = "offline"`
by default), stopping on quiescence, and pausing cleanly on authorization
blocks and executable grant denials for external decision handoff.

For a dated transcript, add `--session <path>` to either of these offline commands.

For a durable pause you can answer from a fresh process, use the offline
runner:

```bash
toas offline run --max-turns 5
toas offline status
toas offline resume BLOCK_ID --reply allow
```

Use the block ID from `status`. Reply `allow` or `deny` for an executable
grant. See the [offline & delegation walkthrough](docs/guides/offline-stepping-and-delegation.md)
for a complete pause-and-resume example, and the [offline capability reference](docs/capabilities.md#offline-block-and-resume)
for notification hooks and expired or edited pauses.

### Configuration Quick-Start

`/config set <key> <value>` applies to the current session; add
`--scope workspace` to persist to `.toas/config.toml` (or `toas.toml` when
present). Discover token budgets, shell timeouts, and tool output thresholds
with `/help limits` or `/config show limits`. Inspect effective values and
winning layers with `/config show <key> --sources`:

```toml
[llm]
base_url = "http://localhost:8080/v1"
model = "qwen3.5-35b-a3b"

[storage]
hot_journal_limit_mb = 4
reasoning_retention = "full"    # full | presence | none

[capability_advertisement]
profile = "core"                # core | full | debug
lane = "text-callable"          # text-callable | native | none

[extraction]
model_tool_acceptance = "both"  # both | native | text | none
```

Advertisement controls what TOAS offers. Acceptance controls which model
actions can stage in ordinary conversation. Set acceptance to `none` to
observe suggestions, or `text` to ignore unsolicited provider calls.

Full CLI, slash-command, config, transport, and rollover reference lives in
[docs/capabilities.md](docs/capabilities.md).

## Development & Releases

Run the full local check gate (pytest at 100% coverage, acceptance scenarios,
Ruff, Mypy, workboard invariants, and Pylint design-metric ratchet):

```bash
./scripts/check.sh
```

See [docs/checks.md](docs/checks.md) for fast xdist iteration and targeted
coverage, and [docs/release-process.md](docs/release-process.md) for the
`EPOCH.MAJOR.MINOR.PATCH` release policy and mechanical release tripwire
(`docs/releases/`).

## Key Docs

- [Working in the transcript](docs/guides/working-in-the-transcript.md) · [Continuing long-running work](docs/guides/continuing-long-running-work.md)
- [Capabilities](docs/capabilities.md) · [Executable policy](docs/executable-policy.md) · [State episodes](docs/state-step.md)
- [Vision](docs/vision.md) · [Roadmap](docs/roadmap.md) · [Workboard](tasks/WORKBOARD.md)
- [Runtime ownership](docs/runtime-ownership.md) · [Contributor instructions](AGENTS.md)
