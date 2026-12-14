# TOAS

TOAS is an agent harness built around an editable transcript. Where chat interfaces organize work around sending messages, TOAS lets you edit the conversation itself, branch from earlier points, and advance execution one step at a time. It preserves the history behind those edits so you can inspect and recover how the work unfolded.

Like other agent harnesses, TOAS handles model calls, tool execution, context management, and session persistence. The transcript is your control surface for that work, including prompting, tool use, and replay. One motivation is making locally available but behaviorally awkward models useful through better operator control.

The name originally stood for **Transcript-Oriented Agent System**.

The system is built around three things:
- `.toas/session.md` (default): the user-controlled working transcript
  - configurable via `.toas/config.toml` (or `toas.toml` compatibility path) as `[session] transcript_path = ".toas/session1.md"`
- `.toas/events.jsonl` (default): append-only durable state
  - compatibility fallback: root `events.jsonl` is still honored when present
- `toas step`: a one-step operator that accepts transcript state and resolves one layer of consequence
- `toas spill telemetry [events_path] [--json]`: inspect local aggregate spill and reread-reference telemetry ([details](docs/spill-telemetry.md))

It is not a hidden conversation loop. It is a small operator runtime over a message graph plus related operator records.

## Release Process

TOAS uses a lightweight stable-release process based on git tags, release
notes, and recurring release review.

- Release policy: `docs/release-process.md`
- Release notes: `docs/releases/`

Version format is:

- `EPOCH.MAJOR.MINOR.PATCH`

Read this as:

- `epoch.{semver}`

The leading `EPOCH` is a deliberate stability/process era identifier. The
trailing `MAJOR.MINOR.PATCH` components carry TOAS's SemVer-style meaning.

## Current Features

- graph-native message history with branching
- durable control records for operator provenance and projection support
- frontier-authoritative `step` with explicit `/replay` for non-frontier callable selection
- local OpenAI-compatible generation
- registry-backed tool execution
- versioned prompt assets
- metadata-backed session-starting prompt family
- transcript projection and history inspection commands
- structured state-transition step with 3x3 Cartesian history projections and vector spelling (see `docs/state-step.md`)

## CLI

- `toas new [slug] [--edit] [--lf]`
  Create a dated transcript. Use `--edit` to open it in your editor and
  `--lf` to start with LF line endings even on Windows. Without a slug,
  `--lf` writes one LF so the editor can detect the format.

- `toas step`
  Accept transcript edits, append new durable state, and print only newly produced consequences.
  A frontier line of the form `$ some_shell_command` runs as explicit user intent with the same shell interpretation as a user-authored `bash exec` fence. TOAS prints the result as a `RESULT` block.
  End each continued line with a backslash to write one command across several lines.
  Session target can be selected per call with `--session <transcript_path>`.
- `toas step N --offline`
  Run up to `N` steps locally. When an assistant tool plan stops on a shell
  command's nonzero exit, the next step sends the completed operations'
  results and the failure to the model if budget remains. A response with no
  callable action ends the run. Stdout carries the transcript additions
  for adoption, as with plain `step`. Set `runtime.command_error_recovery`
  to `"enabled"` to opt plain counted steps in, or `"disabled"` to turn recovery off.
  The default `"offline"` enables it for `--offline`.
- `toas step --async`
  Start one step asynchronously and return a `run_id`.
- `toas watch <run_id> [--offset <n>] [--follow]`
  Read incremental output for an async run.
- `toas cancel <run_id>`
  Request cancellation for an async run.
- `toas heads`
  Show the selected history graph leaf set as a compact branch-tip view.
- `toas transcript [head_id] [--snapshots <all|key|anchor>] [--diffs <none|step|cumulative>] [--projection <alias>] [--record]`
  Print a transcript projection; supports state-history projection options and standard aliases (`snapshots`, `redundant`, `diffs`, `milestones`, `delta`).
  Explicit node/head targeting is read-only projection and does not affect subsequent `step` execution.
  To resume from a given lineage or adopt a projection, redirect the projection into the working
  transcript file (`toas transcript --projection=milestones > <session_path>`); there is no
  separate writeback command.
- `toas llm-input [head_id]`
  Print model-facing projected messages; explicit node/head targeting is read-only projection and does not affect subsequent `step` execution.
- `toas prompt <ref> [--mode <direct|mimic>] [--constraint <name> ...]`
  Print a named prompt asset so it can be inserted explicitly into the transcript.
- `toas prompts [prefix]`
  Browse prompt assets (including composed template assets) and one-line descriptions by library prefix.
- `toas history [limit]`
  Print the current root-to-head lineage as a bounded readable window.
  Zero-arg scope follows the shared implicit anchor: the current default lineage.
- `toas reasoning [message_ref]`
  Print reasoning retained for the latest recorded assistant model call or
  resolve a message reference across the hot journal and rotated segments.
- `toas daemon [start|stop|status]`
  Manage the local `toasd` process used for RPC-backed stepping.
- `toas host serve [--owner-pid <pid>]`
  Run a session host tied to an owner process lifecycle.
  Optional `--session <transcript_path>` sets the host-default transcript surface.
- `toas host stop [--workdir <path>] [--owner-kind <editor|shell>] [--owner-id <id>]`
  Stop and clear the recorded session host for a workdir. If owner filters are provided
  (or `TOAS_OWNER_KIND` / `TOAS_OWNER_ID` are set), stop is conditional on owner identity match.
- `toas replay-script <script_path> [--output <path>] [--dry-run]`
  Run append-first progressive replay scripts and emit artifact snapshots (`steps`, `events_tail`, `session_tail`).

`toas` commands can be routed through daemon RPC using `TOAS_RPC_MODE`:

- `TOAS_RPC_MODE=auto` (default): prefer RPC when daemon endpoint exists, fallback to local
- `TOAS_RPC_MODE=on`: require RPC path, fallback only on RPC error
- `TOAS_RPC_MODE=off`: always run local path

`step --async`, `watch`, and `cancel` are local-first async lifecycle surfaces.
Explicit compatibility opt-back remains available via `TOAS_ASYNC_BACKEND_MODE=rpc`.

Session/transcript selection precedence for step execution (informative):
1. explicit step request/session override (`--session`, async payload `session_path`/`session`)
2. host default (`toas host serve --session ...`)
3. durable selected surface mapping
4. config transcript path (`session.transcript_path`)
5. fallback `.toas/session.md`

Step execution contract:
- `step` resolves from current transcript frontier only.
- Only current frontier content (`user`/`assistant`/`control`) can select what executes next.
- `/replay` is the explicit mechanism for selecting historical non-frontier callable content.
- There is no hidden selector state that may redirect step away from transcript frontier.

## Inspect, summarize, or continue a transcript

| If you want to… | Use |
| --- | --- |
| Find a branch tip or reconstruct its transcript | Run `toas heads`, then `toas transcript <anchor>`. Save the projection to a separate file for review before adopting it as your working transcript. |
| See the model-facing conversation | Run `toas llm-input [anchor]`. Add `--envelope` to inspect packet and system shaping for that projection. |
| Browse and preview reusable prompts | Run `toas prompts [prefix]` and `toas prompt <ref>`. In the working transcript, step a user turn ending in `/prompt [ref_or_prefix]`. |
| Summarize concepts and their relationships | Step a user turn ending in `/concept-graph`. It emits an assistant turn and records a Markdown artifact. Browse its prompt with `toas prompts concept-graph`. |
| Prepare a handoff and choose when to continue from it | Step a user turn ending in `/compact`. Adopt the emitted handoff in your transcript, then run `toas session continue --name <session_name>` to create a successor. Use `/compact --verbose` to include the prompt in the output. [Compaction and continuation](docs/compaction-projections.md) |

Start at `toas --help` for CLI syntax or step a user turn ending in
`/help history` for a guide to the read-only history views. At an inference
frontier in ordinary chat or a typed state episode, use
`toas step --preview-request` to inspect the model request.

Run `toas llm-input` without a selector to inspect a fresh, open channel in
the selected working transcript. It shows the preamble and scoped turns.
A `help` draft adds a TOAS reference index and excludes main-thread turns.
A `meta` draft adds the authored main conversation through the channel
opening as a quoted `<transcript>` subject.
Close the channel with `## /TOAS:CHANNEL` to return to the main history view.
Supply an anchor or `--sources` to inspect durable history while a draft is
open. Channel stepping and `continue=` draft inspection are still pending.

If you want the chat model to see the short message IDs you use when
referring to earlier turns, set `model_turn_ids = "short"` in the
`[session]` section of `.toas/config.toml`. Run `toas llm-input --envelope`
to inspect the prefixes. Each persisted content-addressed turn gets its own
prefix, even when adjacent user turns share one model message. The default is
`"off"`.

### Enter or leave a structured state episode

End a user or control turn with `/state [goal...]` and step it. Adopt the
emitted `## TOAS:STATE [[alpha]]` turn before stepping again. Use
`/state --blank [goal...]` to seed the episode without a model call.
Use `--template <name>` to select a state template.

To approve and run a pending state batch, review its operations, then add
a standalone `/approve` line in a USER or CONTROL turn after the pending
state and step it. TOAS adds the missing shell command grants for that
batch to the session policy and runs the pending operations on that step.
The CONTROL RESULT reports the grants added. Keep the approval turn in
the working transcript to retain its grants on that lineage.

State batch RESULT headings include a run and operation identifier. Keep
the heading when editing or moving a result to preserve its attribution.
Deleting a result removes that operation's output from the next model
request. Unverified results from a batch are included as authored
observation text.

Recover a recorded batch with `toas transcript n1 --attempt attempt1`,
using the durable message ID of the state that proposed it. The command
prints adoptable USER/RESULT turns with their original execution handles.
Review the output before appending it to the working transcript. Attempts
are numbered by when they started, so an interrupted attempt still occupies
its number. For a sealed journal, use a source-qualified anchor such as
`toas transcript 000001:n1 --attempt attempt1 --sources segments`.

For ordinary commands in a state episode, `step` dispatches intent from the
latest USER or CONTROL turn. An explicit `/run` there still searches the
preceding transcript for a plan.

A rejected state proposal appears in an inert block with the validation
error. Adopt the result and step again to include the rejection in the
next state request.

If an authored STATE turn contains invalid YAML, `toas step` reports the
cause and location in the YAML body on stderr. Correct the turn in the
working transcript and step again.

After a model proposes `outcome: complete`, a new user observation continues
the episode. To return to conversation, add a standalone `/done` line in a
user or control turn and step it. Adopt the emitted assistant handoff, then
add your next user turn. The conversation model input carries the handoff in
place of the closed episode's state turns. If you lose the handoff output,
rerun the same exit against the current journal or recover the completed
episode with `toas transcript <anchor>` using the default projection.

## Operating Modes

### 1. CLI-pure local mode (no daemon)

Use this when you want deterministic local execution with no RPC path.

```bash
TOAS_RPC_MODE=off uv run toas step
```

You can also set it for a shell session:

```bash
export TOAS_RPC_MODE=off
```

### 2. Daemon-backed CLI mode

Use this when you want normal `toas` commands to prefer daemon RPC and keep local fallback behavior.

```bash
uv run toas daemon start
TOAS_RPC_MODE=auto uv run toas step
uv run toas daemon status
```

To bias hard toward RPC while still falling back on explicit RPC errors:

```bash
TOAS_RPC_MODE=on uv run toas step
```

For async lifecycle commands, you can opt back to RPC compatibility mode explicitly:

```bash
TOAS_ASYNC_BACKEND_MODE=rpc uv run toas step --async
```

### 3. Persistent Vim channel mode

Use this for lowest per-step latency in editor workflows.

```vim
:ToasStep
```

`ToasStep` uses a persistent RPC channel to `toasd` and falls back to `:read !toas step` if needed.

Editor ownership behavior:
- Vim exports `TOAS_OWNER_KIND=editor` and a stable `TOAS_OWNER_ID` for the Vim process.
- On `VimLeavePre`, the plugin runs `toas host stop` in the workspace.
- Because owner identity is exported, host stop only tears down the matching editor-owned host.

## Shell Policy

- A frontier line of the form `$ ...` is treated as explicit user shell intent.
- That user-shell path is not restricted by TOAS command allowlists or workspace fences.
- The model-addressable `exec` and `shell_script` tools use the effective assistant shell grants.
- Assistant loose `command:` proposals project as:
  - single-line: `$ ...`
  - multiline: preserved multiline command text (not flattened to one line)
- Multiline user execution uses tail-armed structured command shape (for example tail YAML `command:` / `cmd:` blocks), not `$` plus trailing prose.

### Shell Grant Scopes

- `/shell list`
- `/shell add <grant> [--scope <scope>]`
- `/shell remove <grant> [--scope <scope>]`
- `/shell unset <grant> [--scope <scope>]`
- `/shell reset [--scope <scope>]`

For an executable invoked by path, use an exact grant such as
`/shell add ./scripts/check.sh`. Use `/shell add prefix:./scripts/` when
you intend to grant every executable token starting with that path prefix.

A step uses one policy snapshot. The default mutation scope is `session`.
When you run a session grant command in the transcript, keep the declaration
from its output in the working transcript to apply the change on the next
step. Put declarations in their own USER or CONTROL turn. Use CONTROL to
keep them out of the model's input. You can edit the declarations directly.
TOAS reads them in transcript order and uses the resulting policy for both
`/shell list` and bounded assistant commands. Stepping a declaration-only
turn syncs it without calling the model.

```text
## TOAS:CONTROL

Shell policy: add prefix:jj
```

Use `Shell policy: remove <grant>` to deny a grant at session scope,
`Shell policy: unset <grant>` to clear that grant's session edit, and
`Shell policy: reset` to clear all session edits.
To carry a grant forward from an older transcript, add a declaration with
the grant you want to keep.

| Scope | Storage |
| --- | --- |
| `global` | System config, typically `/etc/toas/config.toml` on Unix or `%ProgramData%/toas/config.toml` on Windows. Set `TOAS_SYSTEM_CONFIG` to relocate it. |
| `user` | User config at `~/.config/toas/config.toml`, with the existing `~/.toas.toml` taking precedence when present. |
| `workspace` | Project config at `.toas/config.toml`, with the existing project `toas.toml` taking precedence when present. |
| `session` | Adopted declarations on the current transcript branch. Standalone `--control` changes are recorded in session history. |
| `transient` | Highest-priority grant layer for the current transcript lineage. |

Layers apply from defaults through global, user, workspace, session, and
transient. `unset` clears a grant edit at the selected scope, and `reset`
clears that scope's grant edits. Legacy history records labeled global, user,
or workspace remain in history. Restore any desired grants explicitly in the
corresponding config scope.

An explicit user `/run` selection executes shell operations with the same
authority as a user `$` command. Assistant shell execution uses the effective
grant policy.

To manage assistant executable grants in Python, preview the starter with
`toas policy init --dry-run` and write it with `toas policy init`. An active
`.toas/policy.py` decides grants for ordinary assistant frontier calls and
can opt into the transcript and configuration grants above via
`legacy_shell_grants()`. Its payload hook can inspect the selected session
path and recent main-thread turns from the submitted transcript.
See [executable grant policy](docs/executable-policy.md).

Examples:

```text
/shell add prefix:jj
/shell add prefix:git --scope workspace
/shell remove echo --scope user
/shell reset --scope transient
```

### Callable Schema

Canonical callable shape:

```yaml
- operation: echo
  intent: describe why this call exists
  params:
    text: hello
```

Compatibility aliases are accepted and normalized:
- `operation` or `tool_name`
- `params`, `args`, or `arguments`
- `intent` or `intention`

For `exec` operations, choose one input form:
- use `params.argv` for explicit argv execution
- or use `params.command` / `params.cmd` string sugar

Existing `shell` tool calls and journal entries still resolve through the
compatibility alias. The `/shell` commands still manage assistant grants.

## Executable fences

Use `toas prompt code-fences` to see the active fence syntax and complete examples.

| Fence header | Effect |
| --- | --- |
| `python exec` | Run the body from a content-addressed script in `.toas/scratch/`. |
| `python write path=example.py` | Save the body to a workspace file. |
| `python write path=example.py exec` | Save the body and run the saved file. The saved file remains even if execution fails. |
| `python replace path=example.py` | Replace a matching block using an adjacent `python search` fence or an explicit `search=` block reference. |

Use `write path=<dest> exec` in place of the retired `persist=true` attribute.
For save-and-run, `path=` is relative to the workspace and `cwd=` sets the
child process's working directory.

Use `out=logs/stdout.txt` and `err=logs/stderr.txt` on a Bash fence to
capture streams in workspace files. Set `append_out=true` or
`append_err=true` to keep existing bytes and append the new output.
The RESULT reports the destination for each captured stream.

When an assistant Bash fence exits nonzero, TOAS reports the exit and stops
before later actions in the turn. Set `continue_on_error=true` on the
failing fence to let those actions run.

When a standalone inline Bash fence is denied and TOAS stages a retry,
edit the emitted USER fence, adopt it into the transcript, and step again.
Any staged remainder becomes available for separate adoption after the
retry succeeds.

## Tool Notes

- `capability_help` is a model-addressable, read-only tool for compact capability detail by topic or tool name (`core`, `shell`, `editing`, `debug`, `all`, or a tool name).
- `procedure` loads and runs named reusable procedure assets (for example `repo_discovery_triage_v1`).
- `write_file` explicitly creates or overwrites a workspace file with full provided content.
- `echo_block` echoes multiline payloads with simple diagnostics (`line_count`, `leading_spaces`) for YAML/debug workflows.
- `replace_block` supports optional indentation controls:
  - `search_indent`
  - `replacement_indent`
  These are applied deterministically before match/replace to reduce YAML block-scalar whitespace mismatch failures.
- `get_structure` maps Python `def`/`class` structure for a file or directory (with line ranges).
- `replace_range` replaces an explicit line range in a workspace file.

Example split workflow:
1. Run `get_structure` on a Python file to find target function `start_line`/`end_line`.
2. Run `replace_range` for that span with two new function definitions in `replacement_block`.
   Optional: pass `indent` to left-prefix each non-empty replacement line (for example Python block indentation).
   Optional: pass `context_start` and/or `context_end` to verify boundary lines before replacement.

## Layer Semantics

- `/config` defines operator baseline capability/default space.
- Transcript commands (for example `/model ...`, `/env ...`) define branchable transcript state.
- Capability validation happens at consumption frontier (for example inference step), not at write-time intent capture.
- When selected capability is unavailable at frontier, TOAS emits explicit continuation guidance; it does not silently fallback.

## Selector Commands

- `/prompt [ref_or_prefix]` is the canonical prompt selector:
  - no arg: list top-level prompt namespaces
  - non-leaf prefix: list children
  - leaf ref: render prompt content (fragment or composed template asset)
  - shortcuts: `code-fences` (`session-start/templates/pragmatic-fence-read_v1`), `default` (`session-start/templates/pragmatic-default_v2`), `state-swe` (`state/swe_v1`), `state-triage` (`state/triage_v1`)
- `/prompts [prefix]` remains as a compatibility alias.
- `/model [name]`:
  - no arg: list available models from current capability space (catalog first, fallback/defaults after)
  - with arg: set transcript-scoped model intent (validated at inference frontier)
- `/backend [id]`:
  - no arg: list configured backend aliases
  - with arg: set transcript-scoped backend intent (validated at inference frontier)
- `/env` modifiers are transcript-scoped execution-surface deltas:
  - `/env set <KEY> <VALUE>`
  - `/env unset <KEY>`
- `/extract [--verbose] [index]` previews/adopts callable intent from the latest assistant message.
- `/run p1` runs the first executable plan in the latest assistant turn.
  `/run p1.o2` selects its second operation. A bare `/run` selects the whole turn's executable sequence.
- `/stage p1` emits a user turn containing `/run p1`. Step that turn when
  you want to execute the reference.
- `/replay [--dry-run] [--index <n>] [--force]` re-executes historical callable intent.
- queue continuation controls for replayed multi-op plans:
  - `/replay --resume <queue_id>`
  - `/replay --approve <queue_id>`
  - `/replay --skip <queue_id>`
  - `/replay --cancel <queue_id>`

### Offline permission handoff

Use `toas decision` when an offline run should stop at an assistant shell
grant denial. It adopts the bounded run's output into the working transcript
before publishing the request. Use the same state directory and transcript
for each command.

If model generation fails, `decision start` saves completed results in the
working transcript before exiting with the model error.

```sh
toas decision --state-dir .toas/decisions start 8
decision_id=ID_FROM_START
toas decision --state-dir .toas/decisions reply "$decision_id" deny
toas decision --state-dir .toas/decisions adopt "$decision_id"
toas step
```

The bundled inbox is the default. For live delivery, pass
`--live-executable /path/to/agent-messaging` to `start`, `publish`, and
`adopt` or `wait`, and reply in the messaging channel. `publish <id>` retries delivery
after a failure using the same decision ID. `adopt <id>` reports pending
while awaiting a reply and appends a deny exactly once. The next ordinary
step is explicit. For an allow reply, take over in the transcript and
choose the next operation yourself. If you use `--session`, pass the same
path to these commands and to the next step.

To have a separate process wait and adopt the reply, run
`toas decision --state-dir .toas/decisions wait "$decision_id"`. It polls
every two seconds by default. Use `--poll-interval SECONDS` to change the
cadence or `--timeout SECONDS` to stop waiting with exit status 2.
An in-flight poll can finish before the timeout is reported. The waiter
prints its outcome and exits after adoption. Run ordinary `toas step`
when you are ready to advance the transcript.

## Runtime Defaults

The local model client defaults to:

- `TOAS_LLM_BASE_URL=http://localhost:8080/v1`
- `TOAS_LLM_API_KEY=not-needed`
- `TOAS_LLM_MODEL=qwen3.5-35b-a3b`

That matches a local OpenAI-compatible `llama-cpp` style setup.

## Config Workflow

By default, `/config set` and `/config unset` change session overrides. Use
`--scope workspace` to write project defaults from the transcript:

```text
/config set generation.max_tokens 4096 --scope workspace
/config show generation.max_tokens --sources
/config unset generation.max_tokens --scope workspace
```

File scopes are `workspace`, `user`, and `global`. TOAS reports the file it
updated. The workspace scope usually writes `.toas/config.toml` and uses
`toas.toml` when that compatibility file exists. Use `/config paths` to inspect
the resolved files. On the next step, `/config show <key> --sources` shows the
effective value and its winning source. A session override can still take
precedence over a file edit. A successful file edit can reformat the TOML and
remove comments.

For your first model, add its server and discover what it offers:

```text
/config endpoint add local http://localhost:8080/v1
/models refresh local
```

Discovery prints selection commands such as `/model select local Qwen.gguf`.
Use one to select the model, then send your message. Selection creates the
target automatically and keeps the server's exact model identifier, including
any path prefix. You do not need to set an endpoint default or create a target
manually. If authentication is required, configure the endpoint's `api_key_ref`
before discovery. `/models known local` shows the selection commands again
without another server request.

In session:

```text
/config show
/config show --sources
/config set generation.thinking_mode disabled
/config set generation.max_tokens 4096
/config set generation.max_retries 2
/config set generation.retry_delay_s 0.25
/config unset generation.max_retries
/config restore
/config load ./.toas/config.toml
/config save ./.toas/config.toml
/config set runtime.context_budget_mode strict
/config set runtime.streaming_mode enabled
/config set runtime.async_runs enabled
/config set runtime.cancellation_mode enabled
/config set storage.hot_journal_limit_mb 4
/config set storage.hot_journal_limit_mb 0
/config set capability_advertisement.profile core
/config set capability_advertisement.hidden_tools echo_block
/config set backend_startup.thinking_budget_tokens 0
/config backend list
/config backend add local http://localhost:8080/v1
/config backend set local.model qwen3.5-35b-a3b
/config backend capture local
```

Set `capability_advertisement.skill_allowlist` to advertise only the listed skill
names. Omit it to start with all discovered skills, or set it to `[]` to advertise
none. `capability_advertisement.skill_denylist` removes names from either
selection. These settings only affect model-facing catalogs. Skills remain
available by name or alias.

Choose the shell executable and its command-mode flags in project config:

```toml
[runtime]
shell_runtime = ["/opt/openai_s_own_sh/bin/sh", "-lc"]
```

Use `["/bin/sh", "-lc"]` for the system shell, or `[]` for automatic selection.
This applies to shell scripts and user commands that require shell syntax.
Direct executable `argv` calls keep their own executable. A selected runtime
that cannot start fails visibly; it does not fall back to a different shell.
The script is appended as one argument, so include the shell's command-mode
flags in the prefix. Environment profiles and PATH remain separate choices.

For a session override, use `/config set runtime.shell_runtime '/bin/sh -lc'`.
The `shell_script` tool also accepts `runtime: ["/bin/sh", "-c"]` for one call,
and executable fences accept `sh exec runtime="/bin/sh -c"`. Per-call selection
takes precedence over effective config, followed by automatic selection.
Use TOML argv arrays for native Windows paths; in string forms quote paths
containing spaces and use `/` separators (for example `C:/Program Files/...`).

Project defaults (`.toas/config.toml` preferred, `toas.toml` compatibility):

```toml
[generation]
thinking_mode = "enabled"
max_retries = 2
retry_delay_s = 0.25

[llm]
base_url = "http://localhost:8080/v1"
model = "qwen3.5-35b-a3b"
api_key_source = "env"
api_key_ref = "TOAS_LLM_API_KEY"

[[llm.models]]
id = "qwen3.5-35b-a3b"
label = "Qwen Local"
tags = ["local", "fast"]
notes = "default local loop"

[[llm.models]]
id = "gemma3-27b-it"
label = "Gemma 3 27B"
tags = ["local", "strict-shape"]

[runtime]
context_budget_mode = "balanced"   # runtime-adjustable by TOAS
streaming_mode = "enabled"         # runtime-adjustable by TOAS
async_runs = "enabled"             # runtime-adjustable by TOAS
cancellation_mode = "enabled"      # runtime-adjustable by TOAS
thinking_stream_mode = "disabled"  # runtime-adjustable by TOAS; optional thinking stream projection
prompt_progress_mode = "disabled"  # runtime-adjustable by TOAS; optional prompt-processing progress projection

[storage]
hot_journal_limit_mb = 4            # decimal MB; 0 disables automatic events.jsonl rollover
reasoning_retention = "full"        # full, presence, or none for model-call reasoning

[capability_advertisement]
profile = "core"                   # core|full|debug
# native_tools = ["read_file", "search"]  # opt-in native schemas
hidden_tools = ["echo_block"]
# skill_allowlist = ["capture-work-narrative", "workboard"]
# skill_denylist = ["workboard"]

[backend]
mode = "external"                  # external|managed-local

[backend.managed_local]
command = ["python", "-m", "llama_cpp.server", "--model", "/path/model.gguf"]
cwd = "."
health_url = "http://127.0.0.1:8080/health"
health_timeout_s = 15.0

[backend.managed_local.env]
CUDA_VISIBLE_DEVICES = "0"

[backend_startup]
thinking_budget_tokens = 0         # startup-only constraint; requires backend restart/apply
```

With `storage.reasoning_retention = "full"`, TOAS stores provider-returned
reasoning text on model-call records even with minimal tracing. Use
`"presence"` to keep only the presence indicator or `"none"` to omit both
from new model-call records. Use `toas reasoning` to read retained text.

Managed lifecycle commands (daemon RPC mode):

```text
toas backend status
toas backend start
toas backend stop
toas backend restart
```

Precedence is:
- session override (`/config set`)
- config files (global + project layered; highest precedence is project `toas.toml` compatibility when present)
- environment defaults/runtime defaults

### Tool advertisement lane

In `[capability_advertisement]`, set `lane` to choose what the default and
code-fences seeds teach and what the conversation request advertises.

| Lane | Seed and request |
| --- | --- |
| `text-callable` | Teach the seed's text or fence protocol. Send no native schemas. |
| `native` | Teach native calls. Send schemas for the visible names in `native_tools`. |
| `none` | Use conversation and synthesis guidance. Send no native schemas. |

Use a `chat_messages` target with either an OpenAI-compatible endpoint or
the `gemini-rest` provider:

```toml
[capability_advertisement]
lane = "native"
native_tools = ["read_file", "search"]
```

Only names visible in the effective profile and outside `hidden_tools` are
advertised. If the target is incompatible or the selection has no visible
tools, the step reports why before sending a request. The `llm_call` record
captures the lane, its source, and the native fields sent.

When a native call is staged, append the assistant turn and step again to
execute it. Append the emitted result blocks unchanged. Put any follow-up
question in a new `## TOAS:USER` block. An OpenAI-compatible target can then
send results with their original call IDs. Gemini REST sends adopted results
as text, as do OpenAI-compatible targets for edited, incomplete, or repeated
batches.

To switch for the current session, use `/config set capability_advertisement.lane none`.
The setting affects future prompt renders and requests. Replace old seed
text explicitly if it still teaches a previous lane. TOAS continues to
recognize inbound calls independently of what it advertises.

When `lane` is omitted, `prompt.ingress` continues to select seed guidance
and `native_tools` controls the schemas sent to OpenAI-compatible targets.
In that configuration, the legacy `native_echo = true` selects `echo` only
when `native_tools` is omitted. Gemini REST requires an explicit native lane
to send function declarations.

### Automatic Event-Journal Rollover

`storage.hot_journal_limit_mb` sets the rollover threshold for
`.toas/events.jsonl`. The default is 4 decimal MB. Set it to `0` to disable
automatic rollover. Once a step is durable, TOAS seals an over-limit hot
journal under the next segment ordinal, such as
`.toas/segments/000001-events.jsonl`. The new `events.jsonl` carries the active
branch prefix and its policy and state records forward. Older segments remain
part of the recoverable logical history.

TOAS adds the bytes in the carried prefix to the configured threshold so
the prefix alone does not trigger another seal. A successful LLM call can
further raise the threshold to
`16 × (request input tokens + generated response tokens)`. That allowance
covers normal JSONL framing and keeps a context-fitting active transcript from
triggering repeated seals simply because its durable representation is larger.
The protection is not saved back into configuration: the next successful,
smaller seed or handoff successor replaces it, allowing ordinary size-based
rollover again.

This storage operation never compacts, rewrites, or creates a successor for
the working transcript. Use `/compact` and the explicit `:ToasRotate` session
workflow when an operator wants a semantic handoff or a new transcript.

## Development

TOAS's canonical routine check posture lives in
[`docs/checks.md`](docs/checks.md). The local check spine is:

```bash
scripts/check.sh
```

The gated routine set is portable and uses `uv` directly:

```bash
uv run pytest
uv run pytest tests/acceptance -m acceptance --no-cov -q
uv run ruff check src tests
uv run mypy
```

Default test runs include coverage checks by default (`--cov=toas`,
`--cov-fail-under=100`, and `--cov-max-missing-files=0`) and exclude acceptance
and vim experiment tests through pytest marker addopts.

For focused coverage during refactor work, use `scripts/targeted_coverage.py`
to clear the repo-wide pytest coverage addopts and measure only the modules
passed with `--cov`:

```bash
uv run python scripts/targeted_coverage.py \
  --cov toas.runtime.local_request_handler_edges \
  --fail-under 100 \
  --max-missing-files 0 \
  -- tests/test_runtime_local_request_handler_edges.py -q
```

### Host-stdio cancel race exerciser

The demo async client can reproduce the Vim-style double-cancel timing race
while consuming the same persistent host wire protocol. Start with a frontier
that will invoke the model, then tune the two delays around the expected end:

```bash
TOAS_HOST_STREAM_DEBUG=1 PYTHONPATH=src \
  uv run python src/toas/cli_demo_async_client.py \
  --transport stdio-host --subscribe --workdir . --ignore-owner-check \
  --cancel-after-s 1.0 --second-cancel-after-s 4.5 \
  --max-seconds 30 --read-timeout-s 1 --request-timeout-s 10
```

The timestamped `ui` lines keep outer run state separate from inner
`llm_answer`, `tool`, and `projection` lanes. The client continues through both
scheduled cancel requests even if natural completion wins first, so repeated
runs expose both sides of the boundary. The final status is taken from the
host's `push_complete` payload rather than inferred from an inner-lane event.

For bounded, repeatable breakpoint discovery, use the isolated fake-model
sweep. Each trial gets a fresh temporary TOAS workspace; the main project
history is not touched:

```bash
uv run python scripts/cancel_race_sweep.py \
  --first-start-s 2.5 --first-stop-s 2.75 --first-step-s 0.05 \
  --second-start-s 0.05 --second-stop-s 0.05 --repeats 3 --timeout-s 8
```

The first-cancel and second-cancel ranges can both be swept. Keep the range and
repeat count explicit: this is a timing-race exerciser, not an unbounded fuzzer.

## Vim Persistent Channel

TOAS includes a minimal Vim plugin at `vim/plugin/toas.vim`.

- `:ToasStep`
  Prefers async run/watch flow over persistent RPC (`step_async` + `watch`) and inserts returned blocks after the cursor.
  Falls back to synchronous `step` RPC, then CLI fallback if RPC is unavailable.
  In non-blocking mode it inserts a per-run sentinel region and streams updates in place.
- `:ToasStepAsync`
  Starts async step execution and stores `g:toas_active_run_id`.
- `:ToasWatch [run_id] [--follow]`
  Polls watch events for the active run (or explicit `run_id`) and appends streamed output.
- `:ToasCancel [run_id]`
  Requests cancellation for the active run (or explicit `run_id`).

Quick setup in Vim:

```vim
set runtimepath^=/path/to/toas/vim
```

In a transcript buffer, run `:ToasChannelFolds` to highlight channel boundaries
and scoped turns and enable folding for closed channels in that window. Place
the cursor inside a closed channel and use `zc` to collapse it and `zo` to
expand it. An unfinished channel stays visible. After adding or removing a
closer, use `zx` to refresh the fold ranges.

Optional socket override:

```vim
let g:toas_socket_path = '/custom/path/.toas.sock'
```

Optional non-blocking toggle (default enabled):

```vim
let g:toas_step_nonblocking = 0
```

## Daemon Recovery Notes

- stale socket files are cleaned before daemon start if the endpoint healthcheck fails
- `toas step` and other RPC-routed commands fall back to local execution on RPC errors
- `toas daemon stop` uses SIGTERM with SIGKILL fallback if termination does not complete
- on Windows, named pipes are implemented in transport code but still require real Windows runtime verification in your target environment

## Latency Benchmark

Run local benchmark comparisons with:

```bash
uv run toas-bench --iterations 20 --json
```

Current local sample (8 iterations):

- `spawn_local_cli_step` p50: ~200ms
- `cli_over_rpc_step` p50: ~198ms
- `persistent_rpc_step` p50: ~2.7ms

Interpretation:

- CLI spawn dominates latency even when RPC is used under the hood
- direct persistent channel path (the Vim integration target) is materially faster

## Key Docs

- [docs/vision.md](docs/vision.md)
- [docs/roadmap.md](docs/roadmap.md)
- [docs/runtime-ownership.md](docs/runtime-ownership.md)
- [docs/runtime-direction.md](docs/runtime-direction.md)
- [docs/execution-model.md](docs/execution-model.md)
- [docs/capabilities.md](docs/capabilities.md)
- [docs/llm-notes.md](docs/llm-notes.md)
- [docs/protocol-notes.md](docs/protocol-notes.md)
- [AGENTS.md](AGENTS.md)
